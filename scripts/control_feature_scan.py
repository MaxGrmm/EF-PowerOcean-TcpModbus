#!/usr/bin/env python3
"""Test which Modbus controls an inverter supports.

Before running it, turn off Modbus Control in the integration and wait a minute,
so nothing else is commanding the inverter. Have the EcoFlow app open, battery
saver and the settings are confirmed by you there.

    uv pip install -r requirements-development.txt
    uv run python scripts/control_feature_scan.py <inverter_ip>

It takes 5 to 10 minutes. The battery charges and discharges briefly at the test
power and the inverter is handed back to the EcoFlow app at the end.

    uv run python scripts/control_feature_scan.py <inverter_ip> --reserve-probe

Instead tests the backup reserve. Set in the app, a reserve above the SOC makes the
inverter charge from the grid up to it, and one at the SOC stops it discharging.
The probe does both by writing the register (40536) under each control state, and
asks you to do the same in the app as the reference, so it finds the state the
firmware acts in, if any. Run it while the battery is covering the house.

    uv run python scripts/control_feature_scan.py <inverter_ip> --switch-probe

Instead tests the battery power switch in bits 8-9 of 40534 against today's +1 W
hold, on its own and against charge, discharge and grid commands. Asks before each
step, skips the steps the SOC leaves nothing to show, and saves a log and JSON
(--out-dir). About 90 minutes.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import IntEnum, StrEnum
from pathlib import Path
from typing import Any, Final

from pymodbus.client import ModbusTcpClient
from utils import (
    EXCEPTION_MEANINGS,
    MANIFEST,
    RegisterReader,
    const,
    core,
    models,
    render_address,
    report_device,
    telemetry,
)

ControlMode = models.ControlMode
BatterySwitch = models.BatterySwitch
Feature = models.ControlFeature
RegisterType = models.RegisterType

SETPOINT_KEYS: Final = core.SETPOINT_KEYS

# The registers sampled while testing; a small set, so a sample takes a second.
WATCHED_KEYS: Final = (
    "house_power",
    "grid_power",
    "solar_power",
    "battery_power",
    "battery_soc",
    "system_modes",
    "min_soc_limit",
    "grid_feed_mode",
    const.FEED_IN_POWER_MAX_SETTING_KEY,
    const.FEED_IN_POWER_MAX_EFFECTIVE_KEY,
    "device_led_brightness",
    "inverter_output_power",
    *SETPOINT_KEYS,
)

# The control tests, their judgement and the report are shared with the
# integration's run_control_test action, so both reach the same verdicts.
DEFAULT_TEST_POWER_W: Final = core.DEFAULT_TEST_POWER_W
MIN_TEST_POWER_W: Final = core.MIN_TEST_POWER_W
MAX_TEST_POWER_W: Final = core.MAX_TEST_POWER_W
PROBE_SETPOINT_W: Final = 500
# A 32-bit write is echoed as sent and only republished in read order a few
# seconds later, so the word order is judged on the reading after this.
WRITE_ORDER_SETTLE_S: Final = 15
SAMPLE_GAP_S: Final = 3
CONTROL_SETTLE_S: Final = core.CONTROL_SETTLE_S
RETURN_SETTLE_S: Final = core.RETURN_SETTLE_S
STATUS_BIT_WAIT_S: Final = core.STATUS_BIT_WAIT_S
HANDBACK_WAIT_S: Final = core.HANDBACK_WAIT_S
SOC_MARGIN: Final = core.SOC_MARGIN
MIN_ACHIEVABLE_W: Final = core.MIN_ACHIEVABLE_W
# The grid power above which the export counts as stopped. The inverter holds a
# zero-export limit to within a few tens of watts, not exactly.
EXPORT_STOPPED_W: Final = const.GUARD_POWER_DEADBAND_W
GRID_FEED_SETTLE_S: Final = 45
BUSY_RETRIES: Final = 3
# Illegal function, address and value: the request itself is wrong, so the device
# will refuse it again. Anything else, device busy above all, is worth retrying.
PERMANENT_CODES: Final = frozenset({1, 2, 3})

# The backup reserve probe (--reserve-probe). In the app, a reserve above the SOC
# makes the inverter charge from the grid up to it, and a reserve at the SOC stops
# it discharging. The probe asks whether a write to the register does the same,
# and under which control state, against the app doing it as the reference.
RESERVE_RAISE_PCT: Final = 10
# Grid charging to the reserve started within a minute in the app; this leaves
# margin for a setting read on a slower schedule.
RESERVE_SETTLE_S: Final = 120
# After the reserve goes back, how long to wait for the effect to end.
RESERVE_RELEASE_S: Final = 60
# Charging counts once the battery and the grid both rise this much above their
# baseline, so solar that happened to come out is not mistaken for it.
RESERVE_CHARGE_W: Final = 300.0
# The floor cases need the battery discharging at least this much to start with,
# so that it stopping is a visible change.
RESERVE_FLOOR_MIN_DISCHARGE_W: Final = 300.0
# Unmapped on every model; it held the same value as 40536 in an Ocean 2 Plus scan.
# Read alongside in case it is the copy the firmware enforces; never written.
RESERVE_SHADOW_ADDRESS: Final = 40518

# The battery power switch probe (--switch-probe). EcoFlow's Local API page lists
# bits 8-9 of 40534 as a "battery power switch", and 40632 (meant for Australia) as
# one with 0 allow both, 1 no charge, 2 no discharge, 3 neither. The probe writes
# each value and measures whether the battery obeys it as a hard limit.
SWITCH_SHIFT: Final = 8
SWITCH_MASK: Final = 0b11
# Bits 10-31 are defined on the page but their meanings are not published, so a
# control word reaching any of them is refused like bits 0-1.
CONTROL_WORD_KNOWN_BITS: Final = 0x3FF
SWITCH_REGISTER: Final = 40632
SWITCH_SAMPLE_S: Final = 2.0
SWITCH_STEP_S: Final = 300
SWITCH_REST_S: Final = 120
# Left out of a step's statistics, so the move to the new command does not count:
# the battery took 10-12 s to stop under switch 3 on a PowerOcean Plus.
SWITCH_SETTLE_S: Final = 15.0
# Hard hold: the 95th percentile of |battery power| must stay at or below this.
SWITCH_HOLD_P95_W: Final = 50.0
# A blocked direction: no power above this for longer than SWITCH_BLOCK_RUN_S.
SWITCH_BLOCK_W: Final = 50.0
SWITCH_BLOCK_RUN_S: Final = 10.0
SWITCH_BUSY_W: Final = 100.0
# A step that needs the battery to discharge runs above the first, one that needs
# it to charge below the second.
SWITCH_SOC_RANGE: Final = (30.0, 90.0)
# When step 1 asks for a load to be switched on and off, in seconds into the step.
SWITCH_LOAD_ON_S: Final = 60
SWITCH_LOAD_OFF_S: Final = 120
SWITCH_DISCHARGE_SETPOINT_W: Final = -2000
# The command the later steps hold back or let through, both ways.
SWITCH_COMMAND_W: Final = 1500
# A direction let through counts once the battery averages this much that way.
SWITCH_ALLOW_W: Final = 500.0
# A hold the command does not force needs the house and solar this far apart for
# this share of the time, or the battery would have stayed still anyway.
SWITCH_MOVING_SHARE: Final = 0.3
# Step 12: the block before a release, and how long the release is watched.
SWITCH_RELEASE_BLOCK_S: Final = 90
SWITCH_RELEASE_WATCH_S: Final = 45
# Step 6: how long the heartbeat stops, and how long it runs again after.
SWITCH_FAILSAFE_GAP_S: Final = 90
SWITCH_FAILSAFE_RESUME_S: Final = 60
SWITCH_FAILSAFE_APPLY_S: Final = 60
# Step 7: the switch alone, then the method word without it.
SWITCH_PERSIST_BEFORE_S: Final = 120
SWITCH_PERSIST_AFTER_S: Final = 180
# Unreadable System Status this many samples in a row stops the probe, since it can
# no longer see whether the system went off-grid or stopped.
SWITCH_STATUS_MISSES: Final = 3
STATUS_OFF_GRID_BIT: Final = 0
STATUS_FAULT_BIT: Final = 1
STATUS_RUNNING_BIT: Final = 2
STATUS_MANUAL_BIT: Final = 11


class Aborted(Exception):
    """Stop the scan when its preconditions are not met."""


CoreTest = core.CoreTest
CORE_TESTS: Final = core.CORE_TESTS
Verdict = core.Verdict


class ReserveEffect(StrEnum):
    """What a raised reserve is expected to make the inverter do."""

    # Reserve above the SOC: charge from the grid up to it.
    CHARGE = "charge"
    # Reserve at the SOC while discharging: stop discharging.
    FLOOR = "floor"


@dataclass(frozen=True)
class ReserveCase:
    """One way of setting the backup reserve, under one control state."""

    name: str
    effect: ReserveEffect
    # Whether the heartbeat runs and a control word is written first.
    session: bool
    # Set by the user in the app instead of written to the register: the
    # reference the register cases are judged against.
    via_app: bool = False
    method: models.ControlMode = ControlMode.DEFAULT
    # Write the control word again after the reserve, in case the firmware only
    # reads its settings on a command.
    resend_control_word: bool = False
    # Send the hold the integration's Hold battery sends, to see whether a manual
    # battery command takes precedence over the reserve.
    hold: bool = False


# Grouped by session so the heartbeat starts once, after the cases without it.
# Each control state starts with the app as its reference where there is one.
RESERVE_CASES: Final = (
    ReserveCase(
        "app, no session (reference)", ReserveEffect.CHARGE, False, via_app=True
    ),
    ReserveCase("register, no session", ReserveEffect.CHARGE, False),
    ReserveCase("register floor, no session", ReserveEffect.FLOOR, False),
    ReserveCase("register, session on default method", ReserveEffect.CHARGE, True),
    ReserveCase(
        "register, session, control word re-sent after the write",
        ReserveEffect.CHARGE,
        True,
        resend_control_word=True,
    ),
    ReserveCase("register floor, session on default method", ReserveEffect.FLOOR, True),
    ReserveCase(
        "app, session on default method", ReserveEffect.CHARGE, True, via_app=True
    ),
    ReserveCase(
        "register, session under a battery hold (method 3, +1 W)",
        ReserveEffect.CHARGE,
        True,
        method=ControlMode.BATTERY_LIMITS,
        hold=True,
    ),
)


@dataclass
class ManualResult:
    """Write result and optional app confirmation."""

    register: str
    app: str = "not asked"

    def __str__(self) -> str:
        return f"register {self.register}; app {self.app}"


@dataclass
class Report:
    write_order: str = "not tested"
    heartbeat: str = "not tested"
    manual_mode_bit: str = "not tested"
    manual_mode_bit_s: float | None = None
    grid_feed: str = "not tested"
    handback: str = "not tested"
    handback_s: float | None = None
    manual: dict[str, ManualResult | str] = field(default_factory=dict)
    controls: list[core.FeatureResult] = field(default_factory=list)
    # --reserve-probe: case name -> what the inverter did.
    reserve: dict[str, str] = field(default_factory=dict)
    # --switch-probe: step name -> what the battery did.
    switch: dict[str, str] = field(default_factory=dict)


def refusal_code(reason: str) -> int | None:
    match = re.match(r"exception code (\d+)", reason)
    return int(match.group(1)) if match else None


class Inverter:
    """Synchronous Modbus access and state for one scan."""

    def __init__(
        self,
        client: ModbusTcpClient,
        reader: RegisterReader,
        slave: int,
        model: models.InverterModel,
    ) -> None:
        self._client = client
        self._reader = reader
        self._slave = slave
        self.model = model
        self.registers = {
            key: const.REGISTERS_BY_KEY[key].for_model(model) for key in WATCHED_KEYS
        }
        self.refused: set[str] = set()
        # The integration sends 32-bit values high word first on every model. The
        # probe below checks that, and the rest of the run follows what it finds.
        self.high_word_first_writes = True
        self.last_heartbeat: float | None = None
        self.heartbeat_running = False
        self.writes = 0
        # Values to restore if a check is interrupted.
        self.pending_settings: dict[str, int] = {}
        # A reserve the user raised in the app, which only they can put back.
        self.pending_app_reserve: int | None = None
        # Whether 40632 was written, so every way out writes it back to 0.
        self.switch_register_touched = False
        # The method in the last control word written, as a switch is only taken in
        # a word that keeps it.
        self.word_method: int | None = None
        self.started = time.monotonic()

    def sample(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """Read watched registers and calculate their derived values."""
        self.keep_alive()
        raw: dict[str, Any] = {}
        for key, register in self.registers.items():
            if key in self.refused:
                continue
            value, reason = self._reader.read_value(register)
            if refusal_code(reason) in PERMANENT_CODES:
                self.refused.add(key)
            raw[key] = value
        derived = telemetry.calculate_derived_values(
            telemetry.TelemetryData.from_mapping(raw),
            calculate_solar_power=False,
            startup_voltage=self.model.traits.startup_voltage,
            reports_effective_feed_cap=self.model.traits.reports_effective_feed_cap,
        )
        return raw, derived

    def read_int(self, key: str) -> int | None:
        return self.read_int_reason(key)[0]

    def read_number(self, key: str) -> float | None:
        register = const.REGISTERS_BY_KEY[key].for_model(self.model)
        return self._reader.read_value(register)[0]

    def read_int_reason(self, key: str) -> tuple[int | None, str]:
        """Return an integer value or the reason it could not be read."""
        register = const.REGISTERS_BY_KEY[key].for_model(self.model)
        value, reason = self._reader.read_value(register)
        if value is None:
            return None, reason or "undecodable"
        return int(value), ""

    def read_words_reason(
        self, address: int, count: int
    ) -> tuple[list[int] | None, str]:
        return self._reader.read(address, count)

    def decode(self, words: list[int], register: models.RegisterDef) -> float | None:
        return self._reader.decode(words, register)

    def encode(self, value: int, data_type: RegisterType) -> list[int]:
        words = models.encode_register(value, data_type)
        return words if self.high_word_first_writes else list(reversed(words))

    def write(self, address: int, words: list[int]) -> tuple[bool, str, int | None]:
        """Write with FC6 or FC16; return success, reason, and exception code."""
        reason, code = "", None
        for attempt in range(BUSY_RETRIES):
            if attempt:
                time.sleep(1)
            self.writes += 1
            try:
                if len(words) == 1:
                    response = self._client.write_register(
                        address=address, value=words[0], device_id=self._slave
                    )
                else:
                    response = self._client.write_registers(
                        address=address, values=words, device_id=self._slave
                    )
            except Exception as error:  # a dropped connection rather than a refusal
                reason, code = str(error), None
                self._client.connect()
                continue
            if not response.isError():
                return True, "", None
            code = getattr(response, "exception_code", None)
            reason = (
                f"exception code {code}, {EXCEPTION_MEANINGS.get(code, '?')}"
                if code
                else str(response)
            )
            if code in PERMANENT_CODES:
                break
        return False, reason, code

    def write_value(self, key: str, value: int) -> tuple[bool, str, int | None]:
        register = const.REGISTERS_BY_KEY[key].for_model(self.model)
        address = register.write_address or register.address
        return self.write(address, self.encode(value, register.data_type))

    def write_control_word(self, value: int) -> tuple[bool, str, int | None]:
        if value & const.CONTROL_COMMAND_UNSAFE_BITS:
            raise Aborted(f"Refusing control word 0x{value:08X}: unsafe or unknown bit")
        result = self.write(
            const.CONTROL_COMMAND_REGISTER, self.encode(value, RegisterType.UINT32)
        )
        if result[0]:
            self.word_method = value >> const.CONTROL_COMMAND_METHOD_SHIFT & (
                const.CONTROL_COMMAND_METHOD_MASK
            )
        return result

    def heartbeat(self) -> tuple[bool, str, int | None]:
        sent_at = time.monotonic()
        result = self.write(const.HEARTBEAT_REGISTER, [const.HEARTBEAT_VALUE])
        if result[0]:
            self.last_heartbeat = sent_at
        return result

    def keep_alive(self) -> None:
        """Send a heartbeat when its interval has elapsed."""
        if not self.heartbeat_running:
            return
        age = (
            float("inf")
            if self.last_heartbeat is None
            else time.monotonic() - self.last_heartbeat
        )
        if age >= const.HEARTBEAT_INTERVAL_S:
            self.heartbeat()

    def ensure_fresh(self) -> None:
        """Send a heartbeat before a command if the last one is too old."""
        if not self.heartbeat_running:
            return
        if (
            self.last_heartbeat is None
            or time.monotonic() - self.last_heartbeat > const.HEARTBEAT_REUSE_S
        ):
            self.heartbeat()

    def wait(self, seconds: float) -> None:
        """Wait in short intervals so the heartbeat stays current."""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            time.sleep(min(1.0, left))
            self.keep_alive()

    def elapsed(self) -> str:
        seconds = int(time.monotonic() - self.started)
        return f"{seconds // 60}:{seconds % 60:02d}"


compose_control_word = core.compose_control_word


def fmt_power(value: Any) -> str:
    return "     -" if value is None else f"{value:>+6.0f}"


def sample_line(inverter: Inverter, raw: dict, derived: dict, note: str = "") -> str:
    soc = raw.get("battery_soc")
    control = derived.get("device_modbus_control")
    return (
        f"    [{inverter.elapsed()}] battery {fmt_power(raw.get('battery_power'))} W"
        f"  grid {fmt_power(raw.get('grid_power'))} W"
        f"  solar {fmt_power(raw.get('solar_power'))} W"
        f"  inverter {fmt_power(raw.get('inverter_output_power'))} W"
        f"  soc {'-' if soc is None else f'{soc:.0f}'}%"
        f"  method {derived.get('active_control_mode', '-')}"
        f"  modbus {'-' if control is None else ('on' if control else 'off')}"
        + (f"  {note}" if note else "")
    )


def preflight(inverter: Inverter, force: bool) -> tuple[dict, dict]:
    """Check telemetry and control status before writing anything."""
    print("== Before writing anything ==")
    raw, derived = inverter.sample()
    print(sample_line(inverter, raw, derived))
    if raw.get("system_modes") is None:
        raise Aborted(
            "System Status (40530) is unreadable, so the test could not see what "
            "the inverter does. Run the register scan first."
        )
    if all(not raw.get(key) for key in ("battery_power", "grid_power", "battery_soc")):
        raise Aborted(
            "Power and SOC all read zero, the signature of Modbus TCP being off "
            "in the EcoFlow app."
        )

    busy = derived.get("device_modbus_control") or derived.get(
        "active_control_mode"
    ) not in (str(ControlMode.DEFAULT), None)
    if busy:
        message = (
            "Another controller is active. Turn off Modbus Control in Home "
            "Assistant, wait a minute, then try again."
        )
        if not force:
            raise Aborted(message)
        print(f"  Warning: {message} Continuing because --force was set.")
    else:
        print("  No other controller is active.")
    print()
    return raw, derived


def test_write_order(inverter: Inverter, report: Report) -> None:
    """Probe 32-bit word order before taking control; the probe setpoint is inactive."""
    print("== 32-bit write word order ==")
    key = "battery_power_setpoint"
    register = const.REGISTERS_BY_KEY[key].for_model(inverter.model)
    original = inverter.read_int(key)
    print(f"  {key} at {render_address(register.address)} holds {original}")

    sent = models.encode_register(PROBE_SETPOINT_W, RegisterType.INT32)
    ok, reason, _ = inverter.write(register.address, sent)
    if not ok:
        report.write_order = f"untested, the setpoint write was refused ({reason})"
        print(f"  Write refused: {reason or 'no response'}\n")
        return

    print(
        f"  Sent {PROBE_SETPOINT_W} W as {[f'0x{w:04X}' for w in sent]} "
        f"(high word first); checking readback for {WRITE_ORDER_SETTLE_S}s"
    )
    readings: list[int | None] = []
    end = time.monotonic() + WRITE_ORDER_SETTLE_S
    while time.monotonic() < end:
        readings.append(inverter.read_int(key))
        time.sleep(2)
    settled = inverter.read_int(key)
    readings.append(settled)
    print(f"  Readback: {' -> '.join(str(r) for r in dict.fromkeys(readings))}")

    if settled == PROBE_SETPOINT_W:
        report.write_order = "high word first, as the integration sends"
        inverter.high_word_first_writes = True
    elif settled == PROBE_SETPOINT_W << 16:
        report.write_order = (
            "LOW word first: the integration's writes arrive 65536x too large"
        )
        inverter.high_word_first_writes = False
    else:
        report.write_order = f"unclear, read back {settled} after writing 500"
    print(f"  Result: {report.write_order}")

    restore = original if original is not None else 0
    ok, reason, _ = inverter.write_value(key, restore)
    print(
        f"  restored {restore}"
        + ("" if ok else f" FAILED ({reason or 'no answer'})")
        + "\n"
    )


def wait_for(
    inverter: Inverter, check: Callable[[dict], bool | None], seconds: float
) -> float | None:
    """Wait for a condition to pass, returning elapsed seconds or None."""
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        _, derived = inverter.sample()
        if check(derived):
            return time.monotonic() - start
        inverter.wait(1.5)
    return None


def ask_app(question: str) -> str:
    """Record what the user sees in the EcoFlow app."""
    while True:
        try:
            answer = input(f"  {question} [y]es / [n]o / [c]an't see: ")
        except EOFError:
            return "no answer"
        answer = answer.strip().lower()
        if answer in ("y", "yes"):
            return "confirmed"
        if answer in ("n", "no"):
            return "NOT confirmed"
        if answer in ("c", "cant", "can't", "cannot"):
            return "not visible"


def test_battery_saver(
    inverter: Inverter, report: Report, saver: bool, manual: bool
) -> None:
    """Toggle the saver bit before the heartbeat, then restore its original value."""
    print("== Battery saver (control word bit 3), without the heartbeat ==")
    toggled = not saver
    word = compose_control_word(ControlMode.DEFAULT, toggled)
    ok, reason, _ = inverter.write_control_word(word)
    if not ok:
        report.manual["battery saver"] = f"control word refused ({reason})"
        print(f"  control word 0x{word:08X} refused: {reason}\n")
        return
    state = "ON" if toggled else "OFF"
    print(f"  Battery saver: {state} (control word 0x{word:08X})")
    took = wait_for(
        inverter,
        lambda d: d.get("battery_saver_mode_ena") == toggled,
        STATUS_BIT_WAIT_S,
    )
    result = ManualResult(
        f"status bit 3 followed after {took:.0f}s"
        if took is not None
        else f"status bit 3 unchanged after {STATUS_BIT_WAIT_S}s"
    )
    print(f"  {result.register}")
    if manual:
        result.app = ask_app(f"Does the app show battery saver {state}?")
    report.manual["battery saver"] = result

    inverter.write_control_word(compose_control_word(ControlMode.DEFAULT, saver))
    back = wait_for(
        inverter,
        lambda d: d.get("battery_saver_mode_ena") == saver,
        STATUS_BIT_WAIT_S,
    )
    print(
        f"  restored battery saver {'ON' if saver else 'OFF'}"
        + ("" if back is not None or took is None else ", status bit not back yet")
        + "\n"
    )


@dataclass(frozen=True)
class SettingChange:
    key: str
    app_label: str
    choose: Callable[[int, dict], tuple[int | None, str]]


def _led_value(current: int, _raw: dict) -> tuple[int | None, str]:
    return (20 if current >= 60 else 100), ""


def _reserve_value(current: int, raw: dict) -> tuple[int | None, str]:
    # Raise only when SOC leaves room; avoid zero, which the app may reject.
    soc = raw.get("battery_soc")
    if soc is not None and current + 5 <= soc - SOC_MARGIN:
        return current + 5, ""
    if current >= 10:
        return current - 5, ""
    return None, "the reserve can neither go down nor safely up"


SETTING_CHANGES: Final = (
    SettingChange("device_led_brightness", "LED brightness", _led_value),
    SettingChange("min_soc_limit", "backup reserve / minimum SOC", _reserve_value),
)

FEED_MODE_NAMES: Final = {
    mode.register_value: str(mode) for mode in models.GridFeedMode
}


def render_setting(key: str, value: int | None) -> str:
    if key == "grid_feed_mode" and value is not None:
        return f"{value} ({FEED_MODE_NAMES.get(value, '?')})"
    unit = {"device_led_brightness": " %", "min_soc_limit": " %"}.get(key, " W")
    return f"{value if value is None else int(value)}{unit}"


def test_settings(inverter: Inverter, report: Report, manual: bool) -> None:
    """Change and restore settings before the heartbeat; ask for app confirmation."""
    print("== Settings, without the heartbeat ==")
    raw, _ = inverter.sample()
    for change in SETTING_CHANGES:
        key = change.key
        register = const.REGISTERS_BY_KEY[key].for_model(inverter.model)
        is_wide = register.data_type is not RegisterType.UINT16
        current = inverter.read_int(key)
        print(f"  {change.app_label} at {render_address(register.address)}")
        if current is None:
            report.manual[key] = "unreadable, skipped"
            print("    Unreadable; skipped.")
            continue
        if is_wide and report.write_order.startswith(("unclear", "untested")):
            report.manual[key] = "skipped, the write word order is unknown"
            print("    Write order unknown; skipped.")
            continue
        target, why = change.choose(current, raw)
        if target is None:
            report.manual[key] = f"skipped, {why}"
            print(f"    Skipped: {why}.")
            continue

        inverter.pending_settings[key] = current
        ok, reason, _ = inverter.write_value(key, target)
        if not ok:
            del inverter.pending_settings[key]
            report.manual[key] = f"write refused ({reason})"
            print(f"    Write refused: {reason}")
            continue
        inverter.wait(WRITE_ORDER_SETTLE_S if is_wide else 3)
        after = inverter.read_int(key)
        result = ManualResult(
            f"reads back {render_setting(key, after)}"
            + ("" if after == target else f", not {render_setting(key, target)}")
        )
        print(
            f"    {render_setting(key, current)} -> {render_setting(key, target)}, "
            f"{result.register}"
        )
        if manual:
            result.app = ask_app(
                f"Does the app show {change.app_label} "
                f"{render_setting(key, target)}? Refresh the page first."
            )
        report.manual[key] = result

        ok, reason, _ = inverter.write_value(key, current)
        if ok:
            del inverter.pending_settings[key]
        inverter.wait(WRITE_ORDER_SETTLE_S if is_wide else 2)
        restored = inverter.read_int(key)
        print(
            f"    restored {render_setting(key, current)}"
            + (
                ""
                if ok and restored == current
                else f"; restore failed (readback: {restored})"
            )
        )
    print(
        "  These settings may not appear in the app. 'Can't see' is a valid answer.\n"
    )


def take_control(inverter: Inverter, report: Report) -> bool:
    print("== Modbus control authority ==")
    ok, reason, code = inverter.heartbeat()
    if not ok:
        unsupported = code in PERMANENT_CODES
        report.heartbeat = (
            f"refused as invalid ({reason}): commands would be stored, never acted on"
            if unsupported
            else f"failed ({reason})"
        )
        print(f"  heartbeat {render_address(const.HEARTBEAT_REGISTER)}: {reason}\n")
        return False
    inverter.heartbeat_running = True
    report.heartbeat = "accepted"
    print(f"  heartbeat {render_address(const.HEARTBEAT_REGISTER)} accepted")
    took = wait_for(
        inverter, lambda d: d.get("device_modbus_control"), STATUS_BIT_WAIT_S
    )
    report.manual_mode_bit_s = None if took is None else round(took, 1)
    report.manual_mode_bit = (
        f"set {took:.0f}s after the first heartbeat"
        if took is not None
        else f"not set within {STATUS_BIT_WAIT_S}s"
    )
    print(f"  Manual Mode Status (bit 11): {report.manual_mode_bit}\n")
    return True


def send(inverter: Inverter, test: CoreTest, power: float, saver: bool) -> str:
    """Write the setpoint, then the control word."""
    inverter.ensure_fresh()
    ok, reason, _ = inverter.write_value(test.setpoint_key, round(power) * test.sign)
    if not ok:
        return f"setpoint write refused ({reason})"
    ok, reason, _ = inverter.write_control_word(
        compose_control_word(test.method, saver)
    )
    if not ok:
        return f"control word refused ({reason})"
    return ""


def return_to_default(inverter: Inverter, saver: bool) -> None:
    """Clear the setpoints and select the default method."""
    inverter.ensure_fresh()
    for key in SETPOINT_KEYS:
        if key not in inverter.refused:
            inverter.write_value(key, 0)
    inverter.write_control_word(compose_control_word(ControlMode.DEFAULT, saver))


measure = core.measure
skip_reason = core.skip_reason
judge_modes = core.judge_modes
tolerance = core.tolerance


def achievable_power(test: CoreTest, raw: dict, derived: dict) -> float | None:
    """Return the largest feed target the export cap allows, if it caps one."""
    return core.achievable_power(test, {**raw, **derived})


def observe(
    inverter: Inverter, test: CoreTest, signed_target: float, reserve: float
) -> tuple[
    float | None,
    list[float],
    models.ControlStatus | None,
    list[tuple[float, str]],
    list[dict[str, Any]],
]:
    """Sample until active for three polls.

    Return the time that took, the readings, the last status, the methods reported
    and the trace the report keeps.
    """
    start = time.monotonic()
    measured: list[float] = []
    modes: list[tuple[float, str]] = []
    samples: list[dict[str, Any]] = []
    streak, state = 0, None
    inverter.wait(SAMPLE_GAP_S)
    while time.monotonic() - start < CONTROL_SETTLE_S:
        raw, derived = inverter.sample()
        elapsed = time.monotonic() - start
        value, _ = measure(test, raw)
        soc = raw.get("battery_soc")
        state = models.deviation_state(
            signed_target=signed_target,
            measured=value,
            soc=None if soc is None else float(soc),
            min_soc=reserve,
            battery=None
            if (battery := raw.get("battery_power")) is None
            else float(battery),
        )
        modes.append((elapsed, str(derived.get("active_control_mode"))))
        samples.append(core.trace_sample(elapsed, {**raw, **derived}))
        if value is not None:
            measured.append(value)
        print(sample_line(inverter, raw, derived, str(state)))
        streak = streak + 1 if state is models.ControlStatus.ACTIVE else 0
        if streak >= const.CONTROL_STATUS_DAMPING_POLLS:
            return time.monotonic() - start, measured, state, modes, samples
        inverter.wait(SAMPLE_GAP_S)
    return None, measured, state, modes, samples


def test_control(
    inverter: Inverter, report: Report, test: CoreTest, power: float, saver: bool
) -> None:
    print(f"== {test.name}: method {test.method}, {test.setpoint_key} ==")
    raw, derived = inverter.sample()
    plan, reason = core.plan_test(test, {**raw, **derived}, power)
    if plan is None:
        report.controls.append(
            core.FeatureResult.for_test(test, Verdict.SKIPPED, reason)
        )
        print(f"  Skipped: {reason}.\n")
        return
    signed_target = plan.signed_target(test)
    print(
        f"  Target: {test.measure_key} {signed_target:+.0f} W "
        f"(before: {fmt_power(plan.baseline).strip()} W)"
    )

    if failure := send(inverter, test, plan.power, saver):
        report.controls.append(
            core.FeatureResult.for_test(test, Verdict.WRITE_REFUSED, failure)
        )
        print(f"  Write refused: {failure}\n")
        return_to_default(inverter, saver)
        return

    reserve = float(raw.get("min_soc_limit") or 0)
    took, measured, state, modes, samples = observe(
        inverter, test, signed_target, reserve
    )
    verdict, detail, achieved = core.judge(test, plan, took, state, measured)
    method_ok, mode_report = judge_modes(str(test.method), modes)
    result = core.FeatureResult(
        test.name,
        str(test.method),
        test.setpoint_key,
        test.measure_key,
        verdict,
        detail,
        target_w=signed_target,
        baseline_w=plan.baseline,
        achieved_w=None if achieved is None else round(achieved, 1),
        settle_s=None if took is None else round(took, 1),
        method_reported=method_ok,
        status_report=mode_report,
        samples=samples,
    )
    print(
        f"  Result: {result.verdict.label}"
        + (f" after {took:.0f}s" if result.settle_s is not None else "")
        + (f", {result.detail}" if result.detail else "")
    )
    print(f"  Status: {result.status_report}")

    return_to_default(inverter, saver)
    inverter.wait(RETURN_SETTLE_S)
    _, derived = inverter.sample()
    back = str(derived.get("active_control_mode"))
    if back != str(ControlMode.DEFAULT):
        result.status_report += (
            f"; still reports {back} {RETURN_SETTLE_S}s after default"
        )
    print(f"  Default method restored; status: {back}\n")
    report.controls.append(result)


# Held by the battery power switch, the battery stays within this of 0 W once it has
# stopped, which takes 10-12 s; the first quarter of the settle time is left out.
SWITCH_HOLD_TOLERANCE_W: Final = 50.0
# Moving less than this under self-consumption, a battery would look held anyway.
SWITCH_HOLD_MIN_BATTERY_W: Final = 200.0


def test_hold_switch(inverter: Inverter, report: Report, saver: bool) -> None:
    """Hold the battery with bits 8-9 of 40534 the way the integration does.

    The default method goes out in a word of its own, then the same word with the
    switch, since the switch is ignored in the same word as a new method. Run while
    the battery moves under self-consumption, so a hold shows.
    """
    name = "battery hold switch"
    method = ControlMode.DEFAULT
    print(f"== {name}: method {method}, switch {BatterySwitch.HOLD.name} ==")
    raw, _ = inverter.sample()
    baseline = raw.get("battery_power")

    def result(verdict: Verdict, detail: str, **extra: Any) -> None:
        report.controls.append(
            core.FeatureResult(
                name,
                str(method),
                "",
                "battery_power",
                verdict,
                detail,
                target_w=0.0,
                baseline_w=baseline,
                **extra,
            )
        )
        print(f"  Result: {verdict.label}, {detail}\n")

    if baseline is None or abs(float(baseline)) < SWITCH_HOLD_MIN_BATTERY_W:
        result(
            Verdict.SKIPPED,
            f"the battery moves less than {SWITCH_HOLD_MIN_BATTERY_W:.0f} W on its own",
        )
        return

    switch_word = compose_control_word(method, saver) | (
        BatterySwitch.HOLD << const.CONTROL_COMMAND_SWITCH_SHIFT
    )
    for word in (compose_control_word(method, saver), switch_word):
        ok, reason, _ = inverter.write_control_word(word)
        if not ok:
            return_to_default(inverter, saver)
            result(Verdict.WRITE_REFUSED, f"control word refused ({reason})")
            return

    start = time.monotonic()
    samples: list[dict[str, Any]] = []
    held: list[float] = []
    while (elapsed := time.monotonic() - start) < CONTROL_SETTLE_S:
        inverter.wait(SAMPLE_GAP_S)
        raw, derived = inverter.sample()
        samples.append(core.trace_sample(elapsed, {**raw, **derived}))
        print(sample_line(inverter, raw, derived))
        battery = raw.get("battery_power")
        if battery is not None and elapsed >= CONTROL_SETTLE_S / 4:
            held.append(abs(float(battery)))
    # Lifted on the default method, as the integration does.
    return_to_default(inverter, saver)

    if not held:
        result(Verdict.INCONCLUSIVE, "no battery readings", samples=samples)
        return
    worst = max(held)
    verdict = (
        Verdict.FOLLOWED if worst <= SWITCH_HOLD_TOLERANCE_W else Verdict.NOT_FOLLOWED
    )
    result(
        verdict,
        f"battery within {worst:.0f} W of 0 W, {SWITCH_HOLD_TOLERANCE_W:.0f} W allowed",
        achieved_w=round(statistics.fmean(held), 1),
        samples=samples,
    )
    inverter.wait(RETURN_SETTLE_S)


def watch_grid(
    inverter: Inverter,
    check: Callable[[float], bool],
    seconds: float,
    since: float | None = None,
) -> tuple[float | None, float | None, dict]:
    """Wait for three passing grid samples; return elapsed time and the last reading."""
    start = since if since is not None else time.monotonic()
    # Skip the first gap to avoid judging a pre-command reading.
    inverter.wait(SAMPLE_GAP_S)
    streak, grid, raw = 0, None, {}
    while time.monotonic() - start < seconds:
        raw, derived = inverter.sample()
        grid = raw.get("grid_power")
        passed = grid is not None and check(float(grid))
        print(sample_line(inverter, raw, derived, "ok" if passed else ""))
        streak = streak + 1 if passed else 0
        if streak >= const.CONTROL_STATUS_DAMPING_POLLS:
            return time.monotonic() - start, grid, raw
        inverter.wait(SAMPLE_GAP_S)
    return None, grid, raw


def write_setting_like_integration(inverter: Inverter, key: str, value: int) -> str:
    """Write a setting and accept either the echoed words or decoded readback."""
    register = const.REGISTERS_BY_KEY[key].for_model(inverter.model)
    words = inverter.encode(value, register.data_type)
    ok, reason, _ = inverter.write(register.write_address or register.address, words)
    if not ok:
        return f"{key} write refused ({reason})"
    readback, reason = inverter.read_words_reason(register.address, register.size)
    if readback is None:
        return f"{key} read-back right after the write failed ({reason})"
    decoded = inverter.decode(readback, register)
    if readback != words and (decoded is None or int(decoded) != value):
        return f"{key} read back {decoded} right after writing {value}"
    return ""


def check_settled(inverter: Inverter, key: str, value: int, written: float) -> str:
    """Check the value after the inverter republishes 32-bit words in read order."""
    inverter.wait(WRITE_ORDER_SETTLE_S - (time.monotonic() - written))
    after, reason = inverter.read_int_reason(key)
    if after == value:
        return ""
    return f"{key} reads {after if after is not None else reason} later, not {value}"


def choose_model(
    requested: str | None, detected: models.InverterModel | None
) -> models.InverterModel:
    """Return the model to test as; an unknown one is never written to."""
    if requested:
        return models.InverterModel(requested)
    if detected is not None:
        return detected
    raise Aborted(
        "The model is not recognised. Writing to an unknown map is unsafe; "
        "pass --model to say which one to test as."
    )


def test_grid_feed(
    inverter: Inverter, report: Report, power: float, saver: bool
) -> None:
    """Stop an export, then restore its cap and mode in the integration's order."""
    print("== Grid feed switch: stop and restore the export ==")
    export = next(test for test in CORE_TESTS if test.name == "grid feed")
    raw, derived = inverter.sample()
    mode = derived.get("grid_feed_mode")
    raw_mode = raw.get("grid_feed_mode")
    cap = raw.get(const.FEED_IN_POWER_MAX_SETTING_KEY)

    def skip(reason: str) -> None:
        report.grid_feed = f"skipped, {reason}"
        print(f"  Skipped: {reason}.\n")

    if mode is None or raw_mode is None or cap is None:
        skip("the feed-in mode or cap is unreadable")
        return
    if not mode.switchable:
        skip(f"the feed-in mode is {mode}, which the switch leaves alone")
        return
    if mode is models.GridFeedMode.LIMITED and cap < MIN_ACHIEVABLE_W:
        skip(f"the export is already capped at {cap:.0f} W")
        return
    if report.write_order.startswith(("unclear", "untested")):
        skip("the write word order is unknown")
        return
    if reason := skip_reason(export, raw):
        skip(reason)
        return
    limit = achievable_power(export, raw, derived)
    if limit is not None:
        power = min(power, limit)
    original_mode, original_cap = int(raw_mode), int(cap)
    print(f"  Feed-in mode: {mode}; cap: {original_cap} W")

    print(f"  Set export target to {power:.0f} W")
    if failure := send(inverter, export, power, saver):
        return_to_default(inverter, saver)
        skip(failure)
        return
    took, grid, _ = watch_grid(
        inverter,
        lambda grid: abs(grid + power) <= tolerance(power),
        CONTROL_SETTLE_S,
    )
    if took is None:
        return_to_default(inverter, saver)
        skip(f"no export to stop, the grid stayed at {fmt_power(grid).strip()} W")
        return

    print("  Stopping export (limited mode, 0 W cap)")
    inverter.ensure_fresh()
    limited = models.GridFeedMode.LIMITED.register_value
    inverter.pending_settings["grid_feed_mode"] = original_mode
    inverter.pending_settings[const.FEED_IN_POWER_MAX_SETTING_KEY] = original_cap
    switched_off = time.monotonic()
    problems = [
        problem
        for problem in (
            write_setting_like_integration(inverter, "grid_feed_mode", limited),
            write_setting_like_integration(
                inverter, const.FEED_IN_POWER_MAX_SETTING_KEY, 0
            ),
        )
        if problem
    ]
    stopped, grid_off, raw_off = watch_grid(
        inverter,
        lambda grid: grid >= -EXPORT_STOPPED_W,
        GRID_FEED_SETTLE_S,
        since=switched_off,
    )
    effective = raw_off.get(const.FEED_IN_POWER_MAX_EFFECTIVE_KEY)
    # By now the 32-bit cap has been republished in read order.
    problems += filter(
        None,
        (
            check_settled(inverter, "grid_feed_mode", limited, switched_off),
            check_settled(
                inverter, const.FEED_IN_POWER_MAX_SETTING_KEY, 0, switched_off
            ),
        ),
    )

    print("  Restoring export (cap, then mode)")
    inverter.ensure_fresh()
    switched_on = time.monotonic()
    restores = (
        (const.FEED_IN_POWER_MAX_SETTING_KEY, original_cap),
        ("grid_feed_mode", original_mode),
    )
    for key, value in restores:
        if problem := write_setting_like_integration(inverter, key, value):
            problems.append(problem)
    resumed, grid_on, _ = watch_grid(
        inverter,
        lambda grid: abs(grid + power) <= tolerance(power),
        GRID_FEED_SETTLE_S,
        since=switched_on,
    )
    for key, value in restores:
        if problem := check_settled(inverter, key, value, switched_on):
            problems.append(problem)
        else:
            del inverter.pending_settings[key]
    return_to_default(inverter, saver)

    parts = [
        f"stopped, the grid at {fmt_power(grid_off).strip()} W after {stopped:.0f}s"
        if stopped is not None
        else f"NOT stopped, the grid still at {fmt_power(grid_off).strip()} W after "
        f"{GRID_FEED_SETTLE_S}s",
        f"resumed after {resumed:.0f}s"
        if resumed is not None
        else f"NOT resumed, the grid at {fmt_power(grid_on).strip()} W after "
        f"{GRID_FEED_SETTLE_S}s",
    ]
    # Only where 40609 is known to carry the cap; elsewhere it reads 0 regardless.
    if effective is not None and inverter.model.traits.reports_effective_feed_cap:
        parts.append(f"effective cap (40609) read {effective:.0f} W while off")
    parts += problems
    report.grid_feed = "; ".join(parts)
    print(f"  Result: {report.grid_feed}\n")


