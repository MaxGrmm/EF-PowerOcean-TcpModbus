"""The traits a user may override in the options, with the model's as default."""

from __future__ import annotations

import pytest

from custom_components.ef_powerocean_tcpmodbus.powerocean.models import (
    OPTIONS,
    HoldSupport,
    Ignored,
    InverterModel,
    ModelTraits,
    ReserveSupport,
    Result,
    SpecialFeature,
    Works,
)

PLUS = InverterModel.POWEROCEAN_PLUS.traits
OCEAN = InverterModel.OCEAN_2_THREE_PHASE.traits


def test_the_options_are_the_battery_reserve_and_hold() -> None:
    assert set(PLUS.option_values()) == set(OPTIONS)
    assert set(OPTIONS) == {"battery_reserve", "battery_hold"}


def test_without_a_choice_the_models_traits_apply() -> None:
    assert PLUS.with_options({}) == PLUS
    assert OCEAN.with_options({}).battery_hold is HoldSupport.EMULATED


def test_a_choice_overrides_the_model() -> None:
    traits = OCEAN.with_options({"battery_hold": "native", "battery_reserve": "native"})

    assert traits.battery_hold is HoldSupport.NATIVE
    assert traits.battery_reserve is ReserveSupport.NATIVE
    # Everything else stays the model's.
    assert traits.high_word_first is OCEAN.high_word_first


def test_a_choice_that_is_no_value_of_the_trait_is_ignored() -> None:
    assert OCEAN.with_options({"battery_hold": "bogus"}).battery_hold is (
        HoldSupport.EMULATED
    )


def test_only_choices_that_differ_from_the_model_are_kept() -> None:
    options = {
        "inverter_model": "powerocean_plus",
        "scan_interval": 5,
        "battery_hold": "native",
        "battery_reserve": "native",
    }

    assert PLUS.overrides(options) == {
        "inverter_model": "powerocean_plus",
        "scan_interval": 5,
        "battery_reserve": "native",
    }
    assert OCEAN.overrides({"battery_hold": "native"}) == {"battery_hold": "native"}


@pytest.mark.parametrize(
    ("firmware", "supported"),
    (
        (None, {}),
        ("3.0.21.24", {}),
        # Compared as numbers: as text, 9 would come after 22.
        ("3.0.9.99", {}),
        ("3.0.22.23", {"battery_reserve": "native"}),
        ("3.0.100.1", {"battery_reserve": "native"}),
        ("4.0.0.0", {"battery_reserve": "native"}),
    ),
)
def test_the_plus_keeps_a_written_reserve_from_a_firmware_on(
    firmware: str | None, supported: dict[str, str]
) -> None:
    assert PLUS.firmware_options(firmware) == supported
    assert PLUS.battery_reserve is ReserveSupport.EMULATED


@pytest.mark.parametrize(
    ("result", "default", "offered"),
    (
        (None, "emulated", {}),
        (Ignored(1, on="1.0.9.0"), "emulated", {}),
        (Works(1), "native", {}),
        (Works(1, since="1.0.9.0"), "emulated", {"battery_hold": "native"}),
        (Works(1, since="1.0.11.0"), "emulated", {}),
    ),
)
def test_a_result_decides_the_option(
    result: Result | None, default: str, offered: dict[str, str]
) -> None:
    results = {SpecialFeature.NATIVE_HOLD: result} if result else {}
    traits = ModelTraits("Test", startup_voltage=90, results=results)

    assert traits.battery_hold == default
    assert traits.battery_reserve == "emulated"
    assert traits.firmware_options("1.0.10.0") == offered
    # The user's choice goes first, both ways.
    for choice in HoldSupport:
        assert traits.with_options({"battery_hold": choice}).battery_hold is choice
