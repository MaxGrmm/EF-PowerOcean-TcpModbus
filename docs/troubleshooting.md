[Documentation](README.md) / Troubleshooting

# Troubleshooting

Common problems and what to do about them. If none of this helps, collect the
[logs and diagnostics](#debug-logging-and-diagnostics) and
[open an issue](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/new/choose).

<!-- toc -->

## Contents

- [Setup fails with “Connection failed - please check IP address and port”](#setup-fails-with-connection-failed---please-check-ip-address-and-port)
- [Repairs shows “The inverter stopped answering Modbus” or “is not reachable”](#repairs-shows-the-inverter-stopped-answering-modbus-or-is-not-reachable)
- [Repairs shows “Modbus is disabled on the inverter”](#repairs-shows-modbus-is-disabled-on-the-inverter)
- [Repairs shows “A different inverter answers”](#repairs-shows-a-different-inverter-answers)
- [All entities are unavailable](#all-entities-are-unavailable)
- [The values stop updating](#the-values-stop-updating)
- [The values differ from the EcoFlow app](#the-values-differ-from-the-ecoflow-app)
- [A battery mode has no effect](#a-battery-mode-has-no-effect)
- [Debug logging and diagnostics](#debug-logging-and-diagnostics)
- [Alert verbosity](#alert-verbosity)

<!-- tocstop -->

## Setup fails with “Connection failed - please check IP address and port”

Home Assistant can't open a Modbus TCP connection to the address entered.

1. Check that the IP address is the inverter's, for example in your router's list of
   devices, and that the port is 502.
2. Make sure Home Assistant and the inverter are on the same network, or that the
   networks between them allow port 502.
3. If the inverter updated recently, ask your installer to enable Modbus TCP again. In a
   few cases a firmware update has switched it off.

If Modbus TCP was never enabled, the inverter usually still answers. Setup then works, but
every value is 0. See
[Modbus is disabled on the inverter](#repairs-shows-modbus-is-disabled-on-the-inverter).

If the form says the inverter takes connections but sends no Modbus replies, the
address is right, and step 3 is the likely cause.

## Repairs shows “The inverter stopped answering Modbus” or “is not reachable”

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

## Repairs shows “Modbus is disabled on the inverter”

The inverter answers, but every value reads 0, which is how it behaves with Modbus
disabled. Ask your installer to enable Modbus TCP in the EcoFlow Pro app. The issue
clears by itself once readings arrive.

## Repairs shows “A different inverter answers”

The address now belongs to another device, usually because the inverter got a new IP
address from your router. Nothing is read or written until this is fixed.

1. Find the inverter's current address and use **Reconfigure** on the entry to change
   it.
2. Reserve that address for the inverter in your router so it doesn't move again.

## All entities are unavailable

The connection to the inverter was lost. It is retried automatically and the entities
come back with the next successful poll. If they stay unavailable, check that the
inverter is powered and reachable, and look at the log with debug logging enabled.
Coordinator Status shows why the last poll failed.

## The values stop updating

Some inverters stop refreshing their Modbus readings for a while. The connection still
works, and so does the EcoFlow app. The cause is in the inverter, so the integration can
only detect it.

1. Look at the **Reading Check** sensor. During such a stall, it shows a problem, and the
   affected sensors become unavailable. If the stall lasts for 30 minutes, Repairs shows
   "The inverter stopped updating its readings". See
   [Reading checks](reading-checks.md).
2. If the values do not come back, restart the inverter according to its manual.
3. If it keeps happening, [report it](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/new?template=bug_report.yml)
   with the diagnostics download and the firmware version of the inverter.

## The values differ from the EcoFlow app

The integration shows what the inverter reports over Modbus. The app and the portal
get their data through the EcoFlow cloud, so small differences are normal. House
consumption is always calculated, so it also differs when one of the other values does.

Larger differences usually have one of these causes:

- **Solar Power shows 0 W or too little:** turn on **Calculation of solar power** in the
  [settings](../README.md#change-the-settings).
- **Grid import and export stay at 0 kWh:** turn on **Calculation of grid energy**. See
  [Grid energy calculated from Grid Power](sensors.md#grid-energy-calculated-from-grid-power).
- **A total is lower than in the portal, or stopped rising:** the inverter may have reset
  its counter, for example after a firmware update. See
  [Correcting a lifetime total](sensors.md#correcting-a-lifetime-total).

To see if the inverter itself reports the difference, compare the total with its
**(Device)** sensor, such as Solar Yield Total (Device). That sensor shows the value of the
inverter without checks or corrections.

## A battery mode has no effect

1. Make sure that **Modbus Control** is on.
2. Look at **Control Status**. It shows why the mode does not operate, for example a guard, a full or empty battery, or the export limit. For the meaning of each status, see [Control Status](battery-control.md#control-status).
3. If the inverter had a firmware update, run the [control test](control-test.md). The test shows which control methods the inverter still follows.

## Debug logging and diagnostics

To enable debug logging without editing `configuration.yaml`:

- Settings → Devices & Services → EF-PowerOcean-TcpModbus → Enable debug logging

When reporting a problem, attach the log and the diagnostics download from the device
page, after checking it for anything you would rather not share.

To show what led to the problem, run the [**Export history** action](https://my.home-assistant.io/redirect/tools_perform_action/?service=ef_powerocean_tcpmodbus.export_history) first. It adds the
powers, the state of charge and the battery control of a period of up to 24 hours to the
diagnostics download. Turn on **Start** and **End** to choose the period. Without them, it
takes the last hour.

<img width="520" alt="The Export history action with a start and an end time" src="images/export-history.jpg" />

<details>
<summary>The same action in YAML</summary>

```yaml
action: ef_powerocean_tcpmodbus.export_history
data:
  start_time: "2026-12-24 17:00:00"
  end_time: "2026-12-24 18:00:00"
```

</details>

## Alert verbosity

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
