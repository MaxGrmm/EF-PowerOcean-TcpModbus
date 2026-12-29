"""The config flow keys an inverter by its serial number."""

from __future__ import annotations

import json
import socket
import struct
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.ef_powerocean_tcpmodbus import config_flow, const
from custom_components.ef_powerocean_tcpmodbus.health import watchdog
from custom_components.ef_powerocean_tcpmodbus.health.outage import Cause
from custom_components.ef_powerocean_tcpmodbus.modbus import ModbusError
from custom_components.ef_powerocean_tcpmodbus.powerocean import const as device_const
from custom_components.ef_powerocean_tcpmodbus.powerocean import models as device_models
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    registers as register_map,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import ModelTraits
from custom_components.ef_powerocean_tcpmodbus.powerocean.registers import RegisterType
from tests.fake_inverter import HOST, FakeInverter
from tests.harness import MockConfigEntry

SERIAL = "HJ31ZAS2TEST0001"


@pytest.fixture
def device_settings():
    """What the device reports during the flow, without a connection.

    An address that gives no answer is taken for unreachable, without a probe.
    """
    with (
        patch.object(
            config_flow,
            "async_read_device_settings",
            new=AsyncMock(return_value={config_flow.DEVICE_SERIAL_NUMBER: SERIAL}),
        ) as read,
        patch.object(
            config_flow,
            "async_classify",
            new=AsyncMock(return_value=Cause.UNREACHABLE),
        ),
    ):
        yield read


async def _start(hass: HomeAssistant, host: str, port: int = 502):
    result = await hass.config_entries.flow.async_init(
        const.DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {const.CONF_HOST: host, const.CONF_PORT: port}
    )


@pytest.mark.usefixtures("enable_custom_integrations", "device_settings")
async def test_the_serial_number_is_the_unique_id(hass: HomeAssistant) -> None:
    result = await _start(hass, "192.168.1.10")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "parameters"

    with patch(
        "custom_components.ef_powerocean_tcpmodbus.async_setup_entry",
        return_value=True,
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == SERIAL
    # The connection in the data, everything else in the options.
    entry = result["result"]
    assert entry.data == {const.CONF_HOST: "192.168.1.10", const.CONF_PORT: 502}
    assert entry.options[const.CONF_SCAN_INTERVAL] == const.DEFAULT_SCAN_INTERVAL_S


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    ("model", "firmware", "reserve"),
    (
        ("powerocean_plus", "3.0.22.23", "native"),
        ("powerocean_plus", "3.0.21.24", None),
        ("powerocean_plus", None, None),
        ("ocean_2", "3.0.22.23", None),
    ),
)
async def test_a_new_entry_starts_with_what_its_firmware_supports(
    hass: HomeAssistant,
    device_settings,
    model: str,
    firmware: str | None,
    reserve: str | None,
) -> None:
    device_settings.return_value = {
        const.CONF_INVERTER_MODEL: model,
        config_flow.DEVICE_FIRMWARE: firmware,
    }

    result = await _start(hass, "192.168.1.10")
    with patch(
        "custom_components.ef_powerocean_tcpmodbus.async_setup_entry",
        return_value=True,
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        await hass.async_block_till_done()

    assert result["result"].options.get(const.CONF_BATTERY_RESERVE) == reserve


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_falls_back_to_the_address_without_a_serial_number(
    hass: HomeAssistant, device_settings
) -> None:
    device_settings.return_value = {}

    result = await _start(hass, "192.168.1.10", 5020)
    with patch(
        "custom_components.ef_powerocean_tcpmodbus.async_setup_entry",
        return_value=True,
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        await hass.async_block_till_done()

    assert result["result"].unique_id == "192.168.1.10:5020"


@pytest.mark.usefixtures("enable_custom_integrations", "device_settings")
async def test_an_inverter_that_moved_gets_its_new_address(hass: HomeAssistant) -> None:
    """Adding a known inverter at a new address updates the entry it already has."""
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id=SERIAL,
        data={const.CONF_HOST: "192.168.1.10", const.CONF_PORT: 502},
    )
    entry.add_to_hass(hass)

    result = await _start(hass, "192.168.1.20")

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[const.CONF_HOST] == "192.168.1.20"


def _fields(result: Any) -> dict[Any, Any]:
    schema = result["data_schema"]
    assert schema is not None
    return dict(schema.schema)


def _configured_entry(
    hass: HomeAssistant,
    options: dict[str, Any] | None = None,
    unique_id: str = SERIAL,
    port: int = 502,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id=unique_id,
        minor_version=3,
        title="EcoFlow PowerOcean (192.168.1.10)",
        data={const.CONF_HOST: "192.168.1.10", const.CONF_PORT: port},
        options=options or {},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_options_leave_the_connection_alone(
    hass: HomeAssistant, device_settings
) -> None:
    """The options are the settings only; the address is for reconfigure."""
    entry = _configured_entry(hass)

    form = await hass.config_entries.options.async_init(entry.entry_id)
    assert form["step_id"] == "init"
    assert const.CONF_HOST not in _fields(form)
    assert const.CONF_PORT not in _fields(form)

    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {const.CONF_SCAN_INTERVAL: 10}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    device_settings.assert_not_awaited()
    assert entry.options[const.CONF_SCAN_INTERVAL] == 10
    assert entry.data[const.CONF_HOST] == "192.168.1.10"


def test_the_overridable_traits_are_stored_under_the_option_keys() -> None:
    keys = {item.metadata[device_models.OPTION] for item in ModelTraits.options()}

    assert keys == {const.CONF_BATTERY_RESERVE, const.CONF_BATTERY_HOLD}


@pytest.mark.usefixtures("enable_custom_integrations", "device_settings")
@pytest.mark.parametrize(
    ("model", "default"),
    (
        ("powerocean_plus", "native"),
        ("powerocean_three_phase", "emulated"),
        ("ocean_2", "emulated"),
    ),
)
async def test_battery_hold_is_the_models_and_saved_only_when_it_differs(
    hass: HomeAssistant, model: str, default: str
) -> None:
    """The model's default is not saved, so a later release can change it."""
    entry = _configured_entry(hass, {const.CONF_INVERTER_MODEL: model})

    form = await hass.config_entries.options.async_init(entry.entry_id)
    field = next(key for key in _fields(form) if key == const.CONF_BATTERY_HOLD)
    await hass.config_entries.options.async_configure(form["flow_id"], {})

    assert field.default() == default
    assert const.CONF_BATTERY_HOLD not in entry.options
    assert const.CONF_BATTERY_RESERVE not in entry.options


@pytest.mark.usefixtures("enable_custom_integrations", "device_settings")
async def test_a_battery_hold_back_at_the_models_is_no_longer_saved(
    hass: HomeAssistant,
) -> None:
    entry = _configured_entry(hass, {const.CONF_INVERTER_MODEL: "powerocean_plus"})

    form = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        form["flow_id"], {const.CONF_BATTERY_HOLD: "emulated"}
    )
    assert entry.options[const.CONF_BATTERY_HOLD] == "emulated"

    form = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        form["flow_id"], {const.CONF_BATTERY_HOLD: "native"}
    )
    assert const.CONF_BATTERY_HOLD not in entry.options


