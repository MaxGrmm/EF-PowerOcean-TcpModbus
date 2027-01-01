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
- **Status and faults:** fault names where known, and configurable [alerts](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/troubleshooting.md#alert-verbosity) in Repairs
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
- **Not every model is fully supported.** The PowerOcean DC Fit is untested, and some
  values are wrong on the Ocean 2. See
  [Supported Devices](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus#supported-devices).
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

<a id="register-scan"></a>

Do you have an untested model? Run a [Register Scan](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/register-scan.md) and attach the result to an issue.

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
| Poll Interval [s]          | 5                              | The time between two reads (2–30 s). Below 10 s is best for Modbus Control. See [Poll interval](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/battery-control.md#poll-interval).                                                                                                         |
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

This section is an overview. The [documentation](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/README.md) has the details.

### Sensors

The integration creates sensors for power flow, the battery and each module, the PV
strings, the AC side per phase, the inverter's status, faults and limits, and energy
today and in total. The lifetime totals feed Home Assistant's Energy dashboard
directly.

[Sensors](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md) starts with
[the ones you probably need](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#the-ones-you-probably-need), lists all of them, and
explains how to correct an energy total.

The values update every 5 seconds by default. Each poll reads only what the enabled sensors
and the battery control need, so you can turn off sensors that you don't use.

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

[Battery Control](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/battery-control.md) explains the guards, each Control Status and how to
command the battery from your automations. There are
[ready-made examples](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/automations.md) to paste. The
[Control Test](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/control-test.md) checks which controls the inverter still follows after a
firmware update.

### Troubleshooting

[Troubleshooting](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/troubleshooting.md) helps when the setup
fails, entities are unavailable, values stop or look wrong, or a battery mode has no
effect. It also describes how to
[collect logs and diagnostics](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/troubleshooting.md#debug-logging-and-diagnostics) for a
bug report, and how to choose which
[alerts](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/troubleshooting.md#alert-verbosity) you get.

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

## Project

### Contributing

Contributions use personal forks and pull requests. See
[CONTRIBUTING.md](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/CONTRIBUTING.md) for setup, testing, safety requirements, and the
review checklist.

<a id="technical-details"></a>

The [protocol notes](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/ecoflow-modbus-protocol-implementation.md) explain how the integration
talks to the inverter.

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
