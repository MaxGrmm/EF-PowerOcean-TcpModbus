"""Holding the battery with the battery power switch, bits 8-9 of 40534.

The tests without the switch, in test_control.py and the behaviour tests, keep the
+1 W setpoint hold the switch replaces; these are their counterparts with it.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.ef_powerocean_tcpmodbus import command_sender, const
from custom_components.ef_powerocean_tcpmodbus import control as control_module
from custom_components.ef_powerocean_tcpmodbus.modbus import ModbusClient
from custom_components.ef_powerocean_tcpmodbus.powerocean import const as device_const
from custom_components.ef_powerocean_tcpmodbus.powerocean import models as device_models
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    registers as register_map,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.reading_checks import (
    ReadingChecks,
)
from tests.harness import emulated_traits
from tests.simulation import SwitchSimulation, select
from tests.test_control import (
    Feature,
    Status,
    advance,
    allow_writes,
    commands,
    control,  # noqa: F401 - the fixture the one below builds on
    poll,
)

Switch = device_models.BatterySwitch
WORD = device_const.CONTROL_COMMAND_REGISTER
SETPOINT = register_map.REGISTERS_BY_KEY["battery_power_setpoint"].address


@pytest.fixture
def switched(control):  # noqa: F811 - pytest passes the imported fixture in
    control._sender.native_hold = True
    return control


def words(value: int) -> list[int]:
    return [value >> 16, value & 0xFFFF]


def control_words(write) -> list[int]:
    return [(w[0] << 16) | w[1] for address, w in commands(write) if address == WORD]


def hold(manager, monkeypatch: pytest.MonkeyPatch, **frame: float):
    write = allow_writes(manager, monkeypatch)
    manager._inputs = control_module.ControlInputs.from_mapping(
        {"battery_soc": 50.0, **frame}
    )
    asyncio.run(manager.async_select_feature(Feature.HOLD_BATTERY))
    return write


def test_hold_sends_the_switch_on_the_default_method_and_no_setpoint(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = hold(switched, monkeypatch)

    # The method in a word of its own first: the switch is ignored with a new one.
    assert commands(write) == [(WORD, words(0x0000)), (WORD, words(0x0300))]
    assert switched.battery_switch is Switch.HOLD
    assert switched.method is device_models.ControlMode.DEFAULT
    assert switched.command == 0x0300


def test_hold_releases_the_setpoint_a_mode_before_it_left(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The setpoint stays in force under method 3 otherwise, should it come back."""
    write = allow_writes(switched, monkeypatch)
    switched._inputs = control_module.ControlInputs.from_mapping({"battery_soc": 50.0})
    asyncio.run(switched.async_select_feature(Feature.CHARGE_BATTERY))
    write.reset_mock()

    asyncio.run(switched.async_select_feature(Feature.HOLD_BATTERY))

    # The method goes first, so method 3 never runs on a released setpoint, which
    # it would take as no limit at all. The switch waits for a later poll.
    assert commands(write) == [(WORD, words(0x0000)), (SETPOINT, [0, 0])]


def _charge_then_hold(switched, monkeypatch: pytest.MonkeyPatch):
    write = allow_writes(switched, monkeypatch)
    switched._inputs = control_module.ControlInputs.from_mapping({"battery_soc": 50.0})
    asyncio.run(switched.async_select_feature(Feature.CHARGE_BATTERY))
    asyncio.run(switched.async_select_feature(Feature.HOLD_BATTERY))
    write.reset_mock()
    return write