def read_shadow(inverter: Inverter) -> str:
    """Read the unmapped word beside the reserve, if the model answers for it."""
    words, _ = inverter.read_words_reason(RESERVE_SHADOW_ADDRESS, 1)
    if words is None:
        return ""
    return f"{render_address(RESERVE_SHADOW_ADDRESS)}={words[0]}"


def reserve_target(case: ReserveCase, raw: dict) -> tuple[int | None, str]:
    """Return the reserve the case sets, or why it cannot run now."""
    soc = raw.get("battery_soc")
    battery = raw.get("battery_power")
    if soc is None or battery is None:
        return None, "the SOC or battery power is unreadable"
    if case.effect is ReserveEffect.FLOOR:
        if float(battery) > -RESERVE_FLOOR_MIN_DISCHARGE_W:
            return None, (
                f"the battery is not discharging (at {battery:+.0f} W), so there is "
                "nothing for the floor to stop; run it when the battery covers the "
                "house"
            )
        # At the SOC, not above it, so the floor is tested without asking for a
        # charge as well.
        return int(soc), ""
    target = int(soc) + RESERVE_RAISE_PCT
    if target > models.BATTERY_FULL_SOC - SOC_MARGIN:
        return None, f"battery at {soc:.0f}%, no room to raise the reserve above it"
    return target, ""


