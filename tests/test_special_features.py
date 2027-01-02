"""The table of which special feature works on which model."""

from __future__ import annotations

import importlib.util
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from custom_components.ef_powerocean_tcpmodbus.powerocean.control_test_checks import (
    ControlTestMode,
    checklist,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.control_test_core import (
    CORE_TESTS,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import (
    MODEL_TRAITS,
    Ignored,
    InverterModel,
    Result,
    SpecialFeature,
    Works,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.special_features import (
    FEATURES,
)

ROOT = Path(__file__).parents[1]
MODEL = InverterModel.OCEAN_2_SINGLE_PHASE


def test_every_feature_is_proven_by_checks_its_test_makes() -> None:
    assert [feature.key for feature in FEATURES] == list(SpecialFeature)
    for feature in FEATURES:
        made = (
            {test.name for test in CORE_TESTS}
            if feature.mode is ControlTestMode.METHODS
            else {key for key, _ in checklist(feature.mode)}
        )
        assert set(feature.checks) <= made, feature.key


@pytest.mark.parametrize(
    ("result", "asked"),
    (
        (None, True),
        (Works(1), False),
        (Works(None), False),
        # Older firmware than the first known to work: an update is the answer.
        (Works(1, since="3.0.11.1"), False),
        # Compared as numbers: as text, 9 would come after 10.
        (Ignored(1, on="3.0.9.1"), True),
        (Ignored(1, on="3.0.10.1"), False),
        (Ignored(1, on="3.0.11.1"), False),
    ),
)
def test_only_what_would_tell_something_new_is_asked(
    monkeypatch: pytest.MonkeyPatch, result: Result | None, asked: bool
) -> None:
    feature = FEATURES[0]
    results = {feature.key: result} if result else {}
    for model in (MODEL, InverterModel.POWEROCEAN_DC_FIT):
        traits = replace(model.traits, results=results)
        monkeypatch.setitem(cast(Any, MODEL_TRAITS), model, traits)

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
    feature = replace(
        FEATURES[0], mode=ControlTestMode.BATTERY_RESERVE, checks=("a", "b")
    )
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
