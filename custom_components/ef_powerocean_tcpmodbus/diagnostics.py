"""Diagnostics support for EcoFlow PowerOcean Plus."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Final

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_HOST, DOMAIN
from .coordinator import EcoflowConfigEntry
from .modbus import is_shared
from .powerocean.const import CONTROL_FEATURES
from .powerocean.registers import SERIAL_NUMBER

TO_REDACT: Final = (CONF_HOST, "title", "unique_id")

# Raw readings worth having in a model report, to compare how each model fills them.
PROTOCOL_REPORT_KEYS: Final = (
    "system_modes_hex",
    "system_state_2_hex",
    "system_alerts",
    "active_control_mode",
    "device_modbus_control",
    "bms_connected",
    "grid_feed_mode",
    "feed_in_power_max_setting",
    "feed_in_power_max_effective",
    "feed_in_power_max_percent",
    "limit_inv_power",
    "limit_inv_max",
    "inverter_rated_power",
)


def redact_raw_registers(
    raw_registers: dict[int, list[int]],
) -> dict[int, list[int | None]]:
    """Return the raw reads with any word of the serial number replaced by None.

    The polls do not read it today; this keeps it out should a read ever cover it.
    """
    serial = range(SERIAL_NUMBER.address, SERIAL_NUMBER.end)
    return {
        start: [
            None if start + offset in serial else word
            for offset, word in enumerate(words)
        ]
        for start, words in raw_registers.items()
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,  # noqa: ARG001 - required by the diagnostics API
    entry: EcoflowConfigEntry,
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data

    identity = asdict(coordinator.identity)
    if identity["serial_number"] not in (None, "unknown"):
        identity["serial_number"] = identity["serial_number"][:4]

    return async_redact_data(
        {
            "entry": entry.as_dict(),
            "domain": DOMAIN,
            "inverter_model": coordinator.inverter_model,
            **identity,
            "pymodbus": coordinator.get_pymodbus_version(),
            "modbus_connection": "shared" if is_shared() else "own",
            "heartbeat_supported": coordinator.control.heartbeat_supported,
            "modbus_control_enabled": coordinator.control.enabled,
            "last_heartbeat_time": coordinator.control.last_heartbeat_time,
            "in_control": coordinator.control.in_control,
            "selected_feature": str(coordinator.control.selected_feature),
            "command_expires_at": coordinator.control.expires_at,
            "control_status": str(coordinator.control.status),
            "control_guard": (
                str(guard) if (guard := coordinator.control.active_guard) else None
            ),
            "feature_power": {
                str(feature): coordinator.control.feature_power(feature)
                for feature in CONTROL_FEATURES
            },
            "charge_limit_soc": coordinator.control.charge_limit_soc,
            "battery_reserve_soc": coordinator.control.battery_reserve_soc,
            "control_method": str(coordinator.control.method),
            "control_battery_switch": coordinator.control.battery_switch.name.lower(),
            "control_power": coordinator.control.power,
            "control_command": f"0x{coordinator.control.command:08X}",
            "unsupported_registers": sorted(coordinator.unsupported_registers),
            "has_external_meter": coordinator.has_external_meter,
            # The words the last poll read, undecoded, which the test suite's fake
            # inverter can serve again. Never the serial number.
            "raw_registers": redact_raw_registers(coordinator.raw_registers),
            # Every energy counter as published and as the device reports it.
            "energy": coordinator.energy_report,
            # The last control test run here, whatever its outcome, and the last
            # finished one of each mode, kept across restarts.
            "control_test": {
                "state": str(coordinator.control_test.state),
                "last_report": coordinator.control_test.last_report,
                "reports": coordinator.control_test.reports,
            },
            # The last register scan run here, the report to attach to an issue.
            "register_scan": {
                "state": str(coordinator.register_scan.state),
                "last_report": coordinator.register_scan.last_report,
            },
            # The reports of the current and the previous firmware, kept across
            # restarts, to compare what an update changed.
            "firmware_checks": {
                "enabled": coordinator.firmware_checks.enabled,
                "scans": coordinator.firmware_checks.scans,
                "control_tests": coordinator.firmware_checks.tests,
            },
            # The last history exported here, as the lines of a CSV file.
            "history_export": coordinator.history_export.last_report,
            # The readings each time a reading check started failing, kept across
            # restarts, so a report filed later still shows what the inverter sent.
            "reading_check_snapshots": [
                {
                    **snapshot,
                    "raw_registers": redact_raw_registers(snapshot["raw_registers"]),
                    "raw_registers_before": (
                        redact_raw_registers(before)
                        if (before := snapshot["raw_registers_before"]) is not None
                        else None
                    ),
                }
                for snapshot in coordinator.reading_check_snapshots
            ],
            "protocol_report": {
                key: (coordinator.data or {}).get(key) for key in PROTOCOL_REPORT_KEYS
            },
        },
        TO_REDACT,
    )
