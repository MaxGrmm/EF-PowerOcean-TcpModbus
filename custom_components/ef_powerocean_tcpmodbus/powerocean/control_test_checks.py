"""The control test's modes beyond the control methods, and how their checks judge.

Each mode checks a behaviour the integration cannot yet confirm on every model:

- battery_switch: switches 1, 2 and 3 (bits 8-9 of 40534) in Automatic and against
  charge and discharge commands, and whether switch 3 outlives the heartbeat.
  Native Battery Hold relies on switch 3.
- import_limit: grid draw in steps, to find a cap such as the ~3.3 kW that a
  16 A breaker capacity (40540) held an Ocean 2 Plus to under Modbus (#144).
- battery_reserve: whether a reserve written to 40536 under Modbus charges the
  battery and stops its discharge, which a native Battery Reserve needs.
- new_control: the newer control interface (45633-45655), its targets, its battery
  power limits, and whether they outlive the heartbeat.

Like control_test_core, nothing here talks to the inverter or imports Home
Assistant. A sample is a trace_sample with its time "t" in seconds.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any, Final

from .models import BatterySwitch, ControlMode


class ControlTestMode(StrEnum):
    METHODS = "methods"
    BATTERY_SWITCH = "battery_switch"
    IMPORT_LIMIT = "import_limit"
    BATTERY_RESERVE = "battery_reserve"
    NEW_CONTROL = "new_control"


# How a run takes several modes. The control methods come first, as the other modes
# rely on them. The import limit charges the battery, so it follows the reserve, which
# needs room above the SOC. The switch and the newer registers come last: they can
# leave the battery blocked, which would spoil the modes after them.
RUN_ORDER: Final = (
    ControlTestMode.METHODS,
    ControlTestMode.BATTERY_RESERVE,
    ControlTestMode.IMPORT_LIMIT,
    ControlTestMode.BATTERY_SWITCH,
    ControlTestMode.NEW_CONTROL,
)
# About how long each takes, as docs/battery-control.md says.
MODE_MINUTES: Final = {
    ControlTestMode.METHODS: 10,
    ControlTestMode.BATTERY_RESERVE: 5,
    ControlTestMode.IMPORT_LIMIT: 7,
    ControlTestMode.BATTERY_SWITCH: 20,
    ControlTestMode.NEW_CONTROL: 30,
}


class CheckVerdict(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    # A value with no right or wrong, such as the highest grid draw.
    MEASURED = "measured"
    # The house and the sun left nothing to see.
    INCONCLUSIVE = "inconclusive"
    # The battery had no room, such as when full.
    SKIPPED = "skipped"
    # The inverter refused the write, as when it lacks the register.
    REFUSED = "refused"


@dataclass
class CheckResult:
    key: str
    name: str
    verdict: CheckVerdict
    detail: str = ""
    values: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "verdict": str(self.verdict)}


# ── What the battery did ─────────────────────────────────────────────────────

# Left out of a phase: the battery took 10-12 s to stop under switch 3 on a
# PowerOcean Plus.
SETTLE_S: Final = 15.0
PHASE_S: Final = 45.0
MOVE_W: Final = 150.0
HOLD_P95_W: Final = 50.0
# Charge below the second, discharge above the first and clear of the reserve.
SOC_RANGE: Final = (10.0, 90.0)

CHARGED: Final = "charged"
DISCHARGED: Final = "discharged"
BLOCKED: Final = "blocked"


def settled(samples: Sequence[Mapping[str, Any]], settle_s: float) -> list[float]:
    """Return the battery powers after the settle time."""
    if not samples:
        return []
    start = float(samples[0]["t"])
    return [
        float(s["battery_power"])
        for s in samples
        if float(s["t"]) - start >= settle_s and s.get("battery_power") is not None
    ]


def battery_did(powers: Sequence[float]) -> str:
    """Return charged, discharged, blocked, or in between."""
    if not powers:
        return "unread"
    mean = statistics.fmean(powers)
    if mean >= MOVE_W:
        return CHARGED
    if mean <= -MOVE_W:
        return DISCHARGED
    ordered = sorted(abs(p) for p in powers)
    if ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)] <= HOLD_P95_W:
        return BLOCKED
    return "in between"


def mean_of(samples: Sequence[Mapping[str, Any]], key: str) -> float | None:
    values = [float(s[key]) for s in samples if s.get(key) is not None]
    return round(statistics.fmean(values), 1) if values else None


def room_for(frame: Mapping[str, Any], charging: bool) -> str:
    """Return why the SOC leaves the battery no room, if it does."""
    soc = frame.get("battery_soc")
    if soc is None:
        return ""
    reserve = float(frame.get("min_soc_limit") or 0)
    if charging and soc >= SOC_RANGE[1]:
        return f"battery at {soc:.0f}%, too full to charge"
    if not charging and soc <= max(reserve + 5, SOC_RANGE[0]):
        return f"battery at {soc:.0f}%, too close to its reserve"
    return ""


# ── The battery power switch ─────────────────────────────────────────────────


@dataclass(frozen=True)
class SwitchContext:
    """What the battery is told to do while the switches are tried."""

    key: str
    name: str
    method: ControlMode
    # +1 charge, -1 discharge, 0 the inverter's own self-consumption.
    sign: int


SWITCH_CONTEXTS: Final = (
    SwitchContext("automatic", "in Automatic", ControlMode.DEFAULT, 0),
    SwitchContext("charge", "against a charge command", ControlMode.BATTERY_LIMITS, 1),
    SwitchContext(
        "discharge", "against a discharge command", ControlMode.BATTERY_LIMITS, -1
    ),
)
SWITCHES: Final = (
    BatterySwitch.NO_CHARGE,
    BatterySwitch.NO_DISCHARGE,
    BatterySwitch.HOLD,
)
# Sent the integration's way after leaving a charge command, as on a change from
# Charge battery to Hold battery: the default word, then the switch once
# SWITCH_AFTER_METHOD_S has passed.
METHOD_CHANGE_KEY: Final = "switch_3_after_method_change"
METHOD_CHANGE_NAME: Final = "Switch 3 after leaving a charge command"
# Lifted without a heartbeat, the PowerOcean Plus took about 45 s to move again.
RELEASE_S: Final = 90.0
RELEASED_KEY: Final = "battery_free_after_test"
RELEASED_NAME: Final = "The battery covers the house again after the test"
FAILSAFE_KEY: Final = "switch_3_after_heartbeat"
FAILSAFE_NAME: Final = (
    "Switch 3 stays after the heartbeat stops, and lifts without it both ways"
)


def switch_key(context: SwitchContext, switch: BatterySwitch) -> str:
    return f"switch_{int(switch)}_{context.key}"


def switch_name(context: SwitchContext, switch: BatterySwitch) -> str:
    return f"Switch {int(switch)} {context.name}"


def expected(reference: str, switch: BatterySwitch) -> str:
    """Return what the battery should do under *switch*, as EcoFlow describes it.

    1 stops charging, 2 stops discharging, 3 both; the other way goes through.
    """
    stops = {
        BatterySwitch.NO_CHARGE: (CHARGED,),
        BatterySwitch.NO_DISCHARGE: (DISCHARGED,),
        BatterySwitch.HOLD: (CHARGED, DISCHARGED),
    }[switch]
    return BLOCKED if reference in stops else reference


def judge_switch(
    key: str, name: str, reference: str, switch: BatterySwitch, powers: Sequence[float]
) -> CheckResult:
    if reference not in (CHARGED, DISCHARGED):
        return CheckResult(
            key, name, CheckVerdict.INCONCLUSIVE, f"without a switch: {reference}"
        )
    did, want = battery_did(powers), expected(reference, switch)
    mean = statistics.fmean(powers) if powers else 0.0
    if want == reference and did == want:
        # Nothing for this switch to stop, so it shows nothing.
        return CheckResult(
            key,
            name,
            CheckVerdict.INCONCLUSIVE,
            f"the battery {reference}, which switch {int(switch)} lets through",
            {"mean_w": round(mean, 1)},
        )
    return CheckResult(
        key,
        name,
        CheckVerdict.PASSED if did == want else CheckVerdict.FAILED,
        f"{did} ({mean:+.0f} W), expected {want}",
        {"mean_w": round(mean, 1)},
    )


# ── Import limit ─────────────────────────────────────────────────────────────

IMPORT_STEP_W: Final = 1500
DEFAULT_IMPORT_LIMIT_W: Final = 5000
MAX_IMPORT_LIMIT_W: Final = 10000
IMPORT_S: Final = 60.0
# Grid draw took up to 30 s to ramp on a PowerOcean Plus.
IMPORT_RAMP_S: Final = 30.0
CHARGE_MARGIN_W: Final = 300.0
IMPORT_CEILING: Final = ("import_ceiling", "Highest grid import under Modbus")


def import_steps(limit_w: float) -> list[int]:
    steps = list(range(IMPORT_STEP_W, int(limit_w) + 1, IMPORT_STEP_W))
    if not steps or steps[-1] < int(limit_w):
        steps.append(int(limit_w))
    return steps


def import_room(target_w: float, frame: Mapping[str, Any], charge_max_w: float) -> str:
    """Return why the battery cannot take a grid draw of *target_w*, if so."""
    if reason := room_for(frame, charging=True):
        return reason
    house = float(frame.get("house_power") or 0)
    needed = target_w - house + float(frame.get("solar_power") or 0)
    if needed > charge_max_w - CHARGE_MARGIN_W:
        return f"the battery would charge at {needed:.0f} W, above its limit"
    return ""


def judge_import(
    target_w: int, samples: Sequence[Mapping[str, Any]], ramp_s: float
) -> CheckResult:
    start = float(samples[0]["t"]) if samples else 0.0
    tail = [s for s in samples if float(s["t"]) - start >= ramp_s]
    grid, battery = mean_of(tail, "grid_power"), mean_of(tail, "battery_power")
    key, name = f"grid_draw_{target_w}", f"Grid draw at {target_w} W"
    values = {"grid_w": grid, "battery_w": battery}
    if grid is None:
        return CheckResult(key, name, CheckVerdict.INCONCLUSIVE, "no readings", values)
    reached = abs(grid - target_w) <= max(150.0, target_w * 0.05)
    return CheckResult(
        key,
        name,
        CheckVerdict.PASSED if reached else CheckVerdict.FAILED,
        f"grid {grid:+.0f} W, battery {battery or 0:+.0f} W",
        values,
    )


def import_ceiling(steps: Sequence[CheckResult]) -> CheckResult:
    key, name = IMPORT_CEILING
    reached = [s.values["grid_w"] for s in steps if s.values.get("grid_w") is not None]
    if not reached:
        return CheckResult(key, name, CheckVerdict.INCONCLUSIVE, "no step ran")
    short = [s.values["grid_w"] for s in steps if s.verdict is CheckVerdict.FAILED]
    detail = f"{max(reached):.0f} W"
    if len(short) >= 2 and max(short) - min(short) <= 300:
        detail += f"; the grid stopped at about {statistics.fmean(short):.0f} W"
    return CheckResult(
        key, name, CheckVerdict.MEASURED, detail, {"grid_w": max(reached)}
    )


# ── Battery reserve ──────────────────────────────────────────────────────────

RESERVE_S: Final = 90.0
RESERVE_ABOVE_SOC: Final = 10
RESERVE_CHECKS: Final = (
    ("reserve_charge", "A reserve above the SOC charges the battery"),
    ("reserve_floor", "A reserve at the SOC stops the discharge"),
)


def reserve_target(key: str, soc: float | None) -> tuple[int, str]:
    """Return the reserve to write, or 0 and why the SOC rules it out."""
    if soc is None:
        return 0, "the SOC is unreadable"
    if key == "reserve_charge":
        if soc > 100 - RESERVE_ABOVE_SOC - 5:
            return 0, f"battery at {soc:.0f}%, too full"
        return math.ceil(soc) + RESERVE_ABOVE_SOC, ""
    if soc < 15:
        return 0, f"battery at {soc:.0f}%, too low"
    return math.floor(soc), ""


def judge_reserve(key: str, name: str, before: str, after: str) -> CheckResult:
    needs = DISCHARGED if key == "reserve_floor" else None
    if (needs and before != needs) or (not needs and before == CHARGED):
        return CheckResult(
            key, name, CheckVerdict.INCONCLUSIVE, f"before the write: {before}"
        )
    passed = after != DISCHARGED if needs else after == CHARGED
    return CheckResult(
        key,
        name,
        CheckVerdict.PASSED if passed else CheckVerdict.FAILED,
        f"{before} before, {after} after",
    )


# ── The newer control interface ──────────────────────────────────────────────

# On the Ocean 2 a limit of 0 means 0 W and this value means no limit. EcoFlow gives
# other models a range up to HIGHEST_LIMIT_W, so that is tried where it is refused.
NO_LIMIT_W: Final = 0x7FFFFFFF
HIGHEST_LIMIT_W: Final = 100_000
TARGET_S: Final = 60.0
TARGET_RAMP_S: Final = 30.0

CONTROL_POINT_KEY: Final = "control_point"
CHARGE_LIMIT_KEY: Final = "control_battery_charge_limit"
DISCHARGE_LIMIT_KEY: Final = "control_battery_discharge_limit"


@dataclass(frozen=True)
class ControlPoint:
    """One value of the control point register, and the target it applies."""

    key: str
    name: str
    value: int
    target_key: str
    # Where the target may show; nothing is known to measure the grid port itself.
    measure_keys: tuple[str, ...]


BATTERY_POINT: Final = ControlPoint(
    "battery", "Battery target", 1, "control_battery_target", ("battery_power",)
)
CONTROL_POINTS: Final = (
    BATTERY_POINT,
    ControlPoint("meter", "Meter target", 2, "control_meter_target", ("grid_power",)),
    ControlPoint(
        "inverter",
        "Inverter target",
        3,
        "control_inverter_target",
        ("inverter_output_power",),
    ),
    ControlPoint(
        "grid_port",
        "Grid port target",
        4,
        "control_grid_port_target",
        ("inverter_output_power", "grid_power"),
    ),
)
ZERO_TARGET: Final = ("battery_target_0", "Battery target of 0 W holds the battery")
CHARGE_LIMIT: Final = ("charge_limit", "Charge limit at half the power")
CHARGE_LIMIT_0: Final = ("charge_limit_0", "Charge limit of 0 W stops charging")
DISCHARGE_LIMIT: Final = ("discharge_limit", "Discharge limit at half the power")
DISCHARGE_LIMIT_0: Final = (
    "discharge_limit_0",
    "Discharge limit of 0 W stops discharging",
)
AUTOMATIC_LIMIT_0: Final = (
    "limit_0_automatic",
    "A limit of 0 W stops the battery in Automatic",
)
TARGET_LAPSE: Final = (
    "target_after_heartbeat",
    "Battery target after the heartbeat stops",
)
LIMIT_LAPSE: Final = ("limit_after_heartbeat", "Limit after the heartbeat stops")


def target_check(point: ControlPoint, sign: int) -> tuple[str, str]:
    way = "positive" if sign > 0 else "negative"
    return f"{point.key}_target_{way}", f"{point.name}, {way}"


def limit_to_restore(words: Sequence[int] | None) -> int | None:
    """Return the limit *words* held, or None to lift it instead.

    Tried in both word orders, as the order is not confirmed for these registers. A 0
    is lifted: it may mean no limit was ever set, but written it may stop the battery.
    """
    if words is None or len(words) != 2:
        return None
    for high, low in (words, reversed(words)):
        value = high << 16 | low
        if 0 < value <= HIGHEST_LIMIT_W or value == NO_LIMIT_W:
            return value
    return None


def power_of(sample: Mapping[str, Any], key: str) -> float | None:
    """Return a power, with the inverter's worked out where it is unreadable."""
    value = sample.get(key)
    if value is None and key == "inverter_output_power":
        battery, solar = sample.get("battery_power"), sample.get("solar_power")
        if battery is not None and solar is not None:
            return float(battery) - float(solar)
    return None if value is None else float(value)


