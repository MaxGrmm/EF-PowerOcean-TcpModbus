"""The summary of a diagnostics download, run the way the workflow runs it."""

from __future__ import annotations

import json
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from custom_components.ef_powerocean_tcpmodbus.powerocean.registers import (
    MODBUS_REGISTERS,
    REGISTERS_BY_KEY,
    RegisterType,
    encode_register,
)
from custom_components.ef_powerocean_tcpmodbus.tools.history_export import COLUMNS

SCRIPT = Path(__file__).parents[1] / "scripts" / "summarize_diagnostics.py"
# What an inverter in use reports, as far as the summary judges it.
HEALTHY = {
    **{register.key: 50 for register in MODBUS_REGISTERS if register.never_zero},
    "battery_count": 2,
    "grid_power": 100,
    "limit_inv_max": 10000,
    "fault_1": 0,
}


def _run(path: Path, *link: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), str(path), *link],
        capture_output=True,
        text=True,
        check=False,
    )


def _download(readings: dict[str, int] | None = None, **data: Any) -> dict[str, Any]:
    raw = {}
    for key, value in (HEALTHY | (readings or {})).items():
        register = REGISTERS_BY_KEY[key]
        raw[str(register.address)] = (
            list(struct.unpack("<HH", struct.pack("<f", value)))
            if register.data_type is RegisterType.FLOAT32
            else encode_register(value, register.data_type)[::-1]
        )
    return {
        "home_assistant": {"version": "2026.12.3"},
        "integration_manifest": {"version": "2.15.0"},
        "data": {
            "domain": "ef_powerocean_tcpmodbus",
            "inverter_model": "powerocean_plus",
            "serial_number": "HJ31",
            "firmware_version": "3.0.21.24",
            "entry": {"options": {"battery_count": 2, "scan_interval": 5}},
            "raw_registers": raw,
            **data,
        },
    }


@pytest.fixture
def summarize(tmp_path: Path) -> Any:
    def run(download: Any, *link: str) -> str:
        path = tmp_path / "file"
        path.write_text(json.dumps(download), encoding="utf-8")
        result = _run(path, *link)
        assert result.returncode == 0, result.stderr
        return result.stdout

    return run


def test_a_healthy_inverter_has_no_findings(summarize: Any) -> None:
    summary = summarize(_download())

    assert "| Integration | `2.15.0` |" in summary
    assert "| Firmware | `3.0.21.24` |" in summary
    assert "| house_power | `50` |" in summary
    assert "Nothing unusual found" in summary


@pytest.mark.parametrize(
    ("readings", "data", "finding"),
    (
        ({"battery_count": 0}, {}, "**The inverter reads 0** for `battery_count`."),
        (
            {"battery_count": 0, "system_modes": 16394},
            {},
            "for `battery_count`, while it reports the battery disconnected.",
        ),
        (
            {"inverter_rated_power": 0, "limit_inv_max": 0},
            {},
            "**Modbus looks switched off**",
        ),
        ({"fault_1": 101}, {}, "**Active faults:** 101 (Grid undervoltage)."),
        (
            {},
            {"unsupported_registers": ["breaker_capacity"]},
            "**The inverter refuses** `breaker_capacity`.",
        ),
        ({"battery_count": 1}, {}, "set up with `2`, but the inverter reports `1`"),
        (
            {},
            {"product_number": 4, "product_category": 1},
            "set up as `powerocean_plus`, but the inverter identifies as `ocean_2`",
        ),
        (
            {},
            {
                "reading_check_snapshots": [
                    {"check": "bms", "at": "2026-12-22T18:21:39+01:00"},
                    {"check": "bms", "at": "2026-12-22T21:28:39+01:00"},
                ]
            },
            "reported the battery disconnected, 2x, last at `2026-12-22T21:28`.",
        ),
        (
            {},
            {"energy": {"held": {"solar_total": {"published": 5.5, "device": 0}}}},
            "`solar_total` stays at `5.5` kWh, as the inverter reports `0` kWh.",
        ),
    ),
)
def test_findings(
    summarize: Any, readings: dict[str, int], data: dict[str, Any], finding: str
) -> None:
    assert finding in summarize(_download(readings, **data))


