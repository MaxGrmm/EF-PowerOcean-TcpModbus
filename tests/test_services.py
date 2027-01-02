"""Tests for the set_battery_command action."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_get_all_descriptions
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml_dict

from custom_components.ef_powerocean_tcpmodbus import services
from custom_components.ef_powerocean_tcpmodbus.const import DOMAIN
from custom_components.ef_powerocean_tcpmodbus.powerocean.control_test_checks import (
    RUN_ORDER,
    ControlTestMode,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import ControlFeature
from tests.harness import MockConfigEntry


@pytest.fixture
def inverter(hass: HomeAssistant) -> SimpleNamespace:
    """An inverter set up in the integration, with its control stubbed."""
    entry = MockConfigEntry(domain=DOMAIN, state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "HJ31")}
    )
    control = SimpleNamespace(enabled=True, async_set_command=AsyncMock())
    control_test = SimpleNamespace(
        async_run=AsyncMock(),
        async_start=Mock(),
        async_cancel=AsyncMock(),
    )
    register_scan = SimpleNamespace(async_start=Mock())
    history_export = SimpleNamespace(async_run=AsyncMock())
    entry.runtime_data = SimpleNamespace(
        control=control,
        feature_tests=Mock(),
        control_test=control_test,
        register_scan=register_scan,
        history_export=history_export,
    )
    services.async_setup_services(hass)
    return SimpleNamespace(
        entry=entry,
        device_id=device.id,
        control=control,
        control_test=control_test,
        register_scan=register_scan,
        history_export=history_export,
    )


async def call(hass: HomeAssistant, **data) -> None:
    await hass.services.async_call(
        DOMAIN, services.SERVICE_SET_BATTERY_COMMAND, data, blocking=True
    )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_setting_up_the_integration_offers_the_action(
    hass: HomeAssistant,
) -> None:
    """The fields shown in the UI must be the ones the action accepts."""
    assert await async_setup_component(hass, DOMAIN, {})

    description = (await async_get_all_descriptions(hass))[DOMAIN][
        services.SERVICE_SET_BATTERY_COMMAND
    ]

    assert set(description["fields"]) == {
        str(key) for key in services.SET_BATTERY_COMMAND_SCHEMA.schema
    }
    for name, schema in (
        (services.SERVICE_RUN_CONTROL_TEST, services.RUN_CONTROL_TEST_SCHEMA),
        (services.SERVICE_CANCEL_CONTROL_TEST, services.CANCEL_CONTROL_TEST_SCHEMA),
        (services.SERVICE_RUN_REGISTER_SCAN, services.RUN_REGISTER_SCAN_SCHEMA),
    ):
        fields = (await async_get_all_descriptions(hass))[DOMAIN][name]["fields"]
        assert set(fields) == {str(key) for key in schema.schema}


async def test_a_templated_command_reaches_the_inverter(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    """Predbat fills in its templates as text, so the numbers arrive as strings."""
    await call(
        hass,
        device_id=inverter.device_id,
        mode="charge_battery",
        power="3000",
        charge_limit_soc="80",
        expire_in="900",
    )

    inverter.control.async_set_command.assert_awaited_once_with(
        ControlFeature.CHARGE_BATTERY,
        power=3000.0,
        charge_limit_soc=80.0,
        expire_in_s=900.0,
    )


@pytest.mark.parametrize(
    ("data", "error"),
    (
        ({"mode": "charge_battery"}, ServiceValidationError),
        # The inverter would read a zero setpoint as no limit.
        ({"mode": "charge_battery", "power": 0}, ServiceValidationError),
        ({"mode": "automatic", "power": 1000}, ServiceValidationError),
        ({"mode": "export_solar_first", "power": 0}, ServiceValidationError),
        ({"mode": "automatic", "device_id": ["one", "two"]}, vol.Invalid),
        # One inverter, named one way.
        ({"mode": "automatic", "entity_id": "select.battery_mode"}, vol.Invalid),
        ({"mode": "charge_battery", "power": 1000, "expire_in": 30}, vol.Invalid),
        (
            {"mode": "charge_battery", "power": 1000, "device_id": "not-an-inverter"},
            ServiceValidationError,
        ),
    ),
)
async def test_an_invalid_command_changes_nothing(
    hass: HomeAssistant, inverter: SimpleNamespace, data: dict, error: type
) -> None:
    with pytest.raises(error):
        await call(hass, **{"device_id": inverter.device_id, **data})

    inverter.control.async_set_command.assert_not_awaited()


async def test_export_solar_first_keeps_its_limit_when_the_power_is_left_out(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    await call(
        hass, device_id=inverter.device_id, mode="export_solar_first", expire_in=3600
    )

    inverter.control.async_set_command.assert_awaited_once_with(
        ControlFeature.EXPORT_SOLAR_FIRST,
        power=None,
        charge_limit_soc=None,
        expire_in_s=3600.0,
    )


async def test_only_automatic_is_accepted_while_modbus_control_is_off(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    """Limits are settings that apply without control, but a mode would be ignored."""
    inverter.control.enabled = False

    with pytest.raises(ServiceValidationError):
        await call(hass, device_id=inverter.device_id, mode="hold_battery")
    await call(
        hass, device_id=inverter.device_id, mode="automatic", charge_limit_soc=100
    )

    assert inverter.control.async_set_command.await_count == 1


async def test_the_control_test_needs_the_confirmation(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            services.SERVICE_RUN_CONTROL_TEST,
            {"device_id": inverter.device_id, "confirm": False},
            blocking=True,
        )
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN,
            services.SERVICE_RUN_CONTROL_TEST,
            {"device_id": inverter.device_id},
            blocking=True,
        )

    inverter.control_test.async_start.assert_not_called()
    inverter.control_test.async_run.assert_not_awaited()


async def test_the_control_test_returns_as_soon_as_it_has_started(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    """The run outlives the call: a dropped connection must not look like a failure."""
    await hass.services.async_call(
        DOMAIN,
        services.SERVICE_RUN_CONTROL_TEST,
        {"device_id": inverter.device_id, "confirm": True, "power": "1000"},
        blocking=True,
    )

    inverter.control_test.async_start.assert_called_once_with(
        1000.0, [ControlTestMode.METHODS]
    )
    inverter.control_test.async_run.assert_not_awaited()


@pytest.mark.parametrize(
    ("mode", "expected"),
    (
        ("import_limit", [ControlTestMode.IMPORT_LIMIT]),
        (
            ["battery_switch", "methods"],
            [ControlTestMode.BATTERY_SWITCH, ControlTestMode.METHODS],
        ),
    ),
)
async def test_the_control_test_takes_modes_and_leaves_the_power_to_them(
    hass: HomeAssistant,
    inverter: SimpleNamespace,
    mode: str | list[str],
    expected: list[ControlTestMode],
) -> None:
    await hass.services.async_call(
        DOMAIN,
        services.SERVICE_RUN_CONTROL_TEST,
        {"device_id": inverter.device_id, "confirm": True, "mode": mode},
        blocking=True,
    )

    inverter.control_test.async_start.assert_called_once_with(None, expected)


@pytest.mark.parametrize("mode", ("everything", ["methods", "everything"], []))
async def test_an_unknown_or_no_control_test_mode_is_refused(
    hass: HomeAssistant, inverter: SimpleNamespace, mode: str | list[str]
) -> None:
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN,
            services.SERVICE_RUN_CONTROL_TEST,
            {"device_id": inverter.device_id, "confirm": True, "mode": mode},
            blocking=True,
        )


async def test_a_control_test_power_out_of_range_is_refused(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN,
            services.SERVICE_RUN_CONTROL_TEST,
            {"device_id": inverter.device_id, "confirm": True, "power": 20000},
            blocking=True,
        )


async def test_the_control_test_can_be_cancelled(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    await hass.services.async_call(
        DOMAIN,
        services.SERVICE_CANCEL_CONTROL_TEST,
        {"device_id": inverter.device_id},
        blocking=True,
    )

    inverter.control_test.async_cancel.assert_awaited_once()


async def test_the_register_scan_returns_as_soon_as_it_has_started(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    """Read-only, so it needs no confirmation."""
    await hass.services.async_call(
        DOMAIN,
        services.SERVICE_RUN_REGISTER_SCAN,
        {"device_id": inverter.device_id},
        blocking=True,
    )

    inverter.register_scan.async_start.assert_called_once_with()


async def test_a_history_export_takes_a_period(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    await hass.services.async_call(
        DOMAIN,
        services.SERVICE_EXPORT_HISTORY,
        {"device_id": inverter.device_id, "start_time": "2026-12-24 17:00:00"},
        blocking=True,
    )

    ((start, end), _) = inverter.history_export.async_run.await_args
    assert (start.isoformat(), end) == ("2026-12-24T17:00:00", None)


async def test_a_device_is_found_by_its_config_entry(
    hass: HomeAssistant, inverter: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    """Without the deprecated DeviceEntry.config_entries on Home Assistant 2026.10."""
    await hass.services.async_call(
        DOMAIN,
        services.SERVICE_CANCEL_CONTROL_TEST,
        {"device_id": inverter.device_id},
        blocking=True,
    )

    inverter.control_test.async_cancel.assert_awaited_once()
    assert "config_entries" not in caplog.text


def _battery_mode_entity(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    return (
        er.async_get(hass)
        .async_get_or_create(
            "select", DOMAIN, f"{entry.entry_id}_battery_mode", config_entry=entry
        )
        .entity_id
    )


async def test_an_inverter_can_be_named_by_one_of_its_entities(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    """So YAML can name the Battery Mode select instead of the device's ID."""
    await call(
        hass,
        entity_id=_battery_mode_entity(hass, inverter.entry),
        mode="hold_battery",
    )

    inverter.control.async_set_command.assert_awaited_once()


