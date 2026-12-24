"""The command sender writes in the order the inverter needs."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.ef_powerocean_tcpmodbus.command_sender import (
    Command,
    CommandSender,
)
from custom_components.ef_powerocean_tcpmodbus.heartbeat import Heartbeat
from custom_components.ef_powerocean_tcpmodbus.modbus import ModbusClient
from custom_components.ef_powerocean_tcpmodbus.powerocean.const import (
    CONTROL_COMMAND_REGISTER,
    SWITCH_AFTER_METHOD_S,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import (
    BatterySwitch,
    ControlFeature,
    InverterModel,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.registers import (
    REGISTERS_BY_KEY,
)

START = datetime(2026, 8, 7, 12, 0, tzinfo=UTC)
SETPOINT = REGISTERS_BY_KEY["battery_power_setpoint"].address
CHARGE = Command(ControlFeature.CHARGE_BATTERY, 3000.0)
HOLD = Command(ControlFeature.HOLD_BATTERY, 0.0, BatterySwitch.HOLD)


@pytest.fixture
def write(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    monkeypatch.setattr(dt_util, "now", lambda: START)
    return AsyncMock()


@pytest.fixture
def sender(write) -> CommandSender:
    sender = CommandSender(
        cast(ModbusClient, SimpleNamespace(reachable=True, async_write=write)),
        cast(Heartbeat, SimpleNamespace(async_ensure_fresh=AsyncMock())),
        registers_by_key=REGISTERS_BY_KEY,
        inverter_model=InverterModel.POWEROCEAN_PLUS,
        native_hold=True,
        is_enabled=lambda: True,
        require_authority=AsyncMock(),
    )
    sender._stale = False
    return sender


def addresses(write: AsyncMock) -> list[int]:
    return [call.args[0] for call in write.await_args_list]


def test_a_setpoint_goes_out_before_its_method_and_goes_after_it(sender, write) -> None:
    asyncio.run(sender.async_apply(CHARGE))
    assert addresses(write) == [SETPOINT, CONTROL_COMMAND_REGISTER]
    write.reset_mock()

    asyncio.run(sender.async_apply(Command()))
    assert addresses(write) == [CONTROL_COMMAND_REGISTER, SETPOINT]


def test_a_command_that_failed_is_not_recorded(sender, write) -> None:
    write.side_effect = HomeAssistantError("rejected")

    with pytest.raises(HomeAssistantError):
        asyncio.run(sender.async_apply(CHARGE))

    assert sender.commanded == Command()


def test_the_switch_follows_once_the_method_has_settled(
    sender, write, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(sender.async_apply(CHARGE))
    asyncio.run(sender.async_apply(HOLD))
    assert sender.switch_unsent

    later = START + timedelta(seconds=SWITCH_AFTER_METHOD_S)
    monkeypatch.setattr(dt_util, "now", lambda: later)
    asyncio.run(sender.async_apply(HOLD))

    assert not sender.switch_unsent
    assert addresses(write)[-1] == CONTROL_COMMAND_REGISTER
