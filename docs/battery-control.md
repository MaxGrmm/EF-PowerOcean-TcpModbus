# Battery Control

How the guards, the control status and the battery actions work. Turning on Modbus
Control and choosing a Battery Mode are described in the
[README](../README.md#battery-control).

![Battery, grid, solar and house power in each battery mode at 3 kW of solar and 1 kW of house use](images/battery-modes.svg)

<!-- toc -->

## Contents

- [Hold battery](#hold-battery)
- [Guards](#guards)
- [Poll interval](#poll-interval)
- [Control Status](#control-status)
- [Commanding the battery from automations](#commanding-the-battery-from-automations)
- [Testing the controls after a firmware update](#testing-the-controls-after-a-firmware-update)

<!-- tocstop -->

## Hold battery

How the battery is held is the **Battery Hold** integration option. Only the
PowerOcean Plus is shown to follow Native for now, so Emulated is the default on all
other models.

- **Native**: the inverter's **battery power switch** blocks the battery, so
  it stays at 0 W and load steps go to the grid. A guard that holds the battery uses it
  too. If the battery supplies most of the house
  demand during holds for about 5 minutes, the inverter ignores the switch: Settings →
  Repairs then offers to switch to Emulated with one click. A battery that only moves
  at a load step, or lets a few tens of watts through, stays on Native. Any movement
  shows in the Control Status as **Limited by inverter**. Turn off AI mode in the EcoFlow
  app: the inverter ignores the switch while it is on.
- **Emulated**: a +1 W battery setpoint. The inverter corrects towards it in its own
  loop, so the battery swings a few hundred watts with each load step.

The inverter keeps the switch after the heartbeat stops, even under the app. The
integration releases it whenever it gives up control, retries a release that failed at
every poll, and releases one left by a crash when it starts. With Modbus Control on,
it releases under a heartbeat: on a PowerOcean Plus, a release without one let the
battery charge again but not discharge. It never takes control only to release. If Home Assistant stays down while holding, the battery stays at 0 W until
the integration runs again. If the battery then charges but does not discharge, set
Battery Mode to **Hold battery** for a minute and back to **Automatic**.

## Guards

| Guard                | Stops the battery from       | Off at |
| -------------------- | ---------------------------- | ------ |
| Battery Charge Limit | charging above this level    | 100 %  |
| Battery Reserve      | discharging below this level | 0 %    |

The guards apply in every mode and only ever stop the battery, never reverse it. In
Automatic, the battery can still power the house under the Battery Charge Limit, and
still charge from solar under the Battery Reserve. A guard releases once the charge has
moved 5 % back, and stays on across a restart until then. Until it does, the battery can
still use that band: charge it took above the reserve can be discharged again down to
the reserve, and a battery a little below the Battery Charge Limit can refill up to it. Once
stopped at a limit, it has to move 2 % away first, so a state of charge flickering by a
percent does not charge and discharge it in turn. Both are off by default.

### Native and emulated Battery Reserve

The Battery Reserve is **native** or **emulated**, shown in its `implementation`
attribute:

|                                       | Native                                                              | Emulated                                              |
| ------------------------------------- | ------------------------------------------------------------------- | ----------------------------------------------------- |
| The backup reserve in the EcoFlow app | The same setting: change one, both change                           | A separate setting, shown as _App Backup Reserve_     |
| Kept by                               | The inverter, also with Home Assistant down                         | The integration, while Modbus Control is on           |
| Battery below the reserve             | Charges from the grid up to it                                      | Only stops discharging, unless told to charge (below) |
| Used on                               | PowerOcean Three Phase, and PowerOcean Plus from firmware 3.0.22.23 | Every other model and older Plus firmware             |

- **Native**: Home Assistant and the EcoFlow app mirror each other, as both show and
  change the one reserve in the inverter. It can be set with Modbus Control off. The
  integration still holds the battery at it under a manual command, which outranks the
  inverter's own reserve.
- **Emulated**: the app's own reserve still applies whenever the integration is not in
  control. Once the battery is at the app's reserve, the inverter stops discharging
  there by itself, so in Automatic the integration leaves it to the inverter as with a
  native reserve. That is whenever the Battery Reserve is at or below the app's. Older
  PowerOcean Plus firmware takes a write to the reserve register but keeps acting on
  the app's value, and the other models are unproven.

**When a firmware update brings native support**, a new installation uses it from the
start. An existing one stays emulated and asks in Settings → Repairs:

- **Switch to native** sets the higher of the two reserves in the inverter, so the app
  shows it too, and reloads the integration once.
- **Keep emulated** leaves everything as it is and does not ask again.

Before you switch, check automations that raise the reserve only to stop the battery
from discharging, such as while a car charges: a native reserve above the state of
charge buys power from the grid. [Hold battery](#hold-battery) doesn't, but it also stops
charging from solar.

To change it later, choose Configure in the integration's settings and set **Battery
Reserve**. Switching to native there takes over the app's reserve, so set yours again
afterwards.

_Effective Battery Reserve_ shows which of these holds right now. Its `source` is `app`
while the inverter keeps its own reserve, and `battery_reserve` while the integration
keeps the Battery Reserve, which under a manual command can be below the app's.

To test a model or firmware that is not listed as native,
`scripts/control_feature_scan.py --reserve-probe` shows whether it acts on a written
reserve.

With an emulated reserve, turn on **Charge to Battery Reserve** to also charge from the
grid up to it, as the app's backup reserve does. Below the reserve the battery then
charges at the Battery Charge Power, whatever mode is selected, and the reserve holds it
from there. The Battery Charge Limit still applies, and a Battery Charge Power of 0 W
leaves the reserve a floor only. A native reserve does this in the inverter, so it has no such
switch.

While the battery is below the backup reserve set in the EcoFlow app, the inverter
charges up to that reserve by itself, so the switch shows on and cannot be turned off
until the battery gets there; its `set_by_app_backup_reserve` attribute says so. In
Automatic, an app reserve at or above the Battery Reserve is left to the inverter to
charge to.

<details>
<summary>How the guards work</summary>

The inverter has no charge limit setting, so while a guard is on, the integration runs
self-consumption itself and blocks the forbidden direction. When the battery only needs
to move the allowed way, it hands control back to the inverter, which reacts faster, and
takes over again when the power flow turns. Single-phase models hand back immediately.
Loads that cycle on and off, like an oven, make it wait longer each time.

The guards are soft limits: the battery may move the wrong way for a few seconds before
it is caught. Where a guard holds the battery, a native
[Battery Hold](#hold-battery) keeps it at 0 W; otherwise it drifts a few hundred watts
as clouds pass. See
[Battery power switch](ecoflow-modbus-protocol-implementation.md#battery-power-switch).

</details>

## Poll interval

A **Poll interval** below 10 s is best for Modbus Control; the default is 5 s.

- With an emulated Battery Reserve, or while the Battery Charge Limit stops the battery,
  the integration balances the battery power itself. It corrects the setpoint only at a
  poll, so with a longer interval the battery follows the house and the sun later.
- The inverter closes a connection that is idle for about 10 s. The integration opens it
  again for the next poll, heartbeat or command, so control keeps working.

## Control Status

| Control Status                        | Meaning                                                          |
| ------------------------------------- | ---------------------------------------------------------------- |
| No Modbus control                     | Modbus Control is off, or control was lost                       |
| Handing back to the app               | Modbus Control was turned off; the app takes over                |
| Automatic                             | The inverter runs normal self-consumption                        |
| Active                                | The selected mode is working                                     |
| Ramping                               | The inverter hasn't reached the target yet                       |
| Limited by inverter                   | The inverter goes the other way or past the target               |
| Charge limit reached                  | The Battery Charge Limit is stopping the battery                 |
| Reserve reached                       | The Battery Reserve is stopping the battery                      |
| Charging to battery reserve           | Charge to Battery Reserve is charging up to it                   |
| Below solar export limit              | Export solar first is exporting the whole surplus                |
| Unreachable: battery full             | The target needs the battery to charge, but it's full            |
| Unreachable: battery empty            | The target needs the battery to discharge, but it's empty        |
| Unreachable: export limit             | The target needs more export than the export limit lets out      |
| Not accepted by inverter              | The inverter doesn't report the command, even after resending it |
| Control paused, off-grid              | Grid outage; control steps aside until the grid is back          |
| Control paused, battery disconnected  | The battery dropped off; control steps aside until it's back     |
| Control paused, readings inconsistent | The readings contradict each other; control steps aside          |
| Inverter fault                        | The inverter reports a fault or a stop                           |
| Control test                          | The control test has the inverter; the mode resumes after it     |

If the inverter misses a guard's target, the status shows Ramping or Unreachable; the
guard is still in the `guard` attribute.

**Limited by inverter** means something in the inverter outranks the command, such as a
firmware limit or its own protection: asked to charge, the battery discharges, or it
discharges more than asked. A command is given 30 seconds to turn the battery around
before it counts.

The inverter reports which control method it follows. Once it has shown that it does,
a mismatch for three polls sends the command again, which recovers from an inverter
restart or Modbus mode being toggled in the installer app. After two resends the status
shows **Not accepted by inverter**. A model that doesn't report these is controlled as
before.

Every poll is also checked for conditions in which the inverter is best left to
itself:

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

The checks run whether or not Modbus Control is on, since a bad reading also misleads
the sensors. A reading a check shows to be wrong, and anything calculated from it,
shows unavailable until it makes sense again: the system Battery SOC for `battery_soc`,
each invalid charge level for `soc_out_of_range`,
each voltage or frequency that stopped changing for `frozen`, and every measured reading
that stopped changing for `telemetry_stalled`. Energy counters stay shown as the
inverter counts them. A sustained `soc_out_of_range` finding raises a Repairs warning.
`counter_stalled` only counts as evidence for
`telemetry_stalled`, since some models may update a counter late. A house draws about
100 W or more at any hour, from the sun, the grid or the battery, and the counters step
in 0.01 kWh, so one of them moves every few minutes; 20 minutes is about three missed
steps. How long each reading has stood still survives a reload. After a restart longer
than a minute, the readings count from the restart, so the downtime does not count.

The `ef_powerocean_tcpmodbus_reading_check_failed` and
`ef_powerocean_tcpmodbus_reading_check_cleared` events, also shown in the logbook,
carry the `check` and the `status` it stands for; use them to be notified. Each check
is announced on its own, so a stall that follows frozen voltages is announced too, and
each is logged once when it fails and once when it passes again.

The Reading Check diagnostic sensor is on while a check shows readings to be wrong,
also while Modbus Control is off, with the `check`, `since` when and the `distrusted`
readings as attributes. Off-grid and a disconnected battery are the inverter's state,
so they don't turn it on.

Only `telemetry_stalled` is raised in repairs, once it has lasted 30 minutes, since
restarting the inverter is the fix. The other checks reflect the inverter's state, such
as an outage or the battery saver turning the battery off, not something to fix.

While `battery_soc` fails, the **Battery SOC** sensor shows unavailable rather than
0 %, so history, automations and the Energy dashboard don't take it for an empty
battery. Each time a check starts failing, the readings of that poll and the one before
are kept, also across restarts, and included in the diagnostics download. If a check
fails unexpectedly, download diagnostics from the device page whenever you notice and
attach them to a bug report.

## Commanding the battery from automations

The **Set battery command** action sets the Battery Mode, its power and the Battery
Charge Limit in one step:

```yaml
action: ef_powerocean_tcpmodbus.set_battery_command
data:
  mode: charge_battery
  power: 3000
  charge_limit_soc: 80
  expire_in: 900
```

- `power` is required for Charge, Discharge, Export and Import, and optional for Export
  solar first, where it sets the Solar Export Limit. It must be above 0 W and is capped
  at the inverter's maximum.
- `charge_limit_soc` is optional and applied together with the mode. It stays set after
  the mode ends, until you change it.
- With `expire_in` (60 to 86400 s), the mode returns to Automatic unless the command is
  sent again in time. Control Status shows the deadline as `expires_at`, and the
  `ef_powerocean_tcpmodbus_command_expired` event fires when it passes. Choosing a mode
  by hand cancels it.
- Only `mode: automatic` works while Modbus Control is off.
- With one inverter set up, the action needs no name for it. With several, name it with
  `device_id`, or with `entity_id` and any of its entities, such as
  `select.ecoflow_powerocean_battery_mode`. All the integration's actions accept these.

Run one controller at a time; the action doesn't arbitrate between them.

## Testing the controls after a firmware update

To be offered this test for each new firmware, see
[Checking each firmware automatically](#checking-each-firmware-automatically).

EcoFlow firmware updates can change how the inverter follows Modbus control. The
**Run control test** action checks this and writes a report that you can attach to an
issue. Then a change in behaviour shows before it surprises an automation.

1. Run the [action](https://my.home-assistant.io/redirect/tools_perform_action/?service=ef_powerocean_tcpmodbus.run_control_test), with **Confirm** on. Select one or more **Modes** (the default is `methods`):

   ```yaml
   action: ef_powerocean_tcpmodbus.run_control_test
   data:
     confirm: true
     mode:
       - methods
       - battery_reserve
   ```

2. Follow the **Control Test** sensor (diagnostic), or wait for the notification. It
   shows the mode being tested, and its attributes the current `step`, the `progress`
   in steps and about when the run ends (`expected_end`). The
   sensor's `checklist` attribute shows each check of the modes and its result when
   it is done.
3. When it shows **Done**, open a
   [Control test report](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/new?template=control_test_report.yml) issue and
   attach the report: either **Download diagnostics** on the device page, or the file
   named in the sensor's `report_file` attribute, under
   `config/ef_powerocean_tcpmodbus/`. The download has the last finished report of
   each mode, kept across restarts, so you can also run the modes on different days.

Modbus Control can stay on: a selected battery mode pauses for the test, Control
Status shows **Control test**, and the mode is sent again when the test ends. The
test refuses to start only while another Modbus controller holds the inverter;
nothing is written in that case. While it runs, battery modes, switching Modbus
Control on and Battery Saver are refused.

The action returns as soon as the test has started, so the page can be closed; a
notification says when the report is ready. **Cancel control test** stops a run and
hands control back.

Every run ends with the default method, no battery power switch, the reserve as
before and the EcoFlow app in control, also when cancelled. A check shows as
**refused** when the inverter does not accept the write,
**skipped** when the battery has no room, and as **inconclusive** when the house and
the sun gave nothing to see. These are not failures.

### Checking each firmware automatically

Turn on **Check after firmware updates** in the integration's settings, before an update
if you can. It is off by default. The integration then:

1. Scans the registers once in the background and saves the result. The scan only reads
   and takes 1 to 2 minutes.
2. Scans again about 30 minutes after it sees a new firmware, also if the inverter
   updated while Home Assistant was down.
3. Shows a notification if registers now answer or no longer answer, with a link to a
   filled-in report. Without a change, there is no notification.
4. Offers the control test under Settings → Repairs, once for each firmware. It never
   starts by itself. Run it before an update too, so there is something to compare with.

To run the test later, close the dialog. To skip it for this firmware, choose
**Ignore for this firmware** in it.
The scans and tests of the current and the previous firmware are kept across restarts,
and are part of the diagnostics download.

### Modes

Each mode checks a behaviour that the integration cannot yet confirm on every model.
Several modes in one run go in the order of this table, whatever order you select them
in, and each makes its own report. If one is cancelled or stops early, the rest do not
run. **Power** applies to every mode that takes one; leave it out for the defaults.
Except for `methods`, use them only if you can watch the inverter for the full run.

| Mode                | Time    | Power                         | Checks                                                                                                                                                                                                                                                                                                                                                                                 |
| ------------------- | ------- | ----------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `methods` (default) | ~10 min | 600-3000 W, default 1500 W    | Each control method in each direction, the heartbeat and the hand back.                                                                                                                                                                                                                                                                                                                |
| `battery_reserve`   | ~5 min  | -                             | A reserve above the SOC charges the battery; a reserve at the SOC stops the discharge.                                                                                                                                                                                                                                                                                                 |
| `import_limit`      | ~7 min  | up to 10000 W, default 5000 W | Grid draw in steps of 1500 W, and the highest grid import reached.                                                                                                                                                                                                                                                                                                                     |
| `battery_switch`    | ~20 min | 600-3000 W, default 1500 W    | Switches 1, 2 and 3 in Automatic, against a charge command and against a discharge command. Switch 3 right after leaving a charge command, as on a change from Charge battery to Hold battery. Then whether switch 3 stays after the heartbeat stops, and lifts without one. Ends with switch 3 set and lifted under a heartbeat, and a check that the battery covers the house again. |
| `new_control`       | ~30 min | 600-3000 W, default 1500 W    | Each control point (battery, meter, inverter, grid port) with a positive and a negative target. A battery target of 0 W. The battery charge and discharge limits at half the power and at 0 W. Whether a target and a limit stay active after the heartbeat stops.                                                                                                                     |

- `battery_switch` expects what EcoFlow describes: 1 stops charging, 2 stops
  discharging, 3 stops both. The checks in Automatic need the house to use more than
  the solar makes. Each switch goes out once the method has settled, because the
  inverter can ignore a switch that comes right after a method change. A switch with
  nothing to stop, such as switch 2 while the battery charges, shows as
  **inconclusive**.
- `import_limit` never goes above the **Maximum grid power** setting, or above what the
  battery can charge. Make sure that your main fuse is good for the power you set.
  Two steps that stop at the same value show a cap. On an Ocean 2 Plus that was
  a 16 A Circuit Breaker Capacity kept for Modbus mode, fixed with the
  Circuit Breaker Capacity Setting (#144).
- `new_control` tests the newer control registers (45633-45655) that EcoFlow lists for
  the Ocean 2 and the single phase PowerOcean. It runs on every model: an inverter
  without them shows **refused** and nothing changes. The battery must be between 10 %
  and 90 %. EcoFlow does not say which sign charges, so a target followed with the sign
  reversed passes, and the report says so. A battery limit of 0 W blocks the battery, so
  the test sets a limit only after the inverter accepted the value that lifts it. The run
  ends with control point 0 and the battery limits as before, or lifted where they read 0
  or could not be read. If Home Assistant stops during the run, run the mode again: the
  registers may keep their values. Then check `registers_before` in the report for a
  limit you did not set.
- `battery_reserve` writes 40536 under Modbus and sets it back after each check.

The checks that need the EcoFlow app open, or that change the export settings, are
left to [scripts/control_feature_scan.py](../CONTRIBUTING.md#control-test).