async def test_an_entity_of_another_integration_names_no_inverter(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    other = MockConfigEntry(domain="other", state=ConfigEntryState.LOADED)
    other.add_to_hass(hass)
    entity_id = (
        er.async_get(hass)
        .async_get_or_create("switch", "other", "plug", config_entry=other)
        .entity_id
    )

    with pytest.raises(ServiceValidationError) as raised:
        await call(hass, entity_id=entity_id, mode="automatic")

    assert raised.value.translation_key == "unknown_entity"
    inverter.control.async_set_command.assert_not_awaited()


async def test_the_only_inverter_needs_no_name(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    await call(hass, mode="automatic")

    inverter.control.async_set_command.assert_awaited_once()


async def test_with_several_inverters_one_must_be_named(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    second = MockConfigEntry(domain=DOMAIN, state=ConfigEntryState.LOADED)
    second.add_to_hass(hass)
    second.runtime_data = SimpleNamespace(
        control=SimpleNamespace(enabled=True, async_set_command=AsyncMock())
    )

    with pytest.raises(ServiceValidationError) as raised:
        await call(hass, mode="automatic")

    assert raised.value.translation_key == "inverter_required"
    inverter.control.async_set_command.assert_not_awaited()

    await call(hass, entity_id=_battery_mode_entity(hass, second), mode="automatic")

    second.runtime_data.control.async_set_command.assert_awaited_once()
    inverter.control.async_set_command.assert_not_awaited()


async def test_without_an_inverter_set_up_there_is_none_to_use(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    inverter.entry.mock_state(hass, ConfigEntryState.NOT_LOADED)

    with pytest.raises(ServiceValidationError) as raised:
        await call(hass, mode="automatic")

    assert raised.value.translation_key == "no_inverter"


async def test_naming_the_inverter_twice_says_so(
    hass: HomeAssistant, inverter: SimpleNamespace
) -> None:
    with pytest.raises(vol.Invalid, match="not both"):
        await call(
            hass,
            device_id=inverter.device_id,
            entity_id=_battery_mode_entity(hass, inverter.entry),
            mode="automatic",
        )


@pytest.mark.parametrize(
    ("action", "modes"),
    (
        ("set_battery_command", list(ControlFeature)),
        ("run_control_test", list(RUN_ORDER)),
    ),
)
def test_the_mode_labels_in_the_form_match_the_translations(
    action: str, modes: list[str]
) -> None:
    """They show until the translations load, and the control test's in run order."""
    folder = Path(services.__file__).parent
    actions = load_yaml_dict(str(folder / "services.yaml"))
    select = actions[action]["fields"]["mode"]["selector"]["select"]
    strings = json.loads((folder / "translations" / "en.json").read_text())

    assert [option["value"] for option in select["options"]] == modes
    assert {o["value"]: o["label"] for o in select["options"]} == strings["selector"][
        select["translation_key"]
    ]["options"]


@pytest.mark.parametrize("language", ("en", "de"))
def test_the_battery_command_modes_are_named_as_battery_mode(language: str) -> None:
    path = Path(services.__file__).parent / "translations" / f"{language}.json"
    strings = json.loads(path.read_text())

    assert (
        strings["selector"]["battery_command_mode"]["options"]
        == strings["entity"]["select"]["battery_mode"]["state"]
    )