def reserve_acted(effect: ReserveEffect, baseline: dict, raw: dict) -> bool:
    """Whether the sample shows the inverter doing what the reserve asks."""
    battery, grid = raw.get("battery_power"), raw.get("grid_power")
    if battery is None or grid is None:
        return False
    base_battery = float(baseline.get("battery_power") or 0)
    if effect is ReserveEffect.FLOOR:
        return float(battery) >= -const.GUARD_POWER_DEADBAND_W
    base_grid = float(baseline.get("grid_power") or 0)
    return (
        float(battery) - base_battery >= RESERVE_CHARGE_W
        and float(grid) - base_grid >= RESERVE_CHARGE_W
    )


def watch_reserve(
    inverter: Inverter,
    effect: ReserveEffect,
    baseline: dict,
    seconds: float,
    *,
    expect: bool,
) -> tuple[float | None, dict]:
    """Wait until the effect shows (or, with expect=False, has ended).

    Returns the seconds it took, or None, and the last sample.
    """
    start = time.monotonic()
    streak, raw = 0, {}
    inverter.wait(SAMPLE_GAP_S)
    while time.monotonic() - start < seconds:
        raw, derived = inverter.sample()
        acted = reserve_acted(effect, baseline, raw)
        reserve = raw.get("min_soc_limit")
        note = "  ".join(
            filter(
                None,
                (
                    f"reserve {render_setting('min_soc_limit', reserve)}"
                    if reserve is not None
                    else "",
                    read_shadow(inverter),
                    (
                        "charging from grid"
                        if effect is ReserveEffect.CHARGE
                        else "discharge stopped"
                    )
                    if acted
                    else "",
                ),
            )
        )
        print(sample_line(inverter, raw, derived, note))
        streak = streak + 1 if acted == expect else 0
        if streak >= const.CONTROL_STATUS_DAMPING_POLLS:
            return time.monotonic() - start, raw
        inverter.wait(SAMPLE_GAP_S)
    return None, raw


