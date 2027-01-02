<img align="right" width="88" alt="" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/custom_components/ef_powerocean_tcpmodbus/brand/icon.png" />

# EF-PowerOcean-TcpModbus

[![Home Assistant Marketplace](https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5?style=flat-square&logo=homeassistant&logoColor=white)](https://www.home-assistant.io/integrations/marketplace/)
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
| EcoFlow PowerOcean 1-phase   | ✅ Confirmed | ❓ Untested  |
| EcoFlow PowerOcean DC Fit    | ❓ Untested  | ❓ Untested  |
| EcoFlow Ocean 2 3-phase      | ⚠️ Partial   | ✅ Confirmed |
| EcoFlow Ocean 2 1-phase      | ⚠️ Partial   | ⚠️ Partial   |
| EcoFlow Ocean 2 Plus 1-phase | ✅ Confirmed | ✅ Confirmed |

<details>
<summary>⚠️ Ocean 2: known gaps</summary>

Some Ocean 2 users report:

- The battery count and per-battery values are wrong ([#139](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/139), [#251](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/251)).
- Grid import and export energy stay at 0 ([#218](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/218), [#251](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/251)).
- Grid power doesn't match the EcoFlow app ([#254](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/254)).

These values come from the inverter itself, so EcoFlow's Modbus support for the Ocean 2 looks incomplete. For grid energy, switch on **Calculation of grid energy** in the settings.

</details>

<details>
<summary>Special features by model</summary>

Some features depend on the model and its firmware, as an inverter can ignore them. This is what has been tested so far; features not listed here are assumed to work. Is yours unknown? Turn on [**Help test features**](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/control-test.md#help-test-features) in the settings.

<!-- features -->

| Model                     | Charge, discharge, import and export                                                         | Native Battery Reserve                                                                | Native Battery Hold                                                                         | One-way battery switches                                                                    | Newer control registers                                                                     |
| ------------------------- | -------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| PowerOcean Single Phase   | Unknown                                                                                      | Unknown                                                                               | Unknown                                                                                     | Unknown                                                                                     | Unknown                                                                                     |
| PowerOcean Three Phase    | [Works](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/71)                        | [Works](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/50)                 | [Does not work on 5.2.38.81](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/301) | Unknown                                                                                     | Unknown                                                                                     |
| PowerOcean Plus           | [Works](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/71)                        | [Works from 3.0.22.23](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/346) | [Works](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/264)                      | [Does not work on 3.0.22.23](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/271) | [Does not work on 3.0.22.23](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/327) |
| Ocean 2 Three Phase       | Unknown                                                                                      | Unknown                                                                               | [Does not work on 1.0.4.70](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/295)  | Unknown                                                                                     | [Does not work on 1.0.4.70](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/327)  |
| Ocean 2 Single Phase      | [Does not work on 6.50.99.65](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/132) | Unknown                                                                               | Unknown                                                                                     | Unknown                                                                                     | Unknown                                                                                     |
| Ocean 2 Plus Single Phase | [Works](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/144)                       | Unknown                                                                               | Unknown                                                                                     | Unknown                                                                                     | [Does not work on 1.0.4.43](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/327)  |

<!-- featuresstop -->

</details>

<a id="register-scan"></a>

Do you have an untested model? Run a [Register Scan](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/register-scan.md) and attach the result to an issue.

#### Home Assistant Versions

Home Assistant **2025.12.0** is the earliest supported version. CI tests every change against both 2025.12.0 and a recent release.

### Installation

<a id="via-hacs-recommended"></a>

#### Via the Marketplace (recommended)

[![Open your Home Assistant instance and open this integration in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=MaxGrmm&repository=EF-PowerOcean-TcpModbus&category=integration)

Or install it from within Home Assistant:

1. Open **Settings → Marketplace**
2. Search for **EF-PowerOcean-TcpModbus**
3. Open it and select **Install**
4. Restart Home Assistant if it asks you to

#### Manual

1. Download the latest release
2. Copy the `custom_components/ef_powerocean_tcpmodbus` folder to your HA `config/custom_components/` directory
3. Restart Home Assistant

To check that `ef_powerocean_tcpmodbus.zip` from a release after 2.15.0 was built from this repository, use the [GitHub CLI](https://cli.github.com). Betas made from a pull request are not signed.

```bash
gh attestation verify ef_powerocean_tcpmodbus.zip -R MaxGrmm/EF-PowerOcean-TcpModbus
```

### Configuration

#### Add the inverter

1. Go to **Settings → Devices & Services → Add Integration**.
2. Search for **EF-PowerOcean-TcpModbus**.
3. Enter the **IP Address** of the inverter. Keep the **Modbus TCP Port** at 502.
4. Select **Submit**. On the next page, make sure that the parameters are correct, then
   select **Submit** again.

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

Configure also has **Battery Reserve**, **Battery Hold**, **Alert verbosity** and [**Help test features**](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/control-test.md#help-test-features). Use the **Correct energy totals** section only if the inverter reset a lifetime counter. See [Correcting a lifetime total](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/sensors.md#correcting-a-lifetime-total).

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

Each update reads only what the enabled sensors and the battery control need, so you can
turn off sensors that you don't use.

### Battery Control

Battery control is off by default. When you turn it on, Home Assistant decides what the
battery does. The EcoFlow app continues to show all data, but it cannot control the
inverter.

<img alt="Battery, grid, solar and house power in each battery mode at 3 kW of solar and 1 kW of house use" src="https://raw.githubusercontent.com/MaxGrmm/EF-PowerOcean-TcpModbus/main/docs/images/battery-modes.svg" />

To start:

1. Turn off all automations in the EcoFlow app. Otherwise, the battery can behave
   inconsistently.
2. Turn on **Modbus Control**.
3. Set the power of the mode that you want to use, then select the mode in **Battery Mode**.

To give control back to the app, turn off **Modbus Control**.

<a id="battery-modes"></a><a id="guards"></a><a id="grid-feed-in"></a>

[Battery Control](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/battery-control.md) explains each mode, the charge limit and the
reserve, Grid Feed-in, and what Control Status means. To control the battery from
automations, start with the [examples](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/automations.md).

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
2. To uninstall the integration as well, remove it in the Marketplace, or delete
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
