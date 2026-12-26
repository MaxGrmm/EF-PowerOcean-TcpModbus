# AGENTS.md

CONTRIBUTING.md is the guide for this repository: setup, checks, architecture
and conventions. Read it first, then the section for the area you change:

- Register map or decoding: "Registers and Telemetry", then
  docs/ecoflow-modbus-protocol-implementation.md
- Writes, guards or the control manager: "Writable Registers and Battery Control"
- A new Battery Mode: "Battery Modes"
- Entities or strings: "Entities and Translations"
- A missing, wrong or stuck value, or a problem the user has to know about:
  "Reporting a Problem"
- A bug on a model you do not have: "Replaying a Diagnostics Download"

The rules below are the ones most often broken.

## Hardware

- You cannot confirm a write on hardware. Never say a write change is confirmed
  or tested on a device. Say in the PR that it is untested on hardware.
- Do not run scripts that write to an inverter (`control_feature_scan.py`) or
  call one on the network unless asked.
- Use `tests/fake_inverter.py` and `tests/simulation.py` to show behaviour.

## Tests that guard the structure

Some tests check the repository, not behaviour: the package boundary, that
docs/sensors.md lists every sensor, that every user error has a translation,
that icons come from icons.json, that problems are reported as "Reporting a
Problem" says. When one fails, fix the change, not the test.

## Do not edit

- Version headings in CHANGELOG.md and `version` in manifest.json. The release
  workflow writes them. Add entries under `## Unreleased` only.
- Entity keys and unique IDs, unless the change includes a migration.
- Heading text in README.md and docs/. Other pages and the integration's own
  messages link to their anchors.

## Style

- Comments say why, in one line where possible. Do not narrate what the code
  does.
- Docs and changelog entries use short, plain sentences. Follow the existing
  entries.
- Commit messages are imperative, in sentence case, without a prefix:
  "Add a Battery Power Switch diagnostic sensor".
- Keep every section of the PR template, even when empty.
