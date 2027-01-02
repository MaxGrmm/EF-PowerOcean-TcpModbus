#!/usr/bin/env python3
"""Summarize a diagnostics download, as Markdown for an issue.

    python scripts/summarize_diagnostics.py <diagnostics.json> [link to the file]

Lists the versions, what the inverter itself reported wrong, such as readings of 0,
refused registers, failed reading checks and values that stopped updating, and every
reading of the last poll. The Summarize diagnostics workflow posts it on issues, with
a link, which makes it a collapsed section named after the file.

Needs only Python, so the workflow installs nothing. The file comes from whoever
wrote the issue, so everything taken from it goes through code(), which keeps it from
adding links, mentions or formatting to the comment.

Exits 2, with nothing on stdout, when the file is not a download of this integration.
"""

from __future__ import annotations

import csv
import importlib
import json
import re
import sys
import types
from collections import Counter
from collections.abc import Iterator, Mapping
from datetime import datetime, timedelta
from itertools import product
from pathlib import Path
from typing import Any, Final

# The repository holds one integration, whose manifest names it.
MANIFEST: Final = next(
    Path(__file__).resolve().parents[1].glob("custom_components/*/manifest.json")
)
INTEGRATION: Final = MANIFEST.parent
DOMAIN: Final = json.loads(MANIFEST.read_text(encoding="utf-8"))["domain"]


def _load(name: str) -> types.ModuleType:
    """Import a module of the powerocean package without Home Assistant."""
    parent = types.ModuleType("summarized")
    parent.__path__ = [str(INTEGRATION)]
    sys.modules.setdefault("summarized", parent)
    return importlib.import_module(f"summarized.powerocean.{name}")


control_test_core = _load("control_test_core")
special_features = _load("special_features")
models = _load("models")
reading_checks = _load("reading_checks")
registers = _load("registers")
scan_compare = _load("scan_compare")
telemetry = _load("telemetry")

# A measured value changes with nearly every poll; as flat as this, it stopped.
FLAT_AFTER: Final = timedelta(minutes=10)
UNAVAILABLE: Final = ("unavailable", "unknown")
CHECKS: Final = {check.name: check.meaning for check in reading_checks.CHECKS}


def code(value: object) -> str:
    """Return a value from the file as inline code, without anything else in it."""
    text = re.sub(r"[^\w .,:+\-/%()]", "", str(value))[:60].strip()
    return f"`{text or '?'}`"


def codes(values: Any) -> str:
    return ", ".join(code(value) for value in list(values)[:20])


def section(data: Any, key: str) -> Mapping[str, Any]:
    """Return a part of the file, or nothing where a version did not write it."""
    value = data.get(key) if isinstance(data, Mapping) else None
    return value if isinstance(value, Mapping) else {}


def decode(
    raw: Mapping[str, Any], model: models.InverterModel
) -> dict[str, float | None]:
    """Return the readings in the words of the last poll."""
    words = {
        int(start) + offset: word
        for start, block in raw.items()
        for offset, word in enumerate(block)
    }
    readings: dict[str, float | None] = {}
    for register in registers.MODBUS_REGISTERS:
        at = register.for_model(model)
        found = [words.get(address) for address in range(at.address, at.end)]
        if None in found:
            continue
        readings[at.key] = telemetry.decode_reading(found, at, model.traits)
    return readings


def reading_findings(
    data: Mapping[str, Any], readings: Mapping[str, float | None]
) -> Iterator[str]:
    """Yield what the last poll shows the inverter itself reporting wrong."""
    values = telemetry.TelemetryData.from_mapping(readings)
    if telemetry.is_modbus_disabled(
        data.get("serial_number"), values.inverter_rated_power, values.limit_inv_max
    ):
        yield (
            "**Modbus looks switched off** in the EcoFlow app: the inverter answers, "
            "but reads 0 throughout."
        )
    elif zero := [
        register.key
        for register in registers.MODBUS_REGISTERS
        if register.never_zero and readings.get(register.key) == 0
    ]:
        # In low power mode, as at night with an empty battery, its readings are 0.
        report = models.DeviceReport.from_data(readings)
        asleep = report is not None and not report.bms_connected
        reason = ", while it reports the battery disconnected" if asleep else ""
        yield f"**The inverter reads 0** for {codes(zero)}{reason}."
    if refused := data.get("unsupported_registers"):
        yield f"**The inverter refuses** {codes(refused)}."
    if faults := telemetry.active_fault_codes(values.fault_codes):
        yield f"**Active faults:** {', '.join(map(fault_name, faults))}."
    if values.system_state_2:
        alerts = telemetry.system_alerts(int(values.system_state_2)).split(",")
        yield f"**System alerts:** {codes(alerts)}."


