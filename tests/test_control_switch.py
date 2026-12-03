"""Holding the battery with the battery power switch, bits 8-9 of 40534.

The tests without the switch, in test_control.py and the behaviour tests, keep the
+1 W setpoint hold the switch replaces; these are their counterparts with it.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.ef_powerocean_tcpmodbus import control as control_module
from custom_components.ef_powerocean_tcpmodbus.powerocean import const as device_const
from custom_components.ef_powerocean_tcpmodbus.powerocean import models as device_models
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    registers as register_map,
)
from tests.simulation import SwitchSimulation, select
from tests.test_control import (
    HEARTBEAT_START,
    Feature,
    Status,
    advance,
    allow_writes,
    commands,
    control,  # noqa: F401 - the fixture the one below builds on
)

Switch = device_models.BatterySwitch
WORD = device_const.CONTROL_COMMAND_REGISTER
SETPOINT = register_map.REGISTERS_BY_KEY["battery_power_setpoint"].address


@pytest.fixture
def switched(control):  # noqa: F811 - pytest passes the imported fixture in
    control._battery_switch = True
    return control


def words(value: int) -> list[int]:
    return [value >> 16, value & 0xFFFF]


def control_words(write) -> list[int]:
    return [(w[0] << 16) | w[1] for address, w in commands(write) if address == WORD]


def poll(manager, frame: dict[str, float]) -> None:
    asyncio.run(manager.async_poll(frame))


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

    assert commands(write) == [(WORD, words(0x0300))]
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

    # The switch only takes in a word that keeps the running method, so the new
    # method goes out on its own first.
    assert commands(write) == [
        (SETPOINT, [0, 0]),
        (WORD, words(0x0000)),
        (WORD, words(0x0300)),
    ]


def test_a_full_battery_is_held_against_the_house_but_not_against_the_sun(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As with the setpoint: a full battery held against a surplus only curtails."""
    write = hold(
        switched, monkeypatch, battery_soc=100.0, solar_power=100.0, house_power=900.0
    )
    assert control_words(write) == [0x0300]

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

    assert control_words(write) == [0x0300, 0x0308, 0x0008]


def test_a_word_reaching_an_undocumented_bit_is_never_sent(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = allow_writes(switched, monkeypatch)

    for value in (1 << 10, 1 << 31, 0b10):
        with pytest.raises(HomeAssistantError):
            asyncio.run(switched._async_write_control_word(value))

    write.assert_not_awaited()


def test_leaving_hold_for_another_mode_releases_the_switch(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = hold(switched, monkeypatch)

    asyncio.run(switched.async_select_feature(Feature.CHARGE_BATTERY))

    # Released on the default method before the charge, so the inverter does not
    # lift the block under a running setpoint.
    assert control_words(write) == [0x0300, 0x0000, 0x0030]
    assert switched.battery_switch is Switch.ALLOW


def test_an_expired_hold_releases_the_switch(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = allow_writes(switched, monkeypatch)
    switched._inputs = control_module.ControlInputs.from_mapping({"battery_soc": 50.0})
    asyncio.run(switched.async_set_command(Feature.HOLD_BATTERY, expire_in_s=60))

    advance(switched, monkeypatch, 61)
    poll(switched, {"battery_soc": 50.0})

    assert control_words(write) == [0x0300, 0x0000]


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

    assert control_words(write) == [0x0300, 0x0000]
    assert beating == [0x0000]


def test_giving_up_control_without_a_switch_writes_nothing(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = allow_writes(switched, monkeypatch)

    asyncio.run(switched.async_set_enabled(False))

    write.assert_not_awaited()


def test_a_switch_the_battery_ignores_is_sent_again_then_not_accepted(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No status bit reports the switch, so the battery is what shows it ignored."""
    write = hold(switched, monkeypatch)
    moving = {"battery_soc": 50.0, "battery_power": -1500.0}

    now = HEARTBEAT_START
    for _ in range(4 * device_const.CONTROL_STATUS_DAMPING_POLLS):
        now += timedelta(seconds=device_const.FOLLOW_GRACE_S)
        monkeypatch.setattr(dt_util, "now", lambda now=now: now)
        switched._heartbeat._last_success = now
        poll(switched, moving)

    assert control_words(write).count(0x0300) == 1 + device_const.FOLLOW_RESENDS
    assert switched.status is Status.NOT_ACCEPTED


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


@pytest.mark.parametrize(
    ("left", "written"),
    (
        # Switch 3 with battery saver, from a run that never released it.
        ([0x0000, 0x0308], [0x0000, 0x0008]),
        ([0x0000, 0x0008], None),
        # Not a word the integration writes; left alone.
        ([0x0300, 0x0308], None),
    ),
)
def test_a_switch_left_from_before_a_restart_is_lifted_once(
    switched,
    monkeypatch: pytest.MonkeyPatch,
    left,
    written,
) -> None:
    """It holds the battery under the app too, and needs no control to lift."""
    write = allow_writes(switched, monkeypatch)
    asyncio.run(switched.async_set_enabled(False))
    switched._modbus_client.async_read = AsyncMock(return_value=left)

    poll(switched, {"battery_soc": 50.0})
    poll(switched, {"battery_soc": 50.0})

    assert switched._modbus_client.async_read.await_count == 1
    assert commands(write) == ([] if written is None else [(WORD, written)])
