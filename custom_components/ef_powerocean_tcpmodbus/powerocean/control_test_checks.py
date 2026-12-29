"""The control test's modes beyond the control methods, and how their checks judge.

Each mode checks a behaviour the integration cannot yet confirm on every model:

- battery_switch: switches 1, 2 and 3 (bits 8-9 of 40534) in Automatic and against
  charge and discharge commands, and whether switch 3 outlives the heartbeat.
  Native Battery Hold relies on switch 3.
- import_limit: grid draw in steps, to find a cap such as the ~3.3 kW that a
  16 A breaker capacity (40540) held an Ocean 2 Plus to under Modbus (#144).
- battery_reserve: whether a reserve written to 40536 under Modbus charges the
  battery and stops its discharge, which a native Battery Reserve needs.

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


# How a run takes several modes. The control methods come first, as the other modes
# rely on them. The import limit charges the battery, so it follows the reserve, which
# needs room above the SOC. The switch comes last: it is the one that can leave the
# battery blocked, which would spoil the modes after it.
RUN_ORDER: Final = (
    ControlTestMode.METHODS,
    ControlTestMode.BATTERY_RESERVE,
    ControlTestMode.IMPORT_LIMIT,
    ControlTestMode.BATTERY_SWITCH,
)
# About how long each takes, as docs/battery-control.md says.
MODE_MINUTES: Final = {
    ControlTestMode.METHODS: 10,
    ControlTestMode.BATTERY_RESERVE: 5,
    ControlTestMode.IMPORT_LIMIT: 7,
    ControlTestMode.BATTERY_SWITCH: 20,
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
    return []