def fault_name(fault: int) -> str:
    text = (INTEGRATION / "translations" / "en.json").read_text(encoding="utf-8")
    names = json.loads(text)["selector"]["fault_code"]["options"]
    return f"{fault} ({names[str(fault)]})" if str(fault) in names else str(fault)


def check_findings(data: Mapping[str, Any]) -> Iterator[str]:
    """Yield the reading checks that failed, and the totals held back."""
    snapshots = data.get("reading_check_snapshots") or []
    last = {snapshot["check"]: snapshot["at"][:16] for snapshot in snapshots}
    for check, times in Counter(snapshot["check"] for snapshot in snapshots).items():
        meaning = CHECKS.get(check, f"the {code(check)} reading check failed")
        yield f"**Reading check:** {meaning}, {times}x, last at {code(last[check])}."
    for key, held in section(data.get("energy"), "held").items():
        yield (
            f"**Held total:** {code(key)} stays at {code(held['published'])} kWh, as "
            f"the inverter reports {code(held['device'])} kWh."
        )


def history_findings(export: Mapping[str, Any]) -> Iterator[str]:
    """Yield where the exported history has no values, or ones that did not move."""
    rows = list(csv.DictReader(export.get("csv") or []))
    if not rows:
        return
    end = datetime.fromisoformat(export["end"]).replace(tzinfo=None)
    found: dict[str, list[str]] = {}
    for column in rows[0]:
        register = registers.REGISTERS_BY_KEY.get(column)
        if register is None or register.signal is not registers.Signal.MEASURE:
            continue
        # Every value with when it began, up to the next one.
        changes: list[tuple[str, datetime]] = []
        for row in rows:
            if not changes or changes[-1][0] != row[column]:
                changes.append((row[column], datetime.fromisoformat(row["time"])))
        ends = [since for _, since in changes[1:]] + [end]
        for (value, since), until in zip(changes, ends, strict=True):
            # Solar at night and an idle battery really stay at 0.
            still_at_zero = value in ("0", "-0") and not register.never_zero
            if not value or still_at_zero or until - since < FLAT_AFTER:
                continue
            what = (
                "unavailable" if value in UNAVAILABLE else f"unchanged at {code(value)}"
            )
            period = f"{what} from {code(since)} to {code(until)}"
            found.setdefault(period, []).append(column)
    for period, columns in found.items():
        yield f"**History:** {codes(columns)} {period}."


def firmware_findings(checks: Mapping[str, Any]) -> Iterator[str]:
    """Yield what the saved scans and control tests show a firmware update changed."""
    if len(scans := checks.get("scans") or []) == 2:
        old, new = scans
        changes = scan_compare.compare_scans(old, new)
        for what, addresses in (
            ("now answer", changes.added),
            ("no longer answer", changes.removed),
        ):
            if addresses:
                names = scan_compare.name_addresses(addresses, old, new)
                more = f" and {len(names) - 20} more" if len(names) > 20 else ""
                yield f"**{_update(old, new)}:** {codes(names)}{more} {what}."
        if not changes:
            yield f"**{_update(old, new)}:** the same registers answer."
    if len(tests := checks.get("control_tests") or []) == 2:
        old, new = tests
        for change in control_test_core.compare_reports(old, new):
            if change.significant:
                yield (
                    f"**{_update(old, new)}:** {code(change.feature)} "
                    f"{code(change.what)} from {code(change.old)} to "
                    f"{code(change.new)}."
                )


def feature_findings(data: Mapping[str, Any]) -> Iterator[str]:
    """Yield what the control tests show about a feature, and the entry to add."""
    model = models.InverterModel(data["inverter_model"])
    reports = section(section(data, "control_test"), "reports")
    for report, feature in product(reports.values(), special_features.FEATURES):
        firmware = str(report.get("firmware_version"))
        # Compared and quoted below, so only a real version will do.
        if not re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,9}){1,5}", firmware):
            continue
        if (works := feature.judge(report)) is None:
            continue
        known = model.traits.results.get(feature.key)
        if isinstance(
            known, models.Works if works else models.Ignored
        ) and known.covers(firmware):
            note = f"Known, see #{known.issue}."
        else:
            result = (
                f'Works(<issue>, since="{firmware}")'
                if works
                else f'Ignored(<issue>, until="{firmware}")'
            )
            note = (
                f"**New:** set `SpecialFeature.{feature.key.name}: {result}` in the "
                f"`results` of `{model.name}` in `models.py`."
            )
        yield (
            f"**{feature.name}** {'works' if works else 'does not work'} on the "
            f"{model.traits.display_name}, firmware `{firmware}`. {note}"
        )


def _update(old: Mapping[str, Any], new: Mapping[str, Any]) -> str:
    versions = (code(report.get("firmware_version")) for report in (old, new))
    return f"Firmware {' to '.join(versions)}"


