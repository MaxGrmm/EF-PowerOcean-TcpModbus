"""The traits a user may override in the options, with the model's as default."""

from __future__ import annotations

from custom_components.ef_powerocean_tcpmodbus.powerocean.models import (
    HoldSupport,
    InverterModel,
    ModelTraits,
    ReserveSupport,
)

PLUS = InverterModel.POWEROCEAN_PLUS.traits
OCEAN = InverterModel.OCEAN_2_THREE_PHASE.traits


def test_the_overridable_traits_are_the_battery_reserve_and_hold() -> None:
    assert [item.name for item in ModelTraits.options()] == [
        "battery_reserve",
        "battery_hold",
    ]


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
