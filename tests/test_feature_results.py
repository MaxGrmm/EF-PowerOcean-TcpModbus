"""The table of which special feature works on which model."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

from custom_components.ef_powerocean_tcpmodbus.powerocean.control_test_checks import (
    ControlTestMode,
    checklist,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.control_test_core import (
    CORE_TESTS,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.feature_results import (
    FEATURES,
    MODELS,
    Feature,
    Result,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import InverterModel

ROOT = Path(__file__).parents[1]
BY_OPTION = {feature.option: feature for feature in FEATURES if feature.option}
MODEL = InverterModel.OCEAN_2_SINGLE_PHASE


def test_every_feature_is_proven_by_checks_its_test_makes() -> None:
    assert len({feature.key for feature in FEATURES}) == len(FEATURES)
    for feature in FEATURES:
        made = (
            {test.name for test in CORE_TESTS}
            if feature.mode is ControlTestMode.METHODS
            else {key for key, _ in checklist(feature.mode)}
        )
        assert set(feature.checks) <= made, feature.key


def test_what_a_model_ignored_names_its_firmware() -> None:
    """It is asked for again on newer firmware, which needs one to compare with."""
    for feature in FEATURES:
        for model, result in feature.results.items():
            assert result.works or result.firmware, (feature.key, model)


@pytest.mark.parametrize("option", sorted(BY_OPTION))
@pytest.mark.parametrize("model", MODELS)
def test_a_model_is_native_exactly_where_a_result_says_it_works(
    model: InverterModel, option: str
) -> None:
    result = BY_OPTION[option].results.get(model)
    traits = model.traits
    later = [changes for changes in traits.from_firmware.values() if option in changes]
    native = traits.option_values()[option] == "native" or bool(later)

    assert native == (result is not None and result.works), (
        f"set {option} of {model.name} in models.py to what feature_results.py says"
    )


@pytest.mark.parametrize(
    ("result", "asked"),
    (
        (None, True),
        (Result(True, "3.0.9.1", 1), False),
        (Result(True, None, 1), False),
        (Result(False, "3.0.9.1", 1), True),
        (Result(False, "3.0.10.1", 1), False),
        (Result(False, "3.0.11.1", 1), False),
    ),
)
def test_only_what_would_tell_something_new_is_asked(
    result: Result | None, asked: bool
) -> None:
    results = {} if result is None else {MODEL: result}
    feature = Feature("key", "Name", ControlTestMode.METHODS, (), results)

    assert feature.wanted(MODEL, "3.0.10.1") is asked
    assert not feature.wanted(InverterModel.POWEROCEAN_DC_FIT, "3.0.10.1")


@pytest.mark.parametrize(
    ("verdicts", "works"),
    (
        (("passed", "passed"), True),
        (("passed", "failed"), False),
        (("refused", "skipped"), False),
        (("passed", "inconclusive"), None),
        (("passed",), None),
    ),
)
def test_a_report_is_judged_by_the_checks_that_prove_it(
    verdicts: tuple[str, ...], works: bool | None
) -> None:
    feature = Feature("key", "Name", ControlTestMode.BATTERY_RESERVE, ("a", "b"))
    checks = [
        {"key": key, "verdict": verdict}
        for key, verdict in zip("ab", verdicts, strict=False)
    ]
    report = {"mode": "battery_reserve", "checks": checks, "features": []}

    assert feature.judge(report) is works
    assert feature.judge({**report, "mode": "methods"}) is None


def _script() -> Any:
    path = ROOT / ".github/scripts/update_feature_table.py"
    spec = importlib.util.spec_from_file_location("update_feature_table", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_readme_shows_the_results(tmp_path: Path) -> None:
    script = _script()
    readme = tmp_path / "README.md"
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    readme.write_text(text, encoding="utf-8")
    assert script.main(readme) == 0, "run .github/scripts/update_feature_table.py"

    readme.write_text(text.replace("Unknown", "Works"), encoding="utf-8")
    assert script.main(readme) == 1
    assert readme.read_text(encoding="utf-8") == text