def _near(value: float | None, target: float) -> bool:
    return value is not None and abs(value - target) <= max(200.0, abs(target) * 0.15)


def judge_target(
    point: ControlPoint,
    target: float,
    before: Mapping[str, Any],
    samples: Sequence[Mapping[str, Any]],
    ramp_s: float,
) -> CheckResult:
    """Say whether a reading went to the target, and with which sign.

    The sign is not documented, so a reading at minus the target counts as followed.
    """
    key, name = target_check(point, 1 if target > 0 else -1)
    start = float(samples[0]["t"]) if samples else 0.0
    tail = [s for s in samples if float(s["t"]) - start >= ramp_s]
    was = {k: power_of(before, k) for k in point.measure_keys}
    now: dict[str, float | None] = {}
    for k in point.measure_keys:
        powers = [p for s in tail if (p := power_of(s, k)) is not None]
        now[k] = round(statistics.fmean(powers), 1) if powers else None
    values: dict[str, Any] = {"target_w": target, "before_w": was, "measured_w": now}
    readings = ", ".join(f"{k} {v:+.0f} W" for k, v in now.items() if v is not None)
    if not readings:
        return CheckResult(key, name, CheckVerdict.INCONCLUSIVE, "no readings", values)
    detail = f"target {target:+.0f} W, {readings}"
    already = False
    for sign in (1, -1):
        reached = [k for k, v in now.items() if _near(v, sign * target)]
        moved = [k for k in reached if not _near(was[k], sign * target)]
        if moved:
            values |= {"sign": sign, "followed_by": moved}
            if sign < 0:
                detail += "; followed with the sign reversed"
            return CheckResult(key, name, CheckVerdict.PASSED, detail, values)
        already = already or bool(reached)
    if already:
        return CheckResult(
            key,
            name,
            CheckVerdict.INCONCLUSIVE,
            f"{detail}; it was there before the command",
            values,
        )
    return CheckResult(key, name, CheckVerdict.FAILED, detail, values)


