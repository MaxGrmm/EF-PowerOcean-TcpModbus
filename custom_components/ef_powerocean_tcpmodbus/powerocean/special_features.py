"""The features that an inverter can silently ignore, and the test that proves each.

Only for a feature whose result changes what the integration does. Everything else is
assumed to work, as a user notices when it does not. What tests showed is in the
traits of each model (MODEL_TRAITS in models.py), and the rest follows from it: what
owners with Help test features on are asked to test, the README's table, and what the
summary of a shared report points out.

Imports nothing from Home Assistant, as scripts read it too.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from .control_test_checks import (
    BATTERY_POINT,
    RESERVE_CHECKS,
    CheckVerdict,
    ControlTestMode,
    target_check,
)
from .control_test_core import Verdict
from .models import Ignored, InverterModel, SpecialFeature, firmware_number

WORKED: Final = frozenset({CheckVerdict.PASSED, Verdict.FOLLOWED})
DID_NOT: Final = frozenset(
    {
        CheckVerdict.FAILED,
        CheckVerdict.REFUSED,
        Verdict.NOT_FOLLOWED,
        Verdict.WRITE_REFUSED,
    }
)
# The PowerOcean DC Fit is not supported at all.
MODELS: Final = tuple(
    model for model in InverterModel if model is not InverterModel.POWEROCEAN_DC_FIT
)


@dataclass(frozen=True)
class Feature:
    key: SpecialFeature
    name: str
    # The control test that proves it, and its checks, or core tests, that must pass.
    mode: ControlTestMode
    checks: tuple[str, ...]

    def wanted(self, model: InverterModel, firmware: str) -> bool:
        """Return whether a test on this inverter would tell something new.

        What a model ignored is asked for again on newer firmware only, as EcoFlow
        may have added it since.
        """
        if model not in MODELS:
            return False
        result = model.traits.results.get(self.key)
        if isinstance(result, Ignored):
            return firmware_number(firmware) > firmware_number(result.on)
        return result is None

    def judge(self, report: Mapping[str, Any]) -> bool | None:
        """Return whether it worked in a control test's report, or None if unclear."""
        if report.get("mode") != self.mode:
            return None
        verdicts = {
            item["name"]: item["verdict"] for item in report.get("features", ())
        } | {item["key"]: item["verdict"] for item in report.get("checks", ())}
        found = [verdicts.get(check) for check in self.checks]
        if any(verdict in DID_NOT for verdict in found):
            return False
        return True if all(verdict in WORKED for verdict in found) else None


FEATURES: Final = (
    Feature(
        SpecialFeature.CONTROL_MODES,
        "Charge, discharge, import and export",
        ControlTestMode.METHODS,
        ("battery charge", "battery discharge", "grid draw", "grid feed"),
    ),
    Feature(
        SpecialFeature.NATIVE_RESERVE,
        "Native Battery Reserve",
        ControlTestMode.BATTERY_RESERVE,
        tuple(key for key, _ in RESERVE_CHECKS),
    ),
    Feature(
        SpecialFeature.NATIVE_HOLD,
        "Native Battery Hold",
        ControlTestMode.BATTERY_SWITCH,
        ("switch_3_charge", "switch_3_discharge"),
    ),
    Feature(
        SpecialFeature.ONE_WAY_SWITCHES,
        "One-way battery switches",
        ControlTestMode.BATTERY_SWITCH,
        ("switch_1_charge", "switch_2_discharge"),
    ),
    Feature(
        SpecialFeature.NEW_CONTROL,
        "Newer control registers",
        ControlTestMode.NEW_CONTROL,
        tuple(target_check(BATTERY_POINT, sign)[0] for sign in (1, -1)),
    ),
)