def test_values_that_stood_still_in_the_history_are_found(summarize: Any) -> None:
    assert {"house_power", "grid_power", "solar_power"} <= COLUMNS.keys()
    history = {
        "start": "2026-12-24T17:00:00+01:00",
        "end": "2026-12-24T18:00:00+01:00",
        "csv": [
            "time,house_power,grid_power,solar_power,battery_soc",
            "2026-12-24 17:00:00,500,100,0,80",
            "2026-12-24 17:09:00,510,100,0,80",
            "2026-12-24 17:18:00,520,100,0,80",
            "2026-12-24 17:19:00,unavailable,unavailable,0,80",
            "2026-12-24 17:40:00,0,120,0,80",
            "2026-12-24 17:49:00,0,130,0,80",
            "2026-12-24 17:55:00,550,140,0,80",
        ],
    }
    findings = [
        line
        for line in summarize(_download(history_export=history)).splitlines()
        if "**History:**" in line
    ]

    assert findings == [
        "- **History:** `house_power`, `grid_power` unavailable from "
        "`2026-12-24 17:19:00` to `2026-12-24 17:40:00`.",
        "- **History:** `house_power` unchanged at `0` from `2026-12-24 17:40:00` to "
        "`2026-12-24 17:55:00`.",
        "- **History:** `grid_power` unchanged at `100` from `2026-12-24 17:00:00` to "
        "`2026-12-24 17:19:00`.",
    ]


def test_the_file_cannot_format_the_comment(summarize: Any) -> None:
    """Anyone can attach a file, and the comment is posted for the project."""
    evil = "`\n\n@someone [link](https://example.com) <img src=x> | x"

    summary = summarize(
        _download(
            firmware_version=evil,
            control_status=evil,
            unsupported_registers=[evil],
            reading_check_snapshots=[{"check": evil, "at": evil}],
            energy={"held": {evil: {"published": evil, "device": evil}}},
        )
    )

    for part in ("@", "[", "](", "<img"):
        assert part not in summary


@pytest.mark.parametrize(
    ("download", "result"),
    (
        (_download(), "nothing unusual"),
        (_download({"fault_1": 101}), "1 finding"),
        (_download({"fault_1": 101, "battery_count": 1}), "2 findings"),
        (_download(raw_registers={}), "no readings"),
    ),
)
def test_a_linked_file_becomes_a_section_named_after_it(
    summarize: Any, download: dict[str, Any], result: str
) -> None:
    link = "https://github.com/user-attachments/files/1/before.json"

    summary = summarize(download, link)

    assert summary.startswith(
        f"<details><summary><b>before.json</b>: {result}</summary>\n\n"
        f"[Open the file]({link})\n\n"
    )
    assert summary.count("<details>") == summary.count("</details>")


def test_an_older_download_without_readings_still_gets_its_versions(
    summarize: Any,
) -> None:
    download = _download()
    del download["data"]["raw_registers"]

    summary = summarize(download)

    assert "| Integration | `2.15.0` |" in summary
    assert "no readings of a poll" in summary


@pytest.mark.parametrize(
    "text", ("a log line", "[1, 2]", '{"data": {"domain": "hue"}}', "[" * 100_000)
)
def test_any_other_file_is_refused(tmp_path: Path, text: str) -> None:
    path = tmp_path / "file"
    path.write_text(text, encoding="utf-8")

    result = _run(path)

    assert (result.returncode, result.stdout) == (2, "")


