"""A register is polled because something asks for it.

Entities ask for the keys they show, the control loop for the fields of
ControlInputs, and the coordinator for what its derived values and energy
counters are made from.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityDescription

from custom_components.ef_powerocean_tcpmodbus import const, definitions
from custom_components.ef_powerocean_tcpmodbus.control import ControlInputs
from custom_components.ef_powerocean_tcpmodbus.coordinator import EcoflowCoordinator
from custom_components.ef_powerocean_tcpmodbus.definitions import (
    EcoflowEnergySensorEntityDescription,
    EcoflowSensorEntityDescription,
    shown_keys,
)
from custom_components.ef_powerocean_tcpmodbus.energy_processor import ENERGY_KEYS
from custom_components.ef_powerocean_tcpmodbus.entity import EcoFlowBaseEntity
from custom_components.ef_powerocean_tcpmodbus.powerocean import const as device_const
from custom_components.ef_powerocean_tcpmodbus.powerocean import models as device_models
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    registers as register_map,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.telemetry import TelemetryData
from tests.harness import MockConfigEntry

REGISTERS = frozenset(register_map.REGISTERS_BY_KEY)
# Grid Power is integrated into grid energy, so it is read whatever is shown, and
# the external meter's readings are watched for a meter.
OWN = (
    TelemetryData.keys(REGISTERS)
    | ENERGY_KEYS
    | set(device_const.EXTERNAL_METER_KEYS)
    | {"grid_power"}
    # The powers that measure how much the energy totals may rise.
    | {"solar_power", "battery_power", "inverter_output_power"}
) & REGISTERS


def test_control_inputs_hold_every_key_the_features_read() -> None:
    """A feature looks its values up by key, which must be an input field."""
    keys = {
        key
        for definition in device_const.CONTROL_FEATURES.values()
        for key in (
            definition.measure_key,
            definition.limit_key,
            definition.capacity_key,
        )
        if key is not None
    } | {
        device_const.BATTERY_RESERVE_REGISTER_KEY,
        device_const.FEED_IN_POWER_MAX_KEY,
        device_const.FEED_IN_POWER_MAX_SETTING_KEY,
    }
    assert keys <= ControlInputs.keys()


def test_telemetry_asks_for_the_fault_registers() -> None:
    keys = TelemetryData.keys(REGISTERS)
    assert {"fault_1", "fault_20", "inverter_rated_power", "limit_inv_max"} <= keys
    assert "fault_count" not in keys
    assert "fault_codes" not in keys


def test_every_register_has_something_that_asks_for_it() -> None:
    """A register nothing asks for is never read, so it should not be mapped."""
    every_description: tuple[EntityDescription, ...] = (
        *definitions.SENSOR_MAP,
        *definitions.ENERGY_SENSOR_MAP,
        *definitions.DAILY_ENERGY_SENSORS_DEVICE_RAW,
        *definitions.BINARY_SENSOR_MAP,
        *definitions.WRITABLE_NUMBERS_MAP,
    )
    shown = frozenset().union(*(shown_keys(d) for d in every_description))
    assert REGISTERS - OWN - ControlInputs.keys() - shown == set()


@pytest.fixture
async def coordinator(hass: HomeAssistant) -> EcoflowCoordinator:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={const.CONF_HOST: "127.0.0.1", const.CONF_PORT: 5020},
    )
    entry.add_to_hass(hass)
    coordinator = EcoflowCoordinator(hass, config_entry=entry)
    coordinator.async_poll_on_demand()
    return coordinator


def _model_registers(coordinator: EcoflowCoordinator) -> frozenset[str]:
    return frozenset(
        register.key
        for block in register_map.register_blocks_for(coordinator.inverter_model)
        for register in block.registers
    )


async def test_reads_everything_until_the_entities_have_all_asked(
    hass: HomeAssistant,
) -> None:
    """A poll before the last entity is added would leave out what it shows."""
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={const.CONF_HOST: "127.0.0.1", const.CONF_PORT: 5020},
    )
    entry.add_to_hass(hass)
    coordinator = EcoflowCoordinator(hass, config_entry=entry)
    everything = _model_registers(coordinator)

    remove = coordinator.async_add_listener(lambda: None, {"frequency"})
    assert coordinator.polled_registers == everything

    coordinator.async_poll_on_demand()
    assert coordinator.polled_registers == OWN & everything | {"frequency"}
    remove()


async def test_without_entities_reads_what_the_coordinator_needs(coordinator) -> None:
    remove = coordinator.async_add_listener(lambda: None)
    assert coordinator.polled_registers == OWN & _model_registers(coordinator)
    remove()


async def test_the_control_loop_keeps_its_inputs_polled(coordinator) -> None:
    remove = coordinator.async_require(ControlInputs.keys())
    polled = coordinator.polled_registers
    assert ControlInputs.keys() & REGISTERS <= polled
    assert "frequency" not in polled
    remove()


async def test_polls_a_register_while_an_entity_shows_it(coordinator) -> None:
    base = OWN & _model_registers(coordinator)

    remove_voltage = coordinator.async_add_listener(
        lambda: None, frozenset({"battery_voltage", "house_power"})
    )
    assert coordinator.polled_registers == base | {"battery_voltage", "house_power"}

    remove_soc = coordinator.async_add_listener(lambda: None, {"soc_battery_3"})
    assert "soc_battery_3" in coordinator.polled_registers

    remove_voltage()
    assert "battery_voltage" not in coordinator.polled_registers
    assert "soc_battery_3" in coordinator.polled_registers

    remove_soc()
    assert coordinator.polled_registers == base


async def test_a_key_asked_for_after_the_first_poll_is_fetched_at_once(
    hass: HomeAssistant, coordinator
) -> None:
    """An entity enabled later would otherwise wait a whole interval for a value."""
    coordinator.async_request_refresh = AsyncMock()
    remove_first = coordinator.async_add_listener(lambda: None, frozenset())
    coordinator.data = {}

    remove_second = coordinator.async_add_listener(lambda: None, {"frequency"})
    await hass.async_block_till_done()

    coordinator.async_request_refresh.assert_awaited_once()
    remove_first()
    remove_second()


async def test_a_refused_register_stays_out_whatever_is_asked(coordinator) -> None:
    coordinator._unsupported_keys = frozenset({"breaker_capacity"})
    remove = coordinator.async_add_listener(
        lambda: None, {"breaker_capacity", "frequency"}
    )
    assert "frequency" in coordinator.polled_registers
    assert "breaker_capacity" not in coordinator.polled_registers
    remove()


@pytest.mark.parametrize(
    ("description", "keys"),
    (
        (EcoflowSensorEntityDescription(key="frequency"), {"frequency"}),
        (
            EcoflowSensorEntityDescription(
                key="fault_count", attribute_keys=("system_state_2_hex",)
            ),
            {"fault_count", "system_state_2_hex"},
        ),
        (
            EcoflowEnergySensorEntityDescription(
                key="solar_today", total_source="solar_total"
            ),
            {"solar_today", "solar_total"},
        ),
        (
            definitions.WRITABLE_NUMBERS_MAP[0],
            {definitions.WRITABLE_NUMBERS_MAP[0].key, "device_led_brightness"},
        ),
    ),
)
def test_an_entity_asks_for_the_keys_it_shows(description, keys) -> None:
    entity = EcoFlowBaseEntity(
        cast(EcoflowCoordinator, SimpleNamespace()),
        cast(ConfigEntry, SimpleNamespace(entry_id="entry")),
        description,
    )
    assert entity.coordinator_context == frozenset(keys)


def test_an_optional_register_never_widens_a_required_read() -> None:
    """Outside a required read it is read on its own, where a refusal drops it."""
    required = register_map.RegisterDef(
        "required", 40519, register_map.RegisterType.UINT16
    )
    inside = register_map.RegisterDef(
        "inside", 40520, register_map.RegisterType.UINT16, optional=True
    )
    before = register_map.RegisterDef(
        "before", 40513, register_map.RegisterType.UINT16, optional=True
    )
    tail = register_map.RegisterDef("tail", 40530, register_map.RegisterType.UINT16)

    blocks = register_map.plan_blocks((before, required, inside, tail))

    assert [(block.start, block.count, block.optional) for block in blocks] == [
        (40519, 12, False),
        (40513, 1, True),
    ]
    assert inside in blocks[0].registers


def test_the_grid_code_leaves_every_existing_read_unchanged() -> None:
    """Adding it only adds its own read, on every model."""

    def plan(**kwargs) -> list[tuple[int, int, bool]]:
        return [
            (block.start, block.count, block.optional)
            for block in register_map.register_blocks_for(model, **kwargs)
        ]

    for model in device_models.InverterModel:
        with_code = plan()
        without = plan(exclude=("grid_connection_code",))
        assert [block for block in with_code if block not in without] == [
            (40513, 1, True)
        ], model
        assert [block for block in without if block not in with_code] == [], model


def test_reactive_power_is_read_on_its_own() -> None:
    """Far from the rest, it adds one optional read and changes no other one."""

    def plan(**kwargs) -> list[tuple[int, int, bool]]:
        return [
            (block.start, block.count, block.optional)
            for block in register_map.register_blocks_for(model, **kwargs)
        ]

    for model in device_models.InverterModel:
        with_reactive = plan()
        without = plan(exclude=("inverter_reactive_power",))
        assert [block for block in with_reactive if block not in without] == [
            (40024, 1, True)
        ], model
        assert [block for block in without if block not in with_reactive] == [], model


def test_candidate_registers_stay_out_of_the_poll() -> None:
    """Only the register scan reads them, until one is confirmed and moved over."""
    polled = {
        address
        for register in register_map.MODBUS_REGISTERS
        for address in range(register.address, register.end)
    }
    keys = [register.key for register in register_map.CANDIDATE_REGISTERS]

    assert len(keys) == len(set(keys))
    assert not set(keys) & set(register_map.REGISTERS_BY_KEY)
    for register in register_map.CANDIDATE_REGISTERS:
        assert not set(range(register.address, register.end)) & polled, register.key
        assert register.address != device_const.HEARTBEAT_REGISTER, register.key
