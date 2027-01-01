[Documentation](README.md) / Sensors

# Sensors

Every entity the integration creates, by group, and how the energy totals are
checked and corrected. For setup and battery control, see the
[README](../README.md).

<!-- toc -->

## Contents

- [The ones you probably need](#the-ones-you-probably-need)
- [Power (real-time)](#power-real-time)
- [Battery](#battery)
- [Solar](#solar)
- [AC Grid](#ac-grid)
- [Status](#status)
- [Faults (Diagnostic)](#faults-diagnostic)
- [Inverter Limits (Diagnostic)](#inverter-limits-diagnostic)
- [Modbus (Diagnostic)](#modbus-diagnostic)
- [Energy – Today](#energy--today)
- [Energy – Lifetime](#energy--lifetime)

<!-- tocstop -->

## The ones you probably need

For a dashboard:

| Sensor         | Unit | Description                                             |
| -------------- | ---- | ------------------------------------------------------- |
| Solar Power    | W    | What the solar panels make now                          |
| House Power    | W    | What the house uses now                                 |
| Grid Power     | W    | Positive when you import, negative when you export      |
| Battery Power  | W    | Positive when it charges, negative when it discharges   |
| Battery SOC    | %    | How full the battery is                                 |
| Control Status |      | What the selected battery mode does, or why it does not |

For Home Assistant's Energy dashboard:

| Sensor                   | Unit | Description                         |
| ------------------------ | ---- | ----------------------------------- |
| Grid Import Total        | kWh  | Energy bought from the grid         |
| Grid Export Total        | kWh  | Energy sold to the grid             |
| Solar Yield Total        | kWh  | Energy made by the solar panels     |
| Battery Charged Total    | kWh  | Energy that went into the battery   |
| Battery Discharged Total | kWh  | Energy that came out of the battery |

The rest of this page lists every sensor.

## Power (real-time)

| Sensor        | Unit | Description                                                       |
| ------------- | ---- | ----------------------------------------------------------------- |
| House Power   | W    | Current house consumption                                         |
| Grid Power    | W    | Grid exchange (positive = import, negative = export)              |
| Solar Power   | W    | Total PV generation (sum of active strings)                       |
| Battery Power | W    | Battery power (positive = charge, negative = discharge)           |
| Solar Surplus | W    | Solar Power minus House Power; negative when the house draws more |

## Battery

| Sensor                            | Unit | Description                                                      |
| --------------------------------- | ---- | ---------------------------------------------------------------- |
| Battery SOC                       | %    | System state of charge                                           |
| Battery 1–12 SOC                  | %    | Per-module state of charge (diagnostic)                          |
| Battery Module Count              | –    | Modules reported online by the device (diagnostic)               |
| Battery Remaining Energy          | kWh  | Estimated: Battery Nominal Capacity × SOC                        |
| Battery Voltage                   | V    | Pack voltage                                                     |
| Battery Current                   | A    | Positive = charging, negative = discharging                      |
| Battery Temperature               | °C   | Mean module temperature                                          |
| Battery Nominal Capacity          | Wh   | Pack capacity; the last one kept while the device reads 0        |
| Available Battery Charge Power    | W    | Charge power limit reported from the EcoFlow app (diagnostic)    |
| Available Battery Discharge Power | W    | Discharge power limit reported from the EcoFlow app (diagnostic) |
| App Backup Reserve                | %    | Backup reserve set in the EcoFlow app (emulated reserve only)    |
| Effective Battery Reserve         | %    | Reserve the battery is held at now; `source` says by what        |
| BMS Connected                     |      | The battery management system is connected (diagnostic)          |

> ⚠️ _Available Battery Charge/Discharge Power_ reflect limits configured in the
> EcoFlow app, but **battery control over Modbus ignores those limits**. For example,
> a 500 W app limit will not stop a Modbus charge command from running at the
> configured battery-control ceiling.

## Solar

| Sensor                  | Unit | Description                                     |
| ----------------------- | ---- | ----------------------------------------------- |
| PV String 1/2/3 Power   | W    | Per-string power (current × own string voltage) |
| PV String 1/2/3 Current | A    | MPPT string current                             |
| PV String 1/2/3 Voltage | V    | Per-string DC voltage                           |

## AC Grid

| Sensor                     | Unit | Description                                                          |
| -------------------------- | ---- | -------------------------------------------------------------------- |
| Inverter Voltage L1/L2/L3  | V    | Per-phase voltage at the inverter's AC side                          |
| Inverter Current L1/L2/L3  | A    | Per-phase current at the inverter's AC side                          |
| Inverter AC Power          | W    | Power through the inverter's AC side (positive = drawn) (diagnostic) |
| Inverter Reactive Power    | var  | Reactive power at the inverter's AC side (diagnostic)                |
| Grid Frequency             | Hz   | Frequency the inverter measures                                      |
| Grid-side Voltage L1/L2/L3 | V    | Per-phase voltage at the grid connection (diagnostic)                |
| Grid-side Current L1/L2/L3 | A    | Per-phase current at the grid connection (diagnostic)                |
| Inverter Temperature       | °C   | Inverter temperature                                                 |
| Grid Connection Code       | –    | Grid standard code set by the installer (diagnostic)                 |

The _Grid Connection Code_ is the grid standard the inverter was commissioned with, as a
raw number. EcoFlow doesn't document which standard each number stands for, and
the mapping used by other EcoFlow products doesn't fully match the PowerOcean series, so ask
your installer if you need to know.

### Inverter side and grid side

The _Inverter_ sensors and _Grid Frequency_ are measured by the inverter itself.
On-grid, Inverter Voltage and Grid Frequency follow the grid's.

On models with a built-in smart meter, like the PowerOcean Plus, the meter sits at the
GRID terminals. Inverter Voltage, Inverter Current, Inverter AC Power and Inverter
Reactive Power then show the grid connection.

_Inverter Reactive Power_ comes from a register that is not in EcoFlow's V1.0
protocol, only in their register schema. It is confirmed on a PowerOcean Plus. On a
model that refuses it, the read is dropped and the sensor stays unknown. Its sign is
not known yet.

The _Grid-side_ sensors need an external EcoFlow Smart Meter. Without one they read 0,
so the integration disables them, and enables them again once a meter reports.

## Status

| Sensor               | Values                                                         | Description                                                 |
| -------------------- | -------------------------------------------------------------- | ----------------------------------------------------------- |
| Grid Mode            | Grid-connected / Islanded                                      | On-grid or off-grid operation                               |
| Operating Mode       | Standby / Self-consumption / AI / Following setpoint / Unknown | Working mode reported by the inverter                       |
| Self-powered Mode    | Active / Inactive                                              | Self-consumption mode                                       |
| Intelligent Mode     | Active / Inactive                                              | AI mode                                                     |
| System Fault         |                                                                | Device reports an abnormal system state                     |
| System Alerts        | None / alert codes                                             | Alerts the device reports, comma-separated                  |
| System Powered On    |                                                                | Device is powered on (diagnostic)                           |
| Modbus Control       |                                                                | The device is accepting our commands                        |
| Control Status       |                                                                | What the selected battery mode is achieving                 |
| Battery Power Switch | Both ways / No charging / No discharging / Held                | The switch last sent, with native Battery Hold (diagnostic) |
| Control Test         | Idle / Testing and what it tests / Done / Aborted / Failed     | The last run of the control test (diagnostic)               |
| Reading Check        | Problem / OK                                                   | A check shows readings wrong (diagnostic)                   |

_Operating Mode_ shows the mode set in the EcoFlow app, also while Modbus Control is on.
It shows Following setpoint instead while a battery mode sets a power, or while the
inverter charges the battery to the app's reserve.

No known register shows whether the inverter is heating the batteries. In the cold, the
inverter can list fault 256, Battery temperature too low, for each pack.

## Faults (Diagnostic)

| Sensor             | Description                                               |
| ------------------ | --------------------------------------------------------- |
| Active Fault Count | Number of faults the device is currently reporting (0–20) |
| Active Fault Codes | Comma-separated fault codes, in decimal                   |

The fault codes are shown in decimal, as the EcoFlow app and web portal show them.
The `faults` attribute of Active Fault Codes lists each code with its name in Home
Assistant's language, or `null` for a code nobody has named yet. EcoFlow's protocol
does not include its fault definitions, so the names are collected from the event
history in the EcoFlow portal. To add one, see
[CONTRIBUTING.md](../CONTRIBUTING.md#fault-names).

## Inverter Limits (Diagnostic)

| Sensor                             | Unit | Description                                                                   |
| ---------------------------------- | ---- | ----------------------------------------------------------------------------- |
| Inverter Rated Power               | W    | Nameplate system power                                                        |
| Maximum Inverter Power (DC to AC)  | W    | Nameplate inverter (discharge direction) capacity                             |
| Maximum Rectifier Power (AC to DC) | W    | Nameplate rectifier (charge direction) capacity                               |
| Maximum feed-in Power              | W    | The export cap in force, which bounds Export to grid                          |
| Maximum feed-in Power (Configured) | W    | Export cap as configured (40538)                                              |
| Maximum feed-in Power (Effective)  | W    | Export cap after the safety rules (40609), not on the PO Plus or Ocean 2 Plus |
| Maximum feed-in Power (Percent)    | %    | Export cap as a share of the rated power, not on the PO Plus                  |
| Grid Feed-in Mode                  | –    | Whether the export is limited in watts, in percent or unlimited               |
| Circuit Breaker Capacity           | A    | Circuit breaker capacity set by the installer (40540)                         |
| System Modes                       | –    | Raw system status                                                             |
| Coordinator Status                 | –    | Integration polling state; Readings stalled during a stall                    |

The inverter keeps its own copy of settings such as the export cap for Modbus
mode. It takes the app's values the first time Modbus mode is turned on, and
after that the two copies are no longer kept in step.

The **Circuit Breaker Capacity Setting** number writes 40540, for when the
Modbus copy differs from the breaker set in the app (#144). It starts disabled.
Set it no higher than your main breaker: the inverter uses it to keep the grid
current below what the breaker can take. Not every model accepts the write; if
the sensor does not follow, the inverter refused or ignored it.

## Modbus (Diagnostic)

| Sensor                  | Unit | Description                                                                  |
| ----------------------- | ---- | ---------------------------------------------------------------------------- |
| Active Control Method   | –    | Control method the inverter follows now, which can differ from the one sent  |
| Modbus Control (Device) |      | The device's own flag for Modbus control                                     |
| System Power Setpoint   | W    | Target of the System feed/draw method, as the device reads it back (40542)   |
| Inverter Power Setpoint | W    | Target of the Inverter feed/draw method, as the device reads it back (40544) |
| Battery Power Setpoint  | W    | Battery power target, positive to charge (40571)                             |
| Modbus Protocol Version | –    | Version of the Modbus protocol the device reports                            |
| Modbus Device Address   | –    | Modbus unit ID the device answers to                                         |

## Energy – Today

| Sensor                   | Unit | Description                        |
| ------------------------ | ---- | ---------------------------------- |
| House Consumption Today  | kWh  | Calculated from energy balance     |
| Solar Yield Today        | kWh  | Total solar energy generated today |
| Grid Import Today        | kWh  | Energy imported from grid today    |
| Grid Export Today        | kWh  | Energy exported to grid today      |
| Battery Charged Today    | kWh  | Energy charged today               |
| Battery Discharged Today | kWh  | Energy discharged today            |
| Inverter AC Input Today  | kWh  | AC input of the inverter today     |
| Inverter AC Output Today | kWh  | AC output of the inverter today    |

### Energy - Today (Diagnostic)

Daily energy values are calculated from the corresponding lifetime counters because device-reported daily values have been shown to not reliably reset. The original device values remain available through these diagnostic sensors.

| Sensor                            | Entity key                  | Unit |
| --------------------------------- | --------------------------- | ---- |
| Solar Yield Today (Device)        | `solar_today_raw`           | kWh  |
| Grid Import Today (Device)        | `grid_import_today_raw`     | kWh  |
| Grid Export Today (Device)        | `grid_export_today_raw`     | kWh  |
| Battery Charged Today (Device)    | `bat_charged_today_raw`     | kWh  |
| Battery Discharged Today (Device) | `bat_discharged_today_raw`  | kWh  |
| Inverter AC Input Today (Device)  | `inverter_ac_in_today_raw`  | kWh  |
| Inverter AC Output Today (Device) | `inverter_ac_out_today_raw` | kWh  |

## Energy – Lifetime

| Sensor                   | Unit | Description                           |
| ------------------------ | ---- | ------------------------------------- |
| House Consumption Total  | kWh  | Calculated from energy balance        |
| Solar Yield Total        | kWh  | Lifetime solar generation             |
| Grid Import Total        | kWh  | Lifetime grid import                  |
| Grid Export Total        | kWh  | Lifetime grid export                  |
| Battery Charged Total    | kWh  | Lifetime energy charged               |
| Battery Discharged Total | kWh  | Lifetime energy discharged            |
| Battery Energy Loss      | kWh  | Charged minus discharged (diagnostic) |
| Inverter AC Input Total  | kWh  | Lifetime AC input of the inverter     |
| Inverter AC Output Total | kWh  | Lifetime AC output of the inverter    |

### Energy - Lifetime (Diagnostic)

The lifetime totals above are checked before they are published: a value that drops, or rises faster than the configured maximum power allows, is held. Grid Import Total and Grid Export Total may also rise by up to the energy that Grid Power measured since they last rose. The inverter can keep a total at the same value for hours and then add the energy of that time at once. Grid Power is measured on each poll, so this works best with a short scan interval. Energy during a gap of more than 2 minutes between polls, such as a restart, is not measured. These diagnostic sensors show what the device itself reports, so a held total can be told apart from a device that reports the same. They have no state class, so they never feed the Energy dashboard or long-term statistics.

| Sensor                            | Entity key                  | Unit |
| --------------------------------- | --------------------------- | ---- |
| Solar Yield Total (Device)        | `solar_total_raw`           | kWh  |
| Grid Import Total (Device)        | `grid_import_total_raw`     | kWh  |
| Grid Export Total (Device)        | `grid_export_total_raw`     | kWh  |
| Battery Charged Total (Device)    | `bat_charged_total_raw`     | kWh  |
| Battery Discharged Total (Device) | `bat_discharged_total_raw`  | kWh  |
| Inverter AC Input Total (Device)  | `inverter_ac_in_total_raw`  | kWh  |
| Inverter AC Output Total (Device) | `inverter_ac_out_total_raw` | kWh  |

If a total has been held for more than 24 hours while the device reports a value above 0, a repairs issue lists it with both values. It offers to keep Home Assistant's total, or to switch to the inverter's. If the values look wrong instead, it links to a filled-in bug report and to the device page for the diagnostics download. This happens when the inverter resets a counter or a wrong value was accepted earlier. A total held at 0 while the device's total rises in step with its own daily counter is corrected automatically.

### Grid energy calculated from Grid Power

Some inverters report 0 for grid import and export while Grid Power reads right (#218), which also makes House Consumption wrong. If all four grid energy registers have read 0 for more than 24 hours while at least 1 kWh went through the grid by Grid Power, a repairs issue offers to turn on **Calculation of grid energy**. It is never turned on by itself, since a counter has been seen reading a bogus 0 for hours.

With it on, Grid Import Total and Grid Export Total are integrated from Grid Power on every poll (positive is import, negative export), and the today values follow from them as for any total. The totals continue from the values last shown, so the Energy dashboard records no jump. It is an estimate: power changes between polls are not seen, and nothing is counted across a gap of more than 2 minutes between readings, such as an outage or a restart, or while Grid Power stands still because the inverter stopped updating its readings. The (Device) sensors keep showing what the inverter reports, and the diagnostics download has the integration's state under `energy.grid_energy`. Turning it off again holds the totals at their last value while the inverter reports 0.

### Correcting a lifetime total

Some inverters reset a lifetime counter, while EcoFlow's portal keeps counting. A total can be corrected so it continues as before, by adding an offset to what the device reports:

- **Keep Home Assistant's totals** in the repairs issue keeps each held total at its value in Home Assistant and works the offset out from it, so the Energy dashboard continues without a jump.
- **Correct energy totals**, a collapsed section in **Configure**, sets a total to a value you enter, such as the one under historical data in [EcoFlow's portal](https://user-portal.ecoflow.com/user/eu/en/main/home/dashboard/historicalData). Leave the totals that are right as they are. Decimals can be typed with a comma or a point. Each field names the matching total in the portal, such as "From solar" for Solar Yield Total. The inverter's AC input and output totals are not in the portal, so they are never corrected: a held AC total takes the inverter's value after 24 hours instead of raising the repairs issue. To remove a correction, enter the value of the total's (Device) sensor. While any correction is set, the section also has a **Reset all totals to the inverter's values** toggle that removes them all.

Today's values are not changed by a correction, and the (Device) sensors keep showing what the inverter reports. A value lower than the total shown asks for confirmation first: Home Assistant records a drop as negative energy, or, if it is more than 10%, as a new meter that adds the whole value to the Energy dashboard. Developer tools → Statistics → Adjust sum corrects that history. House Consumption Total is calculated from the corrected totals, so it moves with a correction: up in one step, or held until it has caught up if the correction lowers it. The offsets are in the diagnostics download under `energy_offsets`.

### Energy in the diagnostics download

The diagnostics download has an `energy` section with every counter as published, as the device reports it (totals and today), the time each total was last accepted, which totals are held, the daily snapshots and the maximum powers the totals are checked against.
Its `raw_registers` section holds every word the last poll read, undecoded, by the
address each read started at, so a report shows exactly what the inverter sent.
The serial number is never included.
