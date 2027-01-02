"""Which special features work on which model, as far as anyone has tested.

Only for a feature that an inverter can silently ignore, and whose result changes what
the integration does. Everything else is assumed to work, as a user notices when it
does not.

This one table decides what owners who turned on Help test features are asked to test,
what the README's table shows, and what the summary of a shared report points out:

- A new result: add or replace the model's entry under `results`.
- A new feature: add an entry to FEATURES, with the control test that proves it.
- A new model: nothing. Every feature without a result is unknown on it.
- A new firmware: nothing. What a model ignored is asked for again from then on.

Imports nothing from Home Assistant, as scripts read it too.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from .control_test_checks import (
    BATTERY_POINT,
    RESERVE_CHECKS,
    CheckVerdict,
    ControlTestMode,
    target_check,
)
from .control_test_core import Verdict
from .models import InverterModel, firmware_number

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
class Result:
    """What a test showed on one model."""

    works: bool
    # The firmware it was seen on. Only an older result that works may lack it.
    firmware: str | None
    # The issue or pull request that shows it.
    issue: int


@dataclass(frozen=True)
class Feature:
    key: str
    name: str
    # The control test that proves it, and its checks, or core tests, that must pass.
    mode: ControlTestMode
    checks: tuple[str, ...]
    results: Mapping[InverterModel, Result] = field(default_factory=dict)
    # The trait it turns on, by its key in the options: a model's trait is native
    # exactly when its result says that it works, which a test keeps true.
    option: str | None = None
    # The models worth asking about. The others are assumed to work.
    models: tuple[InverterModel, ...] = MODELS

    def wanted(self, model: InverterModel, firmware: str) -> bool:
        """Return whether a test on this inverter would tell something new.

        What a model ignored is asked for again on newer firmware only, as EcoFlow
        may have added it since.
        """
        if model not in self.models:
            return False
        if (result := self.results.get(model)) is None:
            return True
        return (
            not result.works
            and result.firmware is not None
            and firmware_number(firmware) > firmware_number(result.firmware)
        )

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


_Model = InverterModel
FEATURES: Final = (
    Feature(
        "control_modes",
        "Charge, discharge, import and export",
        ControlTestMode.METHODS,
        ("battery charge", "battery discharge", "grid draw", "grid feed"),
        {
            _Model.POWEROCEAN_PLUS: Result(True, "3.0.20.54", 71),
            _Model.POWEROCEAN_THREE_PHASE: Result(True, None, 71),
            _Model.OCEAN_2_SINGLE_PHASE: Result(False, "6.50.99.65", 132),
            _Model.OCEAN_2_PLUS_SINGLE_PHASE: Result(True, "1.0.3.37", 144),
        },
        models=(_Model.POWEROCEAN_SINGLE_PHASE, _Model.OCEAN_2_SINGLE_PHASE),
    ),
    Feature(
        "native_reserve",
        "Native Battery Reserve",
        ControlTestMode.BATTERY_RESERVE,
        tuple(key for key, _ in RESERVE_CHECKS),
        {
            _Model.POWEROCEAN_PLUS: Result(True, "3.0.22.23", 346),
            _Model.POWEROCEAN_THREE_PHASE: Result(True, None, 50),
        },
        option="battery_reserve",
    ),
    Feature(
        "native_hold",
        "Native Battery Hold",
        ControlTestMode.BATTERY_SWITCH,
        ("switch_3_charge", "switch_3_discharge"),
        {
            _Model.POWEROCEAN_PLUS: Result(True, "3.0.21.24", 264),
            _Model.POWEROCEAN_THREE_PHASE: Result(False, "5.2.38.81", 301),
            _Model.OCEAN_2_THREE_PHASE: Result(False, "1.0.4.70", 295),
        },
        option="battery_hold",
    ),
    Feature(
        "one_way_switches",
        "One-way battery switches",
        ControlTestMode.BATTERY_SWITCH,
        ("switch_1_charge", "switch_2_discharge"),
        {_Model.POWEROCEAN_PLUS: Result(False, "3.0.22.23", 271)},
    ),
    Feature(
        "new_control",
        "Newer control registers",
        ControlTestMode.NEW_CONTROL,
        tuple(target_check(BATTERY_POINT, sign)[0] for sign in (1, -1)),
        {
            _Model.POWEROCEAN_PLUS: Result(False, "3.0.22.23", 327),
            _Model.OCEAN_2_THREE_PHASE: Result(False, "1.0.4.70", 327),
            _Model.OCEAN_2_PLUS_SINGLE_PHASE: Result(False, "1.0.4.43", 327),
        },
    ),
)
