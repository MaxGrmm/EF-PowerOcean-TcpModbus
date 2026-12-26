"""What happens to the inverter when the integration itself keeps crashing."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import Mock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.ef_powerocean_tcpmodbus.control import (
    CRASHES_TO_PAUSE,
    ControlManager,
    SocGuard,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean import const as device_const
from custom_components.ef_powerocean_tcpmodbus.powerocean import models as device_models
from custom_components.ef_powerocean_tcpmodbus.powerocean.plans import CHARGE, DISCHARGE
from tests.simulation import POLL_S, Simulation, SwitchSimulation, select

Feature = device_models.ControlFeature
Status = device_models.ControlStatus

# Polls until the inverter, no longer hearing from us, is back on its app settings.
HANDED_BACK = int(device_const.HEARTBEAT_WINDOW_S / POLL_S) + 2


@contextmanager
def crashing(method: str = "_update_guards") -> Iterator[None]:
    with patch.object(ControlManager, method, Mock(side_effect=TypeError("bug"))):
        yield


def run(sim: Simulation, polls: int) -> None:
    # One poll goes ahead of those counted.
    sim.run(polls=polls - 1, solar=0.0, house=500.0)


@pytest.fixture
def sim(monkeypatch: pytest.MonkeyPatch) -> Simulation:
    sim = Simulation(monkeypatch)
    select(sim, Feature.CHARGE_BATTERY)
    run(sim, 3)
    assert sim.control.in_control
    return sim


def test_a_passing_crash_leaves_control_alone(sim: Simulation) -> None:
    for _ in range(2):
        with crashing():
            run(sim, CRASHES_TO_PAUSE - 1)
        run(sim, 1)

    assert sim.heartbeat.beating
    assert sim.control.in_control


def test_control_that_keeps_crashing_hands_the_inverter_back(sim: Simulation) -> None:
    with crashing():
        run(sim, CRASHES_TO_PAUSE)
        assert not sim.heartbeat.beating
        assert sim.control.status is Status.HANDING_BACK

        run(sim, HANDED_BACK)
        assert sim.control.status is Status.NO_MODBUS_CONTROL
        assert sim.inverter.method == 0


def test_the_selected_mode_resumes_once_a_poll_succeeds(sim: Simulation) -> None:
    with crashing():
        run(sim, CRASHES_TO_PAUSE + HANDED_BACK)

    run(sim, 2)

    assert sim.heartbeat.beating
    assert sim.control.in_control
    assert sim.control.selected_feature is Feature.CHARGE_BATTERY
    assert sim.inverter.setpoint > 0


def test_the_inverter_reaches_its_app_settings_before_control_resumes(
    sim: Simulation,
) -> None:
    """Else control crashing only as it sends would take it back at every poll."""
    with crashing():
        run(sim, CRASHES_TO_PAUSE)

    run(sim, 2)
    assert not sim.heartbeat.beating

    run(sim, HANDED_BACK)
    assert sim.heartbeat.beating


def test_a_command_that_expired_meanwhile_does_not_resume(sim: Simulation) -> None:
    asyncio.run(sim.control.async_set_command(Feature.CHARGE_BATTERY, expire_in_s=30.0))
    with crashing():
        run(sim, CRASHES_TO_PAUSE + HANDED_BACK)

    run(sim, 2)

    assert sim.control.selected_feature is Feature.AUTOMATIC
    sim.command_expired.assert_called_once_with(Feature.CHARGE_BATTERY)


def test_commands_are_refused_while_control_is_paused(sim: Simulation) -> None:
    with crashing():
        run(sim, CRASHES_TO_PAUSE)
        writes = sim.inverter.setpoint_writes

        with pytest.raises(HomeAssistantError) as raised:
            asyncio.run(sim.control.async_set_command(Feature.DISCHARGE_BATTERY))

    assert raised.value.translation_key == "control_paused"
    assert sim.control.selected_feature is Feature.CHARGE_BATTERY
    assert sim.inverter.setpoint_writes == writes


def test_turning_control_off_and_on_ends_the_pause(sim: Simulation) -> None:
    with crashing():
        run(sim, CRASHES_TO_PAUSE)

    asyncio.run(sim.control.async_set_enabled(False))
    asyncio.run(sim.control.async_set_enabled(True))
    run(sim, 1)

    assert sim.heartbeat.beating
    assert sim.control.in_control


def test_a_battery_power_switch_is_lifted_when_control_pauses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The inverter keeps the switch under the app, so the battery would stay held."""
    sim = SwitchSimulation(monkeypatch)
    select(sim, Feature.HOLD_BATTERY)
    run(sim, 5)
    assert sim.inverter.switch == device_models.BatterySwitch.HOLD

    with crashing():
        run(sim, CRASHES_TO_PAUSE)

    assert sim.inverter.switch == device_models.BatterySwitch.ALLOW


def test_the_heartbeat_stops_even_if_lifting_the_switch_crashes(
    sim: Simulation,
) -> None:
    with (
        crashing(),
        patch.object(
            sim.control._sender,
            "async_release_switch",
            Mock(side_effect=TypeError("bug")),
        ),
    ):
        run(sim, CRASHES_TO_PAUSE)

    assert not sim.heartbeat.beating


def test_the_two_guards_mirror_each_other() -> None:
    charge, reserve = SocGuard(CHARGE, 80.0), SocGuard(DISCHARGE, 20.0)
    states = []
    for soc in (79, 80, 79, 77, 80, 78, 76, 75, 79):
        charge.update(soc)
        reserve.update(100 - soc)
        assert (charge.on, charge.stopped) == (reserve.on, reserve.stopped)
        states.append((charge.on, charge.stopped))

    off, held, inside = (False, False), (True, True), (True, False)
    assert states == [off, held, held, inside, held, inside, inside, off, off]