def test_a_switch_after_a_method_change_goes_out_once_the_method_settled(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A PowerOcean Plus ignored a switch sent right after Charge battery ended."""
    write = _charge_then_hold(switched, monkeypatch)

    _poll_at(switched, monkeypatch, 10, 0.0)
    assert control_words(write) == []
    assert switched.battery_switch is Switch.ALLOW

    _poll_at(switched, monkeypatch, 15, 0.0)
    assert control_words(write) == [0x0300]
    assert switched.battery_switch is Switch.HOLD

    _poll_at(switched, monkeypatch, 20, 0.0)
    assert control_words(write) == [0x0300]


def test_leaving_hold_before_the_switch_went_out_never_sends_it(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = _charge_then_hold(switched, monkeypatch)
    _poll_at(switched, monkeypatch, 5, 0.0)

    asyncio.run(switched.async_select_feature(Feature.AUTOMATIC))
    for seconds in (20, 25, 30):
        _poll_at(switched, monkeypatch, seconds, 0.0)

    assert all(word & 0x0300 == 0 for word in control_words(write))


def test_a_new_method_change_starts_the_wait_over(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = _charge_then_hold(switched, monkeypatch)
    advance(switched, monkeypatch, 10)
    asyncio.run(switched.async_select_feature(Feature.CHARGE_BATTERY))
    asyncio.run(switched.async_select_feature(Feature.HOLD_BATTERY))
    write.reset_mock()

    _poll_at(switched, monkeypatch, 20, 0.0)
    assert 0x0300 not in control_words(write)

    _poll_at(switched, monkeypatch, 25, 0.0)
    assert control_words(write) == [0x0300]


def test_waiting_for_the_switch_is_not_judged_as_ignored_or_limited(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The battery runs self-consumption until the switch goes out."""
    # A wait well past the grace after the method word, so only the wait protects.
    monkeypatch.setattr(command_sender, "SWITCH_AFTER_METHOD_S", 120.0)
    _charge_then_hold(switched, monkeypatch)

    for seconds in range(20, 120, 5):
        _poll_at(switched, monkeypatch, seconds, -1500.0)

    assert switched.status is not Status.LIMITED_BY_INVERTER
    assert switched._monitor._switch_covered_s == 0


def test_a_full_battery_is_held_against_the_house_but_not_against_the_sun(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As with the setpoint: a full battery held against a surplus only curtails."""
    write = hold(
        switched, monkeypatch, battery_soc=100.0, solar_power=100.0, house_power=900.0
    )
    assert control_words(write) == [0x0000, 0x0300]

    advance(switched, monkeypatch, 61)
    poll(switched, {"battery_soc": 100.0, "solar_power": 5000.0, "house_power": 500.0})

    assert control_words(write)[-1] == 0x0000
    assert switched.status is Status.HOLD_NOT_NEEDED


def test_battery_saver_keeps_the_switch_and_the_switch_keeps_battery_saver(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = hold(switched, monkeypatch)

    asyncio.run(switched.async_set_battery_saver(True))
    asyncio.run(switched.async_select_feature(Feature.AUTOMATIC))

    assert control_words(write) == [0x0000, 0x0300, 0x0308, 0x0008]


def test_a_word_reaching_an_undocumented_bit_is_never_sent(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = allow_writes(switched, monkeypatch)

    for value in (0b10, 0b100, 1 << 10, 1 << 31):
        with pytest.raises(HomeAssistantError):
            asyncio.run(switched._sender._async_write_word(value))

    write.assert_not_awaited()


def test_leaving_hold_for_another_mode_releases_the_switch(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = hold(switched, monkeypatch)

    asyncio.run(switched.async_select_feature(Feature.CHARGE_BATTERY))

    # Released on the default method before the charge, so the inverter does not
    # lift the block under a running setpoint, which then goes out before its method.
    assert commands(write)[2:] == [
        (WORD, words(0x0000)),
        (SETPOINT, commands(write)[3][1]),
        (WORD, words(0x0030)),
    ]
    assert switched.battery_switch is Switch.ALLOW


def test_an_expired_hold_releases_the_switch(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = allow_writes(switched, monkeypatch)
    switched._inputs = control_module.ControlInputs.from_mapping({"battery_soc": 50.0})
    asyncio.run(switched.async_set_command(Feature.HOLD_BATTERY, expire_in_s=60))

    advance(switched, monkeypatch, 61)
    poll(switched, {"battery_soc": 50.0})

    assert control_words(write) == [0x0000, 0x0300, 0x0000]


@pytest.mark.parametrize(
    "leave",
    (
        pytest.param(lambda c: c.async_set_enabled(False), id="modbus control off"),
        pytest.param(lambda c: c.async_stop(), id="unload"),
        pytest.param(lambda c: c.async_begin_test(), id="control test"),
    ),
)
def test_giving_up_control_releases_the_switch_before_the_heartbeat_stops(
    switched, monkeypatch: pytest.MonkeyPatch, leave
) -> None:
    """The inverter may keep a switch after the heartbeat lapses, so it is never
    left to the lapse."""
    write = hold(switched, monkeypatch)
    beating: list[int] = []

    async def stop() -> None:
        beating.append(control_words(write)[-1])

    monkeypatch.setattr(switched._heartbeat, "async_stop", stop)

    asyncio.run(leave(switched))

    assert control_words(write) == [0x0000, 0x0300, 0x0000]
    assert beating == [0x0000]


def test_giving_up_control_without_a_switch_writes_nothing(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = allow_writes(switched, monkeypatch)

    asyncio.run(switched.async_set_enabled(False))

    write.assert_not_awaited()


def test_a_switch_the_battery_ignores_shows_in_the_status(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No status bit reports the switch: the battery moving is what shows it."""
    hold(switched, monkeypatch)

    for step in range(1, 2 * device_const.CONTROL_STATUS_DAMPING_POLLS + 1):
        advance(switched, monkeypatch, step * device_const.FOLLOW_GRACE_S)
        poll(switched, {"battery_soc": 50.0, "battery_power": -1500.0})

    assert switched.status is Status.LIMITED_BY_INVERTER


def test_a_held_battery_counts_as_followed(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    hold(switched, monkeypatch)

    for step in range(1, 2 * device_const.CONTROL_STATUS_DAMPING_POLLS):
        advance(switched, monkeypatch, step * device_const.FOLLOW_GRACE_S)
        poll(switched, {"battery_soc": 50.0, "battery_power": 30.0})

    assert switched.status is Status.ACTIVE


def test_a_held_battery_takes_no_load_step(monkeypatch: pytest.MonkeyPatch) -> None:
    """The setpoint hold lets each load step land on the battery first (#264)."""
    sim = SwitchSimulation(monkeypatch)
    select(sim, Feature.HOLD_BATTERY)

    run = sim.run(polls=24, solar=500.0, house=[400.0, 2400.0, 600.0])

    assert run.battery == [0.0] * 24
    assert sim.inverter.setpoint_writes == 0


def test_a_switch_that_may_be_left_from_before_a_restart_is_lifted_once(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It holds the battery under the app too, and needs no control to lift."""
    write = allow_writes(switched, monkeypatch)
    asyncio.run(switched.async_set_enabled(False))
    switched._sender.battery_saver = True
    switched._sender.release_pending = True

    poll(switched, {"battery_soc": 50.0})
    poll(switched, {"battery_soc": 50.0})

    assert commands(write) == [(WORD, words(0x0008))]


def test_a_switch_is_lifted_under_a_heartbeat(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lifted without one, the PowerOcean Plus let the battery charge but not
    discharge again."""
    write = allow_writes(switched, monkeypatch)
    switched._heartbeat._last_success = None
    switched._sender.release_pending = True

    asyncio.run(switched._sender.async_release_switch())

    addresses = [call.args[0] for call in write.await_args_list]
    assert addresses == [device_const.HEARTBEAT_REGISTER, WORD]
    assert not switched._sender.release_pending


def test_a_refused_heartbeat_keeps_the_lift_for_the_next_poll(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = allow_writes(switched, monkeypatch)
    switched._sender.release_pending = True
    monkeypatch.setattr(
        switched._heartbeat, "async_ensure_fresh", AsyncMock(return_value=False)
    )

    asyncio.run(switched._sender.async_release_switch())

    assert control_words(write) == []
    assert switched._sender.release_pending


def test_control_is_never_taken_only_to_lift(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lift left over with Modbus Control off goes out without a heartbeat."""
    write = allow_writes(switched, monkeypatch)
    asyncio.run(switched.async_set_enabled(False))
    switched._heartbeat._last_success = None
    switched._sender.release_pending = True

    poll(switched, {"battery_soc": 50.0})

    addresses = [call.args[0] for call in write.await_args_list]
    assert device_const.HEARTBEAT_REGISTER not in addresses
    assert control_words(write) == [0x0000]


@pytest.mark.parametrize(
    ("stored", "pending"),
    (
        ({"switch_may_be_set": False, "modbus_control": True}, False),
        ({"switch_may_be_set": True, "modbus_control": False}, True),
        # Saved before the flag: only Modbus Control could have set a switch.
        ({"modbus_control": True}, True),
        ({"modbus_control": False}, False),
        ({}, False),
    ),
)
def test_a_restart_lifts_only_a_switch_that_may_be_left(
    switched, stored: dict, pending: bool
) -> None:
    """Lifting takes control for a moment, so it is skipped when nothing was set."""
    switched.load_state(stored)

    assert switched._sender.release_pending is pending


def test_a_switch_left_by_a_native_hold_is_lifted_once_the_hold_is_emulated(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Else the battery stays at 0 W, even under the app."""
    write = allow_writes(switched, monkeypatch)
    switched._sender.native_hold = False
    switched.load_state({"modbus_control": False, "switch_may_be_set": True})

    poll(switched, {"battery_soc": 50.0})
    poll(switched, {"battery_soc": 50.0})

    assert control_words(write) == [0x0000]


def test_the_state_says_whether_a_switch_may_be_set(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    switched._sender.release_pending = False
    assert switched.dump_state()["switch_may_be_set"] is False

    hold(switched, monkeypatch)

    assert switched.dump_state()["switch_may_be_set"] is True


def test_a_release_that_fails_is_tried_again_at_the_next_poll(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = hold(switched, monkeypatch)
    write.side_effect = HomeAssistantError("lost")

    asyncio.run(switched.async_set_enabled(False))
    write.side_effect = None
    poll(switched, {"battery_soc": 50.0})
    poll(switched, {"battery_soc": 50.0})

    assert control_words(write) == [0x0000, 0x0300, 0x0000, 0x0000]
    assert not switched._sender.release_pending


def _poll_at(
    manager,
    monkeypatch: pytest.MonkeyPatch,
    seconds: float,
    power: float,
    grid: float = 0.0,
):
    advance(manager, monkeypatch, seconds)
    poll(manager, {"battery_soc": 50.0, "battery_power": power, "grid_power": grid})


def test_a_battery_that_runs_self_consumption_under_the_switch_means_it_is_ignored(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    hold(switched, monkeypatch)

    # Past the settling of the command, the battery covers the house for 5 minutes.
    for seconds in range(40, 40 + 295, 5):
        _poll_at(switched, monkeypatch, seconds, -1500.0)
    assert not switched.battery_switch_ignored

    _poll_at(switched, monkeypatch, 335, -1500.0)
    assert switched.battery_switch_ignored


def test_covering_most_of_the_time_across_holds_means_it_too(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A load step the grid takes now and then does not hide it."""
    hold(switched, monkeypatch)

    for seconds in range(40, 1000, 5):
        covering = seconds % 50 != 0
        _poll_at(switched, monkeypatch, seconds, -1500.0 if covering else -100.0)

    assert switched.battery_switch_ignored


def test_the_ignored_switch_is_not_judged_while_the_command_settles(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    hold(switched, monkeypatch)

    for seconds in (5, 20, 29):
        _poll_at(switched, monkeypatch, seconds, -1500.0)

    assert not switched.battery_switch_ignored


def test_a_held_battery_does_not_mean_the_switch_is_ignored(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    hold(switched, monkeypatch)

    for seconds in range(40, 1000, 5):
        _poll_at(switched, monkeypatch, seconds, 30.0, grid=1500.0)

    assert not switched.battery_switch_ignored


def test_a_loosely_held_battery_does_not_mean_it_either(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A load step and some tens of watts through, the grid taking the rest (#275)."""
    hold(switched, monkeypatch)

    for seconds in range(40, 160, 5):
        _poll_at(switched, monkeypatch, seconds, -450.0, grid=2350.0)
    for seconds in range(160, 3000, 5):
        _poll_at(switched, monkeypatch, seconds, -80.0, grid=2720.0)

    assert not switched.battery_switch_ignored


def test_a_battery_winding_down_into_each_hold_does_not_either(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A minute to reach 0 W after the command, then held (#276)."""
    hold(switched, monkeypatch)

    for seconds in range(40, 3000, 5):
        battery = -2000.0 if seconds % 600 < 70 else 0.0
        _poll_at(switched, monkeypatch, seconds, battery, grid=2000.0 + battery)

    assert not switched.battery_switch_ignored


def test_an_empty_battery_standing_still_is_no_evidence_either_way(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It cannot discharge, whatever holds it."""
    hold(switched, monkeypatch)
    for seconds in range(40, 280, 5):
        _poll_at(switched, monkeypatch, seconds, -1500.0)

    for seconds in range(280, 2000, 5):
        advance(switched, monkeypatch, seconds)
        poll(
            switched,
            {
                "battery_soc": 10.0,
                "min_soc_limit": 10.0,
                "battery_power": 0.0,
                "grid_power": 1500.0,
            },
        )
    assert not switched.battery_switch_ignored

    for seconds in range(2000, 2060, 5):
        _poll_at(switched, monkeypatch, seconds, -1500.0)
    assert switched.battery_switch_ignored


def test_a_battery_moving_under_the_setpoint_hold_is_not_the_switch(
    control,  # noqa: F811 - pytest passes the imported fixture in
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hold(control, monkeypatch)

    for seconds in range(40, 1000, 5):
        _poll_at(control, monkeypatch, seconds, -1500.0)

    assert not control.battery_switch_ignored


def _never_controlled(stored: dict | None):
    """A native-hold manager for a user who never turned Modbus Control on."""
    blocks = register_map.register_blocks_for(const.DEFAULT_INVERTER_MODEL)
    manager = control_module.ControlManager(
        cast(
            ModbusClient,
            SimpleNamespace(
                connected=True,
                reachable=True,
                writes_allowed=True,
                async_write=AsyncMock(),
            ),
        ),
        registers_by_key={
            register.key: register for block in blocks for register in block.registers
        },
        limits={device_const.CONF_MAX_BATTERY_CHARGED_POWER: 5_000},
        inverter_model=const.DEFAULT_INVERTER_MODEL,
        reading_checks=ReadingChecks(),
        enabled=False,
        scan_interval_s=const.DEFAULT_SCAN_INTERVAL_S,
        on_update=Mock(),
        on_refresh=AsyncMock(),
        write_setting=AsyncMock(),
        on_command_expired=Mock(),
        traits=emulated_traits(const.DEFAULT_INVERTER_MODEL, battery_hold="native"),
    )
    if stored is not None:
        manager.load_state(stored)
    manager.start()
    return manager


@pytest.mark.parametrize(
    "stored",
    (
        None,  # A new install.
        {"modbus_control": False},  # Saved by 2.14.0 or earlier.
        {"modbus_control": False, "switch_may_be_set": False},
    ),
)
def test_a_user_who_never_turned_modbus_control_on_sees_no_writes(
    stored: dict | None,
) -> None:
    """No control word and no heartbeat, so the inverter never leaves the app."""
    manager = _never_controlled(stored)

    for _ in range(3):
        poll(manager, {"battery_soc": 50.0})

    manager._sender._modbus_client.async_write.assert_not_awaited()
