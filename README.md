<img align="right" width="88" alt="" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/custom_components/ef_powerocean_tcpmodbus/brand/icon.png" />

# EF-PowerOcean-TcpModbus

[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5?style=flat-square&logo=homeassistantcommunitystore&logoColor=white)](https://github.com/hacs/integration)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.12.0%2B-18BCF2?style=flat-square&logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![Release](https://img.shields.io/github/v/release/MaxGrmm/EF-PowerOcean-TcpModbus?style=flat-square&logo=github&color=blue)](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/releases)
[![Validate](https://img.shields.io/github/actions/workflow/status/MaxGrmm/EF-PowerOcean-TcpModbus/validate.yml?branch=main&style=flat-square&logo=githubactions&logoColor=white&label=validate)](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/github/license/MaxGrmm/EF-PowerOcean-TcpModbus?style=flat-square&color=lightgrey)](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/LICENSE)

**Local Modbus TCP integration for EcoFlow PowerOcean and Ocean 2 home battery systems.**
It reads and controls the inverter directly over your network, without the EcoFlow cloud.

<!-- ha-marketplace:exclude-start -->
<!-- toc -->

## Contents

- [Overview](#overview)
- [Getting Started](#getting-started)
- [Using the Integration](#using-the-integration)
- [Technical Details](#technical-details)
- [Project](#project)

<!-- tocstop -->
<!-- ha-marketplace:exclude-end -->

## Overview

### Features

- **Local:** works without any internet connection to the inverter and without an EcoFlow account
- **Live power:** solar, battery, grid and house, updated every 5 s by default
- **Energy totals:** today and lifetime, ready for the Energy dashboard
- **[Battery control](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus#battery-control)** (optional): seven battery modes, a charge limit, a reserve and a grid feed-in switch
- **Battery details:** state of charge for up to 12 modules, temperature, voltage and remaining energy
- **Solar and AC details:** per PV string and per phase
- **Status and faults:** fault names where known, and configurable [alerts](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus#alert-verbosity) in Repairs
- **[Automations](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/automations.md):** an action to command the battery, events and examples

### Use Cases

<table>
  <tr>
    <td width="33%" valign="top"><img width="100%" alt="" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/docs/images/use-case-cheap-prices.svg" /><br/><b>Charge at cheap prices</b><br/>Fill the battery from the grid while electricity is cheap.<br/><a href="https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/automations.md#charge-from-the-grid-while-power-is-cheap">Example</a></td>
    <td width="33%" valign="top"><img width="100%" alt="" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/docs/images/use-case-negative-prices.svg" /><br/><b>Stop export at negative prices</b><br/>Turn off Grid Feed-in while exporting would cost money.<br/><a href="https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/automations.md#stop-exporting-at-negative-prices">Example</a></td>
    <td width="33%" valign="top"><img width="100%" alt="" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/docs/images/use-case-surplus-solar.svg" /><br/><b>Use surplus solar</b><br/>Run a heater, pool pump or wallbox while there is solar to spare.<br/><a href="https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/automations.md#run-a-device-on-surplus-solar">Example</a></td>
  </tr>
  <tr>
    <td width="33%" valign="top"><img width="100%" alt="" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/docs/images/use-case-midday-peak.svg" /><br/><b>Save the midday peak</b><br/>Export the morning sun first and keep the battery free for the solar above your export limit.<br/><a href="https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/automations.md#keep-the-battery-free-for-the-midday-peak">Example</a></td>
    <td width="33%" valign="top"><img width="100%" alt="" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/docs/images/use-case-alerts.svg" /><br/><b>Get alerts</b><br/>Hear about faults, grid outages and a disconnected battery.<br/><a href="https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/automations.md#get-alerts-for-grid-outages-and-faults">Example</a></td>
    <td width="33%" valign="top"><img width="100%" alt="" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/docs/images/use-case-energy.svg" /><br/><b>Track your energy</b><br/>Use the lifetime totals in Home Assistant's Energy dashboard.<br/><a href="https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#the-ones-you-probably-need">Sensors</a></td>
  </tr>
</table>

All examples are in [docs/automations.md](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/automations.md).

### Screenshots

<table>
  <tr>
    <td valign="top">
      <img width="380" alt="Controls" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/docs/images/controls.jpg" />
    </td>
    <td valign="top">
      <img width="380" alt="Configuration" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/docs/images/configuration.jpg" />
    </td>
  </tr>
</table>

Every sensor is listed in [docs/sensors.md](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md).

### Known Limitations

- **Modbus must be enabled by your installer.** See
  [Prerequisites](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus#prerequisites).
- **The EcoFlow app cannot control the inverter while Modbus Control is on.** See
  [Battery Control](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus#battery-control).
- **No automatic discovery.** The inverter does not announce itself on the network. You
  must add it with its IP address.
- **One inverter per entry.** Add each inverter as its own entry.
- **PowerGlow and PowerPulse aren't available over Modbus yet.** If you have one and
  want to help find out whether that can change, join
  [#26](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/26).
- **Modbus doesn't expose everything the EcoFlow cloud does.** For example, battery
  stats like the cycle count and per-module temperature and voltage are only available
  from the cloud. You can run a cloud-based integration alongside this one to fill the
  gaps.
- **Not every model is tested.** See [Supported Devices](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus#supported-devices); the
  PowerOcean DC Fit is untested, and controls are untested on several models.
- **Some registers read a constant 0 on some models.** Sensors for those are left out
  on the models concerned rather than showing a value that misleads.
- **The Grid-side sensors need an external EcoFlow Smart Meter.** Without one they are
  disabled; see [Inverter side and grid side](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#inverter-side-and-grid-side).
- **The protocol is EcoFlow's trial version.** A firmware update can change which
  controls the inverter follows; see
  [Control Test](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/control-test.md).

## Getting Started

### Requirements

#### Prerequisites

> [!IMPORTANT]
> Modbus TCP is off by default. Only your EcoFlow partner or installer can turn it on.
> Turning it on is safe: nothing breaks, and the EcoFlow app continues to work as before.

Before you add the inverter:

1. Ask your EcoFlow partner or installer to enable Modbus TCP in the EcoFlow Pro app.
2. In your router, reserve a fixed IP address for the inverter. If the address changes,
   the integration loses the connection.

#### Supported Devices

| Device                       | Read         | Control      |
| ---------------------------- | ------------ | ------------ |
| EcoFlow PowerOcean Plus      | ✅ Confirmed | ✅ Confirmed |
| EcoFlow PowerOcean 3-phase   | ✅ Confirmed | ✅ Confirmed |
| EcoFlow PowerOcean 1-phase   | ✅ Confirmed | ✅ Confirmed |
| EcoFlow PowerOcean DC Fit    | ❓ Untested  | ❓ Untested  |
| EcoFlow Ocean 2 3-phase      | ⚠️ Partial   | ✅ Confirmed |
| EcoFlow Ocean 2 1-phase      | ⚠️ Partial   | ✅ Confirmed |
| EcoFlow Ocean 2 Plus 1-phase | ✅ Confirmed | ✅ Confirmed |

<details>
<summary>⚠️ Ocean 2: known gaps</summary>

Some Ocean 2 users report:

- The battery count and per-battery values are wrong ([#139](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/139), [#251](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/251)).
- Grid import and export energy stay at 0 ([#218](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/218), [#251](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/251)).
- Grid power doesn't match the EcoFlow app ([#254](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/254)).

These values come from the inverter itself, so EcoFlow's Modbus support for the Ocean 2 looks incomplete. For grid energy, switch on **Calculation of grid energy** in the settings.

</details>

Do you have an untested model? Run a [Register Scan](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus#register-scan) and attach the result to an issue.

#### Home Assistant Versions

Home Assistant **2025.12.0** is the earliest supported version. HACS blocks installing it on older releases, and CI tests every change against both 2025.12.0 and a recent release.

### Installation

#### Via HACS (recommended)

[![Open your Home Assistant instance and open the repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=MaxGrmm&repository=EF-PowerOcean-TcpModbus&category=integration)

Or install it from within HACS:

1. Open **HACS** in Home Assistant
2. Search for **EF-PowerOcean-TcpModbus**
3. Open it and click **Download**
4. Restart Home Assistant

#### Manual

1. Download the latest release
2. Copy the `custom_components/ef_powerocean_tcpmodbus` folder to your HA `config/custom_components/` directory
3. Restart Home Assistant

### Configuration

#### Add the inverter

1. Go to **Settings → Devices & Services → Add Integration**.
2. Search for **EF-PowerOcean-TcpModbus**.
3. Enter the **IP Address** of the inverter. Keep the **Modbus TCP Port** at 502.
4. Make sure that the parameters are correct, then select **Submit**.

| Parameter                  | Default                        | Description                                                                                                                                                                                                                                                                                                  |
| -------------------------- | ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Inverter model             | The model the inverter reports | The model that the integration uses.                                                                                                                                                                                                                                                                         |
| Battery module count       | 0                              | The number of battery modules (0–12), of any size. The integration uses it for the battery power limits until the inverter reports its total capacity.                                                                                                                                                       |
| Maximum solar power [W]    | 12000                          | The installed solar power (1000–60000 W).                                                                                                                                                                                                                                                                    |
| Maximum grid power [W]     | 15000                          | The limit of your grid connection, set by your main fuse. This is not the inverter rating. The integration uses it to find incorrect readings and to limit Import from grid.                                                                                                                                 |
| Poll interval [s]          | 5                              | The time between two reads (2–30 s). Below 10 s is best for Modbus Control. See [Poll interval](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/battery-control.md#poll-interval).                                                                                                         |
| Calculation of solar power | Off                            | Turn on if Solar Power shows 0 W while the strings supply power. The integration then adds the power of the strings.                                                                                                                                                                                         |
| Calculation of grid energy | Off                            | Turn on if the grid import and export energy stay at 0 while Grid Power is correct. The integration then calculates them from Grid Power. See [Grid energy calculated from Grid Power](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#grid-energy-calculated-from-grid-power). |

#### Change the settings

1. Go to **Settings → Devices & Services → EF-PowerOcean-TcpModbus**.
2. Select **Configure**.

Configure also has **Battery Reserve**, **Battery Hold**, **Alert verbosity** and [**Check after firmware updates**](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/control-test.md#checking-each-firmware-automatically). Use the **Correct energy totals** section only if the inverter reset a lifetime counter. See [Correcting a lifetime total](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#correcting-a-lifetime-total).

#### Change the IP address

1. On the same page, open the **⋮** menu of the entry and select **Reconfigure**.
2. Enter the new IP address.

The integration tests the new address before it saves it. If a different inverter answers at that address, the integration does not save it.

## Using the Integration

### Sensors

The integration creates sensors for power flow, the battery and each module, the PV
strings, the AC side per phase, the inverter's status, faults and limits, and energy
today and in total. The lifetime totals feed Home Assistant's Energy dashboard
directly.

The full list, and how the energy totals are checked and corrected, is in
[docs/sensors.md](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md):

- [The ones you probably need](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#the-ones-you-probably-need)
- [Sensor groups](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#contents)
- [Inverter side and grid side](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#inverter-side-and-grid-side)
- [Grid energy calculated from Grid Power](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#grid-energy-calculated-from-grid-power)
- [Correcting a lifetime total](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#correcting-a-lifetime-total)

### Battery Control

Battery control is off by default. When you turn it on, the integration controls the
battery through Modbus. The EcoFlow app continues to show all data and the state of the
inverter, but the app cannot control the inverter.

> [!IMPORTANT]
> It is recommended to turn off all automations in the EcoFlow app before you use
> battery control. If you do not turn them off, the behavior of the battery can be
> inconsistent.

#### Start battery control

1. Turn on **Modbus Control**.
2. Set the power of the mode that you want to use.
3. Select the mode in **Battery Mode**.
4. Look at **Control Status**. It always shows what the battery control does at this
   time. For the meaning of each status, see
   [Control Status](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/battery-control.md#control-status).

#### Stop battery control

1. Turn off **Modbus Control**.
2. Wait approximately 60 seconds. During this time, Control Status shows **Handing back
   to the app**.

The app then controls the inverter again.

#### Battery modes

<img alt="Battery, grid, solar and house power in each battery mode, with the numbers of the examples below" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/docs/images/battery-modes.svg" />

| Battery Mode       | Power setting           | Function                                                                                                                                                                                                                                                |
| ------------------ | ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Automatic          | –                       | The inverter uses its usual self-consumption. This is the same as the Self-powered mode in the app.<br>_Example: solar 3 kW, house 1 kW → battery charges with the remaining 2 kW, grid 0 kW._                                                          |
| Hold battery       | –                       | The battery does not charge or discharge. The grid supplies the house or receives the surplus solar power.<br>_Example: solar 3 kW, house 1 kW → battery 0 kW, grid receives the remaining 2 kW._                                                       |
| Charge battery     | Battery Charge Power    | The battery charges at the set power. If the solar power is not sufficient, the grid supplies the difference.<br>_Example: solar 3 kW, house 1 kW, set to 4 kW → battery charges at 4 kW, grid supplies the missing 2 kW._                              |
| Discharge battery  | Battery Discharge Power | The battery discharges at the set power. The inverter exports the power that the house does not use.<br>_Example: solar 3 kW, house 1 kW, set to 1 kW → battery discharges at 1 kW, grid receives the remaining 3 kW._                                  |
| Export to grid     | Grid Export Power       | The export to the grid stays at the set power. The battery charges or discharges to supply the difference.<br>_Example: solar 3 kW, house 1 kW, set to 0.5 kW → grid receives 0.5 kW, battery charges with the remaining 1.5 kW._                       |
| Import from grid   | Grid Import Power       | The import from the grid stays at the set power. The battery charges or discharges to supply the difference.<br>_Example: solar 3 kW, house 1 kW, set to 0.5 kW → grid supplies 0.5 kW, battery charges with the remaining 2.5 kW._                     |
| Export solar first | Solar Export Limit      | The inverter exports the surplus solar power up to the set limit. The battery charges only with the solar power above the limit.<br>_Example: solar 3 kW, house 1 kW, set to 1.5 kW → grid receives 1.5 kW, battery charges with the remaining 0.5 kW._ |

- You can set the power of each mode before you select the mode. The integration sends
  only the power of the selected mode.
- If you set Battery Charge Power or Battery Discharge Power to 0 W, the battery does
  not charge or discharge.
- If the battery is full and there is surplus solar power, Hold battery lets the
  inverter operate in Automatic. This prevents a limit on the solar power. Control
  Status then shows **Battery full, hold not needed**.
- Export solar first keeps its limit 100 W below the export limit of the inverter. This
  prevents a limit on the solar power. **Active Control Method** shows the method that
  the inverter uses at this time.

#### Guards

| Guard                | Function                                              | Off at |
| -------------------- | ----------------------------------------------------- | ------ |
| Battery Charge Limit | Stops the charge when the battery is at this level    | 100 %  |
| Battery Reserve      | Stops the discharge when the battery is at this level | 0 %    |

The guards operate in all battery modes. A guard only stops the battery. A guard does
not reverse the direction of the battery. Both guards are off by default.

#### Grid Feed-in

Turn off **Grid Feed-in** to stop all export to the grid, for example when the grid
price is below zero. Turn it on again to restore the export settings that the inverter
had before. The switch operates only when Modbus Control is on.

When Grid Feed-in is off:

- Hold battery cannot export the surplus solar power. The inverter then limits the solar
  power.
- Export solar first operates the same as Automatic.

#### More about battery control

[docs/battery-control.md](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/battery-control.md) goes into more detail on:

- [Hold battery](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/battery-control.md#hold-battery):
  the native and the emulated hold
- [Guards](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/battery-control.md#guards):
  when a guard releases, the native and the emulated reserve, and Charge to Battery
  Reserve
- [Control Status](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/battery-control.md#control-status):
  the meaning of each status
- [Commanding the battery from automations](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/battery-control.md#commanding-the-battery-from-automations):
  the Set battery command action, and
  [example automations](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/automations.md)
- [Control Test](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/control-test.md):
  check which controls the inverter still follows after a firmware update
- [How battery control works](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/how-control-works.md):
  what happens in the background, and the reading checks that pause control

### Register Scan

The **Run register scan** action reads all registers that the integration knows for your model. It also reads the registers from EcoFlow's newer point table that the integration does not poll yet, and the address ranges near them. It does not write to the inverter. Use it to help add support for an untested model.

1. Open the [Run register scan](https://my.home-assistant.io/redirect/tools_perform_action/?service=ef_powerocean_tcpmodbus.run_register_scan) action in Home Assistant and select **Perform action**. Name the inverter only if you have more than one.

   <img width="520" alt="The Run register scan action" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/docs/images/run-register-scan.jpg" />

   <details>
   <summary>The same action in YAML</summary>

   ```yaml
   action: ef_powerocean_tcpmodbus.run_register_scan
   ```

   </details>

2. Wait for the notification. The scan takes 1 to 2 minutes.
3. On the device page, select **Download diagnostics**.
4. Open an issue and attach the file.

Modbus Control can stay on during the scan. The scan does not start during a control test. The report stays available until Home Assistant restarts.

### Troubleshooting

<details>
<summary><b>Setup fails with “Connection failed - please check IP address and port”</b></summary>

Home Assistant can't open a Modbus TCP connection to the address entered.

1. Check that the IP address is the inverter's, for example in your router's list of
   devices, and that the port is 502.
2. Make sure Home Assistant and the inverter are on the same network, or that the
   networks between them allow port 502.
3. Ask your installer to confirm that Modbus TCP is enabled; it is off by default.

If the form says the inverter takes connections but sends no Modbus replies, the
address is right. In a few cases a firmware update has switched Modbus TCP off: ask your
installer to enable it again.

</details>

<details>
<summary><b>Repairs shows “The inverter stopped answering Modbus” or “is not reachable”</b></summary>

The inverter has not answered for at least 5 minutes. The entities stay unavailable,
and the issue clears by itself with the next good read.

- **Stopped answering Modbus:** the inverter takes connections on its Modbus port but
  sends no replies.
- **Not reachable:** nothing answers on the port. Check that the inverter is powered and
  still has the same IP address, and use **Reconfigure** if it moved.

In a few cases a firmware update has switched Modbus TCP off. If the inverter updated
recently, ask your installer to enable it again in the EcoFlow Pro app. That is
different from Modbus never having been enabled: the inverter then still answers, and
Repairs shows "Modbus is disabled on the inverter" instead.

</details>

<details>
<summary><b>Repairs shows “Modbus is disabled on the inverter”</b></summary>

The inverter answers, but every value reads 0, which is how it behaves with Modbus
disabled. Ask your installer to enable Modbus TCP in the EcoFlow Pro app. The issue
clears by itself once readings arrive.

</details>

<details>
<summary><b>Repairs shows “A different inverter answers”</b></summary>

The address now belongs to another device, usually because the inverter got a new IP
address from your router. Nothing is read or written until this is fixed.

1. Find the inverter's current address and use **Reconfigure** on the entry to change
   it.
2. Reserve that address for the inverter in your router so it doesn't move again.

</details>

<details>
<summary><b>All entities are unavailable</b></summary>

The connection to the inverter was lost. It is retried automatically and the entities
come back with the next successful poll. If they stay unavailable, check that the
inverter is powered and reachable, and look at the log with debug logging enabled.
Coordinator Status shows why the last poll failed.

</details>

<details>
<summary><b>The values stop updating</b></summary>

Some inverters stop refreshing their Modbus readings for a while. The connection still
works, and so does the EcoFlow app. The cause is in the inverter, so the integration can
only detect it.

1. Look at the **Reading Check** sensor. During such a stall, it shows a problem, and the
   affected sensors become unavailable. If the stall lasts for 30 minutes, Repairs shows
   "The inverter stopped updating its readings". See
   [Reading checks](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/how-control-works.md#reading-checks).
2. If the values do not come back, restart the inverter according to its manual.
3. If it keeps happening, [report it](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/new?template=bug_report.yml)
   with the diagnostics download and the firmware version of the inverter.

</details>

<details>
<summary><b>The values differ from the EcoFlow app</b></summary>

The integration shows what the inverter reports over Modbus. The app and the portal
get their data through the EcoFlow cloud, so small differences are normal. House
consumption is always calculated, so it also differs when one of the other values does.

Larger differences usually have one of these causes:

- **Solar Power shows 0 W or too little:** turn on **Calculation of solar power** in the
  [settings](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus#change-the-settings).
- **Grid import and export stay at 0 kWh:** turn on **Calculation of grid energy**. See
  [Grid energy calculated from Grid Power](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#grid-energy-calculated-from-grid-power).
- **A total is lower than in the portal, or stopped rising:** the inverter may have reset
  its counter, for example after a firmware update. See
  [Correcting a lifetime total](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#correcting-a-lifetime-total).

To see if the inverter itself reports the difference, compare the total with its
**(Device)** sensor, such as Solar Yield Total (Device). That sensor shows the value of the
inverter without checks or corrections.

</details>

<details>
<summary><b>A battery mode has no effect</b></summary>

1. Make sure that **Modbus Control** is on.
2. Look at **Control Status**. It shows why the mode does not operate, for example a guard, a full or empty battery, or the export limit. For the meaning of each status, see [Control Status](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/battery-control.md#control-status).
3. If the inverter had a firmware update, run the [control test](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/control-test.md). The test shows which control methods the inverter still follows.

</details>

#### Debug logging and diagnostics

To enable debug logging without editing `configuration.yaml`:

- Settings → Devices & Services → EF-PowerOcean-TcpModbus → Enable debug logging

When reporting a problem, attach the log and the diagnostics download from the device
page, after checking it for anything you would rather not share.

To show what led to the problem, run the [**Export history** action](https://my.home-assistant.io/redirect/tools_perform_action/?service=ef_powerocean_tcpmodbus.export_history) first. It adds the
powers, the state of charge and the battery control of a period of up to 24 hours to the
diagnostics download. Turn on **Start** and **End** to choose the period. Without them, it
takes the last hour.

<img width="520" alt="The Export history action with a start and an end time" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/docs/images/export-history.jpg" />

<details>
<summary>The same action in YAML</summary>

```yaml
action: ef_powerocean_tcpmodbus.export_history
data:
  start_time: "2026-12-24 17:00:00"
  end_time: "2026-12-24 18:00:00"
```

</details>

#### Alert verbosity

**Alert verbosity** in the integration's settings sets how much the integration
raises under Settings → Repairs. Each level raises everything the one before it does:

| Level         | Also raises                                                                                                    |
| ------------- | -------------------------------------------------------------------------------------------------------------- |
| **Essential** | Only what you must act on: readings that stopped updating, Modbus off, no answer, held totals (the default)    |
| **Readings**  | A reading check failing, a lifetime counter going back, readings unavailable unexplained, control not accepted |
| **Detailed**  | Frequent reconnects, late polls, repeated control writes with Modbus Control off, power that doesn't add up    |
| **Debug**     | Every warning and error the integration logs                                                                   |

Each type of alert is one issue in Repairs. The issue updates at most every 10 minutes. It shows how often and when the problem occurred.

To ignore an alert, open it and select one of these:

- **Ignore this time:** until the problem stops and occurs again
- **Ignore for 24 hours**
- **Ignore until the next release** of the integration
- **Ignore permanently**

If you set Alert verbosity back to Essential, the integration forgets all ignored alerts.

- The alerts only monitor. They do not change what the integration does.
- Use Debug to test a release on a live inverter.
- The integration logs a failed poll immediately. It shows an alert only if polls fail for 3 minutes, because the inverter sometimes misses a poll.

### Removing the Integration

This integration follows the standard removal process:

1. Go to **Settings → Devices & Services → EF-PowerOcean-TcpModbus**, open the entry's
   **⋮** menu and choose **Delete**.
2. To uninstall the integration as well, remove it in HACS, or delete
   `custom_components/ef_powerocean_tcpmodbus` for a manual installation, then restart
   Home Assistant.

Deleting the entry also deletes the energy counters, control state and test results the
integration saved. Reports of control tests stay in the `ef_powerocean_tcpmodbus` folder of your
configuration directory; delete it if you no longer need them.

## Technical Details

### How Data Is Updated

The integration polls the inverter over your local network every **Poll Interval**
(5 seconds by default, 2–30 configurable). Each poll reads only the registers that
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

### Protocol

- **Protocol:** Modbus TCP (port 502), reading holding registers and writing single
  or multiple registers
- **Tested firmware:** 3.0.19.19, and 3.0.20.54 on the PowerOcean Plus

The register map lives in [`powerocean/registers.py`](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/custom_components/ef_powerocean_tcpmodbus/powerocean/registers.py) as absolute Modbus addresses.

### Protocol Implementation

**[EcoFlow Modbus protocol implementation](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/ecoflow-modbus-protocol-implementation.md)** explains how the integration talks to
the inverter, and why:

- [Connection](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/ecoflow-modbus-protocol-implementation.md#connection) and the address window
- [Data types and word order](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/ecoflow-modbus-protocol-implementation.md#data-types-and-word-order)
- [How the integration reads](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/ecoflow-modbus-protocol-implementation.md#how-the-integration-reads), grouped into blocks
- [Writing registers](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/ecoflow-modbus-protocol-implementation.md#writing-registers) and [battery power limits](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/ecoflow-modbus-protocol-implementation.md#battery-power-limits)
- [Where the specification and the hardware disagree](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/ecoflow-modbus-protocol-implementation.md#where-the-specification-and-the-hardware-disagree)
- [Registers not yet mapped](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/ecoflow-modbus-protocol-implementation.md#not-yet-mapped)

## Project

### Contributing

Contributions use personal forks and pull requests. See
[CONTRIBUTING.md](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/CONTRIBUTING.md) for setup, testing, safety requirements, and the
review checklist.

### Credits

Special thanks to all contributors for the massive amount of time and effort that helped this project grow so fast!

<table>
  <tr>
    <td align="center" width="110">
      <a href="https://github.com/windmark">
        <img src="https://github.com/windmark.png" width="60" height="60" alt="windmark"/><br/>
        <sub><b>windmark</b></sub>
      </a>
    </td>
    <td align="center" width="110">
      <a href="https://github.com/fuchsi585">
        <img src="https://github.com/fuchsi585.png" width="60" height="60" alt="fuchsi585"/><br/>
        <sub><b>fuchsi585</b></sub>
      </a>
    </td>
    <td align="center" width="110">
      <sub><b>Kater Carlo</b></sub>
    </td>
  </tr>
</table>

### Disclaimer

This integration follows EcoFlow's Open Modbus Protocol V1.0, a trial version,
corrected by community measurements where the hardware differs from it. See the
[protocol notes](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/ecoflow-modbus-protocol-implementation.md#where-the-specification-and-the-hardware-disagree).
Use at your own risk. Not affiliated with EcoFlow Technology Co., Ltd.

### License

[MIT License](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/LICENSE): free to use, modify and distribute with attribution.
