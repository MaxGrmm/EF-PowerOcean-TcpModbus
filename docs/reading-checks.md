[Documentation](README.md) / Reading Checks

# Reading Checks

Sometimes the inverter reports values that cannot be right, or stops updating them. The
integration checks every poll for this. It then hides the wrong values, pauses battery
control and tells you about it.

<!-- toc -->

## Contents

- [What is checked](#what-is-checked)
- [Effect on the sensors](#effect-on-the-sensors)
- [Notifications](#notifications)

<!-- tocstop -->

## What is checked

- An outage, or a battery that is disconnected
- Readings that stopped updating
- A battery charge level that cannot be right

While a check fails, battery control pauses and the inverter runs its own
self-consumption. The selected mode resumes once the check passes again.

<details>
<summary>Each check and when it fails</summary>

| Check               | Fails when                                                                                | Control Status                        |
| ------------------- | ----------------------------------------------------------------------------------------- | ------------------------------------- |
| `off_grid`          | The inverter reports running off-grid                                                     | Control paused, off-grid              |
| `grid_voltage`      | The grid-side voltage is gone while the inverter still reports on-grid                    | Control paused, off-grid              |
| `bms`               | The inverter reports its battery disconnected, after it reported one                      | Control paused, battery disconnected  |
| `telemetry_stalled` | `frozen` and `counter_stalled` fail; without counters, most readings still for 30 minutes | Control paused, readings inconsistent |
| `battery_soc`       | The system Battery SOC drops to 0 % from a level no battery empties from                  | Control paused, readings inconsistent |
| `soc_out_of_range`  | The system or a battery module reports a charge level outside 0–100%                      | Control paused, readings inconsistent |
| `frozen`            | Most voltages and the frequency, an AC voltage among them, haven't changed for 5 minutes  | Control paused, readings inconsistent |
| `counter_stalled`   | No solar, grid import or battery discharge counter moved for 20 minutes                   | None on its own                       |

A check counts once it fails three polls in a row.

A frame whose readings contradict each other never moves the Battery Charge Limit or
Battery Reserve, so one bad read can't set them off.

`counter_stalled` only counts as evidence for `telemetry_stalled`, since some models may
update a counter late. A house draws about 100 W or more at any hour, from the sun, the
grid or the battery, and the counters step in 0.01 kWh, so one of them moves every few
minutes; 20 minutes is about three missed steps.

How long each reading has stood still survives a reload. After a restart longer than a
minute, the readings count from the restart, so the downtime does not count.

</details>

## Effect on the sensors

A reading that a check shows to be wrong, and anything calculated from it, shows
unavailable until it makes sense again. History, automations and the Energy dashboard then
don't take a wrong 0 % for an empty battery. Energy counters stay shown as the inverter
counts them.

The checks run whether or not Modbus Control is on.

<details>
<summary>Which readings become unavailable</summary>

- `battery_soc`: the system Battery SOC
- `soc_out_of_range`: each invalid charge level
- `frozen`: each voltage or frequency that stopped changing
- `telemetry_stalled`: every measured reading that stopped changing

</details>

## Notifications

- **Reading Check** sensor (diagnostic): on while a check shows readings to be wrong, also
  while Modbus Control is off. An outage and a disconnected battery are the inverter's
  state, so they don't turn it on.
- **Settings → Repairs:** shows readings that stopped updating once that has lasted 30
  minutes, since restarting the inverter is the fix, and an invalid battery charge level as
  soon as it counts.
- **Logbook and events:** every check that starts or stops failing, for your own
  notifications.

If a check fails unexpectedly, download diagnostics from the device page whenever you
notice and attach them to a bug report.

<details>
<summary>Events, attributes and recorded readings</summary>

- The events are `ef_powerocean_tcpmodbus_reading_check_failed` and
  `ef_powerocean_tcpmodbus_reading_check_cleared`. They carry the `check` and the `status` it
  stands for.
- Each check is announced on its own, so a stall that follows frozen voltages is announced
  too. Each is logged once when it fails and once when it passes again.
- The Reading Check sensor has the `check`, `since` when and the `distrusted` readings as
  attributes.
- Each time a check starts failing, the readings of that poll and the one before are kept,
  also across restarts, and included in the diagnostics download.

</details>