def judge_limit(
    check: tuple[str, str],
    reference: str,
    limit: float,
    powers: Sequence[float],
    what: str = "limit",
) -> CheckResult:
    """Say whether a battery that *reference* describes stays at *limit*."""
    if reference not in (CHARGED, DISCHARGED):
        return CheckResult(
            *check, CheckVerdict.INCONCLUSIVE, f"without the {what}: {reference}"
        )
    if not powers:
        return CheckResult(*check, CheckVerdict.INCONCLUSIVE, "no readings")
    mean = statistics.fmean(powers)
    if limit:
        held = _near(mean, limit if reference == CHARGED else -limit)
    else:
        held = battery_did(powers) == BLOCKED
    return CheckResult(
        *check,
        CheckVerdict.PASSED if held else CheckVerdict.FAILED,
        f"{reference} before; {mean:+.0f} W with a {what} of {limit:.0f} W",
        {"limit_w": limit, "mean_w": round(mean, 1)},
    )


def judge_lapse(
    check: tuple[str, str], during: str, wanted: str, after: Sequence[float]
) -> CheckResult:
    """Say whether what held under the heartbeat still holds without it."""
    if during != wanted:
        return CheckResult(
            *check, CheckVerdict.INCONCLUSIVE, f"with the heartbeat: {during}"
        )
    did = battery_did(after)
    mean = statistics.fmean(after) if after else 0.0
    kept = did == wanted
    return CheckResult(
        *check,
        CheckVerdict.MEASURED,
        f"{'still active' if kept else 'no longer active'}: {did} ({mean:+.0f} W)",
        {"kept": kept, "mean_w": round(mean, 1)},
    )


