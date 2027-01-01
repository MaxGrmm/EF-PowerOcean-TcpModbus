[Documentation](README.md) / Protocol Notes

# EcoFlow PowerOcean – Modbus TCP Protocol Notes

Background on how the PowerOcean speaks Modbus TCP, and on the reasoning behind
this integration's register handling.

**This file deliberately does not list registers.** The register map is code:

> [`custom_components/ef_powerocean_tcpmodbus/powerocean/registers.py`](../custom_components/ef_powerocean_tcpmodbus/powerocean/registers.py) → `MODBUS_REGISTERS`

<!-- toc -->

## Contents

- [Sources](#sources)
- [Enabling Modbus](#enabling-modbus)
- [Connection](#connection)
- [Data types and word order](#data-types-and-word-order)
- [How the integration reads](#how-the-integration-reads)
- [Polling and reconnecting](#polling-and-reconnecting)
- [Not yet mapped](#not-yet-mapped)
- [Where the specification and the hardware disagree](#where-the-specification-and-the-hardware-disagree)
- [Values only available in the Cloud API](#values-only-available-in-the-cloud-api)
- [Writing registers](#writing-registers)
- [Battery power limits](#battery-power-limits)
- [Battery power switch](#battery-power-switch)
- [Disclaimer](#disclaimer)

<!-- tocstop -->

## Sources

1. **EcoFlow Open Modbus Protocol V1.0** (10 June 2026).
   EcoFlow's own register table for the PowerOcean and Ocean2 series. Every
   register the integration reads is in it, at the address it gives plus 40001,
   except Inverter Reactive Power (40024, 0x0017), which is only in the schema below.
   Where it disagrees with the hardware, the hardware wins, see
   [Where the specification and the hardware disagree](#where-the-specification-and-the-hardware-disagree).
   A copy is kept in [docs/EcoFlow_Open_Modbus_Protocol_V1.0_June_2026.pdf](EcoFlow_Open_Modbus_Protocol_V1.0_June_2026.pdf).
2. **[EcoFlow's register schema](https://github.com/ecoflow-oasis-official/ha-ecoflow-official/blob/main/custom_components/ha_ecoflow_official/registers_schema.py)**, from EcoFlow's official Home Assistant
   integration. It lists registers the V1.0 protocol leaves out or marks reserved.
   Those are read by the register scan as `CANDIDATE_REGISTERS` until the hardware
   confirms what they hold.
3. **[EcoFlow's Local API page](https://cdn-fe.ecoflow.com/69dc953de3f384f94257f6a2/20261117/local-api.html?product=PowerOcean)**
   (17 November 2026), the public form of the schema's table. It corrects the V1.0
   protocol in places, see
   [What the Local API page corrects](#what-the-local-api-page-corrects), but says
   nothing about word order or the Ocean 2.
4. **Cross-checks against the EcoFlow web portal.** Live values read over Modbus,
   compared against what the portal reported for the same system at the same
   moment. This is what settles any disagreement about what a register holds.
5. **Community reverse engineering.** The original version of this document was
   produced by scanning 40001–44096 on a PowerOcean Plus and matching values
   against the Cloud API, before the specification was published. It has since
   confirmed every region the integration reads.

## Enabling Modbus

Modbus stays off until an installer changes the control mode of the inverter to **Modbus
control** in the EcoFlow Pro app. See [Prerequisites](../README.md#prerequisites).

## Connection

| Parameter      | Value                                                     |
| -------------- | --------------------------------------------------------- |
| Protocol       | Modbus TCP                                                |
| Port           | 502                                                       |
| Unit / slave   | 1 (the device answers on effectively any unit ID)         |
| Functions      | `0x03` read holding registers, `0x06` / `0x10` for writes |
| Addressing     | Direct 4xxxx addresses (specification address + 40001)    |
| Address window | 40001–44096, and nothing outside it                       |

The window was measured by probing 0–60000 and bisecting the edges. `0x04` read
input registers answers over exactly the same range, and `0x01` / `0x02` answer
nothing at all, so there is no second address space to search: anything reachable
is reachable through `0x03`.

The specification gives its addresses from 0x0000 and says "Starting address:
40001 (Decimal) onwards". That is literal: register 0x0206 is read at address
40519 on the wire, not at 518 as the usual 4xxxx convention would have it.

## Data types and word order

Modbus registers are 16 bits, so anything wider spans consecutive registers.
**Reads and writes disagree about word order.** What the hardware actually does,
measured on a PowerOcean Plus:

| Direction      | Word order          |
| -------------- | ------------------- |
| Read (`0x03`)  | low word first      |
| Write (`0x10`) | **high word first** |

For a 32-bit value read from address _N_:

| Word           | Address | Contents  |
| -------------- | ------- | --------- |
| `registers[0]` | _N_     | low half  |
| `registers[1]` | _N_ + 1 | high half |

A `battery_capacity` of 100000 Wh (`0x000186A0`) therefore arrives as
`registers[0] = 0x86A0` and `registers[1] = 0x0001`.

A write of the same value must send `0x0001` first and `0x86A0` second. Sending it
in read order is not rejected: the device stores the words, interprets them high
word first, and acts on a value 65536 times too large. This is what makes a 32-bit
write look like it succeeded while nothing happens — see
[Writing registers](#writing-registers).

The proof is the device's own read-back. Write `500` to the battery power setpoint
low word first and a few seconds later the register reads `32768000` (= 500 << 16),
because the device re-publishes its internal value in read order. Write it high
word first and the register reads `500`, and the inverter follows the setpoint.

The three-phase Ocean 2 differs on the read side: it publishes 32-bit values
**high word first**, so a PV string voltage of 486.9 V arrives as `0x43F3`,
`0x7333` and decodes to a denormal close to zero when read low word first. The
model traits in `powerocean/models.py` (`high_word_first`) carry this per model. How the
Ocean 2 orders words on writes has not been measured.

Four layouts occur, modelled as `RegisterType` in `powerocean/registers.py`:

| `RegisterType` | Words | Notes                                                        |
| -------------- | ----- | ------------------------------------------------------------ |
| `UINT16`       | 1     | Percentages, counts, fault codes, enums                      |
| `UINT32`       | 2     | Capacities and power limits. `(high << 16) \| low`           |
| `FLOAT32`      | 2     | IEEE 754, word-swapped. Live power, voltage, current, energy |
| `SERIAL`       | 8     | 16 ASCII bytes, high byte first within each word             |

## How the integration reads

Registers are declared individually with absolute addresses and a register type that determines the size.
The read plan is automatically optimized into read blocks.

A new block starts when the gap to the next register exceeds `MAX_REGISTER_GAP`
(48 words) — reading a few dozen unused registers is cheaper than a second round
trip — or when a block would exceed `MAX_REGISTERS_PER_READ` (125, the ceiling for
a single Modbus response).

The write-only heartbeat (40608) is never read, so the effective feed-in cap after
it takes a read of its own. Optional registers outside the required reads, such as
the grid connection code, get reads of their own too. On a PowerOcean Plus with
the default entities:

| Block       | Start | Words | Contents                               |
| ----------- | ----- | ----- | -------------------------------------- |
| Device info | 40002 | 12    | Product type, serial number, firmware  |
| Reactive    | 40024 | 1     | Inverter reactive power                |
| Grid code   | 40513 | 1     | Grid connection code                   |
| Live        | 40519 | 89    | Power, limits, voltages, currents, PV  |
| Feed-in cap | 40609 | 2     | Effective export cap                   |
| Faults      | 42049 | 45    | Fault count and codes, per-battery SOC |
| Energy      | 42161 | 100   | Lifetime and daily energy counters\*   |

\* In kWh, except on the three-phase Ocean 2 and the single-phase Ocean 2 Plus, which report them in Wh
(`energy_in_watt_hours` in the model traits). Over 22 minutes its solar-today
counter rose by 189 while the solar power register averaged 517 W, which
integrates to 190 Wh.

## Polling and reconnecting

The integration polls the inverter every **Poll Interval**. Each poll reads only the registers that
enabled entities, the control loop and the reading checks need, so disabling sensors
you don't use makes polls lighter. The serial number and firmware are read again each
time the connection opens.

A request the connection loses, such as when the inverter closes an idle connection, is
sent once more on a new connection. If a poll still fails, the entities become
unavailable until the next one succeeds. A lost connection is retried within the poll
after 0, 5, 10 and 20 seconds, then again 30 seconds later. If the inverter can't be
reached when Home Assistant starts, the setup is retried automatically in the
background.

With Modbus Control on, a heartbeat is written to the inverter independently of the
polls, to keep control from passing back to the EcoFlow app. The entities stay
available while an idle connection is closed: the next write or heartbeat reopens it.

## Not yet mapped

The specification documents a few registers the integration does not read, as
they add nothing to what it already shows:

- **40514** UTC time, whose format the specification leaves open ("Note
  compatibility").
- **40518** time zone, which the specification says is unused.
- **40558** System Working Mode Setting. Self-consumption is the only mode it
  offers, AI being reserved, and the mode the inverter runs in is already decoded
  from the System Status (40530).
- **42113**, **42129** and **42145**, net energy since midnight at the meter,
  inverter and battery. Each is the difference of two daily counters already
  read, and like them is not trusted to reset at midnight.

Some registers that are read are **signed** 32-bit values, which
`RegisterType.INT32` and `decode_register` both handle.

## Where the specification and the hardware disagree

The specification is a trial version, and the hardware departs from it in a few
places. Each of these is measured, and the code follows the hardware:

| Specification                                                                                   | Hardware                                                                                                                               |
| ----------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| "Starting address: 40001 (Decimal) onwards"                                                     | Literal: specification address + 40001 on the wire, see [Connection](#connection)                                                      |
| "Data storage method: big end", yet Note 1 has `0x12345678` on the wire as `56781234`           | Reads are low word first, as Note 1 says. Writes are high word first, as the header says. See [word order](#data-types-and-word-order) |
| 32-bit values low word first on every product                                                   | The three-phase Ocean 2 and the single-phase Ocean 2 Plus read high word first (`high_word_first`)                                     |
| Energy counters in kWh                                                                          | The three-phase Ocean 2 and the single-phase Ocean 2 Plus report Wh (`energy_in_watt_hours`)                                           |
| System Control Command (40534) and Heartbeat (40608) are write-only                             | Reading 40534 is answered on the PowerOcean Plus. 40608 is kept out of the reads                                                       |
| Backup Power Ratio (40536) is read-write                                                        | The PowerOcean Plus acts on it from firmware 3.0.22.23; older ones keep acting on the app's value                                      |
| Limitation Percentage of Feed to Grid (40573) and Maximum Grid Feed Power Current (40609) exist | Not on the PowerOcean Plus, see `unsupported_models` and the model traits                                                              |
| System Status (40530) bits 4–6: 0 standby, 1 self-consumption, 2 AI                             | Also 7, while the battery follows a Modbus setpoint or charges to the app's reserve. It is not battery heating                         |
| System Status (40530) bits 7–10: the control method                                             | Keeps the last method after control is handed back, when bit 11 clears                                                                 |

### What the Local API page corrects

- 40571 is positive to charge, negative to discharge.
- 40014, 40537, 40538, 40540 and 40573 are read-write; 40558 is write-only.
- 40003's values carry the codenames JT303, JT321 and RE307.
- Bits 8-9 of 40534 are a [battery power switch](#battery-power-switch).

Product Number (40003) only names the three PowerOcean products, so an Ocean 2
cannot be told apart by it. The model the device reports only pre-fills the setup
form, and the one chosen there is what the integration uses.

## Values only available in the Cloud API

The Cloud API returns far more than Modbus exposes. To see it, log in to
https://user-portal.ecoflow.com and find the `detail?<serialnumber>` request in your
browser's network tab. The extra data falls roughly into these groups:

| Group                     | What it adds                                                            |
| ------------------------- | ----------------------------------------------------------------------- |
| Battery internals         | Cell voltages, per-pack temperatures, state of health, cycle counts     |
| Inverter internals        | DC bus, leakage current, relay states, MPPT temperatures and insulation |
| Arc-fault detection       | AFCI enable state, self-test results, per-channel faults                |
| Per-phase power           | Active, reactive and apparent; Modbus has only voltage and current      |
| Grid safety settings      | Around 180 protection thresholds, ride-through and derating curves      |
| Scheduling and dispatch   | Time-of-use, peak shaving, VPP and AI mode configuration                |
| Detailed error codes      | Per-module error lists; Modbus gives a count plus 20 codes              |
| Monthly and yearly energy | Modbus carries daily and lifetime totals only                           |
| Connectivity and site     | Wi-Fi, Ethernet and 4G status, system name, location, timezone          |

## Writing registers

> [!CAUTION]
> In `40534`, **bit 0 forces the system off-grid and bit 1 shuts it down.** Never write
> this register by hand. The integration refuses any command with these bits, or with
> bits nobody has described (`CONTROL_COMMAND_UNSAFE_BITS`).

What the integration writes:

| Register         | What it does                                        | Written by                                   |
| ---------------- | --------------------------------------------------- | -------------------------------------------- |
| `40534`          | Control method, battery saver, battery power switch | `command_sender.py`                          |
| `40542`, `40571` | Power setpoints of the system and the battery       | `command_sender.py`                          |
| `40608`          | Heartbeat: the inverter obeys for 60 s after it     | `heartbeat.py`                               |
| `40536`          | Battery reserve, the app's backup reserve           | `control.py`, when the reserve is native     |
| `40537`-`40539`  | Export mode and export limit                        | `control.py`, for Grid Feed-in               |
| `40540`, `40541` | Breaker capacity and LED brightness                 | Number entities, from `WRITABLE_NUMBERS_MAP` |
| `40544`          | Power setpoint of the inverter                      | The control test only                        |
| `45633`-`45655`  | Newer power targets and limits                      | The control test only                        |

The number entities resolve the write address from the `RegisterDef` they read, so read
and write addresses cannot diverge. 16-bit registers are
written with function code `0x06`, 32-bit ones with `0x10` and the high word first
(`encode_register`).

Read-back proves only that the words arrived, never that the device acted on them.
Immediately after a 32-bit write the register still holds the words as sent; the
firmware swaps them into read order a few seconds later. Both forms count as
confirmation of delivery, and nothing more.

Two registers cannot be verified by reading at all on a PowerOcean Plus:

- `40534` System Control Command is write-only by design and accepts any value,
  including bit patterns with no defined meaning. It is not validated.
- `40532` System State 2 reads zero even while `40530` reports the system running.
  It holds fault flags, so zero only means no fault; it says nothing about whether
  a command was accepted.

The only trustworthy confirmation is behavioural: grid, battery or solar power
moving, the LED changing, or the EcoFlow Pro app reporting that Modbus has control.

Writing to a live inverter can interfere with its internal scheduling. Treat every
writable register as potentially disruptive, and change them one at a time.

## Battery power limits

Unfortunately, we have not found a stable way to set the battery power limits similar
to what the EcoFlow app schedules do. `battery_charge_power_limit` (40556) and
`battery_discharge_power_limit` (40554) are readings, not controls. Every write
to 40556 is refused with `exception code 2` in both word orders, with and without
Modbus control authority.

`battery_charge_power_limit` reports two different quantities depending on what the app is doing:

| App charge schedule | What 40556 holds                           |
| ------------------- | ------------------------------------------ |
| Off                 | BMS instantaneous capability, drifting     |
| Set                 | The configured cap, exactly and unchanging |

There is thus seemingly no modbus register exposed that can control the power the same way
that the app does. Due to this, the integration replicates this behaviour using the `battery_power_setpoint` (40571) and a live monitoring of the situation to balance. It's not perfect,
but it works.

## Battery power switch

EcoFlow's [Local API page](https://cdn-fe.ecoflow.com/69dc953de3f384f94257f6a2/20261117/local-api.html?product=PowerOcean)
(17 November 2026) lists **bits 8-9 of 40534** as a "battery power switch". Its values
are presumably those it gives for **40632**, "Battery power switch (AU)": 0 both ways
allowed, 1 no charging, 2 no discharging, 3 neither.

Measured on a PowerOcean Plus (firmware 3.0.21.24):

- **3 holds the battery at 0 W** within 10-12 s, whatever moves it: a battery setpoint
  either way, a grid draw on the system method, and the inverter's own
  self-consumption, discharging into the house or charging up to the app's backup
  reserve.
- **1 and 2 did nothing** in any of those.
- The switch is only taken once the method has run a while: in the same word as a
  new method, or in a word of its own within a second of a method change, it is
  ignored. 15 s after the change it was taken.
- It outlives the heartbeat: with control back with the app, the battery stayed at
  0 W. A word without the bits, sent without a heartbeat, let the battery charge again
  but not discharge.
- Lifted by that word alone under a battery setpoint, the battery overshot to 4.5-5 kW
  for a few seconds; through the default method first, to about 1.8 kW.
- With AI mode on in the app, the battery kept discharging under 3. A setpoint was
  followed.
- The 40534 read-back shows the bits; the System Status (40530) does not.

Only the PowerOcean Plus is shown to follow the switch for now. An Ocean 2 Three Phase
(#295) and a PowerOcean on firmware 5.2.38.81 (#301) ignore it, so native Battery Hold
is the default on the Plus only.

With the **Battery Hold** option set to native, Hold battery, and a guard that holds the
battery, send 3 on the default method, in a word of its own with the setpoint released; after a change of method, a later poll sends it once the
method has run 15 s; the emulated hold keeps the +1 W setpoint,
which the inverter regulates in its own loop, so each load step reaches the battery
first. If the battery supplies at least 80 % of the net demand under a settled hold,
as self-consumption would, for 5 minutes more than the time it supplies less, the
inverter ignores the switch, and Repairs offers the emulated hold. Time below counts
four times, and the time adds up across holds. Only polls with at least 300 W of net
demand and a battery that is not full or at the inverter's reserve in that direction
count. An inverter that lets a load step through for a minute or two and 70-90 W for
longer (#275) still follows the switch, as the grid supplies the rest. When the
switch is lifted is described in [Hold battery](battery-control.md#hold-battery). Once a
release without a heartbeat had left a PowerOcean Plus charging but not discharging, a
default word under a heartbeat did not clear that; only switch 3 lifted again under a
heartbeat did. Bit 2 and bits 10-31 are undescribed and refused like bits 0-1.
`scripts/control_feature_scan.py` checks a model with its **battery hold switch**
test, and with `--switch-probe` measures each switch value in detail.

## Disclaimer

The register map follows EcoFlow's Open Modbus Protocol V1.0, a trial version, as
corrected by measurements on real inverters. Firmware updates may invalidate any of
it.

- Use at your own risk.
- Do not write registers unless you understand the consequences.
- The authors are not responsible for damage to your system.

Not affiliated with EcoFlow Technology Co., Ltd.
