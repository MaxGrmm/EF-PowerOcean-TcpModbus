#!/usr/bin/env python3
"""Summarize a diagnostics download, as Markdown for an issue.

    python scripts/summarize_diagnostics.py <diagnostics.json>

Lists the versions, what the inverter itself reported wrong, such as readings of 0,
refused registers, failed reading checks and values that stopped updating, and every
reading of the last poll. The Summarize diagnostics workflow posts it on issues.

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
from pathlib import Path
from typing import Any, Final

DOMAIN: Final = "ef_powerocean_tcpmodbus"
INTEGRATION: Final = Path(__file__).resolve().parents[1] / "custom_components" / DOMAIN


def _load(name: str) -> types.ModuleType:
    """Import a module of the powerocean package without Home Assistant."""
    parent = types.ModuleType("summarized")
    parent.__path__ = [str(INTEGRATION)]
    sys.modules.setdefault("summarized", parent)
    return importlib.import_module(f"summarized.powerocean.{name}")


const = _load("const")
models = _load("models")
registers = _load("registers")
telemetry = _load("telemetry")

# Readings that are above 0 on any inverter in use, whatever the sun and the house do.
NEVER_ZERO: Final = (
    "inverter_rated_power",
    "battery_count",
    "battery_capacity",
    "battery_voltage",
    "voltage_l1",
    "frequency",
    "solar_total",
    "grid_import_total",
    "grid_export_total",
    "bat_charged_total",
    "bat_discharged_total",
)
# Powers that change with nearly every poll; as flat as this, they stopped updating.
LIVE_POWERS: Final = ("house_power", "grid_power")
FLAT_AFTER: Final = timedelta(minutes=10)
UNAVAILABLE: Final = ("unavailable", "unknown")
CHECKS: Final = {
    "off_grid": "the inverter reported running off-grid",
    "grid_voltage": "the grid voltage was gone while the inverter reported on-grid",
    "bms": "the inverter reported the battery disconnected",
    "telemetry_stalled": "the inverter answered, but its readings stopped updating",
    "soc_out_of_range": "a state of charge was outside 0 to 100 %",
    "battery_soc": "the state of charge dropped to 0 at once",
    "frozen": "most voltages stopped changing",
}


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
    """Return the readings in the words of the last poll, as the integration does."""
    words = {
        int(start) + offset: word
        for start, block in raw.items()
        for offset, word in enumerate(block)
    }
    traits = model.traits
    readings: dict[str, float | None] = {}
    for register in registers.MODBUS_REGISTERS:
        at = register.for_model(model)
        found = [words.get(address) for address in range(at.address, at.end)]
        if None in found:
            continue
        if at.key in const.POWER_SETPOINT_KEYS:
            value = telemetry.decode_power_setpoint(found, traits.high_word_first)
        else:
            value = telemetry.decode_register(
                found, at.data_type, traits.high_word_first
            )
        if (
            value is not None
            and traits.energy_in_watt_hours
            and at.signal is registers.Signal.COUNTER
        ):
            value = round(value / 1000, 3)
        readings[at.key] = value
    return readings


def reading_findings(
    data: Mapping[str, Any], readings: Mapping[str, float | None]
) -> Iterator[str]:
    """Yield what the last poll shows the inverter itself reporting wrong."""
    if telemetry.is_modbus_disabled(
        data.get("serial_number"),
        readings.get("inverter_rated_power"),
        readings.get("limit_inv_max"),
    ):
        yield (
            "**Modbus looks switched off** in the EcoFlow app: the inverter answers, "
            "but reads 0 throughout."
        )
    elif zero := [key for key in NEVER_ZERO if readings.get(key) == 0]:
        yield f"**The inverter reads 0** for {codes(zero)}."
    if refused := data.get("unsupported_registers"):
        yield f"**The inverter refuses** {codes(refused)}."
    faults = telemetry.active_fault_codes(
        value for key, value in readings.items() if telemetry.is_fault_key(key)
    )
    if faults:
        yield f"**Active faults:** {', '.join(map(fault_name, faults))}."
    if state := readings.get("system_state_2"):
        alerts = telemetry.system_alerts(int(state)).split(",")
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
    for column in LIVE_POWERS:
        if column not in rows[0]:
            continue
        # Every value with when it began, up to the next one.
        changes: list[tuple[str, datetime]] = []
        for row in rows:
            if not changes or changes[-1][0] != row[column]:
                changes.append((row[column], datetime.fromisoformat(row["time"])))
        ends = [since for _, since in changes[1:]] + [end]
        for (value, since), until in zip(changes, ends, strict=True):
            if value and until - since >= FLAT_AFTER:
                what = (
                    "was unavailable"
                    if value in UNAVAILABLE
                    else f"stayed at {code(value)} W"
                )
                yield (
                    f"**History:** {code(column)} {what} from {code(since)} to "
                    f"{code(until)}."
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


def summarize(download: Any) -> str | None:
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
    ]
    setup = list(setup_findings(data, options, readings))
    facts = {
        "Integration": section(download, "integration_manifest").get("version"),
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
    if inverter:
        lines += ["**What the inverter reported**", ""]
        lines += [f"- {finding}" for finding in inverter] + [""]
    if setup:
        lines += ["**Setup**", ""] + [f"- {finding}" for finding in setup] + [""]
    if not readings:
        lines += ["The file has no readings of a poll to check.", ""]
    elif not inverter and not setup:
        lines += ["Nothing unusual found in what the inverter reported.", ""]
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
    return "\n".join(lines)


def main() -> int:
    try:
        text = Path(sys.argv[1]).read_text(encoding="utf-8")
        summary = summarize(json.loads(text))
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