def checklist(mode: ControlTestMode) -> list[tuple[str, str]]:
    """Return a mode's checks as (key, name); the methods mode has its features."""
    if mode is ControlTestMode.BATTERY_SWITCH:
        return [
            *(
                (switch_key(c, s), switch_name(c, s))
                for c in SWITCH_CONTEXTS
                for s in SWITCHES
            ),
            (METHOD_CHANGE_KEY, METHOD_CHANGE_NAME),
            (FAILSAFE_KEY, FAILSAFE_NAME),
            (RELEASED_KEY, RELEASED_NAME),
        ]
    if mode is ControlTestMode.IMPORT_LIMIT:
        return [IMPORT_CEILING]
    if mode is ControlTestMode.BATTERY_RESERVE:
        return list(RESERVE_CHECKS)
    if mode is ControlTestMode.NEW_CONTROL:
        return [
            *(target_check(p, sign) for p in CONTROL_POINTS for sign in (1, -1)),
            ZERO_TARGET,
            CHARGE_LIMIT,
            CHARGE_LIMIT_0,
            DISCHARGE_LIMIT,
            DISCHARGE_LIMIT_0,
            AUTOMATIC_LIMIT_0,
            TARGET_LAPSE,
            LIMIT_LAPSE,
            (RELEASED_KEY, RELEASED_NAME),
        ]
    return []
