"""A set-up entry, seen from Home Assistant: diagnostics, logbook and controls."""

from __future__ import annotations

import asyncio
import json
import runpy
import struct
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import fields
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.const import STATE_UNAVAILABLE, EntityCategory
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.ef_powerocean_tcpmodbus import (
    async_migrate_entry,
    const,
    definitions,
    logbook,
)
from custom_components.ef_powerocean_tcpmodbus import coordinator as coordinator_module
from custom_components.ef_powerocean_tcpmodbus.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.ef_powerocean_tcpmodbus.modbus import ModbusClient
from custom_components.ef_powerocean_tcpmodbus.powerocean import const as device_const
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    models as device_models,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    registers as register_map,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.control_test_checks import (
    ControlTestMode,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.registers import RegisterType
from custom_components.ef_powerocean_tcpmodbus.services import (
    ATTR_EXPIRE_IN,
    SERVICE_SET_BATTERY_COMMAND,
)
from custom_components.ef_powerocean_tcpmodbus.tools import (
    control_test as control_test_module,
)
from custom_components.ef_powerocean_tcpmodbus.tools.control_test import Timing
from tests.fake_inverter import HOST, FakeInverter
from tests.harness import (
    MockConfigEntry,
    async_capture_events,
)

SERIAL = "HJ31ZAS2TEST0001"


type SetUp = Callable[..., Awaitable[MockConfigEntry]]


@pytest.fixture
async def set_up(hass: HomeAssistant, inverter: FakeInverter) -> AsyncIterator[SetUp]:
    """Set up entries against the fake inverter, and unload them afterwards.

    An entry left loaded keeps its connection open, and the fake inverter then
    waits for it forever on the way out.
    """
    entries: list[MockConfigEntry] = []

    async def set_up_entry(**options: Any) -> MockConfigEntry:
        inverter.serve_serial(SERIAL, register_map.SERIAL_NUMBER.address)
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            unique_id=SERIAL,
            minor_version=3,
            data={const.CONF_HOST: HOST, const.CONF_PORT: inverter.port},
            options=options,
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entries.append(entry)
        return entry

    yield set_up_entry
    for entry in entries:
        await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


def _entity_id(
    hass: HomeAssistant, entry: MockConfigEntry, platform: str, key: str
) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, const.DOMAIN, f"{entry.entry_id}_{key}"
    )
    assert entity_id is not None
    return entity_id


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None
    return state.state


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_diagnostics_leave_out_the_address_and_most_of_the_serial(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    entry = await set_up()

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)

    text = str(diagnostics)
    assert HOST not in text
    assert SERIAL not in text
    assert diagnostics["serial_number"] == SERIAL[:4]
    assert diagnostics["modbus_connection"] in ("shared", "own")


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_raw_registers_in_the_diagnostics_never_hold_the_serial_number(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    """Not even from a read that covers it."""
    entry = await set_up()
    serial = register_map.SERIAL_NUMBER
    words = list(range(1, serial.end - 40001 + 3))
    entry.runtime_data._raw_blocks = {40001: words}

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)

    raw = diagnostics["raw_registers"][40001]
    assert len(raw) == len(words)
    for offset, word in enumerate(raw):
        if serial.address <= 40001 + offset < serial.end:
            assert word is None
        else:
            assert word == words[offset]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_diagnostics_replay_on_the_fake_inverter(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    """A user's diagnostics download makes the same poll in a test."""
    entry = await set_up()
    coordinator = entry.runtime_data
    _serve_float(inverter, register_map.REGISTERS_BY_KEY["grid_power"].address, -1234.5)
    await coordinator.async_refresh()
    recorded = coordinator.raw_registers
    assert recorded

    # As downloaded: JSON, with the addresses as strings.
    diagnostics = json.loads(
        json.dumps(await async_get_config_entry_diagnostics(hass, entry), default=str)
    )
    inverter.registers.clear()
    inverter.serve_serial(SERIAL, register_map.SERIAL_NUMBER.address)
    inverter.load_diagnostics(diagnostics)
    await coordinator.async_refresh()

    assert coordinator.raw_registers == recorded
    replayed = await coordinator.async_get_raw_data()
    assert replayed is not None
    assert replayed["grid_power"] == -1234.5


class _AllWritten(dict[str, Any]):
    """A part of a download, in which looking up what it does not hold fails."""

    def get(self, key: str, _default: Any = None) -> Any:
        return self[key]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_summary_reads_what_the_diagnostics_write(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    """Renaming a part of the diagnostics must not silently lose its finding."""
    entry = await set_up(battery_count=2, scan_interval=5)
    _serve_float(inverter, register_map.REGISTERS_BY_KEY["grid_power"].address, -1234.5)
    await entry.runtime_data.async_refresh()
    download = {
        # Home Assistant adds these.
        "home_assistant": {"version": "2026.12.3"},
        "integration_manifest": {"version": "2.15.0"},
        "data": await async_get_config_entry_diagnostics(hass, entry),
    }
    script = Path(__file__).parents[1] / "scripts" / "summarize_diagnostics.py"

    summary = runpy.run_path(str(script))["summarize"](
        json.loads(json.dumps(download, default=str), object_hook=_AllWritten)
    )

    assert "| grid_power | `-1234.5` |" in summary
    # The fake inverter serves 0 for everything else.
    assert "Modbus looks switched off" in summary


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_active_faults_are_named_where_the_code_is_known(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    entry = await set_up()
    inverter.registers[register_map.REGISTERS_BY_KEY["fault_count"].address] = 2
    inverter.registers[register_map.REGISTERS_BY_KEY["fault_1"].address] = 521
    inverter.registers[register_map.REGISTERS_BY_KEY["fault_2"].address] = 9999
    coordinator = entry.runtime_data
    # A poll within a second of the last one returns the last frame.
    coordinator._energy_processor.last_time = dt_util.now() - timedelta(seconds=5)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    state = hass.states.get(_entity_id(hass, entry, "sensor", "active_faults"))

    assert state is not None
    assert state.state == "521, 9999"
    assert state.attributes["faults"] == [
        {"code": 521, "name": "Energy storage communication error"},
        {"code": 9999, "name": None},
    ]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_battery_controls_are_unavailable_while_modbus_control_is_off(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    entry = await set_up()
    select_id = _entity_id(hass, entry, "select", definitions.BATTERY_MODE_SELECT.key)
    assert _state(hass, select_id) == STATE_UNAVAILABLE

    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": _entity_id(hass, entry, "switch", "modbus_control")},
        blocking=True,
    )
    # The heartbeat lands in the background; the next poll shows the inverter
    # following us.
    await hass.async_block_till_done()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert _state(hass, select_id) == "automatic"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_command_that_runs_out_returns_to_automatic_and_says_why(
    hass: HomeAssistant, set_up: SetUp, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The emulated hold, as returning from it writes a setpoint and so renews the
    # heartbeat. The native one only lifts the switch, which needs no heartbeat, so
    # with the clock moved on the inverter would look to have stopped following us.
    entry = await set_up(
        **{
            const.CONF_MODBUS_CONTROL: True,
            const.CONF_BATTERY_HOLD: "emulated",
        }
    )
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    select_id = _entity_id(hass, entry, "select", definitions.BATTERY_MODE_SELECT.key)
    expired = async_capture_events(hass, const.EVENT_COMMAND_EXPIRED)

    await hass.services.async_call(
        const.DOMAIN,
        SERVICE_SET_BATTERY_COMMAND,
        {"device_id": device.id, "mode": "hold_battery", ATTR_EXPIRE_IN: 60},
        blocking=True,
    )
    # Only the clock the expiry reads moves on. Freezing all time would also stop
    # the timers an own Modbus connection waits on.
    later = dt_util.now() + timedelta(seconds=61)
    monkeypatch.setattr(dt_util, "now", lambda: later)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert _state(hass, select_id) == "automatic"
    assert len(expired) == 1
    assert expired[0].data == {
        "device_id": device.id,
        "entity_id": select_id,
        "mode": "hold_battery",
    }
    entry_text = _describe(hass, expired[0])
    assert entry_text["entity_id"] == select_id
    assert entry_text["message"] == (
        "returned to automatic because the hold_battery action expired"
    )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_settings_are_saved_while_polls_keep_coming(
    hass: HomeAssistant,
    set_up: SetUp,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A power cut leaves no time to save, so a save must not wait for a stop."""
    monkeypatch.setattr(coordinator_module, "STATE_SAVE_DELAY_S", 0.1)
    entry = await set_up()

    async def saved_limit_after_polling(limit: float) -> float | None:
        entry.runtime_data.control._charge_limit.limit = limit
        end = hass.loop.time() + 0.5
        while hass.loop.time() < end:
            await entry.runtime_data.async_refresh()
            await asyncio.sleep(0.01)
        saved = hass_storage.get(f"{const.DOMAIN}.{entry.entry_id}.state")
        return saved and saved["data"]["charge_limit_soc"]

    # Several times, as the next save has to follow the last one, also after a changed
    # command was saved at once.
    assert await saved_limit_after_polling(80.0) == 80.0
    entry.runtime_data._schedule_save()
    entry.runtime_data.save_state_now()
    await asyncio.sleep(0.05)
    assert await saved_limit_after_polling(70.0) == 70.0


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_only_a_command_with_an_expiry_continues_after_a_reload(
    hass: HomeAssistant, set_up: SetUp, hass_storage: dict[str, Any]
) -> None:
    entry = await set_up(**{const.CONF_MODBUS_CONTROL: True})
    select_id = _entity_id(hass, entry, "select", definitions.BATTERY_MODE_SELECT.key)

    async def command_and_reload(**data: Any) -> str:
        await hass.services.async_call(
            const.DOMAIN,
            SERVICE_SET_BATTERY_COMMAND,
            {"entity_id": select_id, "mode": "hold_battery", **data},
            blocking=True,
        )
        await asyncio.sleep(0)
        await hass.async_block_till_done()
        saved = next(
            store["data"]["timed_command"]
            for store in hass_storage.values()
            if "timed_command" in store["data"]
        )
        # On disk before the reload, as a crash leaves no time to save.
        assert (saved is not None) == (ATTR_EXPIRE_IN in data)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        return _state(hass, select_id)

    assert await command_and_reload(**{ATTR_EXPIRE_IN: 600}) == "hold_battery"
    assert await command_and_reload() == "automatic"


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    ("hold", "expected"),
    (
        # Emulated by default: a setpoint under the battery method.
        (None, (device_const.CONTROL_COMMAND_REGISTER, [0x0000, 0x0030])),
        # The battery power switch on the default method.
        ("native", (device_const.CONTROL_COMMAND_REGISTER, [0x0000, 0x0300])),
    ),
)
async def test_hold_battery_follows_the_battery_hold_option(
    hass: HomeAssistant,
    set_up: SetUp,
    inverter: FakeInverter,
    hold: str | None,
    expected: tuple[int, list[int]],
) -> None:
    options: dict[str, Any] = {const.CONF_MODBUS_CONTROL: True}
    if hold is not None:
        options[const.CONF_BATTERY_HOLD] = hold
    entry = await set_up(**options)
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    inverter.writes.clear()

    await hass.services.async_call(
        const.DOMAIN,
        SERVICE_SET_BATTERY_COMMAND,
        {"device_id": device.id, "mode": "hold_battery"},
        blocking=True,
    )

    assert expected in inverter.writes


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_unloading_during_a_hold_releases_the_battery(
    hass: HomeAssistant,
    set_up: SetUp,
    inverter: FakeInverter,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The inverter keeps the switch without us, so it must be lifted on the way out.

    Home Assistant closes the connection it shares before the coordinator's own
    shutdown runs, which is too late to write anything.
    """
    entry = await set_up(
        **{const.CONF_MODBUS_CONTROL: True, const.CONF_BATTERY_HOLD: "native"}
    )
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    await hass.services.async_call(
        const.DOMAIN,
        SERVICE_SET_BATTERY_COMMAND,
        {"device_id": device.id, "mode": "hold_battery"},
        blocking=True,
    )
    assert inverter.writes[-1] == (
        device_const.CONTROL_COMMAND_REGISTER,
        [0x0000, 0x0300],
    )

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert inverter.writes[-1] == (device_const.CONTROL_COMMAND_REGISTER, [0, 0])
    assert "Could not release the battery power switch" not in caplog.text


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_stopping_home_assistant_during_a_hold_releases_the_battery(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    """Home Assistant unloads nothing when it stops, and closes the connection."""
    entry = await set_up(
        **{const.CONF_MODBUS_CONTROL: True, const.CONF_BATTERY_HOLD: "native"}
    )
    coordinator = entry.runtime_data
    await coordinator.control.async_select_feature(
        device_models.ControlFeature.HOLD_BATTERY
    )
    assert inverter.writes[-1] == (
        device_const.CONTROL_COMMAND_REGISTER,
        [0x0000, 0x0300],
    )

    await hass.async_stop(force=True)

    assert inverter.writes[-1] == (device_const.CONTROL_COMMAND_REGISTER, [0, 0])
    # A poll still running must not take control again.
    await coordinator.control.async_poll({"battery_soc": 50.0})
    assert inverter.writes[-1] == (device_const.CONTROL_COMMAND_REGISTER, [0, 0])


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("crash", (False, True))
async def test_a_switch_of_the_control_test_is_lifted_after_home_assistant_stopped(
    hass: HomeAssistant,
    set_up: SetUp,
    inverter: FakeInverter,
    hass_storage: dict[str, Any],
    crash: bool,
) -> None:
    """Also with Modbus Control off, when nothing else would write to the inverter."""
    # The power is on and the app is in control.
    inverter.registers[40530] = 0b100
    entry = await set_up()
    coordinator = entry.runtime_data
    test = coordinator.control_test
    test._timing = Timing(**dict.fromkeys((f.name for f in fields(Timing)), 0.3))
    await coordinator.async_refresh()
    test.async_start(modes=[ControlTestMode.BATTERY_SWITCH])
    async with asyncio.timeout(10):
        while not inverter.registers[device_const.CONTROL_COMMAND_REGISTER + 1] & 0x300:
            # Modbus Control and the method, as the inverter reports them.
            inverter.registers[40530] = 1 << 11 | 0b100
            await coordinator.async_refresh()
            await asyncio.sleep(0.01)

    if not crash:
        await hass.async_stop(force=True)
        assert inverter.writes[-1] == (device_const.CONTROL_COMMAND_REGISTER, [0, 0])
        return

    # What is on disk while the switch is set is all a crash leaves.
    key = f"{const.DOMAIN}.{entry.entry_id}.state"
    saved = json.loads(json.dumps(hass_storage[key]))
    assert saved["data"]["test_switch_set"]
    await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[key] = saved
    inverter.registers[device_const.CONTROL_COMMAND_REGISTER + 1] = 0x0100
    inverter.writes.clear()
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # Once, under a heartbeat, and without taking control for longer.
    assert inverter.writes == [
        (device_const.HEARTBEAT_REGISTER, [device_const.HEARTBEAT_VALUE]),
        (device_const.CONTROL_COMMAND_REGISTER, [0, 0]),
    ]
    assert not entry.runtime_data.control.dump_state()["test_switch_set"]


def _describe(hass: HomeAssistant, event: Event) -> dict[str, Any]:
    """Return the logbook entry the integration writes for *event*."""
    describers: dict[str, Any] = {}

    @callback
    def collect(domain: str, event_type: str, describe: Any) -> None:
        assert domain == const.DOMAIN
        describers[event_type] = describe

    logbook.async_describe_events(hass, collect)
    return describers[str(event.event_type)](event)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_setting_the_register_cannot_hold_is_never_sent(
    set_up: SetUp, inverter: FakeInverter
) -> None:
    entry = await set_up()
    setting = next(
        number
        for number in definitions.WRITABLE_NUMBERS_MAP
        if number.data_type is RegisterType.UINT16
    )

    with pytest.raises(HomeAssistantError, match="does not fit"):
        await entry.runtime_data.async_write_modbus_register(setting, 0x10000)
    await entry.runtime_data.async_write_modbus_register(setting, 50)

    assert [
        words for address, words in inverter.writes if address == setting.register
    ] == [[50]]


def _serve_float(inverter: FakeInverter, address: int, value: float) -> None:
    """Write a FLOAT register the way the device sends it, low word first."""
    low, high = struct.unpack("<HH", struct.pack("<f", value))
    inverter.registers[address] = low
    inverter.registers[address + 1] = high


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_device_totals_are_diagnostic_sensors_without_statistics(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    _serve_float(inverter, register_map.REGISTERS_BY_KEY["solar_total"].address, 4296.8)
    entry = await set_up()

    entity_id = _entity_id(hass, entry, "sensor", "solar_total_raw")
    state = hass.states.get(entity_id)
    entity = er.async_get(hass).async_get(entity_id)

    assert state is not None
    assert float(state.state) == pytest.approx(4296.8)
    assert "state_class" not in state.attributes
    assert entity is not None
    assert entity.entity_category is EntityCategory.DIAGNOSTIC


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_diagnostics_show_every_energy_counter_at_every_stage(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    _serve_float(inverter, register_map.REGISTERS_BY_KEY["solar_total"].address, 4296.8)
    entry = await set_up()

    energy = (await async_get_config_entry_diagnostics(hass, entry))["energy"]

    assert energy["published"]["solar_total"] == pytest.approx(4296.8)
    assert energy["device_totals"]["solar_total_raw"] == pytest.approx(4296.8)
    assert set(energy["device_totals"]) == {
        f"{counter.total}_raw" for counter in definitions.DEVICE_COUNTERS
    }
    assert "solar_today_raw" in energy["device_daily"]
    assert energy["last_checked_time"] is not None
    assert "last_checked_data" not in energy
    assert energy["limits_w"][device_const.CONF_MAX_SOLAR_POWER] > 0
    assert energy["last_checked_time"] is not None
    assert "solar_total" in energy["energy_accepted_at"]
    # The fake inverter reads 0 everywhere else: shown, but not yet accepted.
    assert energy["published"]["grid_export_total"] == 0.0
    assert "grid_export_total" not in energy["energy_accepted_at"]


async def _held_export_issue(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> tuple[MockConfigEntry, str]:
    """Set up an entry whose export total was held at 1,548.73 kWh for a month."""
    assert await async_setup_component(hass, "repairs", {})
    _serve_float(
        inverter, register_map.REGISTERS_BY_KEY["grid_export_total"].address, 507.5
    )
    entry = await set_up()
    coordinator = entry.runtime_data
    coordinator._energy_processor.last_data["grid_export_total"] = 1548.73
    coordinator._energy_processor.accepted_at["grid_export_total"] = (
        dt_util.now() - timedelta(days=30)
    )
    coordinator._energy_processor.last_time = dt_util.now() - timedelta(minutes=1)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    issue_id = f"energy_totals_held_{entry.entry_id}"
    issue = ir.async_get(hass).async_get_issue(const.DOMAIN, issue_id)
    assert issue is not None
    assert issue.is_fixable
    return entry, issue_id


async def _poll_a_minute_later(entry: MockConfigEntry) -> None:
    coordinator = entry.runtime_data
    coordinator._energy_processor.last_time = dt_util.now() - timedelta(minutes=1)
    await coordinator.async_refresh()


async def _choose(hass: HomeAssistant, issue_id: str, choice: str) -> None:
    manager = repairs_flow_manager(hass)
    assert manager is not None
    menu = await manager.async_init(const.DOMAIN, data={"issue_id": issue_id})
    assert menu["type"] == "menu"
    done = await manager.async_configure(menu["flow_id"], {"next_step_id": choice})
    await hass.async_block_till_done()
    assert done["type"] == "create_entry"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_held_totals_repair_runs_end_to_end_in_home_assistant(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    """The fix flow through Home Assistant's own Repairs, as the frontend runs it.

    Home Assistant loads repairs.py itself and passes the issue id as the first
    step's input, which must never count as the user choosing.
    """
    entry, issue_id = await _held_export_issue(hass, set_up, inverter)
    manager = repairs_flow_manager(hass)
    assert manager is not None
    menu = await manager.async_init(const.DOMAIN, data={"issue_id": issue_id})

    assert menu["type"] == "menu"
    assert entry.runtime_data.data["grid_export_total"] == 1548.73
    translations = await async_get_translations(hass, "en", "issues", [const.DOMAIN])
    prefix = f"component.{const.DOMAIN}.issues.energy_totals_held"
    description = translations[f"{prefix}.fix_flow.step.init.description"]
    rendered = description.format(**(menu.get("description_placeholders") or {}))
    assert "507.50 kWh on the inverter" in rendered
    assert "github.com" in rendered
    issue = ir.async_get(hass).async_get_issue(const.DOMAIN, issue_id)
    assert issue is not None
    assert translations[f"{prefix}.title"].format(
        **(issue.translation_placeholders or {})
    )
    manager.async_abort(menu["flow_id"])

    await _choose(hass, issue_id, "take_device")

    assert entry.runtime_data.data["grid_export_total"] == pytest.approx(507.5)
    assert ir.async_get(hass).async_get_issue(const.DOMAIN, issue_id) is None


@pytest.mark.parametrize(
    ("kind", "option", "value"),
    (
        ("grid_energy_not_counted", const.CONF_CALC_GRID_ENERGY, True),
        ("battery_switch_ignored", const.CONF_BATTERY_HOLD, "emulated"),
    ),
)
@pytest.mark.usefixtures("enable_custom_integrations", "inverter")
async def test_a_confirmed_repair_saves_its_option_in_home_assistant(
    hass: HomeAssistant, set_up: SetUp, kind: str, option: str, value: Any
) -> None:
    """The confirm dialog through Home Assistant's own Repairs, up to the reload."""
    assert await async_setup_component(hass, "repairs", {})
    entry = await set_up()
    coordinator = entry.runtime_data
    if kind == "grid_energy_not_counted":
        coordinator.grid_energy.zero_since = dt_util.now() - timedelta(days=2)
        coordinator.grid_energy.kwh_while_zero = 5.0
    else:
        coordinator.control._monitor._switch_ignored = True
    await coordinator.async_refresh()
    issue_id = f"{kind}_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(const.DOMAIN, issue_id) is not None

    manager = repairs_flow_manager(hass)
    assert manager is not None
    form = await manager.async_init(const.DOMAIN, data={"issue_id": issue_id})
    assert form["type"] == "form"
    assert option not in entry.options
    done = await manager.async_configure(form["flow_id"], {})
    await hass.async_block_till_done()

    assert done["type"] == "create_entry"
    assert entry.options[option] == value
    assert entry.runtime_data is not coordinator
    assert ir.async_get(hass).async_get_issue(const.DOMAIN, issue_id) is None


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_held_total_keeps_its_value_in_home_assistant_after_the_repair(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    entry, issue_id = await _held_export_issue(hass, set_up, inverter)

    await _choose(hass, issue_id, "keep_shown")
    _serve_float(
        inverter, register_map.REGISTERS_BY_KEY["grid_export_total"].address, 507.51
    )
    await _poll_a_minute_later(entry)
    await hass.async_block_till_done()

    data = entry.runtime_data.data
    assert entry.options[const.CONF_ENERGY_OFFSETS] == {
        "grid_export_total": pytest.approx(1041.23)
    }
    assert data["grid_export_total"] == pytest.approx(1548.74, abs=0.001)
    assert data["grid_export_total_raw"] == pytest.approx(507.51)
    assert ir.async_get(hass).async_get_issue(const.DOMAIN, issue_id) is None


def _section_fields(form: Any) -> set[str]:
    fields = {str(key): value for key, value in form["data_schema"].schema.items()}
    return {str(key) for key in fields["energy_totals"].schema.schema}


async def _parameters_form(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    return await hass.config_entries.options.async_init(entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_total_set_in_the_settings_continues_from_the_value_entered(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    _serve_float(inverter, register_map.REGISTERS_BY_KEY["solar_total"].address, 4296.8)
    entry = await set_up()
    today = entry.runtime_data.data["solar_today"]

    form = await _parameters_form(hass, entry)
    fields = {str(key): value for key, value in form["data_schema"].schema.items()}
    assert fields["energy_totals"].options["collapsed"] is True
    # Nothing to remove yet.
    assert "remove_corrections" not in _section_fields(form)
    assert "eu/en/" in (form.get("description_placeholders") or {})["portal_url"]
    done = await hass.config_entries.options.async_configure(
        form["flow_id"], {"energy_totals": {"solar_total": "4400,5"}}
    )
    await hass.async_block_till_done()

    data = entry.runtime_data.data
    assert done["type"] == "create_entry"
    assert data["solar_total"] == pytest.approx(4400.5)
    assert data["solar_total_raw"] == pytest.approx(4296.8)
    assert data["solar_today"] == pytest.approx(today)
    assert _state(hass, _entity_id(hass, entry, "sensor", "solar_total")) == "4400.5"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_only_the_totals_in_ecoflows_portal_can_be_corrected(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    for key in ("solar_total", "inverter_ac_in_total"):
        _serve_float(inverter, register_map.REGISTERS_BY_KEY[key].address, 1234.5)
    entry = await set_up()

    fields = _section_fields(await _parameters_form(hass, entry))

    assert "solar_total" in fields
    assert "inverter_ac_in_total" not in fields


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_total_not_in_the_portal_is_never_corrected(
    set_up: SetUp, inverter: FakeInverter
) -> None:
    _serve_float(
        inverter, register_map.REGISTERS_BY_KEY["inverter_ac_in_total"].address, 1234.5
    )

    entry = await set_up(**{const.CONF_ENERGY_OFFSETS: {"inverter_ac_in_total": 50.0}})

    assert entry.runtime_data.data["inverter_ac_in_total"] == pytest.approx(1234.5)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_total_not_in_the_portal_takes_the_inverters_value_after_a_day(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    """The user has nothing to check it against, so repairs does not ask."""
    assert await async_setup_component(hass, "repairs", {})
    _serve_float(
        inverter, register_map.REGISTERS_BY_KEY["inverter_ac_in_total"].address, 1234.5
    )
    entry = await set_up()
    coordinator = entry.runtime_data
    coordinator._energy_processor.last_data["inverter_ac_in_total"] = 2000.0
    coordinator._energy_processor.accepted_at["inverter_ac_in_total"] = (
        dt_util.now() - timedelta(days=30)
    )

    # Held since it was last accepted, a month ago, so taken on the first poll
    # and published from the next.
    await _poll_a_minute_later(entry)
    await _poll_a_minute_later(entry)
    await hass.async_block_till_done()

    assert coordinator.data["inverter_ac_in_total"] == pytest.approx(1234.5)
    issue_id = f"energy_totals_held_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(const.DOMAIN, issue_id) is None


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_total_that_is_not_a_number_is_asked_for_again(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    _serve_float(inverter, register_map.REGISTERS_BY_KEY["solar_total"].address, 4296.8)
    entry = await set_up()

    form = await _parameters_form(hass, entry)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {const.CONF_SCAN_INTERVAL: 10, "energy_totals": {"solar_total": "4.400,5"}},
    )

    assert result["type"] == "form"
    assert result["errors"] == {"base": "invalid_energy_total"}
    schema = result["data_schema"]
    assert schema is not None
    fields = {str(key): value for key, value in schema.schema.items()}
    assert fields["energy_totals"].options["collapsed"] is False
    assert const.CONF_ENERGY_OFFSETS not in entry.options
    assert const.CONF_SCAN_INTERVAL not in entry.options


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_lower_total_is_saved_only_once_confirmed(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    _serve_float(inverter, register_map.REGISTERS_BY_KEY["solar_total"].address, 4296.8)
    entry = await set_up()
    form = await _parameters_form(hass, entry)

    async def submit(total: str) -> Any:
        return await hass.config_entries.options.async_configure(
            form["flow_id"], {"energy_totals": {"solar_total": total}}
        )

    assert (await submit("4200"))["errors"] == {"base": "energy_total_lowered"}
    # A different lower value is a new warning, not a confirmation.
    assert (await submit("4100"))["errors"] == {"base": "energy_total_lowered"}
    assert const.CONF_ENERGY_OFFSETS not in entry.options

    assert (await submit("4100"))["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.runtime_data.data["solar_total"] == pytest.approx(4100.0)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_removing_the_corrections_returns_every_total_to_the_inverter(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    _serve_float(inverter, register_map.REGISTERS_BY_KEY["solar_total"].address, 4296.8)
    entry = await set_up(**{const.CONF_ENERGY_OFFSETS: {"solar_total": 103.2}})
    assert entry.runtime_data.data["solar_total"] == pytest.approx(4400.0)
    today = entry.runtime_data.data["solar_today"]

    form = await _parameters_form(hass, entry)
    assert "remove_corrections" in _section_fields(form)
    remove = {"energy_totals": {"solar_total": "4500", "remove_corrections": True}}
    warned = await hass.config_entries.options.async_configure(form["flow_id"], remove)
    # The inverter's value is lower than the total shown.
    assert warned["errors"] == {"base": "energy_total_lowered"}
    await hass.config_entries.options.async_configure(form["flow_id"], remove)
    await hass.async_block_till_done()

    data = entry.runtime_data.data
    assert entry.options[const.CONF_ENERGY_OFFSETS] == {}
    assert data["solar_total"] == pytest.approx(4296.8)
    assert data["solar_today"] == pytest.approx(today)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_total_left_as_shown_is_not_corrected(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    _serve_float(inverter, register_map.REGISTERS_BY_KEY["solar_total"].address, 4296.8)
    entry = await set_up()

    form = await _parameters_form(hass, entry)
    # The total counts on while the form is open.
    _serve_float(
        inverter, register_map.REGISTERS_BY_KEY["solar_total"].address, 4296.81
    )
    await _poll_a_minute_later(entry)
    await hass.config_entries.options.async_configure(
        form["flow_id"], {"energy_totals": {"solar_total": "4296.8"}}
    )
    await hass.async_block_till_done()

    assert const.CONF_ENERGY_OFFSETS not in entry.options
    assert entry.runtime_data.data["solar_total"] == pytest.approx(4296.81, abs=0.001)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_older_entry_copies_its_settings_to_the_options(
    hass: HomeAssistant, inverter: FakeInverter
) -> None:
    """The settings are read from the options, and stay in the data as well.

    An earlier release after a downgrade still finds them there.
    """
    inverter.serve_serial(SERIAL, register_map.SERIAL_NUMBER.address)
    settings = {
        const.CONF_INVERTER_MODEL: "powerocean_plus",
        const.CONF_BATTERY_COUNT: 3,
        const.CONF_SCAN_INTERVAL: 10,
        const.CONF_ENERGY_OFFSETS: {"solar_total": 12.5},
    }
    data = {const.CONF_HOST: HOST, const.CONF_PORT: inverter.port, **settings}
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=SERIAL, data=data)
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert (entry.version, entry.minor_version) == (1, 3)
    assert entry.data == data
    assert entry.options == settings
    assert entry.runtime_data.inverter_model == "powerocean_plus"
    assert entry.runtime_data.scan_interval == 10
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("before", "after"),
    (
        # Native was saved for everyone who kept the default, so the model decides.
        (
            {
                const.CONF_INVERTER_MODEL: "ocean_2",
                "battery_hold": "native",
            },
            {const.CONF_INVERTER_MODEL: "ocean_2"},
        ),
        (
            {
                const.CONF_INVERTER_MODEL: "powerocean_three_phase",
                "battery_hold": "native",
            },
            {const.CONF_INVERTER_MODEL: "powerocean_three_phase"},
        ),
        (
            {const.CONF_INVERTER_MODEL: "powerocean_plus", "battery_hold": "native"},
            {const.CONF_INVERTER_MODEL: "powerocean_plus"},
        ),
        # Emulated was always chosen, if only through the repair.
        (
            {const.CONF_INVERTER_MODEL: "powerocean_plus", "battery_hold": "emulated"},
            {const.CONF_INVERTER_MODEL: "powerocean_plus", "battery_hold": "emulated"},
        ),
        # A reserve that is the model's is dropped, one that differs is kept.
        (
            {
                const.CONF_INVERTER_MODEL: "powerocean_plus",
                "battery_reserve": "emulated",
            },
            {const.CONF_INVERTER_MODEL: "powerocean_plus"},
        ),
        (
            {const.CONF_INVERTER_MODEL: "powerocean_plus", "battery_reserve": "native"},
            {const.CONF_INVERTER_MODEL: "powerocean_plus", "battery_reserve": "native"},
        ),
    ),
    ids=(
        "native-hold-on-ocean-2",
        "native-hold-on-three-phase",
        "native-hold-on-plus",
        "emulated-hold",
        "default-reserve",
        "chosen-reserve",
    ),
)
async def test_an_entry_drops_the_models_defaults_from_its_options(
    hass: HomeAssistant, before: dict[str, Any], after: dict[str, Any]
) -> None:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id=SERIAL,
        minor_version=2,
        data={const.CONF_HOST: HOST, const.CONF_PORT: 502},
        options=before,
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry)

    assert entry.minor_version == 3
    assert dict(entry.options) == after


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_retired_battery_heating_sensor_is_removed(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    entry = await set_up()
    registry = er.async_get(hass)
    unique_id = f"{entry.entry_id}_{const.RETIRED_BATTERY_HEATING_KEY}"
    registry.async_get_or_create(
        "binary_sensor", const.DOMAIN, unique_id, config_entry=entry
    )

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert (
        registry.async_get_entity_id("binary_sensor", const.DOMAIN, unique_id) is None
    )


# ── An idle connection the inverter closed ────────────────────────────────────


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110 - the link has no event for it
            await asyncio.sleep(0.01)


async def _link_closed(entry: MockConfigEntry) -> None:
    await _until(lambda: not entry.runtime_data.connected)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_control_works_while_the_idle_connection_is_closed(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    """The inverter closes it between polls when the interval is long (#301)."""
    entry = await set_up(**{const.CONF_SCAN_INTERVAL: 30})
    control = entry.runtime_data.control
    inverter.idle_timeout = 0.5
    await entry.runtime_data.async_refresh()
    await _link_closed(entry)

    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": _entity_id(hass, entry, "switch", "modbus_control")},
        blocking=True,
    )
    await _until(lambda: control.in_control)
    assert inverter.writes == [(device_const.HEARTBEAT_REGISTER, [1])]

    await _link_closed(entry)
    await hass.services.async_call(
        "select",
        "select_option",
        {
            "entity_id": _entity_id(hass, entry, "select", "battery_mode"),
            "option": "charge_battery",
        },
        blocking=True,
    )

    # Method 3, battery charge and discharge.
    assert (device_const.CONTROL_COMMAND_REGISTER, [0, 0x30]) in inverter.writes


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_setting_is_written_while_the_idle_connection_is_closed(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    entry = await set_up(**{const.CONF_SCAN_INTERVAL: 30})
    inverter.idle_timeout = 0.5
    await entry.runtime_data.async_refresh()
    await _link_closed(entry)

    await hass.services.async_call(
        "number",
        "set_value",
        {
            "entity_id": _entity_id(
                hass, entry, "number", "device_led_brightness_control"
            ),
            "value": 50,
        },
        blocking=True,
    )

    assert [words for _, words in inverter.writes] == [[50]]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_nothing_is_written_after_a_failed_reconnect(
    set_up: SetUp, inverter: FakeInverter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever answers at the address next must show its serial number first."""
    entry = await set_up()
    coordinator = entry.runtime_data
    client = coordinator.modbus_client
    monkeypatch.setattr(ModbusClient, "connected", False)
    monkeypatch.setattr(client, "async_reconnect", AsyncMock(return_value=False))

    await coordinator.async_refresh()

    assert not client.reachable
    with pytest.raises(HomeAssistantError) as raised:
        await coordinator.control.async_set_battery_saver(True)
    assert raised.value.translation_key == "not_connected"
    assert inverter.writes == []


@pytest.mark.usefixtures("enable_custom_integrations", "inverter")
async def test_unloading_takes_down_the_issue_of_an_offer(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    entry = await set_up()
    entry.runtime_data.control._monitor._switch_ignored = True
    await entry.runtime_data.async_refresh()
    issue_id = f"battery_switch_ignored_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(const.DOMAIN, issue_id) is not None

    assert await hass.config_entries.async_unload(entry.entry_id)

    assert ir.async_get(hass).async_get_issue(const.DOMAIN, issue_id) is None


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("expired", (True, False))
async def test_commands_sent_at_the_same_moment_do_not_mix(
    set_up: SetUp,
    monkeypatch: pytest.MonkeyPatch,
    inverter: FakeInverter,
    expired: bool,
) -> None:
    """A command takes several writes, which must all go out before the next one's.

    The other command is the return to Automatic, by a poll as a command expires or by
    a user, which clears the setpoint after changing the method.
    """
    now = dt_util.now
    passed = timedelta()
    monkeypatch.setattr(dt_util, "now", lambda *args: now(*args) + passed)
    entry = await set_up(**{const.CONF_MODBUS_CONTROL: True})
    coordinator = entry.runtime_data
    control = coordinator.control
    charge = device_models.ControlFeature.CHARGE_BATTERY
    write = coordinator.modbus_client.async_write
    clearing = asyncio.Event()

    async def slow_write(address: int, words: list[int], *, what: str) -> None:
        if address == device_const.CONTROL_COMMAND_REGISTER and words == [0, 0]:
            clearing.set()
            # Time for another command to send everything, if nothing stops it.
            await asyncio.sleep(0.1)
        await write(address, words, what=what)

    await control.async_set_command(charge, power=3000, expire_in_s=60)
    monkeypatch.setattr(coordinator.modbus_client, "async_write", slow_write)
    if expired:
        passed = timedelta(seconds=61)
        other = asyncio.ensure_future(coordinator.async_refresh())
    else:
        other = asyncio.ensure_future(
            control.async_select_feature(device_models.ControlFeature.AUTOMATIC)
        )
    await clearing.wait()
    await control.async_set_command(charge, power=2000)
    await other

    last_written = dict(inverter.writes)
    setpoint = register_map.REGISTERS_BY_KEY["battery_power_setpoint"].address
    assert last_written[setpoint] == [0, 2000]
    assert last_written[device_const.CONTROL_COMMAND_REGISTER] == [0x0000, 0x0030]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("cut_off_again", (False, True))
async def test_the_next_start_repairs_the_battery_after_a_test_that_was_cut_off(
    hass: HomeAssistant,
    set_up: SetUp,
    inverter: FakeInverter,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    cut_off_again: bool,
) -> None:
    """The battery may not discharge until a hold is lifted under a heartbeat."""
    fast = Timing(**dict.fromkeys((f.name for f in fields(Timing)), 0.1))
    monkeypatch.setattr(control_test_module, "Timing", lambda: fast)
    inverter.registers[40530] = 0b100
    entry = await set_up()
    control = entry.runtime_data.control
    control.note_test_repair(True)
    await asyncio.sleep(0)
    await hass.async_block_till_done()
    key = f"{const.DOMAIN}.{entry.entry_id}.state"
    assert hass_storage[key]["data"]["test_repair_needed"]
    inverter.writes.clear()

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    test = coordinator.control_test
    word = device_const.CONTROL_COMMAND_REGISTER
    hold, released = (word, [0, 0x0300]), (word, [0, 0])
    async with asyncio.timeout(10):
        while test.running and not (cut_off_again and hold in inverter.writes):
            await coordinator.async_refresh()
            await asyncio.sleep(0.01)
    await test.async_cancel()

    words = [write for write in inverter.writes if write[0] == word]
    assert words == [released, hold, released]
    assert inverter.writes[0][0] == device_const.HEARTBEAT_REGISTER
    # Kept for the next start if it did not get to its end.
    assert coordinator.control.test_repair_needed is cut_off_again
    assert not coordinator.control.test_running


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(("found", "written"), ((60, [(40536, [20])]), (35, [])))
async def test_the_next_start_puts_back_the_reserve_of_a_test_that_was_cut_off(
    hass: HomeAssistant,
    set_up: SetUp,
    inverter: FakeInverter,
    found: int,
    written: list[tuple[int, list[int]]],
) -> None:
    """Unless it was changed since, which the user or the app did."""
    entry = await set_up()
    entry.runtime_data.control.note_test_reserve((60, 20))
    inverter.registers[40536] = found
    inverter.writes.clear()

    await hass.config_entries.async_reload(entry.entry_id)
    coordinator = entry.runtime_data
    async with asyncio.timeout(10):
        while coordinator.control_test.running:  # noqa: ASYNC110
            await asyncio.sleep(0.01)

    assert [write for write in inverter.writes if write[0] == 40536] == written
    assert coordinator.control.test_reserve is None
