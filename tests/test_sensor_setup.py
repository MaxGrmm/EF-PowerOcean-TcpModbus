"""Which sensors are set up, and what the Effective Battery Reserve shows."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from homeassistant.helpers.entity_platform import AddEntitiesCallback

from custom_components.ef_powerocean_tcpmodbus import const, definitions, sensor
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import (
    DeviceIdentity,
    InverterModel,
    ReserveSource,
)
from tests.harness import MockConfigEntry


async def set_up(hass, reserve_in_force=(None, None)) -> list:
    control = SimpleNamespace(
        reserve_native=False, reserve_in_force=reserve_in_force, status=None
    )
    coordinator = SimpleNamespace(
        control=control,
        data={},
        inverter_model=InverterModel.POWEROCEAN_THREE_PHASE,
        identity=DeviceIdentity(),
        limits={const.CONF_BATTERY_COUNT: 1},
        connected=True,
        last_update_success=True,
        has_external_meter=False,
    )
    entry = MockConfigEntry(domain=const.DOMAIN, entry_id="entry")
    entry.add_to_hass(hass)
    entry.runtime_data = coordinator
    added: list = []
    await sensor.async_setup_entry(hass, entry, cast(AddEntitiesCallback, added.extend))
    return added


async def effective_reserve(hass, reserve_in_force):
    return next(
        entity
        for entity in await set_up(hass, reserve_in_force)
        if entity.entity_description.key == definitions.EFFECTIVE_RESERVE_SENSOR.key
    )


async def test_the_sensor_shows_the_reserve_in_force(hass) -> None:
    entity = await effective_reserve(hass, (30.0, ReserveSource.BATTERY_RESERVE))

    assert entity.native_value == 30.0
    assert entity.extra_state_attributes == {"source": "battery_reserve"}


async def test_nothing_known_is_unknown_not_zero(hass) -> None:
    entity = await effective_reserve(hass, (None, None))

    assert entity.native_value is None
    assert entity.extra_state_attributes == {"source": None}


async def test_a_disabled_number_keeps_its_read_only_sensor(hass) -> None:
    keys = {entity.entity_description.key for entity in await set_up(hass)}

    # The breaker number starts disabled, so the sensor is what shows the value.
    assert "breaker_capacity" in keys
    # The LED number is enabled and shows the value itself.
    assert "device_led_brightness" not in keys
