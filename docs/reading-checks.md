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

The first three checks look for an outage or a disconnected battery. Control pauses for
these too, but the values are not wrong.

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

A check counts once it fails three polls in a row. While one does, control hands the
inverter its own self-consumption and resumes the selected mode once it passes again.
A frame whose readings contradict each other never moves the Battery Charge Limit or
Battery Reserve, so one bad read can't set them off.

## Effect on the sensors

The checks run whether or not Modbus Control is on, since a bad reading also misleads
the sensors. A reading a check shows to be wrong, and anything calculated from it,
shows unavailable until it makes sense again: the system Battery SOC for `battery_soc`,
each invalid charge level for `soc_out_of_range`, each voltage or frequency that stopped
changing for `frozen`, and every measured reading that stopped changing for
`telemetry_stalled`. Energy counters stay shown as the inverter counts them.

`counter_stalled` only counts as evidence for `telemetry_stalled`, since some
models may update a counter late. A house draws about 100 W or more at any hour, from
the sun, the grid or the battery, and the counters step in 0.01 kWh, so one of them moves
every few minutes; 20 minutes is about three missed steps. How long each reading has
stood still survives a reload. After a restart longer than a minute, the readings count
from the restart, so the downtime does not count.

While `battery_soc` fails, the **Battery SOC** sensor shows unavailable rather than
0 %, so history, automations and the Energy dashboard don't take it for an empty
battery. Each time a check starts failing, the readings of that poll and the one before
are kept, also across restarts, and included in the diagnostics download. If a check
fails unexpectedly, download diagnostics from the device page whenever you notice and
attach them to a bug report.

## Notifications

The `ef_powerocean_tcpmodbus_reading_check_failed` and
`ef_powerocean_tcpmodbus_reading_check_cleared` events, also shown in the logbook,
carry the `check` and the `status` it stands for; use them to be notified. Each check
is announced on its own, so a stall that follows frozen voltages is announced too, and
each is logged once when it fails and once when it passes again.

The Reading Check diagnostic sensor is on while a check shows readings to be wrong,
also while Modbus Control is off, with the `check`, `since` when and the `distrusted`
readings as attributes. Off-grid and a disconnected battery are the inverter's state,
so they don't turn it on.

Repairs shows `telemetry_stalled` once it has lasted 30 minutes, since restarting the
inverter is the fix, and `soc_out_of_range` as soon as it counts. The other checks
reflect the inverter's state, such as an outage or the battery saver turning the battery
off, not something to fix.
