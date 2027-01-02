# Changelog

## Unreleased

### Added

- Releases are signed with a build attestation, so you can [check a downloaded zip](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus#manual).
- The **Help test features** setting asks in Repairs for the control tests that are missing for your model. Most start by themselves at the right moment once you agree.
- The README shows which special features have been tested on each model.

### Changed

- **Help test features** replaces **Check after firmware updates** and keeps what you chose. Off by default.
- A command sent with **Expire in** now continues after a restart of Home Assistant until its time is over. A mode selected without it still returns to Automatic.

### Fixed

- Settings changed since the last restart, such as the Battery Charge Limit, are no longer lost after a power cut or crash.
- Two commands sent at the same moment no longer mix, which could leave the battery running without its power limit.
- Stopping or restarting Home Assistant during a native Battery Hold releases the battery.
- Stopping Home Assistant during the **Battery power switch** control test no longer leaves the battery blocked. If the test could not finish its clean-up, the next start does, which takes about a minute.
- A crash during the **Battery reserve register** control test no longer leaves the backup reserve changed.
- Modbus control no longer pauses when the system clock is set back.
- Removing the integration also deletes the saved choices of ignored alerts.
- Repairs no longer offers the control test again when a restart cut off a later mode of the same run.

## [2.15.0] - 2026-12-29

### Help wanted

- **Do you have an Ocean 2 or PowerOcean Single Phase?** Help bring the native Battery Reserve to your model. Wait for the firmware update that mentions "AI mode supports dynamic electricity prices" in the EcoFlow app. Then [run the control test](https://my.home-assistant.io/redirect/tools_perform_action/?service=ef_powerocean_tcpmodbus.run_control_test) with the mode **Battery reserve register**, after sunset and with the battery between 15 and 85%, and [share the report](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/new?template=control_test_report.yml).

### Added

- Native **Battery Reserve** on the PowerOcean Plus from firmware 3.0.22.23, mirrored with the EcoFlow app. Existing installations are asked in Repairs first.
- **Run control test** can run several modes in one go, in a fixed order.
- The diagnostics download has the last finished control test of each mode, kept across restarts.
- The control test has a **New control registers** mode for the newer power targets and battery limits (#251).

### Changed

- **Breaking change:** The Control Test sensor shows what it is testing, such as **Testing import limit**, instead of **Running**, and has an `expected_end` attribute. Automations that wait for `running` need the new states, such as `testing_import_limit`.

### Fixed

- The modes of **Run control test** show their names at once, not first as `battery_switch`.
- The modes of **Set battery command** show their names, not raw values such as `hold_battery`.

## [2.14.4] - 2026-12-27

### Added

- Home Assistant lists the integration under its solar and battery category.
- The **Export history** action adds the power, state of charge and control history of a chosen period to the diagnostics download.
- The **Check after firmware updates** option scans the registers of each new firmware, shows what changed and offers the control test in Repairs. Off by default.
- The register scan also reads the newer registers EcoFlow lists for the Ocean 2 and single phase models (#251).

### Changed

- New icon with a larger sun and battery, so it is easier to distinguish at small sizes.

### Fixed

- Reloading or disabling the integration during a Battery Hold releases the battery again.
- Modbus control pauses, and the inverter returns to its app settings, if the integration keeps failing to process its readings.

## [2.14.3] - 2026-12-24

### Removed

- **Breaking change:** The Battery Heating sensor and Operating Mode state, as they were based on a misunderstood status value (#301).

### Added

- Names for fault codes 75 (PV1 bus slow undervoltage), 145 (Grid relay overcurrent alarm) and 149 (BACKUP port overload warning, grid-connected operation), as the EcoFlow portal names them. They were collected by the cloud-based [niltrip/powerocean](https://github.com/niltrip/powerocean) integration, which reads the same codes.
- Operating Mode shows **Following setpoint** while the battery follows a power setpoint (#301).

### Changed

- Control Status labels explicitly say that control is paused for off-grid, battery disconnected and readings inconsistent.
- The Repairs issue for an ignored battery power switch mentions AI mode (#301).
- **Battery Hold** is Emulated by default again, as only the PowerOcean Plus is shown to follow Native for now (#295, #301). A saved Native is reset on all other models.

### Fixed

- Active Control Method no longer shows the last method after control is handed back (#301).
- Battery control works with poll intervals above 10 s (#301).
- Steady readings no longer look as if they stopped updating (#301).
- Flag battery charge levels outside 0–100% and raise a Repairs warning after three consecutive failed polls.

## [2.14.2] - 2026-12-17

### Changed

- The errors logged for a failed poll are translated, like the other errors of the integration.

### Fixed

- A grid energy total that catches up after the inverter kept it flat for a long time is no longer held. The PowerOcean can keep a total at the same value for hours and then add several kWh at once. Such a rise is now accepted up to what Grid Power measured since the total last rose, so it shows at once and not up to 20 minutes later. A rise that Grid Power did not measure is held as before.
- The "Entities unavailable after a good poll" alert no longer counts entities that the integration no longer creates for the model, such as Feed-in Power Max Effective and Feed-in Power Max Percent on the PowerOcean Plus. They stay in the entity registry as unavailable and can be removed there.

## [2.14.1] - 2026-12-13

### Added

- A **Circuit Breaker Capacity Setting** number (40540), disabled by default. It can be used to fix an invalid capacity set by the installer.
- A **Battery Power Switch** diagnostic sensor, with native Battery Hold: the switch the integration last sent, as Both ways, No charging, No discharging or Held. The inverter reports no switch, so it shows what was sent. Its `release_pending` attribute is true while a switch may still be set.

### Fixed

- With native Battery Hold, Hold battery after Charge battery, Discharge battery or another mode with a setpoint now holds. The inverter ignored a battery power switch sent right after a method change, so the battery kept running self-consumption and, after 5 minutes, Repairs offered the emulated hold. The switch now goes out at a poll 15 s after the method change, and the hold is judged only from then.
- With native Battery Hold and Modbus Control on, the battery power switch is now released under a heartbeat. A release without one let the PowerOcean Plus charge again but not discharge. A restart no longer writes a release when Modbus Control was off, as no switch can be set then, and the integration never takes control only to release.
- The control test's `battery_switch` mode waits for the method to settle before each switch. A switch sent right after a method change was ignored on the PowerOcean Plus, so some checks failed for the wrong reason. A new check sends switch 3 after a charge command, as the integration does on a change to Hold battery. A switch with nothing to stop now shows as inconclusive, and the lift without a heartbeat is watched for 90 s and judged on a discharging battery. Each run, also a cancelled one, ends by setting switch 3 and lifting it under a heartbeat, then checks that the battery covers the house again.

## [2.14.0] - 2026-12-12

### Added

- A **Solar Surplus** sensor: Solar Power minus House Power, whether the battery stores the surplus or it is exported. Automations that switch a device on spare solar can trigger on it directly, since Grid Power stays near 0 W while the battery takes the surplus.
- The actions accept the inverter by any of its entities, such as `entity_id: select.ecoflow_powerocean_battery_mode`, as well as by its device. With only one inverter set up, they need neither.
- The integration's events are offered as device triggers, so the automation editor lists them under the inverter. [docs/automations.md](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/automations.md#events) lists every event and its data.
- A blueprint that runs one or more devices on surplus solar, importable with one click from [docs/automations.md](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/automations.md#run-a-device-on-surplus-solar).

- The **Run control test** action has a **Mode**. Next to the control methods (`methods`, the default), it can check the battery power switch (`battery_switch`), how far grid import goes under Modbus (`import_limit`) and whether the inverter acts on a written reserve (`battery_reserve`). The Control Test sensor's `checklist` attribute shows each check of the mode. See [docs/battery-control.md](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/battery-control.md#modes).

### Fixed

- On the Ocean 2 Plus, the export cap now comes from the configured setting (40538). Register 40609 holds a voltage on this model, so a cap of 0 W was read as about 82800 W (#144). The Maximum feed-in Power (Effective) sensor is no longer created for this model.
- The power setpoint sensors no longer show a value 65536 times too large, such as 655360000 W for 10000 W, for a poll right after the integration writes a setpoint (#275). The inverter echoes a new setpoint in the order it was written before swapping it into read order, and such a reading is now decoded the other way round.
- Repairs offers the emulated Battery Hold only when the battery supplies most of the house demand during a hold (#275, #276). A short battery movement at a load step or at the start of a hold no longer causes the repair.

## [2.13.0] - 2026-12-07

### Added

- A **Battery Hold** option. Native holds the battery with the inverter's battery power switch (bits 8-9 of 40534), so Hold battery, and a guard that holds the battery, stay at 0 W instead of swinging with each load step (#264). Native is the default, and confirmed on the PowerOcean Plus only: where the inverter ignores the switch, Repairs offers the emulated hold, which keeps the +1 W setpoint, with one click.
- `scripts/control_feature_scan.py --switch-probe` measures the battery power switch on a live inverter, each value against commands and the inverter's own self-consumption.

### Changed

- The register scan no longer reads 44609 and 44611, which EcoFlow's Local API page dropped, and the candidate registers carry the page's descriptions.

## [2.12.0] - 2026-12-02

### Added

- A **Battery Heating** binary sensor, and Battery heating as an Operating Mode, for the operating state 7 that a PowerOcean Three Phase reports while it heats its batteries. It is not in EcoFlow's protocol, so the Operating Mode showed Unknown meanwhile.
- Fault codes 80 (PV3 hardware overcurrent) and 583 (Energy storage module knob OFF) are named, from the EcoFlow portal.
- Fault code 256 is named Battery temperature too low, after what the EcoFlow portal calls it (Batterie-Untertemperatur). A PowerOcean Three Phase reports it once per battery pack while it heats the batteries.

### Changed

- The README marks the Ocean 2 models as partially supported, with the known gaps and their issues, as EcoFlow's Modbus support for this series looks incomplete.
- Tests run on Home Assistant's own [pytest-homeassistant](https://pypi.org/project/pytest-homeassistant/) from 2026.11 on, as pytest-homeassistant-custom-component stopped at 2026.10. Home Assistant 2025.12.0 is still tested with the latter.

### Fixed

- Home Assistant no longer warns that the integration sets `sw_version` on the device info as a key, which stops working in Home Assistant 2027.12. The firmware version is passed in when the device info is made.

## [2.11.0] - 2026-11-26

### Added

- An **Inverter Reactive Power** sensor (diagnostic), from register 40024 in [EcoFlow's register schema](https://github.com/ecoflow-oasis-official/ha-ecoflow-official/blob/main/custom_components/ha_ecoflow_official/registers_schema.py). Confirmed on a PowerOcean Plus, where it follows the built-in meter like Inverter AC Power. On a model that refuses the register, the read is dropped and the sensor stays unknown.
- The register scan reads the registers EcoFlow's register schema lists for the PowerOcean that the integration does not poll yet, such as the battery control mode, the reactive power limits and the house consumption counters, so they can be confirmed on a live inverter first.
- A **Run register scan** action that reads, without writing anything, the register map, those candidate registers and the address ranges around them from Home Assistant, and puts the report in the diagnostics download, so an untested model can be reported without running the script.

### Changed

- At Debug alert verbosity, a failed poll is raised only once polls have kept failing for 3 minutes, as an inverter misses a poll now and then, such as early in the morning. It is still logged at once, and an alert you ignored for it stays ignored.
- The Grid-side Voltage and Current sensors are disabled by the integration while no external EcoFlow Smart Meter has reported, since all six read 0 without one, as on a PowerOcean Plus that uses its built-in meter (#240). They are enabled again once a meter reports, and one you disabled yourself stays disabled. The log says why at each start, and the diagnostics download shows `has_external_meter`.
- The README has a contents list and is ordered by setup. The sensor tables moved to [docs/sensors.md](docs/sensors.md) and the battery control details to [docs/battery-control.md](docs/battery-control.md) and the protocol notes to [docs/ecoflow-modbus-protocol-implementation.md](docs/ecoflow-modbus-protocol-implementation.md), and the README links to both from absolute URLs, so they also work where HACS or the Marketplace shows it, and the contents list is left out of the Marketplace.
- The sensor documentation explains which AC readings the inverter measures itself and which come from an external EcoFlow Smart Meter, and that on a PowerOcean Plus the Inverter sensors show its built-in meter at the grid connection.

## [2.10.1] - 2026-11-21

### Fixed

- A request the connection loses, as when the inverter closes an idle connection just as a poll starts, is sent once more on a new connection instead of failing the poll (#237). A refusal from the inverter is not sent again.
- A restart no longer counts as readings standing still, which could fail the `frozen`, `counter_stalled` or `telemetry_stalled` check right after Home Assistant was down.

### Changed

- Requests time out after 10 seconds instead of 3, on both connections, as inverters on Wi-Fi can answer slowly (#42). A poll gets 25 seconds, so a request that times out still leaves time to send it again.

## [2.10.0] - 2026-11-20

### Added

- An Alert verbosity setting: Essential (the default, as before), Readings, Detailed or Debug. Each level raises more in repairs, from readings that can't be trusted, to the connection's health, to every warning and error the integration logs. Each alert can be ignored this time, for 24 hours, until the next release, or permanently.
- A `telemetry_stalled` check for an inverter that keeps answering but stopped updating most of its readings (#227). It fails once the voltages and frequency stand still and either none of the solar, grid import and battery discharge counters, which supply the house, has moved for 20 minutes, day or night. A model that reports none of those counters is judged by most readings standing still for 30 minutes instead. Control steps aside, and every measured reading that stopped changing shows unavailable, including one that stands at 0, while those that still move, such as grid and solar power, stay shown. How long each reading has stood still survives a restart.
- A repairs issue once `telemetry_stalled` has lasted 30 minutes, asking to restart the inverter. It goes as soon as the readings move again.
- A Reading Check diagnostic sensor, on while a check shows readings to be wrong, with the check, since when and the distrusted readings as attributes. Unlike Control Status, it shows them while Modbus Control is off too.
- Coordinator Status shows Readings stalled instead of Success while `telemetry_stalled` holds, since a poll that runs fine can still bring readings the inverter no longer updates.
- A repairs issue when the inverter has not answered for 5 minutes or more, as after a firmware update that switched Modbus TCP off (#222). The inverter then stays silent instead of reading 0, which the Modbus disabled issue does not catch. The issue says whether the port still takes connections or nothing answers at all, and that in a few cases a firmware update has switched Modbus TCP off. It stays across a reload and clears with the next good read.
- Setup and Reconfigure say when the inverter takes connections but sends no replies, instead of asking to check the address, and that a firmware update has in a few cases switched Modbus TCP off.
- Firmware changes appear in the logbook, from an `ef_powerocean_tcpmodbus_firmware_changed` event.
- A **Calculation of grid energy** option, for inverters whose grid import and export registers stay at 0 while Grid Power reads right (#218). Grid Import and Grid Export are then integrated from Grid Power, continuing from the totals shown, and House Consumption follows. A repairs issue offers to turn it on once the registers have read 0 for a day while at least 1 kWh went through the grid; it is never turned on by itself.

### Changed

- The `frozen` check judges each voltage and the frequency on its own, and fails once most of them, an AC voltage among them, haven't changed for five minutes instead of all of them for two (#227). One reading that still moved hid the others before. Each one that stopped shows unavailable while the check fails, and so does anything calculated from a distrusted reading, such as Battery Remaining Energy from the Battery SOC.
- A lost connection is retried after 0, 5, 10 and 20 seconds, then every 30 seconds instead of every 2 minutes, so the inverter is read again soon after it is back. On the connection Home Assistant shares, requests time out after 3 seconds, as on an own connection, instead of 10.
- Entities now show unavailable while a poll fails, and available again with the next good one, as the README describes. Before, they kept showing their last value, because a value that had not changed wrote no state (#219).

### Fixed

- With Modbus Control off, a reconnect no longer makes every poll write the default control method to the inverter (#227). An inverter that left the write unanswered dropped the connection each time, so polls ran every 25 seconds instead of every 5 and never stopped writing.
- On the connection Home Assistant shares, a request that times out now drops the connection, and the next poll opens a new one. A connection whose packets a firewall dropped stayed open without answers, and kept the inverter unreadable for minutes after it was reachable again.
- Entities whose value had not changed could stay unavailable after a start whose first read failed, until their value next changed (#219).

## [2.9.5] - 2026-11-04

### Added

- Every poll is checked for conditions in which the inverter is best left to itself: off-grid and a disconnected battery, as the inverter reports them; a grid-side voltage gone while it still reports on-grid; a system Battery SOC that drops to 0 % from above 10 %, or reads 0 % while a battery reports more (#32, #200); and voltages and frequency that stop changing for two minutes. Control steps aside while one fails, and Control Status shows Off-grid, Battery disconnected or the new Readings inconsistent.
- `ef_powerocean_tcpmodbus_reading_check_failed` and `ef_powerocean_tcpmodbus_reading_check_cleared` events, also in the logbook. The checks run, and the events fire, whether or not Modbus Control is on.
- Icons for the Battery Mode options and for the actions.
- README sections on use cases, troubleshooting, removal, how data is updated and known limitations.
- `quality_scale.yaml`, recording how the integration meets each rule of Home Assistant's integration quality scale.
- The diagnostics now include the readings from each time a check started failing, kept across restarts, so a report can be downloaded after the fact.

### Changed

- Frequency, the voltages and every battery's SOC are now read on each poll for the reading checks, even when their sensors are disabled.
- Entity icons come from `icons.json` rather than the entities' state, as Home Assistant recommends. They look the same.
- Error messages from the controls and settings are translated, so they appear in German in a German Home Assistant.
- Writes to the inverter from the controls are sent one at a time.
- A connection that stays down is logged once, and its recovery once, instead of an error on every poll.
- The Battery SOC sensor shows unavailable instead of 0 % while the `battery_soc` check fails (#200).

### Fixed

- A Battery SOC reading 0 % for one poll, or for half an hour, no longer sets off the Battery Reserve and has the house draw from the grid while the batteries are nearly full (#200). A frame whose readings contradict each other never moves the Charge Limit or Battery Reserve.
- Effective Battery Reserve sensor: the reserve the battery is held at right now, as the control loop keeps it. Without Modbus control or in Automatic that is the app's backup reserve, or a higher emulated Battery Reserve; under a manual command only the Battery Reserve, since the command outranks the app's. A `source` attribute says which
- Battery Nominal Capacity and Battery Remaining Energy no longer drop to 0 while the battery sleeps at its reserve; the last plausible capacity is kept, also across restarts.
- Deleting the integration now also deletes the energy counters and control state it saved.
- A setup that fails, such as when the inverter is unreachable at startup, no longer leaves the Modbus connection open and, with Modbus Control on, the heartbeat running; every retry used to add another heartbeat writing to the inverter. Setup also gives up after one connection attempt instead of blocking Home Assistant's startup for over two minutes, and Home Assistant retries it with its own backoff.

## [2.9.4] - 2026-10-28

### Added

- **Reconfigure** in the entry's menu changes the IP address or port. It tests the new address and refuses it if a different inverter answers there, or if another entry already uses it.
- Lifetime energy totals can be corrected for a counter the inverter reset. The held-totals repairs issue offers to keep Home Assistant's totals and count on from them, and a collapsed **Correct energy totals** section in **Configure** sets a total to the value in EcoFlow's portal. The correction is added to what the inverter reports from then on, without changing today's values.

### Changed

- **Configure** opens on the settings; the IP address and port moved to **Reconfigure**.
- The settings are read from the entry's options instead of its data. Existing entries are migrated on first start. An earlier release still loads after a downgrade, with the settings as they were at the migration.

## [2.9.3] - 2026-10-23

### Added

- Active Fault Codes names each code it knows in a `faults` attribute, in English or German. The names come from the EcoFlow portal; a code without one is listed with `null`.
- Grid Connection Code diagnostic sensor: the grid standard the inverter was commissioned with, as EcoFlow numbers it.
- The diagnostics download has a `raw_registers` section: every word the last poll read, undecoded and without the serial number, which the test suite's fake inverter can serve again.

### Changed

- Active Fault Codes shows the codes in decimal, as the EcoFlow app and portal do, instead of hexadecimal. Automations matching a code such as `0x0209` need `521` instead.
- An optional register is only read together with required ones when that read already covers it, and one that makes polls fail three times in a row is no longer read, so an unconfirmed register cannot take the poll down.

### Fixed

- Support for the new 8 kWh battery modules, alone or mixed with the original ones.

## [2.9.2] - 2026-10-21

### Fixed

- An emulated Battery Reserve no longer takes control once the battery is at the backup reserve set in the EcoFlow app, which the inverter keeps by itself. On the PowerOcean Plus holding it there made the battery charge a little and discharge again in a loop. Automatic and Export solar first now leave it to the inverter, as with a native reserve; a manual command is still held at the reserve, and an app reserve below the Battery Reserve is still guarded.
- Below the backup reserve set in the EcoFlow app, the battery now charges up to it, as the inverter does by itself. An emulated Battery Reserve above the app's used to hold the battery below both all night. Charge to Battery Reserve shows on meanwhile and cannot be turned off, and in Automatic an app reserve at or above the Battery Reserve is left to the inverter to charge to.
- A Charge Limit below the Battery Reserve keeps the battery frozen again when the app's backup reserve is at or above the Battery Reserve.
- The Discharge Battery, Export to Grid and Solar Export Limit numbers no longer change their maximum with the inverter's capacity reading, which moves from poll to poll. Home Assistant warned that they updated their capabilities too often, and a value set while the reading was low was cut to it for good. They now go up to the inverter's rating, and the capacity only caps the power sent.
- A battery a few percent from a guard's limit can use those percent again. Charge taken just above the Battery Reserve was held until the battery reached 5 % above it, and a battery just below the Charge Limit was not refilled. It now moves back to the limit once it has moved 2 % away from it.
- A Charge Limit or Battery Reserve that is on stays on across a restart. Restarting while the battery was within 5% of the limit used to turn the guard off, so the battery charged or discharged where it would otherwise have been held.
- Control Status shows Export limit reached, target unreachable when a command such as Discharge battery would export more than the export limit lets out, instead of Ramping for as long as it runs.
- Switching the Battery Reserve from emulated to native removes the Charge to Battery Reserve switch instead of leaving it unavailable.

## [2.9.1] - 2026-10-17

### Added

- System Alerts sensor naming the active System State 2 bits as documented in EcoFlow's Open Modbus Protocol, or `none`.
- Nothing is read from or written to the inverter, the heartbeat included, until it shows the entry's serial number. A different serial raises a repairs issue.
- Diagnostic sensors with the device's own lifetime energy totals, such as Solar Yield Total (Device), next to the checked totals. They have no state class, so they never feed the Energy dashboard.
- A repairs issue when an energy total has been held for more than 24 hours while the inverter reports another value, offering to take the inverter's value, or to report it with a filled-in bug report and the diagnostics.
- The diagnostics download has an `energy` section: every counter as published and as the device reports it, when each total was last accepted, which totals are held, the daily snapshots and the maximum powers the totals are checked against.

### Changed

- Modbus requests time out after 3 s instead of 20 s, and a whole poll after 12 s.
- Processing errors make the entities unavailable instead of publishing an empty update.
- CI type-checks the integration with mypy in strict mode, lints with a wider set of ruff rules, and pins every GitHub Action to a commit.

### Fixed

- A reconnect no longer holds the Modbus connection during its backoff, which stalled writes and unloading for up to two minutes.
- Self-use Mode and Intelligent Mode no longer both turn on for an undocumented operating status.
- Sensors shown without decimals round their value instead of cutting it off, so 1499.7 W shows as 1500 W.
- A lifetime energy total whose first read is 0 no longer holds the real value back for days. The 0 is shown but not trusted, and the first real value is taken once the next read follows it as a counter would (#169).
- An energy total held at 0 by an earlier version while the inverter reports its real total is corrected once the inverter's total rises in step with its daily counter (#169).
- An energy total restored from a state file written by 2.4.0 is no longer frozen for good when its first poll after loading is held, for example because that poll came back without the energy registers (#169).

## [2.9.0] - 2026-10-10

### Added

- Control sends the command again when the inverter doesn't report following it, as after an inverter restart, and shows Not accepted by inverter if that doesn't help.
- Control steps aside while off-grid or with the battery disconnected, and Control Status shows Off-grid, Battery disconnected or Inverter fault.
- Control Status shows Limited by inverter when the battery goes the other way from the command, or past it, instead of Ramping indefinitely.
- Run control test action: checks which control methods the inverter's firmware follows and writes a report to attach to an issue, followed by the new Control Test sensor. The action returns as soon as the test has started, and a notification says when the report is ready. It can start with Modbus Control on: the selected battery mode pauses, Control Status shows Control test, and the mode resumes afterwards. Cancel control test stops it. The last report is included in the diagnostics.
- `scripts/compare_reports.py` lists what changed between two control test reports, such as before and after a firmware update, and `scripts/control_feature_scan.py --json` writes the same report.
- Charge to Battery Reserve: below the Battery Reserve, the battery charges from the grid up to it at the Charge Battery power, as the app's backup reserve does.
- Each poll reads only the registers an enabled entity, the battery control or the energy counters need, so a disabled sensor no longer costs a read. On the Ocean 2, which reads registers one at a time, this takes them off the poll.
- Registers the inverter refused are tried again once its firmware version changes, rather than only after a restart of Home Assistant or a reload, and the device page shows the new version straight away.
- The inverter's serial number is the config entry's unique id. An entry keyed by host and port takes the serial number the first time it reads it, and adding an inverter that has moved on the network updates its entry's address instead of making a second one.

### Changed

- "Modbus is disabled" is a repairs issue under Settings → Repairs rather than a persistent notification.
- The inverter is a device in its own right rather than a service.

- The Battery Reserve is the one reserve control: native on the PowerOcean Three Phase, where it writes the inverter's own reserve, and emulated by the integration on the other models. Its `implementation` attribute says which, and the integration options can switch it to test a model.
- The Minimum SOC Limit number is removed. The inverter's reserve shows as the App Backup Reserve sensor on models with an emulated reserve.

### Fixed

- The battery command actions no longer log a deprecation warning on Home Assistant 2026.10 for looking up the device's config entry.

## [2.8.2] - 2026-10-07

### Changed

- Import from Grid is capped by the configured maximum grid power instead of the inverter's rating, since the house counts towards it.
- Maximum grid power is no longer pre-filled from the inverter's rating during setup, as it is the grid connection's limit.

## Fixed

- integration shows up properly in the new Modbus menu introduced in home assistant 2026.10.

## [2.8.1] - 2026-10-05

### Changed

- Added the Ocean 2 Plus Single Phase
- Export solar first under the Battery Reserve can charge from a surplus while it waits to switch, as Automatic does, instead of always holding.
- Export solar first keeps its wait between switches through a full battery or a reached Charge Limit.

### Fixed

- Export solar first keeps exporting while it waits to switch back to Export to grid, instead of charging the battery under Automatic, unless the surplus is more than the grid can take.
- Export solar first no longer charges the battery past the Charge Limit when solar hovers around the house load.
- Export to grid and Import from grid respect the Charge Limit and Battery Reserve whichever way they move the battery, and are stopped from the first watt rather than after 200 W.
- Charge battery and Discharge battery at 0 W hold the battery instead of running as Automatic past the guards.
- HACS now installs from the release zip asset, so GitHub tracks download counts. The zip contains the integration files at its root, as HACS expects.

## [2.8.0] - 2026-10-04

### Added

- Import from grid Battery Mode, the counterpart of Export to grid. It holds the grid at a draw with a power of its own, so the battery charges with what the house leaves and backs off when a heavy load starts, where Charge battery keeps charging and the draw grows.
- Export solar first Battery Mode, which exports solar up to a limit before charging the battery.
- The System State 2 word (40532) as the `system_state_2_hex` attribute of Active Fault Count and in the diagnostics.

### Fixed

- Fixed the wrong word order for Ocean 2 Single Phase.
- Battery guards on models whose guards do not track setpoints (PowerOcean Single Phase and Ocean 2 Single Phase) now hand control back directly to native Automatic mode during solar deficits or surpluses rather than attempting Modbus setpoint tracking. A 20 W deadband with hysteresis, a 30-second settling window, and a 30-second dwell time prevent rapid toggling between Hold and Automatic.
- Reconciles grid-side and solar-side natural battery power estimates using the smaller surplus on models whose guards do not track setpoints, ensuring false surpluses or DC-DC settling transients do not delay handback or cause grid import.

## [2.7.0] - 2026-09-30

### Added

- Set battery command action for automations and battery planners. It sets the Battery Mode, its power and the Charge Limit in one step. With a timeout, the mode returns to Automatic unless the command is sent again in time, leaving the Charge Limit as it is.
- On Home Assistant 2026.9 and later, the inverter is reached over the connection Home Assistant's Modbus integration shares, so another integration using the same host and port no longer competes with this one. Older versions keep their own connection as before.

### Fixed

- Changing the Charge Limit or Battery Reserve no longer takes control back from the inverter while the guard stays on. An automation that raises the reserve a percent at a time, as a battery planner does, used to make the integration take over for a minute after every change. Writing the value a limit already has now does nothing at all.

## [2.6.0] - 2026-09-29

### Fixed

- Grid Feed-in Mode 2, a limit by percentage of the rated power, was shown as Unlimited. It is now shown as Limited (percent).
- Discharge Battery and Export to Grid can no longer be set above the inverter's maximum DC-to-AC power (40546). Charging is not limited by the rectifier power, because solar on the DC side charges the battery alongside it.
- Three-phase Ocean 2 energy counters are no longer a thousand times too high. The Ocean 2 reports its lifetime and daily counters in Wh where the PowerOcean models use kWh, so a solar today of 11.84 kWh was read as 11840 kWh. The counters are now converted for this model; every other model is read as before.

### Added

- Grid Feed-in switch that stops the export to the grid and puts the inverter's own settings back afterwards. It remembers the configured cap (40538), never the effective one (40609), which the safety rules can derate, and it is unavailable while the inverter limits the export by percentage. A model that refuses to read 40538 has nothing to restore, so the switch stays unavailable there.
- Maximum feed-in Power (Configured) and (Effective), 40538 and 40609 read side by side, and Maximum feed-in Power (Percent), 40573. Maximum feed-in Power keeps following the effective cap, or the configured one on the PowerOcean Plus. The PowerOcean Plus gets neither the Effective nor the Percent sensor, since it reads 0 in both.
- Registers not every model has confirmed can be marked optional. A model that refuses reads over addresses it does not implement, such as the Ocean 2, reads them apart from the others and stops polling any it refuses as invalid, so a missing one cannot break the rest of the poll.
- More registers as diagnostic sensors, so they can be checked against each model:
  - Active Control Method, Modbus Control (Device) and BMS Connected, from bits 7-12 of the System Status. The raw status word is the `system_modes_hex` attribute of Active Control Method.
  - Grid-side voltage and current per phase, Inverter AC Power and Circuit Breaker Capacity. The existing Grid Voltage and Grid Current sensors are renamed Inverter Voltage and Inverter Current, since those registers measure the inverter's own phases; their entity ids are unchanged.
  - Inverter AC Input and Output energy counters.

### Changed

- Modbus Control is now a switch in the device's Configuration section instead of an option in the setup and settings dialog, so it can be turned on and off without reloading the integration. An existing setting carries over.
- The inverter model selected in the setup and settings dialog now decides how the device is read. The model the device reports only pre-fills the setup form; it no longer overrides the selection for word order and energy units.
- Serial number and firmware version are read again after every reconnect, not only at startup. A firmware update reboots the inverter, and a failed first connect used to leave them unknown until Home Assistant restarted. New Modbus Protocol Version and Modbus Device Address diagnostic sensors show what the inverter reports for them.

## [2.5.2] - 2026-09-28

### Fixed

- Three-phase Ocean 2 support. The model is now recognised from its product number, its 32-bit registers are read high word first, and its reads stop at every address it does not implement instead of being refused as a whole.
- The grid no longer powers the house while the Charge Limit is on and the battery could. When the house uses more than the solar for a while, the inverter now runs by itself until the power flow turns. Small power corrections also wait until the battery has reached the last one.

### Changed

- Control Status now shows Ramping or Unreachable when the inverter is not doing what a guard asks for, instead of always showing Charge limit reached or Reserve reached. Automations that check for those states should read the new `guard` attribute instead.
- Instead of using hardcoded defaults when setting up the integration, we query the integration and pre-fill the values for battery count, solar power etc. The user can adjust these manually during and after, but the pre-filled values should be good for the vast majority of users.
- Rework tests to use [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component) and support all versions back to Home Assistant 2025.12.0

### Added

- Ocean 2 Single Phase as a selectable model, detected as product number 4 with the single-phase category.

## [2.5.1] - 2026-09-21

### Added

- Control Status now reports when a full battery does not need to be held.

### Fixed

- House Consumption Total retains its full precision with 2 decimals, instead of being rounded to whole kWh.
- Modbus control heartbeat now runs independently of polling and retries temporary busy responses, preventing avoidable handover back to the EcoFlow app.
- Hold Battery no longer curtails solar production when the battery is full, and selecting Automatic now clears the previous power setpoint.
- Charge Limit and Battery Reserve guards now remain stable in Automatic mode, including on systems where solar power must be calculated.
- Lots of improvement to the robustness of the modbus controls.

## [2.5.0] - 2026-09-16

### Added

- Modbus Control setting, off by default, that lets the integration command the inverter. While it is enabled the EcoFlow app cannot control the system, and turning it off hands control back after about 60 seconds.
- Battery Mode control: automatic, hold battery, charge battery, discharge battery and export to grid, each with its own power setting.
- Control Status sensor reporting whether the commanded mode is active, still ramping, or unreachable because the battery is full or empty.
- Charge Limit and Battery Reserve guards, which apply in every mode including automatic. Both are off by default.
- Battery Saver Mode switch.
- Modbus Control binary sensor showing whether the inverter is currently following the integration.
- System Power Setpoint, Inverter Power Setpoint and Battery Power Setpoint sensors.

### Changed

- Battery mode and its power sit under Controls, the two guards under Configuration.
- Moved to Diagnostic: System Modes, Battery Charge Power Limit, Battery Discharge Power Limit and Battery Net Energy. System Fault is no longer diagnostic.
- Writable controls dropped the "Control" suffix from their names.

### Fixed

- 32-bit register writes were sent low word first and silently ignored by the inverter. They are now sent high word first.

### Removed

- Device LED brightness sensor, which duplicated the LED Brightness control.
- Battery Saver Mode binary sensor. The switch now carries the inverter's own state as an attribute instead.
- Minimum SOC Limit control on PowerOcean Plus, whose firmware accepts the write and then ignores it.

## [2.4.3] - 2026-09-04

### Fixed

- Remove remaining last usage of UnitOfRatio preventing launch on pre 2026.7

## [2.4.2] - 2026-09-04

### Fixed

- Revert the usage of UnitOfRatio since that only was introduced in 2026.7
- Let the configured battery count override, and only log when they don't match
- Rework modbus disabled to use inverter_rated_power+limit_inv_max = 0 for 3 consecutive reads

## [2.4.1] - 2026-09-02

### Added

- Control LED brightness and minimum battery SOC limit

### Changed

- Fix display values for grid mode
- Rework the energy validation and the daily reset

## [2.4.0] - 2026-08-18

### Added

- Add notification if Modbus TCP is not enabled in the EcoFlow Pro app.

## [2.3.0] - 2026-08-13

### Added

- **Inverter Rated Power** sensor (register 40528)
- **Maximum Battery Charge Power** sensor (register 40556)
- **Grid Mode** sensor (Bit 0 register 40530)

### Changed

- Updated Maximum feed-in Power with separate register (40529) for PowerOcean Plus

## [2.2.0] – 2026-08-08

### Added

- Improve code quality and add tests
- Download diagnostic data

### Fixed

- Fix the phantom voltage filter for all inverter models
- Fix CI running twice on PR pushes
- Increase timeout to reduce connection errors

## [2.1.0] – 2026-08-06

### Added

- **Maximum feed-in Power** sensor (register 40609)
- **Battery Module Count** sensor (register 42081)
- **Battery 1 SOC** sensor (register 42082)
- **Battery 2 SOC** sensor (register 42083)
- **Battery 3 SOC** sensor (register 42084)
- **Self-powered Mode** binary sensor (Bit 3 register 40530)
- **Intelligent Mode** binary sensor (Bit 4 register 40530)
- **Battery Saver Mode** binary sensor (Bit 5 register 40530)
- **Device LED brightness** sensor (register 40541)
- Added new reconnect behavior

### Changed

- Switch the pymodbus client to AsyncModbusTcpClient to reduce the configurable polling interval to 2 seconds
- Detection of unauthorized spikes in the energy sensors

### Fixed

- Reconnect Bugfix

## [2.0.0] – 2026-03-31

### Added

- **House Power** sensor (register 40519) – previously incorrectly listed as cloud-only
- **Grid Power** sensor (register 40521) – previously incorrectly listed as cloud-only
- **Solar Power** sensor – calculated from active PV strings (more reliable than register 40523)
- **Per-string PV Power** sensors (W) for strings 1/2/3, calculated from current × PV voltage
- **PV Voltage Global** sensor (register 40598)
- **Serial Number** and **Operation Mode** diagnostic sensors
- **Battery Nominal Capacity** sensor
- **Min SOC Limit**, **Battery Temp Warning Max/Min** diagnostic sensors
- **Inverter power limit** sensors (nominal + current)
- **Max Battery Discharge Power** and **Max Charge Power** sensors (calculated from module count)
- **House Consumption Today/Total** energy sensors (calculated from energy balance)
- **Solar Yield Today/Total** energy sensors
- **Configurable battery capacity** – workaround for unreliable register 40528
- **Configurable PV string count** (1–3) – unused strings are ignored
- **Phantom current filter** – string currents below 0.05 A are treated as 0
- **Configurable poll interval** (5–60 seconds) via UI
- **Options Flow** – all settings editable after setup via Configure button
- **Debug logging** toggle in HA UI via `manifest.json` loggers field
- **German and English translations** for all config/options flow fields
- **Heartbeat check** at the start of each poll cycle – detects inverter unavailability immediately
- **Automatic reconnect** after inverter restart or network interruption – stale TCP connections are detected and cleanly closed, with reconnect on the next poll

### Changed

- Switched from individual register reads to **block reads** (5 requests per poll cycle instead of ~25)
- Inverter Temperature register corrected to 40592 (was incorrectly mapped to 40600)
- `inverter_ac_power` (40530) now read as direct INT16 Watts (division by 100 removed)
- Power limit register offsets corrected (40546/40548/40550/40552)
- Registers 40550/40552 replaced by calculated values (were unreliable)
- `const.py` cleaned up – individual REG\_\* constants removed, block addressing used in coordinator
- `sensor.py` uses `UnitOfApparentPower.VOLT_AMPERE` instead of hardcoded `"VA"`

### Fixed

- Grid power and solar power returning 0 due to incorrect register mapping
- Battery remaining energy returning double the correct value (wrong scale factor)
- Phantom voltage on unconfigured PV string 3

### Removed

- Unused `ConfigEntryNotReady` import from `__init__.py`
- Unused REG\_\* constants from `const.py`
- `pv1_today` / `pv2_today` individual string energy sensors (not available via Modbus)

---

## [1.0.5] – 2026-03-23

- Previous release (see GitHub releases for details)