@pytest.mark.usefixtures("enable_custom_integrations", "device_settings")
async def test_changing_the_settings_keeps_the_energy_corrections(
    hass: HomeAssistant,
) -> None:
    offsets = {"grid_export_total": 1041.23}
    entry = _configured_entry(hass, {const.CONF_ENERGY_OFFSETS: offsets})

    form = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        form["flow_id"], {const.CONF_SCAN_INTERVAL: 10}
    )

    assert entry.options[const.CONF_ENERGY_OFFSETS] == offsets


@pytest.mark.usefixtures("enable_custom_integrations", "device_settings")
@pytest.mark.parametrize(
    ("before", "after", "forgets"),
    (
        ("debug", "essential", True),
        ("readings", "essential", True),
        ("debug", "detailed", False),
        ("essential", "essential", False),
    ),
)
async def test_back_to_essential_alerts_forgets_the_ignored_ones(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    before: str,
    after: str,
    forgets: bool,
) -> None:
    forget = AsyncMock()
    monkeypatch.setattr(watchdog, "async_forget_ignores", forget)
    entry = _configured_entry(hass, {const.CONF_ALERT_VERBOSITY: before})

    form = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        form["flow_id"], {const.CONF_ALERT_VERBOSITY: after}
    )

    assert entry.options[const.CONF_ALERT_VERBOSITY] == after
    assert forget.await_count == int(forgets)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_energy_totals_wait_for_the_inverter_to_report_them(
    hass: HomeAssistant,
) -> None:
    entry = _configured_entry(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["step_id"] == "init"
    assert config_flow.ENERGY_TOTALS not in _fields(result)


async def _reconfigure(
    hass: HomeAssistant, entry: MockConfigEntry, host: str, port: int = 502
):
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    with patch(
        "custom_components.ef_powerocean_tcpmodbus.async_setup_entry",
        return_value=True,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {const.CONF_HOST: host, const.CONF_PORT: port}
        )
        await hass.async_block_till_done()
    return result


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_reconfigure_shows_the_current_address(hass: HomeAssistant) -> None:
    entry = _configured_entry(hass, port=5020)

    result = await entry.start_reconfigure_flow(hass)

    suggested = {
        str(key): key.description["suggested_value"] for key in _fields(result)
    }
    assert suggested == {const.CONF_HOST: "192.168.1.10", const.CONF_PORT: 5020}


@pytest.mark.usefixtures("enable_custom_integrations", "device_settings")
async def test_reconfigure_moves_the_entry_to_an_address_that_answers(
    hass: HomeAssistant,
) -> None:
    entry = _configured_entry(hass, {const.CONF_BATTERY_COUNT: 3})

    result = await _reconfigure(hass, entry, "192.168.1.99", 5020)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[const.CONF_HOST] == "192.168.1.99"
    assert entry.data[const.CONF_PORT] == 5020
    # Only the connection changes.
    assert entry.options[const.CONF_BATTERY_COUNT] == 3
    assert entry.title == "EcoFlow PowerOcean (192.168.1.99)"


@pytest.mark.usefixtures("enable_custom_integrations", "device_settings")
async def test_reconfigure_keeps_a_title_the_user_chose(hass: HomeAssistant) -> None:
    entry = _configured_entry(hass)
    hass.config_entries.async_update_entry(entry, title="Garage")

    await _reconfigure(hass, entry, "192.168.1.99")

    assert entry.title == "Garage"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_reconfigure_refuses_an_address_that_does_not_answer(
    hass: HomeAssistant, device_settings
) -> None:
    entry = _configured_entry(hass)
    device_settings.return_value = None

    result = await _reconfigure(hass, entry, "192.168.1.99")

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    assert entry.data[const.CONF_HOST] == "192.168.1.10"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_reconfigure_refuses_another_inverter(
    hass: HomeAssistant, device_settings
) -> None:
    entry = _configured_entry(hass)
    device_settings.return_value = {
        config_flow.DEVICE_SERIAL_NUMBER: "HJ31ZAS2OTHER002"
    }

    result = await _reconfigure(hass, entry, "192.168.1.99")

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    assert entry.data[const.CONF_HOST] == "192.168.1.10"


@pytest.mark.usefixtures("enable_custom_integrations", "device_settings")
async def test_reconfigure_moves_an_entry_still_keyed_by_its_address(
    hass: HomeAssistant,
) -> None:
    """Without a serial to compare, the entry follows the address it is given."""
    entry = _configured_entry(hass, unique_id="192.168.1.10:502")

    result = await _reconfigure(hass, entry, "192.168.1.99")

    assert result["reason"] == "reconfigure_successful"
    assert entry.data[const.CONF_HOST] == "192.168.1.99"


@pytest.mark.usefixtures("enable_custom_integrations", "device_settings")
async def test_reconfigure_refuses_the_address_of_another_entry(
    hass: HomeAssistant,
) -> None:
    entry = _configured_entry(hass)
    MockConfigEntry(
        domain=const.DOMAIN,
        unique_id="HJ31ZAS2OTHER002",
        data={const.CONF_HOST: "192.168.1.99", const.CONF_PORT: 502},
    ).add_to_hass(hass)

    result = await _reconfigure(hass, entry, "192.168.1.99")

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[const.CONF_HOST] == "192.168.1.10"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_inverter_fills_in_its_model_and_serial(
    hass: HomeAssistant, inverter: FakeInverter
) -> None:
    """Read over Modbus TCP from the fake inverter, with nothing patched."""
    inverter.serve_serial(SERIAL, register_map.SERIAL_NUMBER.address)
    inverter.registers[register_map.PRODUCT_NUMBER.address] = 3  # PowerOcean Plus
    inverter.registers[register_map.PRODUCT_CATEGORY.address] = 1  # three-phase

    result = await _start(hass, HOST, inverter.port)
    with patch(
        "custom_components.ef_powerocean_tcpmodbus.async_setup_entry",
        return_value=True,
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == SERIAL
    assert result["options"][const.CONF_INVERTER_MODEL] == "powerocean_plus"


@pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
async def test_an_address_nothing_answers_on_is_reported(hass: HomeAssistant) -> None:
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        unused_port = probe.getsockname()[1]

    result = await _start(hass, HOST, unused_port)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_port_that_never_answers_modbus_points_to_the_setting(
    hass: HomeAssistant, device_settings
) -> None:
    device_settings.return_value = None

    with patch.object(
        config_flow, "async_classify", AsyncMock(return_value=Cause.MODBUS_SILENT)
    ) as probe:
        result = await _start(hass, "192.168.1.10")

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "modbus_silent"}
    probe.assert_awaited_once_with("192.168.1.10", 502)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_reconfigure_points_to_the_setting_when_modbus_is_silent(
    hass: HomeAssistant, device_settings
) -> None:
    entry = _configured_entry(hass)
    device_settings.return_value = None

    with patch.object(
        config_flow, "async_classify", AsyncMock(return_value=Cause.MODBUS_SILENT)
    ):
        result = await _reconfigure(hass, entry, "192.168.1.99")

    assert result["errors"] == {"base": "modbus_silent"}
    assert entry.data[const.CONF_HOST] == "192.168.1.10"


def test_every_connect_error_has_a_message_in_every_language() -> None:
    component = Path(const.__file__).parent
    files = sorted(component.glob("translations/*.json"))
    assert files

    for path in files:
        errors = json.loads(path.read_text(encoding="utf-8"))["config"]["error"]
        assert {"cannot_connect", "modbus_silent"} <= errors.keys(), path.name


def test_section_descriptions_are_plain_text_in_every_language() -> None:
    """The frontend shows a section's description as plain text, unlike a field's.

    A link or placeholder there shows up raw, so those belong in data_description.
    """
    component = Path(const.__file__).parent
    files = sorted(component.glob("translations/*.json"))
    assert files

    for path in files:
        steps = json.loads(path.read_text(encoding="utf-8"))["options"]["step"]
        for step in steps.values():
            for name, section in step.get("sections", {}).items():
                assert "](" not in section["description"], (path.name, name)
                assert "{" not in section["description"], (path.name, name)


def test_every_portal_total_names_its_portal_term_in_every_language() -> None:
    component = Path(const.__file__).parent
    files = sorted(component.glob("translations/*.json"))
    assert files

    for path in files:
        steps = json.loads(path.read_text(encoding="utf-8"))["options"]["step"]
        section = steps["init"]["sections"][config_flow.ENERGY_TOTALS]
        totals = set(section["data"]) - {config_flow.REMOVE_CORRECTIONS}
        assert totals == device_const.ECOFLOW_PORTAL_TOTALS, path.name
        assert set(section["data_description"]) >= totals, path.name


# ── Reading the settings the device suggests ──────────────────────────────────


class _Client:
    """Answers reads from a register map, or raises for addresses it refuses."""

    def __init__(self, words: dict[int, int], refused: set[int]) -> None:
        self._words = words
        self._refused = refused

    async def async_read(self, address: int, count: int) -> list[int]:
        if address in self._refused:
            raise ModbusError("refused")
        return [self._words.get(address + i, 0) for i in range(count)]


async def test_settings_the_device_cannot_read_are_left_out() -> None:
    refused = {register_map.DEVICE_INFO_BLOCK.start} | {
        register.address
        for register, _, _ in config_flow.DEVICE_SUGGESTED_SETTINGS.values()
    }

    settings = await config_flow._async_read_settings(
        _Client({}, refused)  # type: ignore[arg-type]
    )

    assert settings == {}


async def test_plausible_settings_pre_fill_the_form() -> None:
    battery_count = register_map.REGISTERS_BY_KEY["battery_count"]
    rated_power = register_map.REGISTERS_BY_KEY["limit_inv_power"]
    assert battery_count.data_type is RegisterType.UINT16
    words = {battery_count.address: 3}
    words.update(
        zip(
            range(rated_power.address, rated_power.address + rated_power.size),
            _words(rated_power.data_type, 10_000),
            strict=True,
        )
    )

    settings = await config_flow._async_read_settings(
        _Client(words, set())  # type: ignore[arg-type]
    )

    assert settings[const.CONF_BATTERY_COUNT] == 3
    assert settings[device_const.CONF_MAX_SOLAR_POWER] == 10_000


async def test_the_firmware_is_read_with_the_model() -> None:
    firmware = register_map.FIRMWARE_VERSION.address
    words = {
        register_map.PRODUCT_NUMBER.address: 3,
        firmware: 0x1617,
        firmware + 1: 0x0300,
    }

    settings = await config_flow._async_read_settings(
        _Client(words, set())  # type: ignore[arg-type]
    )

    assert settings[const.CONF_INVERTER_MODEL] == "powerocean_plus"
    assert settings[config_flow.DEVICE_FIRMWARE] == "3.0.22.23"


async def test_an_error_while_connecting_counts_as_unreachable(
    hass: HomeAssistant,
) -> None:
    with patch.object(
        config_flow, "async_temporary_client", side_effect=OSError("no route")
    ):
        assert (
            await config_flow.async_read_device_settings(hass, "192.168.1.10", 502)
            is None
        )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_energy_totals_are_left_out_while_the_inverter_reports_none(
    hass: HomeAssistant,
) -> None:
    entry = _configured_entry(hass)
    entry.runtime_data = SimpleNamespace(correctable_totals={})

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert config_flow.ENERGY_TOTALS not in _fields(result)


def _words(data_type: RegisterType, value: int) -> list[int]:
    """Encode *value* the way the device sends it, low word first."""
    formats = {
        RegisterType.UINT16: ">H",
        RegisterType.UINT32: "<I",
        RegisterType.INT32: "<i",
        RegisterType.FLOAT32: "<f",
    }
    packed = struct.pack(formats[data_type], value)
    if data_type is RegisterType.UINT16:
        return [value]
    return list(struct.unpack("<HH", packed))