def enter_case(inverter: Inverter, case: ReserveCase, saver: bool) -> str:
    """Put the inverter in the case's control state; return a failure reason."""
    if not case.session:
        return ""
    inverter.ensure_fresh()
    if case.hold:
        ok, reason, _ = inverter.write_value(
            "battery_power_setpoint", int(const.HOLD_SETPOINT_W)
        )
        if not ok:
            return f"hold setpoint refused ({reason})"
    ok, reason, _ = inverter.write_control_word(
        compose_control_word(case.method, saver)
    )
    return "" if ok else f"control word refused ({reason})"


@contextmanager
def heartbeat_in_background(inverter: Inverter) -> Iterator[None]:
    """Keep the heartbeat going while the main thread waits on the user.

    Only safe while the main thread does no Modbus traffic of its own, which holds
    for a blocking input().
    """
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(1.0):
            inverter.keep_alive()

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def ask_app_change(inverter: Inverter, instruction: str) -> bool:
    """Ask the user to make a change in the app; False if they skip it."""
    print(f"  >>> {instruction}")
    try:
        with heartbeat_in_background(inverter):
            answer = input("      Press Enter once the app shows it, or s to skip: ")
    except EOFError:
        return False
    return answer.strip().lower() not in ("s", "skip")


def set_reserve(
    inverter: Inverter, case: ReserveCase, value: int, *, restoring: bool
) -> str:
    """Set the reserve the way the case does; return why it failed, if it did."""
    if case.via_app:
        verb = "back to" if restoring else "to"
        if not ask_app_change(
            inverter, f"In the EcoFlow app, set the backup reserve {verb} {value}%."
        ):
            return "skipped in the app"
        inverter.pending_app_reserve = None if restoring else value
        return ""
    ok, reason, _ = inverter.write_value("min_soc_limit", value)
    if not ok:
        return f"write refused ({reason})"
    if restoring:
        inverter.pending_settings.pop("min_soc_limit", None)
    return ""


def probe_reserve_case(
    inverter: Inverter,
    report: Report,
    case: ReserveCase,
    original: int,
    saver: bool,
    manual: bool,
) -> None:
    key = "min_soc_limit"
    print(f"== Backup reserve: {case.name} ==")
    if case.via_app and not manual:
        report.reserve[case.name] = "skipped, needs the app (no --skip-manual)"
        print("  Skipped: needs a change in the app.\n")
        return
    if failure := enter_case(inverter, case, saver):
        report.reserve[case.name] = failure
        print(f"  {failure}\n")
        return
    if case.session:
        inverter.wait(RETURN_SETTLE_S)
    baseline, derived = inverter.sample()
    print(sample_line(inverter, baseline, derived, "before"))
    target, why = reserve_target(case, baseline)
    if target is None:
        report.reserve[case.name] = f"skipped, {why}"
        print(f"  Skipped: {why}.\n")
        return

    # Any cleanup puts a written reserve back; one set in the app is left to the user.
    if not case.via_app:
        inverter.pending_settings[key] = original
    if failure := set_reserve(inverter, case, target, restoring=False):
        if not case.via_app:
            inverter.pending_settings.pop(key, None)
        report.reserve[case.name] = failure
        print(f"  {failure}\n")
        return
    if case.resend_control_word:
        inverter.ensure_fresh()
        inverter.write_control_word(compose_control_word(case.method, saver))
    readback = inverter.read_int(key)
    goal = (
        "grid charging"
        if case.effect is ReserveEffect.CHARGE
        else "the discharge to stop"
    )
    print(
        f"  Reserve {original}% -> {target}%, register reads {readback}%; "
        f"watching {RESERVE_SETTLE_S}s for {goal}"
    )
    took, last = watch_reserve(
        inverter, case.effect, baseline, RESERVE_SETTLE_S, expect=True
    )
    power = (
        f"battery {fmt_power(last.get('battery_power')).strip()} W, "
        f"grid {fmt_power(last.get('grid_power')).strip()} W"
    )
    acted = (
        "CHARGED from the grid"
        if case.effect is ReserveEffect.CHARGE
        else ("STOPPED discharging")
    )
    verdict = (
        f"{acted} after {took:.0f}s, {power}"
        if took is not None
        else f"NOT acted on within {RESERVE_SETTLE_S}s, {power}"
    )
    if readback != target:
        verdict += f"; register read {readback}%, not {target}%"
    report.reserve[case.name] = verdict
    print(f"  Result: {verdict}")

    if failure := set_reserve(inverter, case, original, restoring=True):
        print(f"  Could not put the reserve back: {failure}")
    if case.session:
        return_to_default(inverter, saver)
    after = inverter.read_int(key)
    print(f"  Reserve back to {original}%, register reads {after}%")
    if took is not None:
        ended, _ = watch_reserve(
            inverter, case.effect, baseline, RESERVE_RELEASE_S, expect=False
        )
        print(
            f"  Effect ended after {ended:.0f}s"
            if ended is not None
            else f"  Effect still going {RESERVE_RELEASE_S}s later"
        )
    print()


def probe_reserve_persistence(
    inverter: Inverter, report: Report, original: int, saver: bool
) -> None:
    """Write the reserve in a session and see what the register holds after it ends."""
    key = "min_soc_limit"
    label = "register value after the session ends"
    print(f"== Backup reserve: {label} ==")
    if not inverter.heartbeat_running:
        report.reserve[label] = "skipped, no session"
        print("  Skipped: no session.\n")
        return
    probe = original + 1 if original < 99 else original - 1
    inverter.ensure_fresh()
    inverter.pending_settings[key] = original
    ok, reason, _ = inverter.write_value(key, probe)
    if not ok:
        del inverter.pending_settings[key]
        report.reserve[label] = f"write refused ({reason})"
        print(f"  Write refused: {reason}\n")
        return
    print(f"  Wrote {probe}% in the session; ending it (no more heartbeats)")
    return_to_default(inverter, saver)
    inverter.heartbeat_running = False
    took = wait_for(
        inverter, lambda d: d.get("device_modbus_control") is False, HANDBACK_WAIT_S
    )
    after = inverter.read_int(key)
    if after == probe:
        held = f"still holds our {probe}%"
    elif after == original:
        held = f"reverted to the app's {original}%"
    else:
        held = f"reads {after}%"
    ended = (
        f"bit 11 cleared after {took:.0f}s"
        if took is not None
        else f"bit 11 still set after {HANDBACK_WAIT_S}s"
    )
    report.reserve[label] = f"{held} ({ended})"
    report.handback = ended
    print(f"  Result: {report.reserve[label]}")
    ok, _, _ = inverter.write_value(key, original)
    if ok:
        del inverter.pending_settings[key]
    print(f"  Reserve put back to {original}%\n")


def run_reserve_probe(
    inverter: Inverter, report: Report, saver: bool, manual: bool
) -> None:
    """Set the reserve under each control state, by the app and by the register."""
    original = inverter.read_int("min_soc_limit")
    if original is None:
        raise Aborted("The backup reserve (40536) is unreadable.")
    print(
        f"Backup reserve reads {original}%. Charge cases raise it "
        f"{RESERVE_RAISE_PCT}% above the SOC and watch for grid charging; floor "
        "cases set it to the SOC while discharging and watch the discharge stop."
    )
    if manual:
        print(
            "The app cases ask you to change the reserve in the EcoFlow app, as "
            "the reference."
        )
    print()

    session_ok: bool | None = None
    for case in RESERVE_CASES:
        if case.session and session_ok is None:
            session_ok = take_control(inverter, report)
        if case.session and not session_ok:
            report.reserve[case.name] = "skipped, the heartbeat was refused"
            continue
        probe_reserve_case(inverter, report, case, original, saver, manual)
    probe_reserve_persistence(inverter, report, original, saver)


class Switch(IntEnum):
    """The battery power switch values, as the Local API page gives them for 40632."""

    ALLOW = 0
    NO_CHARGE = 1
    NO_DISCHARGE = 2
    HOLD = 3


class SwitchCheck(StrEnum):
    """What a step's battery power is judged against."""

    NONE = "reference"
    HOLD = "hard hold"
    NO_DISCHARGE = "no discharge"
    NO_CHARGE = "no charge"
    ALLOWS_DISCHARGE = "discharge let through"


@dataclass(frozen=True)
class SwitchStep:
    number: int
    name: str
    switch: Switch
    check: SwitchCheck
    method: models.ControlMode = ControlMode.DEFAULT
    # Written to the setpoint register before the control word, if set.
    setpoint_w: int | None = None
    setpoint_key: str = "battery_power_setpoint"
    # Written to 40632 before the control word, if set.
    switch_register: int | None = None
    conditions: str = ""
    load_step: bool = False
    # Whether the command itself would move the battery the way the switch blocks,
    # so the step decides whatever the house and solar do.
    forced: bool = False


SWITCH_STEPS: Final = (
    SwitchStep(
        0,
        "baseline: today's hold (method 3, +1 W)",
        Switch.ALLOW,
        SwitchCheck.NONE,
        method=ControlMode.BATTERY_LIMITS,
        setpoint_w=int(const.HOLD_SETPOINT_W),
        conditions="normal house load",
    ),
    SwitchStep(
        1,
        "hard hold: switch 3",
        Switch.HOLD,
        SwitchCheck.HOLD,
        conditions="a 1-2 kW load on for a minute, then off",
        load_step=True,
    ),
    SwitchStep(
        2,
        "no discharge: switch 2",
        Switch.NO_DISCHARGE,
        SwitchCheck.NO_DISCHARGE,
        conditions="load above solar; a surplus too if there is one",
    ),
    SwitchStep(
        3,
        "no charge: switch 1",
        Switch.NO_CHARGE,
        SwitchCheck.NO_CHARGE,
        conditions="a solar surplus if there is one",
    ),
    SwitchStep(
        4,
        "switch 2 under method 3 at -2000 W",
        Switch.NO_DISCHARGE,
        SwitchCheck.NO_DISCHARGE,
        method=ControlMode.BATTERY_LIMITS,
        setpoint_w=SWITCH_DISCHARGE_SETPOINT_W,
        conditions="battery above 10 %",
        forced=True,
    ),
    SwitchStep(
        5,
        "AU register 40632 = 3",
        Switch.ALLOW,
        SwitchCheck.HOLD,
        switch_register=int(Switch.HOLD),
        conditions="a 1-2 kW load on for a minute, then off",
        load_step=True,
    ),
    SwitchStep(
        8,
        f"switch 3 under method 3 at +{SWITCH_COMMAND_W} W",
        Switch.HOLD,
        SwitchCheck.HOLD,
        method=ControlMode.BATTERY_LIMITS,
        setpoint_w=SWITCH_COMMAND_W,
        conditions="battery below 90 %",
        forced=True,
    ),
    SwitchStep(
        9,
        f"switch 1 under method 3 at -{SWITCH_COMMAND_W} W",
        Switch.NO_CHARGE,
        SwitchCheck.ALLOWS_DISCHARGE,
        method=ControlMode.BATTERY_LIMITS,
        setpoint_w=-SWITCH_COMMAND_W,
        conditions="battery above 10 %",
        forced=True,
    ),
    SwitchStep(
        10,
        f"switch 1 under method 1 drawing +{SWITCH_COMMAND_W} W from the grid",
        Switch.NO_CHARGE,
        SwitchCheck.NO_CHARGE,
        method=ControlMode.SYSTEM_FEED,
        setpoint_w=SWITCH_COMMAND_W,
        setpoint_key="system_power_setpoint",
        conditions="battery below 90 %",
        forced=True,
    ),
)
# Steps 6, 7, 11 and 12 follow their own sequence; listed for --steps and the
# summary.
SWITCH_FAILSAFE_STEP: Final = 6
SWITCH_PERSIST_STEP: Final = 7
SWITCH_TRANSITION_STEP: Final = 11
SWITCH_RELEASE_STEP: Final = 12
SWITCH_STEP_NUMBERS: Final = (
    *sorted(
        (
            *(step.number for step in SWITCH_STEPS),
            SWITCH_FAILSAFE_STEP,
            SWITCH_PERSIST_STEP,
        )
    ),
    SWITCH_TRANSITION_STEP,
    SWITCH_RELEASE_STEP,
    13,
    14,
    15,
    16,
)


