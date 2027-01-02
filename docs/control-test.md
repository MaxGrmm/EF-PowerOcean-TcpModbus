[Documentation](README.md) / Control Test

# Control Test

EcoFlow firmware updates can change how the inverter follows Modbus control. The
**Run control test** action checks this and writes a report that you can attach to an
issue. Then a change in behaviour shows before it surprises an automation.

To be offered the test for each new firmware, see
[Checking each firmware automatically](#checking-each-firmware-automatically). For the
battery modes and guards, see [Battery Control](battery-control.md).

<!-- toc -->

## Contents

- [Run the test](#run-the-test)
- [Checking each firmware automatically](#checking-each-firmware-automatically)
- [When a beta asks for a test](#when-a-beta-asks-for-a-test)
- [Modes](#modes)

<!-- tocstop -->

## Run the test

1. Open the [Run control test](https://my.home-assistant.io/redirect/tools_perform_action/?service=ef_powerocean_tcpmodbus.run_control_test)
   action in Home Assistant.
2. To test more than the control methods, turn on **Mode** and select the
   [modes](#modes). Leave the other fields off, unless you have more than one inverter or
   want another test power.
3. Turn on **Confirm** and select **Perform action**.

   <img width="520" alt="The Run control test action with two modes selected and Confirm turned on" src="images/run-control-test.jpg" />

   <details>
   <summary>The same action in YAML</summary>

   ```yaml
   action: ef_powerocean_tcpmodbus.run_control_test
   data:
     confirm: true
     mode:
       - methods
       - battery_reserve
   ```

   </details>

4. Follow the **Control Test** sensor (diagnostic), or wait for the notification. It
   shows the mode being tested, and its attributes the current `step`, the `progress`
   in steps and about when the run ends (`expected_end`). The
   sensor's `checklist` attribute shows each check of the modes and its result when
   it is done.
5. When it shows **Done**, open a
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
before and the EcoFlow app in control, also when cancelled. If Home Assistant stops
during the battery power switch test, the next start finishes its clean-up. Battery modes
may be refused for about a minute then. A check shows as
**refused** when the inverter does not accept the write,
**skipped** when the battery has no room, and as **inconclusive** when the house and
the sun gave nothing to see. These are not failures.

## Checking each firmware automatically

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

## When a beta asks for a test

Some changes can only be confirmed on a model that the developers do not have. A beta
can then ask you for a control test under Settings → Repairs. Releases never ask.

1. Open the repair. It says what the test does, how long it takes and roughly how much it
   takes from the grid.
2. Select **Yes, start it by itself**. You don't have to be there.
3. When a notification says that the test is done, attach the diagnostics download where
   it says.

The test starts once all of this is true for 5 minutes:

- The battery is between 15 and 85 %, and at least 5 points above the backup reserve.
- The house uses at least 300 W more than the solar makes.
- Modbus Control is off, or **Battery Mode** is Automatic.

It waits for up to 7 days, also across restarts, and runs once. **Cancel control test**
calls it off. Select **No thanks** to skip it for this firmware. If the result leaves the
question open, or after a firmware update, the repair asks again.

A battery mode that you or an automation select during the test ends it and goes first.
If Home Assistant crashes during the test, its next start puts the backup reserve back.

## Modes

Each mode checks a behaviour that the integration cannot yet confirm on every model.
Several modes in one run go in the order of this table, whatever order you select them
in, and each makes its own report. If one is cancelled or stops early, the rest do not
run. **Test power** applies to every mode that takes one; leave it out for the defaults.
Except for **Control methods**, use them only if you can watch the inverter for the full
run. The second name of each mode is the one for YAML.

| Mode                                           | Time    | Power                         | Checks                                                                                                                                                                                                                                                                                                                                                                                 |
| ---------------------------------------------- | ------- | ----------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Control methods (default)<br/>`methods`        | ~10 min | 600-3000 W, default 1500 W    | Each control method in each direction, the heartbeat and the hand back.                                                                                                                                                                                                                                                                                                                |
| Battery reserve register<br/>`battery_reserve` | ~5 min  | -                             | A reserve above the SOC charges the battery; a reserve at the SOC stops the discharge.                                                                                                                                                                                                                                                                                                 |
| Import limit<br/>`import_limit`                | ~7 min  | up to 10000 W, default 5000 W | Grid draw in steps of 1500 W, and the highest grid import reached.                                                                                                                                                                                                                                                                                                                     |
| Battery power switch<br/>`battery_switch`      | ~20 min | 600-3000 W, default 1500 W    | Switches 1, 2 and 3 in Automatic, against a charge command and against a discharge command. Switch 3 right after leaving a charge command, as on a change from Charge battery to Hold battery. Then whether switch 3 stays after the heartbeat stops, and lifts without one. Ends with switch 3 set and lifted under a heartbeat, and a check that the battery covers the house again. |
| New control registers<br/>`new_control`        | ~30 min | 600-3000 W, default 1500 W    | Each control point (battery, meter, inverter, grid port) with a positive and a negative target. A battery target of 0 W. The battery charge and discharge limits at half the power and at 0 W. Whether a target and a limit stay active after the heartbeat stops.                                                                                                                     |

Before you run one of these:

- **Import limit:** make sure that your main fuse is good for the power you set.
- **Battery power switch:** the house has to use more than the solar makes.
- **New control registers:** the battery must be between 10 % and 90 %. If Home Assistant
  stops during the run, run the mode again, because the registers may keep their values.
  Then check `registers_before` in the report for a limit you did not set.

<details>
<summary>More about each mode</summary>

**Battery reserve register** writes 40536 under Modbus and sets it back after each check.

**Import limit**

- It never goes above the **Maximum grid power** setting, or above what the battery can
  charge.
- Two steps that stop at the same value show a cap. On an Ocean 2 Plus that was a 16 A
  Circuit Breaker Capacity kept for Modbus mode, fixed with the Circuit Breaker Capacity
  Setting (#144).

**Battery power switch**

- It expects what EcoFlow describes: 1 stops charging, 2 stops discharging, 3 stops both.
- Each switch goes out once the method has settled, because the inverter can ignore a
  switch that comes right after a method change.
- A switch with nothing to stop, such as switch 2 while the battery charges, shows as
  **inconclusive**.

**New control registers**

- It tests the newer control registers (45633-45655) that EcoFlow lists for the Ocean 2 and
  the single phase PowerOcean. It runs on every model: an inverter without them shows
  **refused** and nothing changes.
- EcoFlow does not say which sign charges, so a target followed with the sign reversed
  passes, and the report says so.
- A battery limit of 0 W blocks the battery, so the test sets a limit only after the
  inverter accepted the value that lifts it.
- The run ends with control point 0 and the battery limits as before, or lifted where they
  read 0 or could not be read.

</details>

The checks that need the EcoFlow app open, or that change the export settings, are
left to [scripts/control_feature_scan.py](../CONTRIBUTING.md#control-test).
