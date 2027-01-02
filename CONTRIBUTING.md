# Contributing to EF-PowerOcean-TcpModbus

Thank you for helping improve this Home Assistant custom integration. Bug reports, device testing, documentation fixes, translations, and code contributions are all welcome.

## Before You Start

- Search the [existing issues](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues) before opening a new one.
- Use the appropriate issue template. Bug reports must include the diagnostics download, which has the firmware, Home Assistant and integration versions.
- For a significant behavior change or a new writable register, open an issue first. Modbus writes can change how the inverter operates, so agreeing on the behavior and evidence before implementation saves review time.
- Never publish credentials, a complete serial number, a private IP address, or an unreviewed diagnostics file. Home Assistant diagnostics redact known identifiers, but check the resulting file before attaching it.

## Development Setup

If you do not have write access, fork the repository on GitHub and clone your fork locally.

The project and CI use Python 3.14, which Home Assistant requires. You may install Python using any method you prefer. [`uv`](https://docs.astral.sh/uv/getting-started/installation/) is recommended for creating the development environment and running project commands:

```shell
git clone https://github.com/YOUR-USERNAME/EF-PowerOcean-TcpModbus.git
cd EF-PowerOcean-TcpModbus
uv venv --python 3.14
uv pip install -r requirements-development.txt
uv run pre-commit install
```

Create a branch from the latest `main` and keep it focused on one fix or feature.

The tests run against a real Home Assistant installed by [pytest-homeassistant](https://pypi.org/project/pytest-homeassistant/), which Home Assistant publishes with each release and beta. It supplies the `hass` fixture and `MockConfigEntry`. Import harness helpers from `tests/harness.py`, not from the harness package. CI runs the tests against the version locked in [requirements-development.txt](requirements-development.txt) and against the oldest Home Assistant release that [hacs.json](hacs.json) allows. That release is older than pytest-homeassistant, so its job uses pytest-homeassistant-custom-component. When you raise the minimum, update `hacs.json`, the versions in `requirements-minimum.in` and the version of that job in the workflow. When the minimum is 2026.11 or later, remove `tests/harness.py` and the old harness. The `Home Assistant beta` workflow runs the tests every Monday against the newest Home Assistant beta. For manual end-to-end testing, link or copy `custom_components/ef_powerocean_tcpmodbus` into the `custom_components` directory in Home Assistant.

The `requirements-*.txt` files are locks with the package versions that Home Assistant itself installs, so do not edit them. Change the `.in` files instead; a pre-commit hook updates the locks with `uv pip compile`. A weekly workflow opens a pull request with newer versions.

## Run the Checks

Run the same core checks used by CI:

```shell
uv run pytest
uv run mypy
uv run pre-commit run --all-files
```

`uv run pytest -n logical` uses all CPU cores. CI also fails if a module is less than 95 % covered by tests:

```shell
uv run pytest -n logical --cov=custom_components/ef_powerocean_tcpmodbus --cov-report=term-missing --cov-report=json
uv run python .github/scripts/check_coverage.py coverage.json
```

Mypy checks types in strict mode for `custom_components/` and `tests/`, with the settings in [pyproject.toml](pyproject.toml). It is not a pre-commit hook, so run it yourself before you push. It is a required step in CI. Add type hints to new and changed functions in `custom_components/`; tests need none of their own. If a line needs `# type: ignore`, give the error code, such as `# type: ignore[attr-defined]`.

Pre-commit runs Ruff checks and formatting, Prettier for Markdown, the contents lists between `<!-- toc -->` markers (`<!-- toc depth=3 -->` nests third-level headings; the README's list sits between `ha-marketplace:exclude` markers, since the Home Assistant Marketplace can't follow links within a page), and basic YAML, JSON, whitespace, and line-ending checks. It's recommended to have pre-commit installed (see above) so that it runs automatically on commit. This is a required step in CI and it will fail on any deviation. Pull requests are also validated by HACS and hassfest.

All checks should pass before requesting review.

## How Changes Are Verified

- **Every change:** the tests run in a real Home Assistant against a simulated inverter, on the oldest supported version and a recent one.
- **Decoding:** recorded registers from real inverters are decoded and compared with the expected readings (see [Adding a Real Inverter](#adding-a-real-inverter)).
- **Battery control:** simulated days with random solar, load, outages and settings check that the safety rules always hold.
- **Writes to the inverter:** the tests can't prove these. They need a run on real hardware (see [Writable Registers and Battery Control](#writable-registers-and-battery-control)). The pull request names the model and firmware, or says that it is untested.

## Releases

Keep unreleased user-facing changes under the `Unreleased` heading in [CHANGELOG.md](CHANGELOG.md). That is all a contributor has to do; the rest of this section is for maintainers.

When it is time to publish, run the `Prepare Release` workflow from the Actions tab and enter the version without a `v` prefix. It verifies that the Unreleased section is not empty, moves it to a dated version heading, updates the integration manifest, and opens a release pull request.

After that pull request is merged and `Validate` passes on `main`, the `Publish Release` workflow creates the matching `v<version>` tag and GitHub release. The release description starts with that version's changelog section, followed by GitHub's generated release notes. Versions containing a hyphen, such as `2.6.0-beta.7`, are published as prereleases. Both this and a manual run of `Publish Release` sign the zip with a [build attestation](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations). Betas made from a label have none, because it would name the commit on `main` instead of the pull request's.

To test a pull request before release, add a `beta: patch`, `beta: minor` or `beta: major` label to it. The `Publish Release` workflow waits for `Validate` to pass on the PR head, bumps the manifest version accordingly, picks the next free `-beta.N` and publishes the PR head as a prerelease. The label is removed afterwards; add it again for another beta. Every issue under the PR's **Related Issue** heading gets a comment with the beta and how to install it, which a later beta updates. This works for pull requests from forks too, and only someone who can label pull requests can start it.

### Beta Testing

A change that writes to the inverter, or that affects a model the author does not own, is tested as a beta before its stable release:

1. Comment on the pull request and tag the testers who signed up for that model in [this discussion](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/discussions/376). Name one beta, one thing to run and one file to attach, usually the [control test](docs/control-test.md) and its report. A bot summarizes the attached file.
2. Wait for one confirmation per affected model, for up to a week.
3. If nobody answers for a model, release anyway and name the model as untested in the changelog entry.

An urgent fix, such as for a release that leaves the battery in the wrong state, does not have to wait.

Whether a model follows a control feature at all is asked for without a beta round. Owners with **Help test features** on get those tests in Repairs, see [Features That Depend on the Model](#features-that-depend-on-the-model).

## Architecture

The integration separates

- Modbus transport
- Register decoding
- Polling and persistence
- Energy processing
- Control decisions
- Home Assistant

The `powerocean` package holds what belongs to the device rather than to Home Assistant: the register map and its decoding, the device's types and constants, the Battery Mode plans, the reading checks and the control test's judgement. It must not import Home Assistant or the rest of the integration, which `tests/test_package_boundary.py` checks.

Next to it, `health` holds how the integration watches itself and tells the user (repairs issues, outages, the watchdog's alerts) and `tools` the checks users run as actions (the control test and the register scan). The platforms and Home Assistant's own hooks stay at the top level, where Home Assistant looks for them.

The control manager in `control.py` decides what the inverter should do. `command_sender.py` sends it, in the order the inverter needs. `follow_monitor.py` judges whether the inverter does it, and never writes.

For example, this is how Battery Power gets on the screen:

1. `powerocean/registers.py` defines it as register 40525.
2. At each poll, `coordinator.py` reads it together with its neighbors, through `modbus.py`.
3. `powerocean/telemetry.py` turns the raw words into a number, such as 1500 W.
4. `sensor.py` shows it, with the unit that `definitions.py` gives it.

And this is what happens when you select **Charge battery** at 3000 W:

1. `select.py` passes the mode on. When an automation sends it, `services.py` does.
2. `control.py` looks up what the mode does in `powerocean/plans.py`: charge at the set power.
3. `control.py` then checks the guards. If the battery is at its charge limit, it does not charge.
4. `command_sender.py` writes the power first and the control method second, so that the inverter never acts on an old power.
5. `heartbeat.py` writes every 20 seconds, or the inverter goes back to the app's settings.
6. At the next polls, `follow_monitor.py` checks that the battery really charges.

Keep changes within the layer that owns the behavior and place tests alongside the corresponding behavior in the test suite. Follow existing nearby code when deciding where new functionality belongs.

## Coding Guidelines

- Follow the existing style and Home Assistant async patterns.
- Add type hints to new and changed functions.
- Use module loggers (`logging.getLogger(__name__)`) and include actionable context. Do not log secrets or full device identifiers.
- Add or update focused tests for every behavior change and bug fix.
- Avoid unrelated refactoring in the same pull request.
- Do not add a dependency when the standard library or an existing dependency is sufficient. Any new runtime dependency must also be declared in [manifest.json](custom_components/ef_powerocean_tcpmodbus/manifest.json).

### Registers and Telemetry

Register changes need stronger evidence than a field name or a successful read:

- Read the [protocol notes](docs/ecoflow-modbus-protocol-implementation.md) before changing register handling.
- Add decoding and block-planning tests where the change affects either behavior.
- Treat missing or invalid telemetry as unavailable, as [Reporting a Problem](#reporting-a-problem) describes.
- Use synthetic values and placeholder identifiers in tests and fixtures.

A new sensor for a register needs:

- a `RegisterDef` in `MODBUS_REGISTERS` in [registers.py](custom_components/ef_powerocean_tcpmodbus/powerocean/registers.py), with `optional=True` unless every model is known to have it, and a `signal` if it is a live measurement. If the register is in `CANDIDATE_REGISTERS`, move it from there;
- what [Entities and Translations](#entities-and-translations) lists: an entry in `SENSOR_MAP`, the translations and a row in [docs/sensors.md](docs/sensors.md);
- its value under `expected` in the files in [tests/inverters](tests/inverters) that hold its words, as a failing test tells you. A file without them needs no change;
- a changelog entry.

Each register outside the blocks that are read already adds a read to every poll. `test_the_powerocean_reads_optional_registers_without_extra_requests` counts them for the PowerOcean Plus. Raise its number only if the sensor is worth that read.

### Reporting a Problem

A poll can go wrong in four ways, and each has one place that handles it:

| What happened                           | What to do                                                                                                 |
| --------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| A value is missing                      | Return `None`                                                                                              |
| A value is wrong or stuck               | Add a check to [reading_checks.py](custom_components/ef_powerocean_tcpmodbus/powerocean/reading_checks.py) |
| The user has to decide or fix something | Add a class to [repair_offers.py](custom_components/ef_powerocean_tcpmodbus/health/repair_offers.py)       |
| The inverter does not answer            | Nothing. The Modbus client raises an error, the poll fails and `outage.py` tells the user if it lasts      |

Never return 0 for a value you do not have. Home Assistant records it as a real reading, and for a `total_increasing` energy sensor that corrupts the long-term statistics. Do not raise an exception for a bad value either: it fails the whole poll and makes every entity unavailable. [test_problem_reporting.py](tests/test_problem_reporting.py) checks these rules where it can.

**A check** says whether a poll's readings are wrong. While it fails, the sensors in `distrusts` are unavailable, Modbus Control steps aside and the logbook shows it. Write the class and list it in `CHECKS`:

```python
class PackCountOutOfRange(Check):
    """The inverter reports more battery packs than it can have."""

    name = "pack_count"
    status = ControlStatus.INCONSISTENT_READINGS
    keys = frozenset({"battery_count"})
    distrusts = keys

    def check(self, data: Mapping[str, Any], _now: datetime, /) -> bool:
        count = data.get("battery_count")
        return count is not None and count > 20
```

To also tell the user what to do, set `remedy` to the key of a text under `issues` in the translations.

**A repair offer** is a message under Settings → Repairs, shown while `needed` is true. With a `ConfirmedOffer`, the user reads what the fix does and confirms it. Write the class, list it in `OFFERS` and add its texts under `issues` in the translations:

```python
class GridEnergyOffer(ConfirmedOffer):
    """The grid energy registers stay at 0 while Grid Power reads."""

    kind = "grid_energy_not_counted"

    @property
    def needed(self) -> bool:
        return self.coordinator.grid_energy.registers_not_counting(dt.now())

    def fix(self) -> None:
        self._save_options(**{CONF_CALC_GRID_ENERGY: True})
```

Use `RepairOffer` instead when there is nothing the integration can fix, as `ModbusDisabled` does.

### Summarizing a Diagnostics Download

[scripts/summarize_diagnostics.py](scripts/summarize_diagnostics.py) lists the versions in a diagnostics download, what the inverter itself reported wrong (readings of 0, refused registers, failed reading checks, values that stopped updating, what a firmware update changed) and every reading of the last poll:

```shell
python scripts/summarize_diagnostics.py diagnostics.json
```

The `Summarize diagnostics` workflow posts this when a download is attached to an issue, a pull request or a comment on one: one reply per comment, linking back to it, with a collapsed section per file. Values that stopped updating need an exported history.

### Replaying a Diagnostics Download

The `raw_registers` section of a diagnostics download is every word the last poll
read, undecoded, with the serial number's words left out as `null`. `FakeInverter.load_diagnostics()` in
[tests/fake_inverter.py](tests/fake_inverter.py) takes the `data` part of the
download and serves them again, so a decoding
bug on a model you do not own can be reproduced in a test from the reporter's
download. Trim the download to what the test needs and replace any identifiers
with placeholders before committing it.

If the reporter ran the **Export history** action, `history_export` holds the period as
the lines of a CSV file. This makes them one, to open in a spreadsheet:

```shell
jq -r '.data.history_export.csv[]' diagnostics.json > history.csv
```

### Adding a Real Inverter

Each file in [tests/inverters](tests/inverters) holds the words of one real inverter, and `tests/test_real_inverters.py` decodes them all. A new inverter needs a new file, not new test code:

1. Take a diagnostics download with solar, battery and grid all in use.
2. Write a new file with only the fields of the existing ones: the issue number, the model, the firmware, `raw_registers` and the `expected` readings. Do not trim the download, as something personal could stay in. Words of the serial number must be `null`.
3. Check `expected` by hand, since it comes from our own decoding: about 230 V and 50 Hz, energy today below the total, and solar, battery, grid and house power that roughly add up.

If the integration does not know the model yet, also add:

- an `InverterModel` value and its `MODEL_TRAITS` in [models.py](custom_components/ef_powerocean_tcpmodbus/powerocean/models.py);
- its name under `selector.inverter_model` in both translations;
- the model in the device lists of the [issue forms](.github/ISSUE_TEMPLATE) and in the Supported Devices table in [README.md](README.md).

If the words come from a register scan, name the file in `SCANS` in the test.

### Fault Names

The Fault Event registers hold one code each, and EcoFlow's protocol refers to a
fault definition it does not include. The names come from the event history in the
EcoFlow portal (user-portal.ecoflow.com), whose `errorCode` is the code the
registers report, in decimal.

The names live in the translations, under `selector.fault_code.options`, keyed by
the decimal code:

- To add a code, add it to [translations/en.json](custom_components/ef_powerocean_tcpmodbus/translations/en.json),
  and to every other language you can. A language without a code shows the English name.
- To add a language, add its `translations/<language>.json` with the codes it names.
  Switching the portal's language shows the same history in that language.

Use the portal's `errorName` as the name, and leave out serial numbers.

### Register Scan

[scripts/register_scan.py](scripts/register_scan.py) compares a live inverter against the register map in [powerocean/registers.py](custom_components/ef_powerocean_tcpmodbus/powerocean/registers.py) and prints a report to attach to an issue. It is read-only: it never writes a register and never takes Modbus control away from the EcoFlow app. The map, the decoding and the block planning are imported from the integration, so the report cannot drift from the code.

When requesting support for a new inverter model, this is the script that should be run to compare the registers. Users without a computer at hand can run the [**Run register scan** action](docs/register-scan.md) instead: it reads the same map, candidates and ranges once from Home Assistant and puts the raw words in the diagnostics download, under `register_scan`. The repeated sampling and `--watch` stay in the script.

To run it:

```shell
uv pip install -r requirements-development.txt
uv run python scripts/register_scan.py <inverter_ip>
```

Reading the result:

- Every register reading zero usually means Modbus TCP is switched off in the EcoFlow app, not that the map differs.
- A refused register that is readable elsewhere means the address moved on that model. Add an `address_overrides` entry to its `RegisterDef` rather than changing the shared address.
- The candidate section reads `CANDIDATE_REGISTERS` from powerocean/registers.py: registers in [EcoFlow's register schema](https://github.com/ecoflow-oasis-official/ha-ecoflow-official/blob/main/custom_components/ha_ecoflow_official/registers_schema.py) or the protocol that the integration does not poll yet, as they are undocumented or what they hold is not clear. The comment by each says what we think it is. A plausible value there is the evidence for moving one into `MODBUS_REGISTERS`, and the raw words show whether the assumed type and word order fit. A refused read of a writable register does not prove that it is missing, as it may only accept writes.
- A `maybe ...` in the `looks like` column is only a guess from the value's magnitude. It's an educated guess, but can be wrong. Use it as a reference together with the [protocol notes](docs/ecoflow-modbus-protocol-implementation.md).

To find where a setting in the EcoFlow app lives on Modbus, run it with `--watch` instead. It reads everything a few times to learn which registers move by themselves, then asks you to make one change in the app at a time, waits for it to reach Modbus (`--settle`, default 20 s) and lists the registers that followed. Mapped measurements are left out of that list, as they drift on their own; the ones that show what the inverter did (battery, grid, inverter and house power, and the status word) are shown decoded after each change instead. It ends with a table of both after every step, and stays read-only.

```shell
uv run python scripts/register_scan.py <inverter_ip> --watch
```

### Control Test

[scripts/control_feature_scan.py](scripts/control_feature_scan.py) checks which Modbus controls a live inverter follows. Like the register scan it imports the map, the model traits and the control constants from the integration, and it sends commands the way the control manager does: the heartbeat first, then the setpoint, then the control word.

Unlike the scan, it **writes**, and runs in two parts:

1. **Without the heartbeat**, tests that the battery saver, LED brightness and backup reserve are each changed to another value, confirmed by you in the EcoFlow app, and changed back.
2. **With the heartbeat**, the three control methods, each both ways, battery (40571), system power at the meter (40542) and inverter power (40544). Each is judged on whether the measured power reaches the setpoint and whether System Status (40530, bits 7-10) reports the method that was sent.

It also learns the 32-bit write word order from one setpoint write before anything else, and watches the inverter hand back to the app at the end. Ctrl+C at any point puts back the setpoints and any setting it was in the middle of checking.

Turn off Modbus Control in the integration first and wait a minute; the script refuses to start while the inverter reports Modbus control. Have the EcoFlow app open, then:

```shell
uv pip install -r requirements-development.txt
uv run python scripts/control_feature_scan.py <inverter_ip>
```

It takes 5 to 10 minutes. `--power` sets the test power (default 1500 W), `--skip-manual` leaves out the app checks, `--no-handback-wait` skips the final 80 s and `--json <path>` also writes the report as JSON. A method counts as followed once the measurement has stayed within the integration's tolerance for three samples in a row, so the verdicts match what the Control Status sensor would show.

`--reserve-probe` runs a different path for one question: does writing the backup reserve (40536) do what setting it in the app does? Set in the app, a reserve above the SOC makes the inverter charge from the grid up to it, and one at the SOC stops it discharging. The probe tests both effects by writing the register under each control state: without a session, in a session on the default method, with the control word re-sent after the write, and under a battery hold. Before and after the register cases it asks you to set the reserve in the app, without and with a session, as the reference the register is judged against, and it ends by checking whether a value written in a session survives its end. Each case watches for two minutes and puts the reserve back. Run it while the battery is covering the house, as the floor cases are skipped otherwise; `--skip-manual` leaves out the app cases. A model whose register floor case passes can get a `Works` result for `NATIVE_RESERVE` in its traits, which makes the Battery Reserve write the inverter's own reserve.

`--switch-probe` tests the battery power switch in bits 8-9 of 40534 against today's +1 W hold: each switch value on its own and against charge, discharge and grid draw commands, 40632 if the bits do nothing, a heartbeat lapse, a rewrite without the switch, changing from one switch to another, and lifting a block under a charge command. Steps run 5 minutes each and ask first (`--yes` skips that); `--steps` picks some. A step that discharges is skipped below 30 % SOC (`--discharge-from` lowers it; a few percent will do while the house draws more than the solar) and one that charges above 90 %; steps 8, 10-12 and 15 charge from the grid, so they run on a nearly empty battery too. Steps 13 and 16 test the switch on the inverter's own self-consumption: discharging into the house, and charging from the grid up to a backup reserve you raise in the app. It stops and restores on off-grid or a fault, and saves a log and JSON in `--out-dir`. About 90 minutes.

The control methods can also be tested from Home Assistant with the `run_control_test` action, which is what users run after a firmware update (see [Control Test](docs/control-test.md)). Both run the tests in [control_test_core.py](custom_components/ef_powerocean_tcpmodbus/powerocean/control_test_core.py): the same plans, the same verdicts and the same JSON report. The action covers the control methods and the hand-back only; the write order, the app checks, the grid feed switch and the reserve probe stay in the script and show as `not_tested` in its reports. A verdict is one of `followed`, `not_followed`, `unreachable` (battery full or at its reserve), `inconclusive` (already at the target before the command), `skipped`, `write_refused` and `not_tested`.

### Features That Depend on the Model

An inverter can silently ignore some features, such as the native Battery Reserve. What tests showed is in the `results` of each model's traits, in [models.py](custom_components/ef_powerocean_tcpmodbus/powerocean/models.py). Owners who turned on **Help test features** are asked in Repairs for the tests that are missing for their model, in betas and releases alike. The README's table is made from the same results by pre-commit.

- **A new result:** the comment that summarizes a shared diagnostics download shows the line to set in the model's `results`, with the number of the issue:
  - `Works(346, since="3.0.22.23")` for a feature that works from that firmware on. Without `since`, it works on any. Battery Reserve and Battery Hold are then native by default, or offered in Repairs from that firmware on.
  - `Ignored(301, until="5.2.38.81")` for one that the inverter still ignored or refused on that firmware. Owners with newer firmware are asked to test it again.
- **A new feature:** add it to `SpecialFeature` in `models.py`, and to `FEATURES` in [special_features.py](custom_components/ef_powerocean_tcpmodbus/powerocean/special_features.py) with the control test and the checks that prove it. All models start as unknown.
- **A new model or firmware:** nothing to add. A model without results starts as unknown on every feature.

Leave out features that are safe to assume, as their users notice when they fail. Only the modes in `UNATTENDED`, in [feature_tests.py](custom_components/ef_powerocean_tcpmodbus/tools/feature_tests.py), start by themselves, as they leave nothing behind. The others ask the owner to be there.

### Comparing Firmware

[scripts/compare_reports.py](scripts/compare_reports.py) lists what changed between two control test reports, typically one per firmware version of the same model:

```shell
uv run python scripts/compare_reports.py <old report> <new report>
```

It reads the action's saved JSON, a diagnostics download, the action's response pasted from Developer Tools, or the script's `--json` output. Lines marked `!` are likely the firmware: a method that stopped being followed or reported, or a ramp that became much slower. Lines marked `~` are likely the conditions, such as a test skipped for a full battery; ask for a run in other conditions before concluding anything. It exits 1 when anything significant changed.

Changing what a report field means needs `REPORT_SCHEMA_VERSION` raised in `control_test_core.py`; adding a field does not.

### Writable Registers and Battery Control

Writable changes require confirmation against real hardware. A write response or register readback alone is not proof that firmware applied a command; describe the observed physical or application behavior, inverter model, and firmware version in the pull request.

Keep Modbus control opt-in and fail-safe. New control paths must respect control authority, existing command safety checks, configured power limits, and state-of-charge guards. Tests must cover rejection and failure paths as well as successful writes.

### Battery Modes

Each Battery Mode is one entry in `MODES` in [plans.py](custom_components/ef_powerocean_tcpmodbus/powerocean/plans.py), saying what it runs depending on the solar surplus. The control manager carries out every mode by the same rules, guards included, so a new mode should not need changes there. Besides its entry, a new mode needs:

- a `ControlFeature` value in [powerocean/models.py](custom_components/ef_powerocean_tcpmodbus/powerocean/models.py) and a `CONTROL_FEATURES` entry in [powerocean/const.py](custom_components/ef_powerocean_tcpmodbus/powerocean/const.py), with a `default_power` if it has a power setting;
- its name in the translations and in the `mode` options of [services.yaml](custom_components/ef_powerocean_tcpmodbus/services.yaml), and its icon in [icons.json](custom_components/ef_powerocean_tcpmodbus/icons.json);
- with a power setting, the name and the icon of its number entity, `<mode>_power`;
- if it does something else depending on the surplus, an exception in `test_a_mode_that_always_runs_one_command` in [test_plans.py](tests/test_plans.py), and a test of its own there;
- a row in each outcome table in [test_control_behaviour.py](tests/test_control_behaviour.py), in the mode table in [docs/battery-control.md](docs/battery-control.md), and in the picture above it, [battery-modes.svg](docs/images/battery-modes.svg).

### Entities and Translations

When adding or changing an entity:

- Update the entity description in [definitions.py](custom_components/ef_powerocean_tcpmodbus/definitions.py) and its platform implementation as needed.
- Add new strings to [translations/en.json](custom_components/ef_powerocean_tcpmodbus/translations/en.json), the English source, and keep [translations/de.json](custom_components/ef_powerocean_tcpmodbus/translations/de.json) in sync with it. Home Assistant loads only the `translations/` folder, so there is no `strings.json` to maintain.
- Add state translations for enum entities.
- In `docs/`, say what something does and what to do first. Put reasons, edge cases and numbers in a collapsed section right below. State each fact in one place and link to it.
- Update the entity tables in [docs/sensors.md](docs/sensors.md), and the behavior documentation in [README.md](README.md), [docs/battery-control.md](docs/battery-control.md) or [docs/reading-checks.md](docs/reading-checks.md).
- Preserve entity keys and unique IDs unless a migration is included. Changing them can orphan existing entities and dashboard references.

## Pull Requests

Push your branch to your fork and open a pull request against this repository's `main` branch. This project follows the standard fork-and-pull-request workflow in [GitHub's contribution guide](https://docs.github.com/en/get-started/exploring-projects-on-github/contributing-to-a-project). Before opening a pull request:

- Update your branch from `main` if it conflicts or is materially outdated.
- Explain the problem, the chosen solution, and how you verified it.
- Link the related issue.
- Include tests for changed behavior.
- Update [CHANGELOG.md](CHANGELOG.md) under the appropriate category.
- Update [README.md](README.md) when setup changes, [docs/sensors.md](docs/sensors.md) when entities change, and [docs/battery-control.md](docs/battery-control.md) when battery control behavior changes.
- Ensure all required GitHub Actions checks pass, including tests, pre-commit,
  HACS validation, and hassfest.

Keep review discussions technical. Avoid rewriting reviewed history unless
requested or agreed with reviewers.
