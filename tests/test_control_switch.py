"""Holding the battery with the battery power switch, bits 8-9 of 40534.

The tests without the switch, in test_control.py and the behaviour tests, keep the
+1 W setpoint hold the switch replaces; these are their counterparts with it.
"""

from __future__ import annotations

import asyncio
from typing import Final, TypedDict

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.ef_powerocean_tcpmodbus import control as control_module
from custom_components.ef_powerocean_tcpmodbus.powerocean import const as device_const
from custom_components.ef_powerocean_tcpmodbus.powerocean import models as device_models
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    registers as register_map,
)
from tests.simulation import SwitchSimulation, select
from tests.test_control import (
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
    # it would take as no limit at all.
    assert commands(write) == [
        (WORD, words(0x0000)),
        (SETPOINT, [0, 0]),
        (WORD, words(0x0300)),
    ]


def test_a_full_battery_is_only_kept_from_discharging(
    switched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rather than stepping aside to Automatic, which a draw would then follow."""
    write = hold(
        switched, monkeypatch, battery_soc=100.0, solar_power=5000.0, house_power=500.0
    )

    assert control_words(write) == [0x0000, 0x0200]
    assert switched.status is not Status.HOLD_NOT_NEEDED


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
            asyncio.run(switched._async_write_control_word(value))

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


def test_one_switch_never_follows_another_directly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A PowerOcean Plus kept blocking charging when switch 2 replaced switch 1."""
    sim = SwitchSimulation(monkeypatch, soc=100.0, charge_limit=100.0)
    select(sim, Feature.HOLD_BATTERY)
    sim.run(polls=2, solar=0.0, house=800.0)
    words: list[int] = []
    write = sim.inverter.async_write

    async def record(address: int, values: list[int], *, what: str = "") -> None:
        if address == WORD:
            words.append((values[0] << 16) | values[1])
        await write(address, values, what=what)

    monkeypatch.setattr(sim.inverter, "async_write", record)
    # Past the dwell between two commands each time.
    sim.inverter.soc = 50.0
    sim.run(polls=14, solar=0.0, house=800.0)
    sim.inverter.soc = 100.0
    sim.run(polls=14, solar=0.0, house=800.0)

    assert words == [0x0000, 0x0300, 0x0000, 0x0200]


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
    switched._battery_saver = True
    switched._release_pending = True

    poll(switched, {"battery_soc": 50.0})
    poll(switched, {"battery_soc": 50.0})

    assert commands(write) == [(WORD, words(0x0008))]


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
    assert not switched._release_pending


# The guards with the switch: in the inverter's own self-consumption, a guard at its
# limit only blocks one way, with no setpoint to track and nothing to hand back.


class _Guard(TypedDict, total=False):
    soc: float
    charge_limit: float
    reserve: float


CHARGE_LIMIT: Final[_Guard] = {"soc": 80.0, "charge_limit": 80.0}
RESERVE: Final[_Guard] = {"soc": 20.0, "reserve": 20.0}
# Surplus, then a draw, then a surplus again: each guard has a way to block and a
# way to let through.
SOLAR: Final = [3000.0] * 12 + [0.0] * 12 + [3000.0] * 12
HOUSE: Final = 800.0


@pytest.mark.parametrize(
    ("guard", "blocked", "word"),
    (
        (CHARGE_LIMIT, lambda watts: watts > 0, 0x0100),
        (RESERVE, lambda watts: watts < 0, 0x0200),
    ),
    ids=("charge limit", "reserve"),
)
def test_a_guard_in_automatic_blocks_one_way_and_lets_the_other_through(
    monkeypatch: pytest.MonkeyPatch, guard, blocked, word
) -> None:
    sim = SwitchSimulation(monkeypatch, **guard)

    run = sim.run(polls=36, solar=SOLAR, house=HOUSE)

    assert not any(blocked(watts) for watts in run.battery)
    # The way it allows from the first poll, rather than after a hand-back.
    assert sum(watts != 0 for watts in run.battery) >= 12
    assert sim.inverter.setpoint_writes == 0
    assert sim.inverter.switch << 8 == word
    assert sim.inverter.method == 0


@pytest.mark.parametrize("guard", (CHARGE_LIMIT, RESERVE), ids=("charge", "reserve"))
@pytest.mark.parametrize("mode", Feature)
def test_a_switched_guard_never_lets_the_battery_move_the_way_it_forbids(
    monkeypatch: pytest.MonkeyPatch, mode: Feature, guard
) -> None:
    """The counterpart of the behaviour test without the switch, with no poll of
    leeway: the switch stops the battery in the inverter itself."""
    charging = "charge_limit" in guard
    sim = SwitchSimulation(monkeypatch, export_cap=6000.0, **guard)
    select(sim, mode)

    run = sim.run(polls=36, solar=SOLAR, house=HOUSE)

    for soc, watts in zip(run.soc, run.battery, strict=True):
        if charging and soc >= guard["charge_limit"]:
            assert watts <= 0, mode
        if not charging and soc <= guard["reserve"]:
            assert watts >= 0, mode


def test_a_mode_under_a_guard_carries_its_switch_in_the_word(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A word without the switch may clear it, so a new method rewrites it too."""
    sim = SwitchSimulation(monkeypatch, **CHARGE_LIMIT)
    sim.run(polls=3, solar=3000.0, house=800.0)

    select(sim, Feature.DISCHARGE_BATTERY)
    sim.run(polls=3, solar=3000.0, house=800.0)

    assert sim.inverter.method == device_models.ControlMode.BATTERY_LIMITS.command_value
    assert sim.inverter.switch == Switch.NO_CHARGE
    assert sim.control.status is not Status.NOT_ACCEPTED


def test_a_guard_turned_off_releases_its_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sim = SwitchSimulation(monkeypatch, **CHARGE_LIMIT)
    sim.run(polls=3, solar=3000.0, house=800.0)
    assert sim.inverter.switch == Switch.NO_CHARGE

    asyncio.run(sim.control.async_set_charge_limit_soc(100.0))
    run = sim.run(polls=3, solar=3000.0, house=800.0)

    assert sim.inverter.switch == Switch.ALLOW
    assert run.battery[-1] > 0


def test_giving_up_control_under_a_command_releases_on_the_default_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lifting a block under a running setpoint overshot it on a PowerOcean Plus."""
    sim = SwitchSimulation(monkeypatch, **CHARGE_LIMIT)
    select(sim, Feature.DISCHARGE_BATTERY)
    sim.run(polls=3, solar=0.0, house=800.0)
    assert sim.inverter.switch == Switch.NO_CHARGE
    assert sim.inverter.method == device_models.ControlMode.BATTERY_LIMITS.command_value

    asyncio.run(sim.control.async_set_enabled(False))

    assert (sim.inverter.method, sim.inverter.switch) == (0, Switch.ALLOW)


def test_a_guard_switch_follows_its_method_in_a_second_word(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In one word with a new method, a PowerOcean Plus ignored the switch."""
    sim = SwitchSimulation(monkeypatch, **CHARGE_LIMIT)
    sim.run(polls=3, solar=3000.0, house=800.0)
    words: list[int] = []
    write = sim.inverter.async_write

    async def record(address: int, values: list[int], *, what: str = "") -> None:
        if address == WORD:
            words.append((values[0] << 16) | values[1])
        await write(address, values, what=what)

    monkeypatch.setattr(sim.inverter, "async_write", record)
    select(sim, Feature.DISCHARGE_BATTERY)

    assert words == [0x0030, 0x0130]
