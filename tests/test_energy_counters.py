"""The energy counters: their rules, and the sensors made from them."""

from __future__ import annotations

from collections import Counter

from homeassistant.const import EntityCategory

from custom_components.ef_powerocean_tcpmodbus import definitions
from custom_components.ef_powerocean_tcpmodbus.powerocean import const as device_const
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    registers as register_map,
)

GRID = device_const.CONF_MAX_GRID_POWER
SOLAR = device_const.CONF_MAX_SOLAR_POWER


def test_each_energy_rises_no_faster_than_its_power() -> None:
    assert {
        counter.total: counter.max_power for counter in definitions.ENERGY_COUNTERS
    } == {
        "grid_import_total": GRID,
        "grid_export_total": SOLAR,
        "bat_charged_total": device_const.CONF_MAX_BATTERY_CHARGED_POWER,
        "bat_discharged_total": device_const.CONF_MAX_BATTERY_DISCHARGED_POWER,
        "solar_total": SOLAR,
        "inverter_ac_in_total": GRID,
        "inverter_ac_out_total": GRID,
        "house_energy_total": GRID,
    }


def test_the_two_counters_of_an_energy_belong_together() -> None:
    for counter in definitions.ENERGY_COUNTERS:
        name = counter.total.removesuffix("_total")
        assert (counter.total, counter.today) == (f"{name}_total", f"{name}_today")


def test_only_a_calculated_counter_has_no_register() -> None:
    for counter in definitions.ENERGY_COUNTERS:
        for key in (counter.total, counter.today):
            assert (key not in register_map.REGISTERS_BY_KEY) is counter.calculated


def test_every_counter_has_one_sensor() -> None:
    sensors = Counter(sensor.key for sensor in definitions.ENERGY_SENSOR_MAP)

    assert sensors == Counter(definitions.ENERGY_KEYS)
    assert {
        sensor.key
        for sensor in definitions.ENERGY_SENSOR_MAP
        if sensor.entity_category is EntityCategory.DIAGNOSTIC
    } == {
        "inverter_ac_in_total",
        "inverter_ac_in_today",
        "inverter_ac_out_total",
        "inverter_ac_out_today",
    }