def switch_word(method: models.ControlMode, switch: Switch, saver: bool) -> int:
    """Return the 40534 word for a method and switch value, refusing any other bit."""
    word = compose_control_word(method, saver) | (
        (int(switch) & SWITCH_MASK) << SWITCH_SHIFT
    )
    if word & const.CONTROL_COMMAND_UNSAFE_BITS or word & ~CONTROL_WORD_KNOWN_BITS:
        raise Aborted(f"Composed an unsafe control word 0x{word:08X}")
    return word


def write_switch_register(inverter: Inverter, value: int) -> None:
    if value not in tuple(Switch):
        raise Aborted(f"Refusing {SWITCH_REGISTER} = {value}: not a switch value")
    inverter.ensure_fresh()
    inverter.switch_register_touched = True
    ok, reason, _ = inverter.write(SWITCH_REGISTER, [value])
    if not ok:
        raise Aborted(f"{SWITCH_REGISTER} = {value} refused ({reason})")


def release_switch(inverter: Inverter, saver: bool) -> None:
    """Write the baseline: 40632 back to 0 if touched, default method, no switch."""
    if inverter.switch_register_touched:
        ok, _, _ = inverter.write(SWITCH_REGISTER, [int(Switch.ALLOW)])
        if ok:
            inverter.switch_register_touched = False
    return_to_default(inverter, saver)


def bit(value: int | None, number: int) -> bool | None:
    return None if value is None else bool(value >> number & 1)


def hex_words(words: list[int] | None) -> str | None:
    return None if words is None else " ".join(f"{word:04X}" for word in words)


def switch_sample(inverter: Inverter) -> dict[str, Any]:
    """Read what the probe watches; raw words where the bits matter."""
    inverter.keep_alive()
    sample: dict[str, Any] = {"wall": datetime.now(UTC).astimezone().isoformat()}
    for key, name in (
        ("battery_power", "battery_w"),
        ("grid_power", "grid_w"),
        ("solar_power", "solar_w"),
        ("house_power", "house_w"),
        ("battery_soc", "soc"),
        ("battery_power_setpoint", "setpoint_w"),
        ("fault_count", "faults"),
    ):
        sample[name] = inverter.read_number(key)
    for name, address, count in (
        ("status_1", 40530, 2),
        ("status_2", 40532, 2),
        ("command", const.CONTROL_COMMAND_REGISTER, 2),
        ("switch_register", SWITCH_REGISTER, 1),
    ):
        words, _ = inverter.read_words_reason(address, count)
        sample[f"{name}_words"] = hex_words(words)
        if words is None:
            sample[name] = None
        elif count == 1:
            sample[name] = words[0]
        elif address == const.CONTROL_COMMAND_REGISTER:
            # Echoed as written, high word first, unlike the other 32-bit reads.
            sample[name] = words[0] << 16 | words[1]
        else:
            sample[name] = inverter.decode(
                words, models.RegisterDef(name, address, RegisterType.UINT32)
            )
        if sample[name] is not None:
            sample[name] = int(sample[name])
    sample["heartbeat"] = inverter.heartbeat_running
    return sample


def check_surprises(sample: dict[str, Any], misses: int) -> int:
    """Stop the probe on anything the safety rules call a surprise."""
    status = sample["status_1"]
    if status is None:
        misses += 1
        if misses >= SWITCH_STATUS_MISSES:
            raise Aborted(
                f"System Status (40530) unreadable {misses} times in a row; cannot "
                "see whether the system is still running"
            )
        return misses
    if bit(status, STATUS_OFF_GRID_BIT):
        raise Aborted(f"System Status 0x{status:08X} reports OFF-GRID")
    if bit(status, STATUS_FAULT_BIT):
        raise Aborted(f"System Status 0x{status:08X} reports a fault")
    if not bit(status, STATUS_RUNNING_BIT):
        raise Aborted(f"System Status 0x{status:08X}: the system is not running")
    if sample["faults"]:
        raise Aborted(f"Fault count (42049) reads {sample['faults']}")
    return 0


def switch_line(inverter: Inverter, sample: dict[str, Any]) -> str:
    soc = sample["soc"]
    return (
        f"    [{inverter.elapsed()}] +{sample['t']:>3.0f}s"
        f"  battery {fmt_power(sample['battery_w'])} W"
        f"  grid {fmt_power(sample['grid_w'])} W"
        f"  solar {fmt_power(sample['solar_w'])} W"
        f"  house {fmt_power(sample['house_w'])} W"
        f"  soc {'-' if soc is None else f'{soc:.0f}'}%"
        f"  40530 {sample['status_1_words'] or '-'}"
        f"  40534 {sample['command_words'] or '-'}"
        + ("" if sample["heartbeat"] else "  (no heartbeat)")
        + (f"  {sample['note']}" if sample.get("note") else "")
    )