def test_a_firmware_update_shows_what_it_changed(summarize: Any) -> None:
    def scan(firmware: str, **parts: Any) -> dict[str, Any]:
        return {"firmware_version": firmware, "words": {}, "refused": {}, **parts}

    def control_test(firmware: str, verdict: str) -> dict[str, Any]:
        feature = {"name": "battery charge", "verdict": verdict}
        return {"firmware_version": firmware, "features": [feature]}

    missing = {"100": {"count": 2, "reason": "exception code 2"}}
    summary = summarize(
        _download(
            firmware_checks={
                "scans": [
                    scan("3.0.20.54", refused=missing),
                    scan("3.0.21.24", words={"100": [1, 2]}),
                ],
                "control_tests": [
                    control_test("3.0.20.54", "followed"),
                    control_test("3.0.21.24", "not_followed"),
                ],
            }
        )
    )

    update = "**Firmware `3.0.20.54` to `3.0.21.24`:**"
    assert f"{update} `100-101` now answer." in summary
    assert (
        f"{update} `battery charge` `verdict` from `followed` to `not_followed`."
        in summary
    )


def test_a_saved_report_of_another_integration_version_is_pointed_out(
    summarize: Any,
) -> None:
    def report(version: str | None) -> dict[str, Any]:
        return {
            "firmware_version": "3.0.21.24",
            "integration_version": version,
            "created_at": "2026-10-01T12:00:00+02:00",
        }

    def summary(*versions: str | None) -> str:
        checks = {
            "scans": [report(versions[0])],
            "control_tests": [report(versions[1])],
        }
        return str(summarize(_download(firmware_checks=checks)))

    older = summary("2.14.0", "2.15.0")
    assert (
        "- **Register scan of firmware `3.0.21.24`:** made by integration `2.14.0` "
        "on `2026-10-01`, not by the running `2.15.0`." in older
    )
    assert "Control test of" not in older
    assert "Nothing unusual found" in older
    assert "Saved reports" not in summary("2.15.0", None)


def test_a_control_test_shows_the_result_to_set(summarize: Any) -> None:
    def summary(verdict: str, firmware: str, model: str = "powerocean_plus") -> str:
        checks = [
            {"key": key, "verdict": verdict}
            for key in ("reserve_charge", "reserve_floor")
        ]
        report = {
            "mode": "battery_reserve",
            "firmware_version": firmware,
            "features": [],
            "checks": checks,
        }
        reports = {"reports": {"battery_reserve": report}}
        return str(summarize(_download(inverter_model=model, control_test=reports)))

    assert (
        "- **Native Battery Reserve** does not work on the Ocean 2 Three Phase, "
        "firmware `3.0.22.23`. **New:** set `SpecialFeature.NATIVE_RESERVE: "
        'Ignored(<issue>, until="3.0.22.23")` in the `results` of '
        "`OCEAN_2_THREE_PHASE` in `models.py`."
    ) in summary("failed", "3.0.22.23", "ocean_2")
    assert "Tested features" not in summary("failed", "3.0.22.23`@x")
    # The result covers newer firmware too, but not older.
    assert "Known, see #346." in summary("passed", "3.0.23.1")
    assert 'since="3.0.21.24"' in summary("passed", "3.0.21.24")
    assert "Tested features" not in summary("skipped", "3.0.22.23")


def test_a_feature_still_ignored_on_newer_firmware_is_new(summarize: Any) -> None:
    """Otherwise every owner of the newer firmware would be asked to test it again."""

    def summary(firmware: str) -> str:
        report = {
            "mode": "battery_switch",
            "firmware_version": firmware,
            "checks": [{"key": "switch_3_charge", "verdict": "failed"}],
        }
        reports = {"reports": {"battery_switch": report}}
        return str(summarize(_download(inverter_model="ocean_2", control_test=reports)))

    assert "Known, see #295." in summary("1.0.4.70")
    assert 'NATIVE_HOLD: Ignored(<issue>, until="1.0.5.1")' in summary("1.0.5.1")