def older_reports(checks: Mapping[str, Any], running: object) -> Iterator[str]:
    """Yield the saved reports another version of the integration made."""
    for key, name in (("scans", "Register scan"), ("control_tests", "Control test")):
        for report in checks.get(key) or []:
            version = report.get("integration_version")
            if version and running and version != running:
                yield (
                    f"**{name} of firmware {code(report.get('firmware_version'))}:** "
                    f"made by integration {code(version)} on "
                    f"{code(str(report.get('created_at'))[:10])}, not by the running "
                    f"{code(running)}."
                )


def setup_findings(
    data: Mapping[str, Any],
    options: Mapping[str, Any],
    readings: Mapping[str, float | None],
) -> Iterator[str]:
    """Yield where the integration is set up for another inverter than this one."""
    detected = models.InverterModel.from_product_info(
        data.get("product_number"), data.get("product_category")
    )
    if detected is not None and detected != data.get("inverter_model"):
        yield (
            f"**Model:** set up as {code(data.get('inverter_model'))}, but the "
            f"inverter identifies as {code(detected)}."
        )
    configured, reported = options.get("battery_count"), readings.get("battery_count")
    if configured and reported and configured != reported:
        yield (
            f"**Batteries:** set up with {code(configured)}, but the inverter reports "
            f"{code(int(reported))}."
        )


def collapsed(link: str, result: str, lines: list[str]) -> list[str]:
    """Return the lines as a collapsed section that says which file it is about."""
    name = link.rsplit("/", 1)[-1]
    return [
        f"<details><summary><b>{name}</b>: {result}</summary>",
        "",
        f"[Open the file]({link})",
        "",
        *lines,
        "</details>",
        "",
    ]


def summarize(download: Any, link: str | None = None) -> str | None:
    """Return the summary, or None for any other file."""
    data = section(download, "data")
    if data.get("domain") != DOMAIN:
        return None
    options = section(data.get("entry"), "options")
    raw = section(data, "raw_registers")
    model = data.get("inverter_model")
    known = model in tuple(models.InverterModel)
    readings = decode(raw, models.InverterModel(model)) if known else {}
    history = section(data, "history_export")

    inverter = [
        *reading_findings(data, readings),
        *check_findings(data),
        *history_findings(history),
        *firmware_findings(checks := section(data, "firmware_checks")),
    ]
    version = section(download, "integration_manifest").get("version")
    reports = list(older_reports(checks, version))
    setup = list(setup_findings(data, options, readings))
    features = list(feature_findings(data)) if known else []
    facts = {
        "Integration": version,
        "Home Assistant": section(download, "home_assistant").get("version"),
        "Model": model,
        "Firmware": data.get("firmware_version"),
        "Poll interval": f"{options.get('scan_interval', '?')} s",
        "Modbus Control": "on" if data.get("modbus_control_enabled") else "off",
        "Control Status": data.get("control_status"),
        "External meter": "yes" if data.get("has_external_meter") else "no",
        "History": (
            f"{history['start'][:16]} to {history['end'][:16]}"
            if history
            else "not exported"
        ),
    }
    lines = [
        "| | |",
        "| --- | --- |",
        *(f"| {name} | {code(value)} |" for name, value in facts.items()),
        "",
    ]
    if features:
        lines += ["**Tested features**", ""]
        lines += [f"- {finding}" for finding in features] + [""]
    if inverter:
        lines += ["**What the inverter reported**", ""]
        lines += [f"- {finding}" for finding in inverter] + [""]
    if setup:
        lines += ["**Setup**", ""] + [f"- {finding}" for finding in setup] + [""]
    if not readings:
        lines += ["The file has no readings of a poll to check.", ""]
    elif not inverter and not setup:
        lines += ["Nothing unusual found in what the inverter reported.", ""]
    if reports:
        lines += ["**Saved reports**", ""] + [f"- {report}" for report in reports]
        lines += [""]
    if readings:
        lines += [
            "<details><summary>Readings of the last poll</summary>",
            "",
            "| Reading | Value |",
            "| --- | --- |",
            *(
                f"| {key} | {code(value if value is None else f'{value:.10g}')} |"
                for key, value in readings.items()
                # An empty fault register says nothing.
                if value or not telemetry.is_fault_key(key)
            ),
            "",
            "</details>",
            "",
        ]
    if link:
        if count := len(inverter) + len(setup):
            result = f"{count} finding{'s' if count > 1 else ''}"
        else:
            result = "nothing unusual" if readings else "no readings"
        lines = collapsed(link, result, lines)
    return "\n".join(lines)


def main() -> int:
    try:
        text = Path(sys.argv[1]).read_text(encoding="utf-8")
        summary = summarize(json.loads(text), *sys.argv[2:3])
    except (ValueError, RecursionError) as error:
        print(f"Not a diagnostics download: {error}", file=sys.stderr)
        return 2
    if summary is None:
        print("Not a diagnostics download of this integration.", file=sys.stderr)
        return 2
    print(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
