[Documentation](README.md) / Battery Control

# Battery Control

With battery control, Home Assistant decides what the battery does: when it charges,
discharges, or stands still. It is off by default.

<!-- toc depth=3 -->

## Contents

- [Start and stop](#start-and-stop)
- [Battery modes](#battery-modes)
  - [Hold battery](#hold-battery)
- [Guards](#guards)
  - [Native and emulated Battery Reserve](#native-and-emulated-battery-reserve)
- [Grid Feed-in](#grid-feed-in)
- [Control Status](#control-status)
- [Commanding the battery from automations](#commanding-the-battery-from-automations)
- [Other controls](#other-controls)
- [Poll interval](#poll-interval)
- [Testing the controls after a firmware update](#testing-the-controls-after-a-firmware-update)

<!-- tocstop -->

## Start and stop

> [!IMPORTANT]
> Turn off all automations in the EcoFlow app before you use battery control. Otherwise,
> the battery can behave inconsistently.

To start:

1. Turn on **Modbus Control**. The EcoFlow app continues to show all data, but it cannot
   control the inverter.
2. Set the power of the mode that you want to use.
3. Select the mode in **Battery Mode**.
4. Look at [Control Status](#control-status). It always shows what the battery control does
   now.

To stop:

1. Turn off **Modbus Control**.
2. Wait approximately 60 seconds. During this time, Control Status shows **Handing back
   to the app**. The app then controls the inverter again.

If Home Assistant stops or loses the connection, the inverter also returns to the app's
settings after approximately 60 seconds. Only a native [hold](#hold-battery) continues
after a crash or a lost connection.

After a restart, the mode is Automatic again. Only a command sent with
[Expire in](#commanding-the-battery-from-automations) continues until its time is over.

## Battery modes

![Battery, grid, solar and house power in each battery mode at 3 kW of solar and 1 kW of house use](images/battery-modes.svg)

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

### Hold battery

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

The battery runs normally while Home Assistant restarts. After a crash or power cut
during a native hold, it stays at 0 W until the integration runs again. If the battery then charges but does not discharge, set
Battery Mode to **Hold battery** for a minute and back to **Automatic**.

<details>
<summary>How the battery power switch is released</summary>

The inverter keeps the switch after the heartbeat stops, even under the app. The
integration releases it on the default method whenever it gives up control or sends
another command, retries a release that failed at every poll, and releases one left by a
crash when it starts. With Modbus Control on, it releases under a heartbeat: on a
PowerOcean Plus, a release without one let the battery charge again but not discharge. It
never takes control only to release.

</details>

## Guards

| Guard                | Stops the battery from       | Off at |
| -------------------- | ---------------------------- | ------ |
| Battery Charge Limit | charging above this level    | 100 %  |
| Battery Reserve      | discharging below this level | 0 %    |

The guards apply in every mode and only ever stop the battery, never reverse it. In
Automatic, the battery can still power the house under the Battery Charge Limit, and
still charge from solar under the Battery Reserve. Both are off by default.

A guard releases once the charge has moved 5 % back. The guards are soft limits: the
battery may move the wrong way for a few seconds before it is caught.

<details>
<summary>How the guards work</summary>

The inverter has no charge limit setting, so while a guard is on, the integration runs
self-consumption itself and blocks the forbidden direction. When the battery only needs
to move the allowed way, it hands control back to the inverter, which reacts faster, and
takes over again when the power flow turns. Single-phase models hand back immediately.
Loads that cycle on and off, like an oven, make it wait longer each time.

Where a guard holds the battery, a native [Battery Hold](#hold-battery) keeps it at 0 W;
otherwise it drifts a few hundred watts as clouds pass. See
[Battery power switch](ecoflow-modbus-protocol-implementation.md#battery-power-switch).

A guard stays on across a restart until it releases. Until then, the battery can
still use the 5 % band: charge it took above the reserve can be discharged again down to
the reserve, and a battery a little below the Battery Charge Limit can refill up to it.
Once stopped at a limit, it has to move 2 % away first, so a state of charge flickering by
a percent does not charge and discharge it in turn.

</details>

### Native and emulated Battery Reserve

The Battery Reserve is **native** or **emulated**, shown in its `implementation`
attribute:

|                                       | Native                                                              | Emulated                                              |
| ------------------------------------- | ------------------------------------------------------------------- | ----------------------------------------------------- |
| The backup reserve in the EcoFlow app | The same setting: change one, both change                           | A separate setting, shown as _App Backup Reserve_     |
| Kept by                               | The inverter, also with Home Assistant down                         | The integration, while Modbus Control is on           |
| Battery below the reserve             | Charges from the grid up to it                                      | Only stops discharging, unless told to charge (below) |
| Used on                               | PowerOcean Three Phase, and PowerOcean Plus from firmware 3.0.22.23 | Every other model and older Plus firmware             |

**Charge to Battery Reserve** makes an emulated reserve also charge the battery from the
grid up to it, as the app's backup reserve does. It charges at the Battery Charge Power,
whatever mode is selected. With a native reserve, the inverter does this by itself, so
there is no such switch.

#### When a firmware update brings native support

A new installation uses the native reserve from the start. An existing one stays emulated
and asks in Settings → Repairs:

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

<details>
<summary>How the two reserves work together</summary>

**Native**

- It can be set with Modbus Control off.
- The integration still holds the battery at it under a manual command, which outranks the
  inverter's own reserve.

**Emulated**

- The app's own reserve still applies whenever the integration is not in control.
- Once the battery is at the app's reserve, the inverter stops discharging there by itself.
  In Automatic, the integration therefore leaves it to the inverter, as with a native
  reserve, whenever the Battery Reserve is at or below the app's.
- Older PowerOcean Plus firmware takes a write to the reserve register but keeps acting on
  the app's value, and the other models are unproven. To test a model or firmware that is
  not listed as native, `scripts/control_feature_scan.py --reserve-probe` shows whether it
  acts on a written reserve.

**Which reserve holds now**

_Effective Battery Reserve_ shows it. Its `source` is `app` while the inverter keeps its own
reserve, and `battery_reserve` while the integration keeps the Battery Reserve, which under
a manual command can be below the app's.

**Charge to Battery Reserve**

- The reserve holds the battery once it is charged up to it. The Battery Charge Limit still
  applies, and a Battery Charge Power of 0 W leaves the reserve a floor only.
- While the battery is below the backup reserve set in the EcoFlow app, the inverter
  charges up to that reserve by itself. The switch then shows on and cannot be turned off
  until the battery gets there; its `set_by_app_backup_reserve` attribute says so.
- In Automatic, an app reserve at or above the Battery Reserve is left to the inverter to
  charge to.

</details>

## Grid Feed-in

Turn off **Grid Feed-in** to stop all export to the grid, for example when the grid
price is below zero. Turn it on again to restore the export settings that the inverter
had before. The switch operates only when Modbus Control is on.

When Grid Feed-in is off:

- Hold battery cannot export the surplus solar power. The inverter then limits the solar
  power.
- Export solar first operates the same as Automatic.

## Control Status

| Control Status                           | Raw value                   | Meaning                                                                                       |
| ---------------------------------------- | --------------------------- | --------------------------------------------------------------------------------------------- |
| Modbus Control off                       | `no_modbus_control`         | Modbus Control is off, or control was lost                                                    |
| Handing back to the app                  | `handing_back`              | Modbus Control was turned off; the app takes over                                             |
| Automatic                                | `automatic`                 | The inverter runs normal self-consumption                                                     |
| Active                                   | `active`                    | The selected mode is working                                                                  |
| Ramping                                  | `ramping`                   | The inverter hasn't reached the target yet                                                    |
| Limited by inverter                      | `limited_by_inverter`       | The inverter goes the other way or past the target                                            |
| Charge limit reached                     | `charge_limit_reached`      | The Battery Charge Limit is stopping the battery                                              |
| Battery reserve reached                  | `reserve_reached`           | The Battery Reserve is stopping the battery                                                   |
| Charging to battery reserve              | `charging_to_reserve`       | Charge to Battery Reserve is charging up to it                                                |
| Below solar export limit                 | `below_solar_export_limit`  | Export solar first is exporting the whole surplus                                             |
| Battery full, hold not needed            | `hold_not_needed`           | Hold battery leaves the inverter in Automatic, so that the surplus solar power is not limited |
| Battery full, target unreachable         | `unreachable_battery_full`  | The target needs the battery to charge, but it's full                                         |
| Battery empty, target unreachable        | `unreachable_battery_empty` | The target needs the battery to discharge, but it's empty                                     |
| Export limit reached, target unreachable | `unreachable_export_limit`  | The target needs more export than the export limit lets out                                   |
| Not accepted by inverter                 | `not_accepted`              | The inverter doesn't report the command, even after resending it                              |
| Control paused, off-grid                 | `off_grid`                  | Grid outage; control steps aside until the grid is back                                       |
| Control paused, battery disconnected     | `battery_disconnected`      | The battery dropped off; control steps aside until it's back                                  |
| Control paused, readings inconsistent    | `inconsistent_readings`     | The readings contradict each other; control steps aside                                       |
| Inverter fault                           | `inverter_fault`            | The inverter reports a fault or a stop                                                        |
| Control test                             | `control_test`              | The control test has the inverter; the mode resumes after it                                  |

In automations, use the raw value.

If the inverter misses a guard's target, the status shows Ramping or one that ends in
"target unreachable"; the guard is still in the `guard` attribute.

**Limited by inverter** means something in the inverter outranks the command, such as a
firmware limit or its own protection: asked to charge, the battery discharges, or it
discharges more than asked. A command is given 30 seconds to turn the battery around
before it counts.

**Not accepted by inverter** means the command was sent again twice without effect. Run
the [control test](control-test.md) to see which controls the inverter still follows.

<details>
<summary>How close is close enough</summary>

The status stays **Active** while the power is within 500 W or 15 % of the target,
whichever is larger, and a change takes three polls to show. To check a small
charge or discharge, compare Battery Power with the status's `commanded_power`
attribute, which has no sign.

</details>

<details>
<summary>When a command is sent again</summary>

The inverter reports which control method it follows. Once it has shown that it does,
a mismatch for three polls sends the command again, which recovers from an inverter
restart or Modbus mode being toggled in the installer app. After two resends the status
shows **Not accepted by inverter**. A model that doesn't report these is controlled as
before.

</details>

**Control paused** means the integration leaves the inverter to its own
self-consumption, because of an outage, a disconnected battery or readings that cannot be
right. The selected mode resumes by itself. See
[Reading checks](reading-checks.md) for what is checked, and for the
events you can use in automations.

## Commanding the battery from automations

The [Set battery command](https://my.home-assistant.io/redirect/tools_perform_action/?service=ef_powerocean_tcpmodbus.set_battery_command)
action sets the Battery Mode, its power and the Battery Charge Limit in one step. In the
automation editor, add it as an action and fill in the same form:

<img width="520" alt="The Set battery command action, set to charge at 3000 W up to 80 % for 900 seconds" src="images/set-battery-command.jpg" />

<details>
<summary>The same action in YAML</summary>

```yaml
action: ef_powerocean_tcpmodbus.set_battery_command
data:
  mode: charge_battery
  power: 3000
  charge_limit_soc: 80
  expire_in: 900
```

</details>

- **Power** is required for Charge, Discharge, Export and Import, and optional for Export
  solar first, where it sets the Solar Export Limit. It must be above 0 W and is capped
  at the inverter's maximum.
- **Charge limit** is optional and applied together with the mode. It stays set after the
  mode ends, until you change it.
- With **Expire in** (60 to 86400 s), the mode returns to Automatic unless the command is
  sent again in time. Control Status shows the deadline as `expires_at`, and the
  `ef_powerocean_tcpmodbus_command_expired` event fires when it passes. Choosing a mode
  by hand cancels it.
- Only the mode **Automatic** works while Modbus Control is off.
- With one inverter set up, the action needs no name for it. With several, select the
  **Inverter** (`device_id`), or any of its entities under **Inverter entity**
  (`entity_id`), such as `select.ecoflow_powerocean_battery_mode`.

Run one controller at a time; the action doesn't arbitrate between them.

## Other controls

These also work while Modbus Control is off.

- **Battery Saver Mode** turns on the inverter's own power-saving mode. The inverter may
  then turn the battery off while it is not needed. The switch shows what you set. Its
  `device_reports_battery_saver` attribute shows what the inverter reports, which only
  changes once the inverter has gone idle.
- **LED Brightness** sets the brightness of the inverter's indicator light, from 0 to 100 %.

The **Circuit Breaker Capacity Setting** is described under
[Inverter Limits](sensors.md#inverter-limits-diagnostic).

## Poll interval

A **Poll Interval** below 10 s, such as the default, is best for Modbus Control.

- With an emulated Battery Reserve, or while the Battery Charge Limit stops the battery,
  the integration balances the battery power itself. It corrects the setpoint only at a
  poll, so with a longer interval the battery follows the house and the sun later.
- The inverter closes a connection that is idle for about 10 s. The integration opens it
  again for the next poll, heartbeat or command, so control keeps working.

## Testing the controls after a firmware update

<a id="checking-each-firmware-automatically"></a>

A firmware update can change how the inverter follows Modbus control. The
**Run control test** action checks this, and the integration can offer the test after
each update. See [Control Test](control-test.md).
