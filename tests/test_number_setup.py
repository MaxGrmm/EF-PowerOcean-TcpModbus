"""The Battery Reserve number, native or emulated, and the number it replaced."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from custom_components.ef_powerocean_tcpmodbus import const, definitions, number
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import InverterModel
from tests.harness import MockConfigEntry


def fake_coordinator(*, native: bool) -> SimpleNamespace:
    control = SimpleNamespace(
        reserve_native=native,
        battery_reserve_soc=20.0,
        charge_limit_soc=100.0,
        async_set_battery_reserve_soc=None,
        async_set_charge_limit_soc=None,
        feature_power=lambda _feature: 0.0,
        feature_power_max=lambda _feature: 0.0,
    )
    return SimpleNamespace(
        control=control, inverter_model=InverterModel.POWEROCEAN_THREE_PHASE
    )


async def set_up(hass, *, native: bool) -> list:
    entry = MockConfigEntry(domain=const.DOMAIN, entry_id="entry")
    entry.add_to_hass(hass)
    entry.runtime_data = fake_coordinator(native=native)
    added: list = []
    await number.async_setup_entry(hass, entry, cast(AddEntitiesCallback, added.extend))
    return added


def reserve(entities: list):
    return next(
        entity
        for entity in entities
        if entity.entity_description.key == definitions.BATTERY_RESERVE_SOC_NUMBER.key
    )


async def test_the_retired_minimum_soc_number_is_removed(hass) -> None:
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "number",
        const.DOMAIN,
        f"entry_{const.RETIRED_MIN_SOC_NUMBER_KEY}",
    )

    entities = await set_up(hass, native=False)

    assert not registry.async_get_entity_id(
        "number", const.DOMAIN, f"entry_{const.RETIRED_MIN_SOC_NUMBER_KEY}"
    )
    assert not any(
        entity.entity_description.key == const.RETIRED_MIN_SOC_NUMBER_KEY
        for entity in entities
    )


async def test_the_battery_reserve_says_whether_it_is_native(hass) -> None:
    emulated = reserve(await set_up(hass, native=False))
    assert emulated.extra_state_attributes == {"implementation": "emulated"}
    assert emulated.entity_description.availability is not None

    native = reserve(await set_up(hass, native=True))
    assert native.extra_state_attributes == {"implementation": "native"}
    # The inverter keeps it without us, so it needs no Modbus control.
    assert native.entity_description.availability is None


async def test_the_breaker_capacity_starts_disabled_and_writes_40540(hass) -> None:
    breaker = next(
        entity
        for entity in await set_up(hass, native=False)
        if entity.entity_description.key == "breaker_capacity_control"
    )

    # Set too high, the inverter stops protecting the breaker: opt in only.
    assert breaker.entity_registry_enabled_default is False
    assert breaker.entity_description.register == 40540
    assert breaker.mode == "box"
    assert (breaker.native_min_value, breaker.native_max_value) == (5.0, 400.0)
    assert breaker.native_unit_of_measurement == "A"