def watch_switch(
    inverter: Inverter,
    seconds: float,
    phase: str,
    markers: tuple[tuple[float, str], ...] = (),
    into: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Sample every SWITCH_SAMPLE_S for *seconds*, stopping on a surprise.

    Samples go into *into* as they come, so a step that stops keeps them.
    """
    samples: list[dict[str, Any]] = [] if into is None else into
    pending = list(markers)
    start = time.monotonic()
    tick, misses = start, 0
    while (elapsed := time.monotonic() - start) < seconds:
        sample = switch_sample(inverter)
        sample["t"] = round(elapsed, 1)
        sample["phase"] = phase
        while pending and elapsed >= pending[0][0]:
            note = pending.pop(0)[1]
            sample["note"] = note
            print(f"  >>> {note}")
        samples.append(sample)
        print(switch_line(inverter, sample))
        misses = check_surprises(sample, misses)
        tick += SWITCH_SAMPLE_S
        inverter.wait(max(0.0, tick - time.monotonic()))
    return samples


def longest_run(
    samples: list[dict[str, Any]], condition: Callable[[float], bool]
) -> float:
    """Return the longest time, in seconds, the battery power met *condition*."""
    longest, began = 0.0, None
    for sample in samples:
        power = sample["battery_w"]
        if power is not None and condition(power):
            began = sample["t"] if began is None else began
            continue
        if began is not None:
            longest = max(longest, sample["t"] - began)
            began = None
    if began is not None and samples:
        longest = max(longest, samples[-1]["t"] - began + SWITCH_SAMPLE_S)
    return round(longest, 1)


def battery_metrics(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Return how far the battery strayed from 0 W, after the settle time."""
    settled = [s for s in samples if s["t"] >= SWITCH_SETTLE_S]
    powers = [s["battery_w"] for s in settled if s["battery_w"] is not None]
    if not powers:
        return {"samples": 0}
    magnitudes = sorted(abs(power) for power in powers)
    rank = max(0, math.ceil(0.95 * len(magnitudes)) - 1)
    known = [
        s for s in settled if s["house_w"] is not None and s["solar_w"] is not None
    ]
    socs = [s["soc"] for s in settled if s["soc"] is not None]
    return {
        "samples": len(powers),
        "mean_w": round(sum(powers) / len(powers), 1),
        "moving_share": round(
            sum(abs(s["solar_w"] - s["house_w"]) > SWITCH_BUSY_W for s in known)
            / len(known),
            3,
        )
        if known
        else None,
        "mean_abs_w": round(sum(magnitudes) / len(magnitudes), 1),
        "p95_abs_w": round(magnitudes[rank], 1),
        "max_abs_w": round(magnitudes[-1], 1),
        "share_above_100w": round(
            sum(m > SWITCH_BUSY_W for m in magnitudes) / len(magnitudes), 3
        ),
        "longest_discharge_s": longest_run(settled, lambda p: p < -SWITCH_BLOCK_W),
        "longest_charge_s": longest_run(settled, lambda p: p > SWITCH_BLOCK_W),
        "deficit_share": round(
            sum(s["house_w"] > s["solar_w"] + SWITCH_BLOCK_W for s in known)
            / len(known),
            3,
        )
        if known
        else None,
        "surplus_share": round(
            sum(s["solar_w"] > s["house_w"] + SWITCH_BLOCK_W for s in known)
            / len(known),
            3,
        )
        if known
        else None,
        "grid_mean_w": round(
            sum(s["grid_w"] for s in settled if s["grid_w"] is not None)
            / max(1, sum(s["grid_w"] is not None for s in settled)),
            1,
        ),
        "soc_start": socs[0] if socs else None,
        "soc_end": socs[-1] if socs else None,
    }


def judge_switch(
    check: SwitchCheck, metrics: dict[str, Any], forced: bool = True
) -> tuple[str, bool]:
    """Return a one-line verdict and whether the switch acted.

    Unless *forced*, a block only decides anything where the house and solar gave
    the battery a reason to move that way.
    """
    if not metrics.get("samples"):
        return "no battery readings", False
    if check is SwitchCheck.NONE:
        return "reference", False
    if check is SwitchCheck.ALLOWS_DISCHARGE:
        passed = metrics["mean_w"] <= -SWITCH_ALLOW_W
        return (
            f"{'PASS' if passed else 'FAIL'}: battery averaged "
            f"{metrics['mean_w']:+.0f} W (at most {-SWITCH_ALLOW_W:+.0f} W expected)",
            passed,
        )
    if check is SwitchCheck.HOLD:
        passed = metrics["p95_abs_w"] <= SWITCH_HOLD_P95_W
        verdict = (
            f"{'PASS' if passed else 'FAIL'}: p95 |battery| "
            f"{metrics['p95_abs_w']:.0f} W (limit {SWITCH_HOLD_P95_W:.0f} W)"
        )
        moving = metrics.get("moving_share") or 0.0
        if passed and not forced and moving < SWITCH_MOVING_SHARE:
            return f"INCONCLUSIVE: house and solar balanced ({verdict})", False
        return verdict, passed
    if check is SwitchCheck.NO_DISCHARGE:
        run, need = metrics["longest_discharge_s"], metrics["deficit_share"]
        direction = "discharge"
    else:
        run, need = metrics["longest_charge_s"], metrics["surplus_share"]
        direction = "charge"
    passed = run <= SWITCH_BLOCK_RUN_S
    verdict = (
        f"{'PASS' if passed else 'FAIL'}: longest {direction} above "
        f"{SWITCH_BLOCK_W:.0f} W lasted {run:.0f}s (limit {SWITCH_BLOCK_RUN_S:.0f}s)"
    )
    if passed and not need and not forced:
        reason = "deficit" if direction == "discharge" else "surplus"
        return f"INCONCLUSIVE: no {reason} to block ({verdict})", False
    return verdict, passed


def bits_seen(samples: list[dict[str, Any]], name: str) -> list[str]:
    return sorted({f"0x{s[name]:08X}" for s in samples if s[name] is not None})


@dataclass
class SwitchRun:
    """The probe's results, in the JSON saved next to the log."""

    started: str
    firmware: str | None
    model: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    outcome: str = "running"
    abort_reason: str | None = None

    def step(self, number: int, name: str, **fields: Any) -> dict[str, Any]:
        entry = {"number": number, "name": name, **fields}
        self.steps.append(entry)
        return entry


def confirm_step(inverter: Inverter, assume_yes: bool, plan: str) -> bool:
    """Show what a step writes and wait for the go-ahead; False skips the step."""
    print(f"  Will write: {plan}")
    if assume_yes:
        return True
    try:
        with heartbeat_in_background(inverter):
            answer = input("  Enter to run it, s to skip it, q to stop the probe: ")
    except EOFError:
        raise Aborted("no answer to the step confirmation") from None
    answer = answer.strip().lower()
    if answer in ("q", "quit", "stop"):
        raise Aborted("stopped at a step confirmation")
    return answer not in ("s", "skip")


def describe_step(step: SwitchStep, saver: bool) -> str:
    parts = []
    if step.setpoint_w is not None:
        address = const.REGISTERS_BY_KEY[step.setpoint_key].address
        parts.append(f"{address} = {step.setpoint_w:+d} W")
    if step.switch_register is not None:
        parts.append(f"{SWITCH_REGISTER} = {step.switch_register}")
    parts.append(f"40534 = 0x{switch_word(step.method, step.switch, saver):08X}")
    return ", ".join(parts)


def apply_switch_step(inverter: Inverter, step: SwitchStep, saver: bool) -> None:
    inverter.ensure_fresh()
    if step.setpoint_w is not None:
        ok, reason, _ = inverter.write_value(step.setpoint_key, step.setpoint_w)
        if not ok:
            raise Aborted(f"{step.setpoint_key} = {step.setpoint_w} refused ({reason})")
    if step.switch_register is not None:
        write_switch_register(inverter, step.switch_register)
    write_word(inverter, step.method, step.switch, saver)


def rest(inverter: Inverter, saver: bool, entry: dict[str, Any]) -> None:
    """Write the baseline and watch the battery go back to its own behaviour."""
    release_switch(inverter, saver)
    print(f"  Baseline written; watching {SWITCH_REST_S}s before the next step")
    entry["rest_samples"] = []
    watch_switch(inverter, SWITCH_REST_S, "rest", into=entry["rest_samples"])
    entry["rest_metrics"] = battery_metrics(entry["rest_samples"])


def run_switch_step(
    inverter: Inverter,
    report: Report,
    run: SwitchRun,
    step: SwitchStep,
    saver: bool,
    assume_yes: bool,
) -> bool | None:
    """Run one step; return whether the switch acted, None if skipped."""
    print(f"== Switch step {step.number}: {step.name} ==")
    print(f"  Conditions: {step.conditions}")
    plan = describe_step(step, saver)
    if not confirm_step(inverter, assume_yes, plan):
        report.switch[f"{step.number} {step.name}"] = "skipped"
        print("  Skipped.\n")
        return None
    entry = run.step(
        step.number,
        step.name,
        written=plan,
        check=str(step.check),
        conditions=step.conditions,
    )
    markers = (
        (
            (SWITCH_LOAD_ON_S, "Switch ON a 1-2 kW load now (kettle, oven)."),
            (SWITCH_LOAD_OFF_S, "Switch the load OFF now."),
        )
        if step.load_step
        else ()
    )
    apply_switch_step(inverter, step, saver)
    entry["samples"] = []
    watch_switch(inverter, SWITCH_STEP_S, "step", markers, entry["samples"])
    metrics = battery_metrics(entry["samples"])
    verdict, acted = judge_switch(step.check, metrics, step.forced)
    entry.update(
        metrics=metrics,
        verdict=verdict,
        acted=acted,
        status_1_seen=bits_seen(entry["samples"], "status_1"),
        status_2_seen=bits_seen(entry["samples"], "status_2"),
        command_seen=bits_seen(entry["samples"], "command"),
    )
    report.switch[f"{step.number} {step.name}"] = verdict
    print(f"  Result: {verdict}")
    print(f"  {format_metrics(metrics)}")
    print(
        f"  40530 seen {entry['status_1_seen']}; 40532 seen "
        f"{entry['status_2_seen']}; 40534 read back {entry['command_seen']}"
    )
    rest(inverter, saver, entry)
    print()
    return acted


def format_metrics(metrics: dict[str, Any]) -> str:
    if not metrics.get("samples"):
        return "no battery readings"
    return (
        f"|battery| mean {metrics['mean_abs_w']:.0f} W, p95 {metrics['p95_abs_w']:.0f}"
        f" W, max {metrics['max_abs_w']:.0f} W, "
        f"{metrics['share_above_100w']:.0%} above {SWITCH_BUSY_W:.0f} W; longest "
        f"discharge {metrics['longest_discharge_s']:.0f}s, charge "
        f"{metrics['longest_charge_s']:.0f}s; SOC {metrics['soc_start']} -> "
        f"{metrics['soc_end']}%"
    )


def phase(
    inverter: Inverter, entry: dict[str, Any], seconds: float, name: str
) -> list[dict[str, Any]]:
    """Watch one phase of a step into its samples; return that phase's samples."""
    start = len(entry["samples"])
    watch_switch(inverter, seconds, name, into=entry["samples"])
    return entry["samples"][start:]


def first_time(
    samples: list[dict[str, Any]], condition: Callable[[dict[str, Any]], bool]
) -> float | None:
    return next((s["t"] for s in samples if condition(s)), None)


def run_switch_failsafe(
    inverter: Inverter,
    report: Report,
    run: SwitchRun,
    saver: bool,
    assume_yes: bool,
    gap_s: float = SWITCH_FAILSAFE_GAP_S,
) -> None:
    """Step 6: does the switch outlive the heartbeat, and can it be lifted without?

    A PowerOcean Plus kept switch 3 after handing control back to the app, so the
    integration has to lift it itself; after a crash only without control.
    """
    name = "fail-safe: heartbeat stopped under switch 3"
    print(f"== Switch step {SWITCH_FAILSAFE_STEP}: {name} ==")
    word = switch_word(ControlMode.DEFAULT, Switch.HOLD, saver)
    release = switch_word(ControlMode.DEFAULT, Switch.ALLOW, saver)
    plan = (
        f"40534 = 0x{word:08X}, then no heartbeat for {gap_s:.0f}s, then 40534 = "
        f"0x{release:08X} still without a heartbeat, watched for "
        f"{SWITCH_FAILSAFE_RESUME_S}s"
    )
    if not confirm_step(inverter, assume_yes, plan):
        report.switch[f"{SWITCH_FAILSAFE_STEP} {name}"] = "skipped"
        print("  Skipped.\n")
        return
    entry = run.step(SWITCH_FAILSAFE_STEP, name, written=plan, samples=[])
    write_word(inverter, ControlMode.DEFAULT, Switch.HOLD, saver)
    applied = phase(inverter, entry, SWITCH_FAILSAFE_APPLY_S, "applied")
    print("  Stopping the heartbeat.")
    inverter.heartbeat_running = False
    stopped_at = inverter.last_heartbeat or time.monotonic()
    offset = time.monotonic() - stopped_at
    lapsed = phase(inverter, entry, gap_s, "no heartbeat")
    for sample in lapsed:
        sample["since_heartbeat_s"] = round(sample["t"] + offset, 1)
    print("  Releasing the switch without a heartbeat.")
    ok, reason, _ = inverter.write_control_word(release)
    if not ok:
        print(f"  Release refused ({reason})")
    unbeaten = phase(
        inverter, entry, SWITCH_FAILSAFE_RESUME_S, "released, no heartbeat"
    )
    inverter.heartbeat_running = True
    inverter.heartbeat()

    released_bit = first_time(
        lapsed, lambda s: bit(s["status_1"], STATUS_MANUAL_BIT) is False
    )
    moved = first_time(
        lapsed,
        lambda s: s["battery_w"] is not None and abs(s["battery_w"]) > SWITCH_BUSY_W,
    )
    after = battery_metrics(unbeaten)
    resumed = after.get("samples") and abs(after["mean_w"]) >= SWITCH_MOVE_W
    verdict = (
        "battery moved "
        + (f"{moved + offset:.0f}s" if moved is not None else "never")
        + " after the last heartbeat; bit 11 cleared "
        + (f"{released_bit + offset:.0f}s" if released_bit is not None else "never")
        + " after it; released without a heartbeat, the battery "
        + (
            f"moved again ({after['mean_w']:+.0f} W)"
            if resumed
            else f"stayed blocked ({after.get('mean_w', 0):+.0f} W)"
        )
    )
    entry.update(
        applied_metrics=battery_metrics(applied),
        lapsed_metrics=battery_metrics(lapsed),
        released_metrics=after,
        battery_moved_after_s=None if moved is None else round(moved + offset, 1),
        manual_bit_cleared_after_s=None
        if released_bit is None
        else round(released_bit + offset, 1),
        released_without_heartbeat=bool(resumed),
        verdict=verdict,
    )
    report.switch[f"{SWITCH_FAILSAFE_STEP} {name}"] = verdict
    print(f"  Result: {verdict}")
    rest(inverter, saver, entry)
    print()


def run_switch_persistence(
    inverter: Inverter, report: Report, run: SwitchRun, saver: bool, assume_yes: bool
) -> None:
    """Step 7: does a control word without the switch bits clear the switch?"""
    name = "persistence: method word rewritten without the switch"
    print(f"== Switch step {SWITCH_PERSIST_STEP}: {name} ==")
    hold = switch_word(ControlMode.DEFAULT, Switch.HOLD, saver)
    method = switch_word(ControlMode.BATTERY_LIMITS, Switch.ALLOW, saver)
    # 40571 at 0 is "no limit" under method 3, so a cleared switch lets the battery
    # move again, where the +1 W hold would look the same as a kept switch.
    plan = (
        f"40534 = 0x{hold:08X} for {SWITCH_PERSIST_BEFORE_S}s, then 40571 = 0 and "
        f"40534 = 0x{method:08X} for {SWITCH_PERSIST_AFTER_S}s"
    )
    if not confirm_step(inverter, assume_yes, plan):
        report.switch[f"{SWITCH_PERSIST_STEP} {name}"] = "skipped"
        print("  Skipped.\n")
        return
    entry = run.step(SWITCH_PERSIST_STEP, name, written=plan, samples=[])
    write_word(inverter, ControlMode.DEFAULT, Switch.HOLD, saver)
    before = phase(inverter, entry, SWITCH_PERSIST_BEFORE_S, "switch")
    print("  Rewriting 40534 with the method only.")
    inverter.ensure_fresh()
    inverter.write_value("battery_power_setpoint", 0)
    inverter.write_control_word(method)
    after = phase(inverter, entry, SWITCH_PERSIST_AFTER_S, "method only")
    before_metrics, after_metrics = battery_metrics(before), battery_metrics(after)
    held_before, _ = judge_switch(SwitchCheck.HOLD, before_metrics)
    held_after, kept = judge_switch(SwitchCheck.HOLD, after_metrics)
    verdict = (
        f"switch {'KEPT' if kept else 'CLEARED'} by the rewrite "
        f"(before: {held_before}; after: {held_after}; 40534 read back "
        f"{bits_seen(before, 'command')} -> {bits_seen(after, 'command')})"
    )
    entry.update(
        before_metrics=before_metrics,
        after_metrics=after_metrics,
        kept=kept,
        verdict=verdict,
    )
    report.switch[f"{SWITCH_PERSIST_STEP} {name}"] = verdict
    print(f"  Result: {verdict}")
    rest(inverter, saver, entry)
    print()


def write_word(
    inverter: Inverter, method: models.ControlMode, switch: Switch, saver: bool
) -> None:
    """Write a control word; a switch with a new method goes out as a second word.

    Measured on a PowerOcean Plus: a switch in the same word as a new method is
    ignored, and taken in a word that keeps the running method.
    """
    inverter.ensure_fresh()
    words = [switch_word(method, switch, saver)]
    if switch is not Switch.ALLOW and inverter.word_method != method.command_value:
        words.insert(0, switch_word(method, Switch.ALLOW, saver))
    for word in words:
        ok, reason, _ = inverter.write_control_word(word)
        if not ok:
            raise Aborted(f"40534 = 0x{word:08X} refused ({reason})")


def write_command(inverter: Inverter, key: str, watts: int) -> None:
    inverter.ensure_fresh()
    ok, reason, _ = inverter.write_value(key, watts)
    if not ok:
        raise Aborted(f"{key} = {watts} refused ({reason})")


def charge_command(inverter: Inverter) -> None:
    write_command(inverter, "battery_power_setpoint", SWITCH_COMMAND_W)


class Room(StrEnum):
    """Which way a step needs the battery free to move, so its effect can show."""

    # Commands a charge from the grid, so it runs at any SOC below full.
    CHARGE = "charge"
    # Commands or needs a discharge.
    DISCHARGE = "discharge"
    # Relies on the house and solar moving the battery either way.
    BOTH = "both"


class Expect(StrEnum):
    """What the battery should do in a phase."""

    # What the battery does without the switch; the step needs it to move.
    REFERENCE = "reference"
    CHARGE = "charged"
    DISCHARGE = "discharged"
    BLOCK = "blocked"


# A phase counts as charging or discharging once the battery averages this much.
SWITCH_MOVE_W: Final = 150.0


@dataclass(frozen=True)
class Phase:
    """One change of the control word, and what the battery should do after it.

    The words are written in order; a word on a method other than the default gets
    the step's command written just before it, as the integration writes a setpoint
    before its word.
    """

    label: str
    words: tuple[tuple[models.ControlMode, Switch], ...]
    expect: Expect
    seconds: float = 45


@dataclass(frozen=True)
class PhaseStep:
    """A step of phases, each a change of the switch under one command."""

    number: int
    name: str
    phases: tuple[Phase, ...]
    room: Room
    # The setpoint key and watts written before each word off the default method.
    command: tuple[str, int] | None = ("battery_power_setpoint", SWITCH_COMMAND_W)
    # What the reference phase has to show for the rest to decide anything.
    needs: Expect | None = None
    # Shown before the step, for what the user has to do or know.
    note: str = ""


M1: Final = ControlMode.SYSTEM_FEED
M3: Final = ControlMode.BATTERY_LIMITS
DEFAULT: Final = ControlMode.DEFAULT
THROUGH_DEFAULT: Final = (DEFAULT, Switch.ALLOW)
CHARGES, DISCHARGES, BLOCKS = Expect.CHARGE, Expect.DISCHARGE, Expect.BLOCK
REFERENCE: Final = Expect.REFERENCE

PHASE_STEPS: Final[dict[int, PhaseStep]] = {
    step.number: step
    for step in (
        # Under a charge command, from a block to switch 2, which allows charging:
        # straight from switch 1 and 3, twice, and the integration's way.
        PhaseStep(
            SWITCH_TRANSITION_STEP,
            "transitions between switches under a charge command",
            (
                Phase("switch 1", ((M3, Switch.NO_CHARGE),), CHARGES),
                Phase("1 to 2 directly", ((M3, Switch.NO_DISCHARGE),), CHARGES),
                Phase("2 to 1 directly", ((M3, Switch.NO_CHARGE),), CHARGES),
                Phase(
                    "1 to 2 through default",
                    (THROUGH_DEFAULT, (M3, Switch.NO_DISCHARGE)),
                    CHARGES,
                ),
                Phase("2 to 3 directly", ((M3, Switch.HOLD),), BLOCKS),
                Phase("3 to 2 directly", ((M3, Switch.NO_DISCHARGE),), CHARGES),
                Phase("2 to 3 directly, again", ((M3, Switch.HOLD),), BLOCKS),
                Phase(
                    "3 to 2 through default",
                    (THROUGH_DEFAULT, (M3, Switch.NO_DISCHARGE)),
                    CHARGES,
                ),
            ),
            Room.CHARGE,
        ),
        # Switch 3 lifted under a charge command: by the word without the switch,
        # which overshot to 5 kW once, and the integration's way.
        PhaseStep(
            SWITCH_RELEASE_STEP,
            "release of switch 3 under a charge command",
            (
                Phase("blocked", ((M3, Switch.HOLD),), BLOCKS, SWITCH_RELEASE_BLOCK_S),
                Phase(
                    "released directly",
                    ((M3, Switch.ALLOW),),
                    CHARGES,
                    SWITCH_RELEASE_WATCH_S,
                ),
                Phase(
                    "blocked again",
                    ((M3, Switch.HOLD),),
                    BLOCKS,
                    SWITCH_RELEASE_BLOCK_S,
                ),
                Phase(
                    "released through default",
                    (THROUGH_DEFAULT, (M3, Switch.ALLOW)),
                    CHARGES,
                    SWITCH_RELEASE_WATCH_S,
                ),
            ),
            Room.CHARGE,
            note="Lifted directly, the battery charged at 5 kW from the grid for a "
            "few seconds once; make sure the main fuse allows it",
        ),
        # The inverter's own self-consumption discharging into the house: what the
        # Battery Reserve guard and native Hold send in Automatic.
        PhaseStep(
            13,
            "switches on the inverter's own discharge (default method)",
            (
                Phase("no switch", (THROUGH_DEFAULT,), REFERENCE),
                Phase("switch 3", ((DEFAULT, Switch.HOLD),), BLOCKS),
                Phase("released", (THROUGH_DEFAULT,), DISCHARGES),
                Phase("switch 2", ((DEFAULT, Switch.NO_DISCHARGE),), BLOCKS),
                Phase(
                    "switch 1 through default",
                    (THROUGH_DEFAULT, (DEFAULT, Switch.NO_CHARGE)),
                    DISCHARGES,
                ),
                Phase("1 to 3 directly", ((DEFAULT, Switch.HOLD),), BLOCKS),
                Phase("released again", (THROUGH_DEFAULT,), DISCHARGES),
            ),
            Room.DISCHARGE,
            command=None,
            needs=DISCHARGES,
            note="Needs the house drawing clearly more than the solar",
        ),
        PhaseStep(
            14,
            f"switches against a -{SWITCH_COMMAND_W} W discharge command",
            (
                Phase("no switch", ((M3, Switch.ALLOW),), REFERENCE),
                Phase("switch 2", ((M3, Switch.NO_DISCHARGE),), BLOCKS),
                Phase(
                    "switch 1 through default",
                    (THROUGH_DEFAULT, (M3, Switch.NO_CHARGE)),
                    DISCHARGES,
                ),
                Phase(
                    "switch 3 through default",
                    (THROUGH_DEFAULT, (M3, Switch.HOLD)),
                    BLOCKS,
                ),
                Phase(
                    "released through default",
                    (THROUGH_DEFAULT, (M3, Switch.ALLOW)),
                    DISCHARGES,
                ),
            ),
            Room.DISCHARGE,
            command=("battery_power_setpoint", -SWITCH_COMMAND_W),
            needs=DISCHARGES,
        ),
        # What the guards under Import from grid would rely on.
        PhaseStep(
            15,
            f"switch 3 under a +{SWITCH_COMMAND_W} W grid draw (method 1)",
            (
                Phase("no switch", ((M1, Switch.ALLOW),), REFERENCE),
                Phase("switch 3", ((M1, Switch.HOLD),), BLOCKS),
                Phase(
                    "released through default",
                    (THROUGH_DEFAULT, (M1, Switch.ALLOW)),
                    CHARGES,
                ),
            ),
            Room.CHARGE,
            command=("system_power_setpoint", SWITCH_COMMAND_W),
            needs=CHARGES,
        ),
        # The inverter's own charging, from the grid up to the app's backup reserve:
        # what the Charge Limit guard sends in Automatic, without needing sun.
        PhaseStep(
            16,
            "switches on the app's own charge to its backup reserve (default method)",
            (
                Phase("no switch", (THROUGH_DEFAULT,), REFERENCE),
                Phase("switch 1", ((DEFAULT, Switch.NO_CHARGE),), BLOCKS),
                Phase(
                    "switch 2 through default",
                    (THROUGH_DEFAULT, (DEFAULT, Switch.NO_DISCHARGE)),
                    CHARGES,
                ),
                Phase(
                    "switch 3 through default",
                    (THROUGH_DEFAULT, (DEFAULT, Switch.HOLD)),
                    BLOCKS,
                ),
                Phase("released", (THROUGH_DEFAULT,), CHARGES),
            ),
            Room.CHARGE,
            command=None,
            needs=CHARGES,
            note="Set the backup reserve in the EcoFlow app well above the SOC "
            "before this step, and back after it",
        ),
    )
}

SWITCH_STEP_ROOM: Final[dict[int, Room]] = {
    0: Room.BOTH,
    1: Room.BOTH,
    2: Room.DISCHARGE,
    3: Room.BOTH,
    4: Room.DISCHARGE,
    5: Room.BOTH,
    # The lapse is seen by the battery starting to cover the house again.
    6: Room.DISCHARGE,
    7: Room.BOTH,
    8: Room.CHARGE,
    9: Room.DISCHARGE,
    10: Room.CHARGE,
    **{number: step.room for number, step in PHASE_STEPS.items()},
}


def room_missing(inverter: Inverter, number: int, discharge_from: float) -> str:
    """Return why the battery's SOC leaves step *number* nothing to show, if so.

    A step that only needs a discharge runs from *discharge_from*; one that needs
    both ways keeps the full range.
    """
    soc = inverter.read_number("battery_soc")
    low, high = SWITCH_SOC_RANGE
    if soc is None:
        return "the SOC is unreadable"
    room = SWITCH_STEP_ROOM[number]
    if room is Room.DISCHARGE:
        low = discharge_from
    if room is not Room.DISCHARGE and soc > high:
        return f"battery at {soc:.0f}%, above {high:.0f}%, too full to charge"
    if room is not Room.CHARGE and soc < low:
        return f"battery at {soc:.0f}%, below {low:.0f}%, too low to discharge"
    return ""


def write_phase(
    inverter: Inverter, step: PhaseStep, phase_: Phase, saver: bool
) -> None:
    for method, switch in phase_.words:
        if method is not DEFAULT and step.command is not None:
            write_command(inverter, *step.command)
        write_word(inverter, method, switch, saver)


def phase_outcome(phase_: Phase, samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Return what the battery did in a phase against what the phase expects."""
    metrics = battery_metrics(samples)
    if not metrics.get("samples"):
        return {
            "phase": phase_.label,
            "result": "no battery readings",
            "as_expected": None,
        }
    if metrics["mean_w"] >= SWITCH_MOVE_W:
        did = Expect.CHARGE
    elif metrics["mean_w"] <= -SWITCH_MOVE_W:
        did = Expect.DISCHARGE
    elif metrics["p95_abs_w"] <= SWITCH_HOLD_P95_W:
        did = Expect.BLOCK
    else:
        did = None
    powers = [s["battery_w"] for s in samples if s["battery_w"] is not None]
    return {
        "phase": phase_.label,
        "result": str(did) if did else "in between",
        "as_expected": None if phase_.expect is REFERENCE else did is phase_.expect,
        "mean_w": metrics["mean_w"],
        "peak_w": round(max(powers, key=abs), 1),
        "house_w": round(
            statistics.fmean(s["house_w"] for s in samples if s["house_w"] is not None),
            1,
        ),
        "solar_w": round(
            statistics.fmean(s["solar_w"] for s in samples if s["solar_w"] is not None),
            1,
        ),
    }


def describe_phases(step: PhaseStep, saver: bool) -> str:
    words = " -> ".join(
        "+".join(f"0x{switch_word(m, w, saver):04X}" for m, w in p.words)
        for p in step.phases
    )
    command = (
        ""
        if step.command is None
        else f"{const.REGISTERS_BY_KEY[step.command[0]].address} = "
        f"{step.command[1]:+d} W with "
    )
    return f"{command}40534 = {words}" + (f". {step.note}" if step.note else "")


def run_phase_step(
    inverter: Inverter,
    report: Report,
    run: SwitchRun,
    saver: bool,
    assume_yes: bool,
    step: PhaseStep,
) -> None:
    """Run a step's phases, each a switch change, and judge them together."""
    print(f"== Switch step {step.number}: {step.name} ==")
    plan = describe_phases(step, saver)
    if not confirm_step(inverter, assume_yes, plan):
        report.switch[f"{step.number} {step.name}"] = "skipped"
        print("  Skipped.\n")
        return
    entry = run.step(step.number, step.name, written=plan, samples=[], phases=[])
    for phase_ in step.phases:
        print(f"  -- {phase_.label}")
        write_phase(inverter, step, phase_, saver)
        outcome = phase_outcome(
            phase_, phase(inverter, entry, phase_.seconds, phase_.label)
        )
        entry["phases"].append(outcome)
        mark = {True: "as expected", False: "UNEXPECTED", None: ""}[
            outcome["as_expected"]
        ]
        print(
            f"     {outcome['result']}, mean {outcome.get('mean_w', 0):+.0f} W, peak "
            f"{outcome.get('peak_w', 0):+.0f} W; house "
            f"{outcome.get('house_w', 0):.0f} W, solar "
            f"{outcome.get('solar_w', 0):.0f} W  {mark}"
        )
    rest(inverter, saver, entry)
    reference = entry["phases"][0]
    if step.needs is not None and reference["result"] != str(step.needs):
        verdict = (
            f"INCONCLUSIVE: without a switch the battery {reference['result']} "
            f"({reference.get('mean_w', 0):+.0f} W), not {step.needs}"
        )
    else:
        verdict = "; ".join(
            f"{item['phase']}: {item['result']}"
            + ("" if item["as_expected"] is not False else " (UNEXPECTED)")
            for item in entry["phases"]
        )
    entry["verdict"] = verdict
    report.switch[f"{step.number} {step.name}"] = verdict
    print(f"  Result: {verdict}\n")


def check_switch_conditions(inverter: Inverter) -> None:
    """Refuse to start with a fault standing; each step checks the SOC it needs."""
    sample = switch_sample(inverter)
    sample["t"] = 0.0
    print(switch_line(inverter, sample))
    check_surprises(sample, SWITCH_STATUS_MISSES - 1)
    if sample["soc"] is None:
        raise Aborted("The SOC is unreadable.")


def run_switch_probe(
    inverter: Inverter,
    report: Report,
    run: SwitchRun,
    saver: bool,
    steps: tuple[int, ...],
    assume_yes: bool,
    discharge_from: float = SWITCH_SOC_RANGE[0],
    lapse_s: float = SWITCH_FAILSAFE_GAP_S,
) -> None:
    """Run the switch steps; 5 stands in when no hold worked.

    Step 8 runs right after 1: it holds against a charge command, so it decides
    even where the house and solar left step 1 nothing to hold back. A step the SOC
    leaves nothing to show is skipped.
    """
    if not take_control(inverter, report):
        raise Aborted("The heartbeat was refused, so no command would be acted on.")
    release_switch(inverter, saver)
    by_number = {step.number: step for step in SWITCH_STEPS}

    def runnable(number: int) -> bool:
        if number not in steps:
            return False
        if why := room_missing(inverter, number, discharge_from):
            label = (
                by_number[number].name
                if number in by_number
                else PHASE_STEPS[number].name
                if number in PHASE_STEPS
                else ""
            )
            report.switch[f"{number} {label}".strip()] = f"skipped, {why}"
            print(f"== Switch step {number}: skipped, {why} ==\n")
            return False
        return True

    def step_(number: int) -> bool | None:
        return run_switch_step(
            inverter, report, run, by_number[number], saver, assume_yes
        )

    acted = {number: step_(number) for number in (0, 1, 8, 2, 3) if runnable(number)}
    tried = [acted[number] for number in (1, 8) if acted.get(number) is not None]
    if tried and not any(tried):
        # The other switches may still act where switch 3 does not, so the rest runs.
        print("No step held the battery at 0 W.\n")
        if not any(acted.get(number) for number in (1, 2, 3, 8)) and runnable(5):
            step_(5)
    for number in (4, 9, 10):
        if runnable(number):
            step_(number)
    if not tried and runnable(5):
        step_(5)
    # The heartbeat lapse last, as it hands control back to the app for a while.
    for number in (
        SWITCH_TRANSITION_STEP,
        SWITCH_RELEASE_STEP,
        15,
        13,
        14,
        16,
        SWITCH_PERSIST_STEP,
        SWITCH_FAILSAFE_STEP,
    ):
        if not runnable(number):
            continue
        if number in PHASE_STEPS:
            run_phase_step(
                inverter, report, run, saver, assume_yes, PHASE_STEPS[number]
            )
        elif number == SWITCH_PERSIST_STEP:
            run_switch_persistence(inverter, report, run, saver, assume_yes)
        else:
            run_switch_failsafe(inverter, report, run, saver, assume_yes, lapse_s)


def print_switch_table(run: SwitchRun) -> None:
    rows = [
        (
            str(entry["number"]),
            f"{entry['metrics']['mean_abs_w']:.0f}",
            f"{entry['metrics']['p95_abs_w']:.0f}",
            f"{entry['metrics']['max_abs_w']:.0f}",
            f"{entry['metrics']['share_above_100w']:.0%}",
            f"{entry['metrics']['longest_discharge_s']:.0f}",
            f"{entry['metrics']['longest_charge_s']:.0f}",
            entry["verdict"].split(":")[0],
        )
        for entry in run.steps
        if entry.get("metrics", {}).get("samples")
    ]
    if not rows:
        return
    header = ("step", "mean W", "p95 W", "max W", ">100 W", "dis s", "chg s", "")
    widths = [max(len(row[i]) for row in (header, *rows)) for i in range(len(header))]
    print(f"== Switch steps, |battery power| after the first {SWITCH_SETTLE_S:.0f}s ==")
    for row in (header, *rows):
        print(
            "  "
            + "  ".join(
                cell.rjust(width) for cell, width in zip(row, widths, strict=True)
            )
        )
    print()


def write_switch_run(path: Path, run: SwitchRun) -> None:
    path.write_text(
        json.dumps(asdict(run), indent=2, default=str) + "\n", encoding="utf-8"
    )
    print(f"Switch probe data written to {path}.")


class Tee:
    """Write to the terminal and a log file at once."""

    def __init__(self, stream: Any, log: Any) -> None:
        self._stream = stream
        self._log = log

    def write(self, text: str) -> int:
        self._log.write(text)
        self._log.flush()
        return self._stream.write(text)

    def flush(self) -> None:
        self._stream.flush()
        self._log.flush()

    def isatty(self) -> bool:
        return self._stream.isatty()


def hand_back(inverter: Inverter, report: Report, saver: bool, wait: bool) -> None:
    print("== Handing back to the EcoFlow app ==")
    return_to_default(inverter, saver)
    inverter.heartbeat_running = False
    print("  Default method selected; setpoints cleared; heartbeat stopped.")
    if not wait:
        report.handback = "not observed (--no-handback-wait)"
        print()
        return
    took = wait_for(
        inverter, lambda d: d.get("device_modbus_control") is False, HANDBACK_WAIT_S
    )
    since = time.monotonic() - (inverter.last_heartbeat or time.monotonic())
    report.handback_s = round(since, 1) if took is not None else None
    report.handback = (
        f"bit 11 cleared {since:.0f}s after the last heartbeat"
        if took is not None
        else f"bit 11 still set {since:.0f}s after the last heartbeat"
    )
    print(f"  Result: {report.handback}\n")


def restore_originals(inverter: Inverter, originals: dict[str, int | None]) -> None:
    """Restore original setpoints and any setting left changed by a check."""
    for key, value in originals.items():
        if value is not None and key not in inverter.refused:
            inverter.write_value(key, value)
    # Newest first: the grid feed cap goes back before its mode, the order the
    # integration's grid feed switch restores them in.
    for key, value in reversed(list(inverter.pending_settings.items())):
        if inverter.write_value(key, value)[0]:
            del inverter.pending_settings[key]
            print(f"  {key} put back to {render_setting(key, value)}")


def print_summary(inverter: Inverter, report: Report) -> None:
    rows: list[tuple[str, str]] = [
        ("model", inverter.model.traits.display_name),
        ("32-bit write word order", report.write_order),
    ]
    rows += [(label, str(result)) for label, result in report.manual.items()]
    rows += [
        ("heartbeat", report.heartbeat),
        ("manual mode status bit", report.manual_mode_bit),
    ]
    for result in report.controls:
        line = result.verdict.label
        if result.settle_s is not None:
            line += f" in {result.settle_s:.0f}s"
        if result.detail:
            line += f" ({result.detail})"
        if result.status_report:
            line += f"; status {result.status_report}"
        rows.append((result.name, line))
    rows += [(f"reserve: {case}", result) for case, result in report.reserve.items()]
    rows += [(f"switch: {step}", result) for step, result in report.switch.items()]
    if report.grid_feed != "not tested":
        rows.append(("grid feed switch", report.grid_feed))
    rows.append(("hand back", report.handback))

    print("== Summary ==")
    width = max(len(label) for label, _ in rows)
    for label, value in rows:
        print(f"  {label:<{width}}  {value}")
    print()


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("host", help="the inverter's IP address")
    parser.add_argument("--port", type=int, default=const.DEFAULT_PORT)
    parser.add_argument("--slave", type=int, default=const.DEFAULT_SLAVE)
    parser.add_argument(
        "--model",
        choices=[model.value for model in models.InverterModel],
        help="model to test as. Default: whatever the device reports. Required "
        "when the device is not recognised.",
    )
    parser.add_argument(
        "--power",
        type=int,
        default=DEFAULT_TEST_POWER_W,
        metavar="WATTS",
        help=f"power to test each control method at. Default "
        f"{DEFAULT_TEST_POWER_W}, between {MIN_TEST_POWER_W} and {MAX_TEST_POWER_W}.",
    )
    parser.add_argument(
        "--reserve-probe",
        action="store_true",
        help="instead of the control methods, test whether writing the backup "
        "reserve (40536) does what setting it in the app does: charge from the "
        "grid when above the SOC, stop discharging when at it. --skip-manual "
        "leaves out the app reference cases.",
    )
    parser.add_argument(
        "--switch-probe",
        action="store_true",
        help="instead of the control methods, test whether bits 8-9 of 40534 (and "
        "40632, if they do nothing) block the battery: hold, no discharge, no "
        "charge. About an hour; asks before each step unless --yes. Saves a log "
        "and JSON in --out-dir.",
    )
    parser.add_argument(
        "--steps",
        default=",".join(str(number) for number in SWITCH_STEP_NUMBERS),
        metavar="N,N",
        help="with --switch-probe, the steps to run. Default: all; 5 only runs when "
        "1 to 3 had no effect, or when 1 is left out.",
    )
    parser.add_argument(
        "--discharge-from",
        type=float,
        default=SWITCH_SOC_RANGE[0],
        metavar="PCT",
        help="with --switch-probe, the SOC from which steps that only need the "
        f"battery to discharge run. Default {SWITCH_SOC_RANGE[0]:.0f}; a few "
        "percent is enough while the house draws more than the solar.",
    )
    parser.add_argument(
        "--lapse",
        type=float,
        default=SWITCH_FAILSAFE_GAP_S,
        metavar="SECONDS",
        help="with --switch-probe, how long step 6 stops the heartbeat under "
        f"switch 3. Default {SWITCH_FAILSAFE_GAP_S}.",
    )
    parser.add_argument(
        "--out-dir",
        default=".",
        metavar="DIR",
        help="with --switch-probe, where the log and JSON go. Default: here.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="start without asking for confirmation; with --switch-probe, only "
        "skips the question before each step",
    )
    parser.add_argument(
        "--skip-manual",
        action="store_true",
        help="skip battery saver and the settings, which need checking in the app",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="start even though the inverter already reports Modbus control",
    )
    parser.add_argument(
        "--no-handback-wait",
        action="store_true",
        help="skip watching the inverter return to the app at the end (saves 80s)",
    )
    parser.add_argument(
        "--show-serial", action="store_true", help="the serial is masked by default"
    )
    parser.add_argument(
        "--json",
        metavar="PATH",
        help="also write the report as JSON, the form the run_control_test action "
        "saves, to attach to an issue or compare with scripts/compare_reports.py",
    )
    arguments = parser.parse_args()
    if not MIN_TEST_POWER_W <= arguments.power <= MAX_TEST_POWER_W:
        parser.error(
            f"--power must be between {MIN_TEST_POWER_W} and {MAX_TEST_POWER_W}"
        )
    if arguments.switch_probe and arguments.reserve_probe:
        parser.error("--switch-probe and --reserve-probe run separately")
    try:
        arguments.steps = tuple(
            int(number) for number in arguments.steps.split(",") if number.strip()
        )
    except ValueError:
        parser.error("--steps takes step numbers separated by commas")
    if unknown := set(arguments.steps) - set(SWITCH_STEP_NUMBERS):
        parser.error(f"--steps: no step {', '.join(map(str, sorted(unknown)))}")
    return arguments


def build_report(
    arguments: argparse.Namespace,
    version: str,
    identity: dict,
    model: models.InverterModel | None,
    conditions: dict,
    report: Report,
    outcome: str,
    abort_reason: str | None,
) -> core.ControlTestReport:
    """Return the run in the form shared with the integration's action."""
    now = datetime.now(UTC).astimezone().isoformat()
    return core.ControlTestReport(
        source="script",
        created_at=now,
        finished_at=now,
        integration_version=version,
        model=str(model) if model else None,
        firmware_version=identity.get("firmware_version"),
        protocol_version=identity.get("protocol_version"),
        parameters={
            "power_w": arguments.power,
            "settle_s": CONTROL_SETTLE_S,
            "reserve_probe": arguments.reserve_probe,
            "switch_probe": arguments.switch_probe,
        },
        conditions=conditions,
        heartbeat=report.heartbeat,
        manual_mode_bit=report.manual_mode_bit,
        manual_mode_bit_s=report.manual_mode_bit_s,
        features=report.controls,
        handback=report.handback,
        handback_s=report.handback_s,
        extra={
            "write_order": report.write_order,
            "battery_saver_and_settings": {
                key: str(value) for key, value in report.manual.items()
            },
            "grid_feed_switch": report.grid_feed,
            "reserve_probe": report.reserve,
            "switch_probe": report.switch,
        },
        outcome=outcome,
        abort_reason=abort_reason,
    )


def write_json(path: str, report: core.ControlTestReport) -> None:
    Path(path).write_text(
        json.dumps(report.to_dict(), indent=2, default=str) + "\n", encoding="utf-8"
    )
    print(f"Report written to {path}.")


def confirm(arguments: argparse.Namespace, manual: bool) -> bool:
    if arguments.switch_probe:
        print("This probe writes to the inverter. It takes about 90 minutes:")
        print("  - write a battery setpoint to check the 32-bit word order,")
        print(
            f"  - steps {', '.join(map(str, arguments.steps))}, each "
            f"{SWITCH_STEP_S // 60} minutes then {SWITCH_REST_S // 60} on the "
            "baseline: today's hold, then bits 8-9 of 40534 as hold, no discharge,"
        )
        print(
            "    no charge, against charge and discharge commands and a grid draw; "
            "40632 only if those do nothing;"
        )
        print(
            "    then a heartbeat lapse, a rewrite without the switch, switch changes "
            "and a release under a charge command,"
        )
        print("  - ask before each step, and for a 1-2 kW load during the hold,")
        print("  - return control to the EcoFlow app.")
        print(
            "It never sets bits 0-1 (off-grid, shutdown) or 10-31 of 40534, and stops "
            "and restores at once on off-grid, a fault or the system stopping."
        )
        print(
            "Turn off Modbus Control in Home Assistant a minute before, and have the "
            "EcoFlow app open. Ctrl+C stops the probe and restores the inverter."
        )
        # Asked even with --yes, which only skips the questions before each step.
        try:
            return input("Type yes to start: ").strip().lower() == "yes"
        except EOFError:
            return False
    if arguments.reserve_probe:
        minutes = len(RESERVE_CASES) * (RESERVE_SETTLE_S + RESERVE_RELEASE_S) // 60 + 3
        print(f"This probe writes to the inverter. It takes up to {minutes} minutes:")
        print("  - write a battery setpoint to check the 32-bit word order,")
        print(
            f"  - set the backup reserve {RESERVE_RAISE_PCT}% above the SOC and "
            "watch for grid charging, and to the SOC while discharging and watch "
            "the discharge stop,"
        )
        print(
            "    by writing 40536 under each control state, and by asking you to "
            "set it in the app as the reference; it goes back after each,"
        )
        print("  - check whether a value written in a session survives its end,")
        print("  - return control to the EcoFlow app.")
        print(
            "The battery may charge briefly from the grid. Run it when the battery "
            "is covering the house, so the floor cases can run too."
        )
        print("Turn off Modbus Control in Home Assistant first. Ctrl+C stops the probe")
        print("and restores the reserve.")
        if arguments.yes:
            return True
        try:
            return input("Type yes to start: ").strip().lower() == "yes"
        except EOFError:
            return False
    print("This test writes to the inverter. It takes about 5 to 10 minutes:")
    print("  - write a battery setpoint to check the 32-bit word order,")
    if manual:
        print("  - change battery saver, LED brightness and backup reserve; ask you to")
        print("    check each in the app; then restore them,")
    print(
        f"  - test the battery, system and inverter control methods at "
        f"{arguments.power} W in both directions (up to {CONTROL_SETTLE_S}s each),"
    )
    print("  - stop and restore grid export using the integration's switch sequence,")
    print("  - return control to the EcoFlow app.")
    print("Turn off Modbus Control in Home Assistant first. Ctrl+C stops the test")
    print("and restores the inverter.")
    if arguments.yes:
        return True
    try:
        return input("Type yes to start: ").strip().lower() == "yes"
    except EOFError:
        return False


def main() -> int:
    arguments = parse_arguments()
    manual = not arguments.skip_manual and sys.stdin.isatty()
    version = json.loads(MANIFEST.read_text(encoding="utf-8"))["version"]
    switch_run: SwitchRun | None = None
    switch_path: Path | None = None
    if arguments.switch_probe:
        stamp = datetime.now(UTC).astimezone().strftime("%Y%m%d-%H%M%S")
        switch_path = Path(arguments.out_dir) / f"switch-probe-{stamp}.json"
        switch_path.parent.mkdir(parents=True, exist_ok=True)
        log = switch_path.with_suffix(".log").open("w", encoding="utf-8")
        sys.stdout = Tee(sys.stdout, log)
        print(f"Logging to {switch_path.with_suffix('.log')}")
    print("EcoFlow PowerOcean control test")
    print(
        f"Version {version}; {arguments.host}:{arguments.port}; "
        f"unit {arguments.slave}\n"
    )
    if not confirm(arguments, manual):
        print("Nothing was written.")
        return 1
    print()

    client = ModbusTcpClient(arguments.host, port=arguments.port, timeout=10)
    if not client.connect():
        print(f"Could not connect to {arguments.host}:{arguments.port}.")
        print("Check the IP address and enable Modbus TCP in the EcoFlow app.")
        return 1

    reader = RegisterReader(client, arguments.slave)
    report = Report()
    identity: dict = {}
    model: models.InverterModel | None = None
    conditions: dict = {}
    abort_reason: str | None = None
    inverter: Inverter | None = None
    saver = False
    originals: dict[str, int | None] = {}
    # Set from the first write until everything is put back, so an interruption
    # anywhere in between still restores the inverter.
    needs_cleanup = False
    interrupted = False
    try:
        detected = report_device(reader, arguments.show_serial, identity)
        model = choose_model(arguments.model, detected)
        print(f"Testing as the {model.traits.display_name}.\n")
        reader.high_word_first = model.traits.high_word_first
        inverter = Inverter(client, reader, arguments.slave, model)

        raw, derived = preflight(inverter, arguments.force)
        conditions = core.conditions_of({**raw, **derived})
        saver = bool(derived.get("battery_saver_mode_ena"))
        originals = {key: inverter.read_int(key) for key in SETPOINT_KEYS}
        if arguments.switch_probe:
            switch_run = SwitchRun(
                started=datetime.now(UTC).astimezone().isoformat(),
                firmware=identity.get("firmware_version"),
                model=str(model),
            )
            check_switch_conditions(inverter)

        needs_cleanup = True
        test_write_order(inverter, report)
        if switch_run is not None:
            report.manual["battery saver and settings"] = "skipped (--switch-probe)"
            run_switch_probe(
                inverter,
                report,
                switch_run,
                saver,
                arguments.steps,
                arguments.yes,
                arguments.discharge_from,
                arguments.lapse,
            )
            if inverter.heartbeat_running:
                hand_back(inverter, report, saver, not arguments.no_handback_wait)
        elif arguments.reserve_probe:
            report.manual["battery saver and settings"] = "skipped (--reserve-probe)"
            run_reserve_probe(inverter, report, saver, manual)
            if inverter.heartbeat_running:
                hand_back(inverter, report, saver, not arguments.no_handback_wait)
        else:
            if manual:
                print("Have the EcoFlow app open on this inverter for the next part.\n")
                test_battery_saver(inverter, report, saver, manual)
                test_settings(inverter, report, manual)
            else:
                reason = (
                    "skipped (--skip-manual)"
                    if arguments.skip_manual
                    else "skipped, no terminal to answer in"
                )
                report.manual["battery saver and settings"] = reason
            if take_control(inverter, report):
                for test in CORE_TESTS:
                    test_control(inverter, report, test, arguments.power, saver)
                test_hold_switch(inverter, report, saver)
                test_grid_feed(inverter, report, arguments.power, saver)
                hand_back(inverter, report, saver, not arguments.no_handback_wait)
        restore_originals(inverter, originals)
        needs_cleanup = False
    except KeyboardInterrupt:
        interrupted = True
        abort_reason = "interrupted"
        print("\n\nInterrupted.")
    except Aborted as reason:
        abort_reason = str(reason)
        print(f"Stopped: {reason}\n")
        if switch_run is not None and needs_cleanup:
            print(
                "  Check the system and the EcoFlow app before running anything else.\n"
            )
    finally:
        if inverter is not None and needs_cleanup:
            print("Restoring the inverter...")
            try:
                # Also writes 40632 back to 0 if a step touched it.
                release_switch(inverter, saver)
                # The grid feed settings are only acted on under control, so they
                # go back before the heartbeat stops.
                restore_originals(inverter, originals)
                inverter.heartbeat_running = False
                print(
                    "  Default method selected and setpoints restored. The app takes "
                    f"control within {const.HEARTBEAT_WINDOW_S}s."
                )
                for key, value in inverter.pending_settings.items():
                    print(
                        f"  Could not restore {key} to {render_setting(key, value)}; "
                        "set it in the app."
                    )
                if inverter.pending_app_reserve is not None:
                    print(
                        "  The backup reserve was raised in the app to "
                        f"{inverter.pending_app_reserve}%; set it back there."
                    )
                print()
            except (Exception, KeyboardInterrupt) as error:
                print(
                    f"  Restore failed ({error!r}). The inverter returns to the app "
                    f"without a heartbeat within "
                    f"{const.HEARTBEAT_WINDOW_S}s.\n"
                )
        if inverter is not None:
            print_summary(inverter, report)
            print(f"{reader.reads} reads; {inverter.writes} writes.")
        client.close()
        if switch_run is not None and switch_path is not None:
            switch_run.outcome = "done" if abort_reason is None else "aborted"
            switch_run.abort_reason = abort_reason
            print_switch_table(switch_run)
            write_switch_run(switch_path, switch_run)
        if arguments.json:
            write_json(
                arguments.json,
                build_report(
                    arguments,
                    version,
                    identity,
                    model,
                    conditions,
                    report,
                    "done" if abort_reason is None else "aborted",
                    abort_reason,
                ),
            )

    if interrupted:
        print("The test was interrupted, so the summary is incomplete.")
    print("Attach this report to the GitHub issue.")
    return 0 if inverter is not None and not interrupted else 1


if __name__ == "__main__":
    sys.exit(main())
