"""A control manager against a fake inverter that answers, stepped one poll at a time.

Shared by the closed-loop scenarios and the behaviour tests. The fake follows every
command at once and exactly, so what a run shows is the control manager's decisions.

The control manager is only driven the way the integration drives it: built with an
inverter and a heartbeat, polled with frames, set up through its public setters, and
read through what it writes and reports. Nothing here reaches into it, so the tests
on top keep passing however it is arranged inside, as long as it behaves the same.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar, Final, cast
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.ef_powerocean_tcpmodbus import const
from custom_components.ef_powerocean_tcpmodbus.control import ControlManager
from custom_components.ef_powerocean_tcpmodbus.heartbeat import Heartbeat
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

POLL_S: Final = 5.0
START: Final = datetime(2026, 9, 21, 9, 0, tzinfo=UTC)
SETPOINT_REGISTER: Final = register_map.REGISTERS_BY_KEY[
    "battery_power_setpoint"
].address
BATTERY_LIMITS: Final = device_models.ControlMode.BATTERY_LIMITS.command_value
SYSTEM_SETPOINT_REGISTER: Final = register_map.REGISTERS_BY_KEY[
    "system_power_setpoint"
].address
SYSTEM_FEED: Final = device_models.ControlMode.SYSTEM_FEED.command_value
AUTOMATIC: Final = device_models.ControlMode.DEFAULT.command_value


def take_switch(method: int, switch: int, new_method: int, new_switch: int) -> int:
    """Return the switch a control word leaves, as a PowerOcean Plus took it.

    A word without the switch clears it. One with it only sets it while keeping the
    running method and with no other switch set; otherwise it is ignored.
    """
    if not new_switch:
        return 0
    if new_method != method:
        return 0
    return switch or new_switch


def at(watts: float | Sequence[float], step: int) -> float:
    """Return a steady value, or one poll of a pattern that repeats."""
    if isinstance(watts, Sequence):
        return float(watts[step % len(watts)])
    return float(watts)


@dataclass
class FakeInverter:
    """The most basic inverter possible, to be used in closed-loop simulations."""

    soc: float = 50.0
    charge_max: float = 5000.0
    discharge_max: float = 5000.0
    capacity_wh: float = 10_000.0
    solar: float = 0.0
    house: float = 0.0
    battery: float = 0.0
    method: int = 0
    # The battery power switch, bits 8-9 of the control word.
    switch: int = 0
    setpoint: int = 0
    method_writes: int = 0
    setpoint_writes: int = 0
    # The meter setpoint, positive for a draw, which the system feed method holds.
    system_setpoint: int = 0
    system_setpoint_writes: int = 0
    connected: bool = True
    reachable: bool = True
    # Polls the battery stays put after each new setpoint.
    setback_polls: int = 0
    setback: int = 0
    # New setpoints sent before the battery reached the previous one.
    interruptions: int = 0
    # Most the battery power can change per poll, if limited.
    ramp_w: float | None = None
    # The export limit, above which the solar is curtailed: infinite for the
    # unlimited feed mode, and None for a frame that does not report one at all.
    export_cap: float | None = None
    # What the export limit took from the solar on the last poll.
    curtailed: float = 0.0
    # The backup reserve set in the EcoFlow app (40536), below which the inverter
    # does not discharge when it runs itself. None for a frame without it.
    app_reserve: float | None = None
    # How fast it charges up to that reserve when the battery is below it.
    app_reserve_charge_w: float = 1500.0

    async def async_write(
        self,
        address: int,
        words: list[int],
        *,
        what: str = "",  # noqa: ARG002 - matches ModbusClient
    ) -> None:
        if not self.reachable:
            raise HomeAssistantError("the inverter is unreachable")
        if address not in (
            device_const.CONTROL_COMMAND_REGISTER,
            SETPOINT_REGISTER,
            SYSTEM_SETPOINT_REGISTER,
        ):
            return  # the heartbeat, which carries nothing this simulation needs
        value = (words[0] << 16) | words[1]
        if address == SYSTEM_SETPOINT_REGISTER:
            self.system_setpoint_writes += 1
            self.system_setpoint = value - (1 << 32) if value >> 31 else value
            return
        if address == device_const.CONTROL_COMMAND_REGISTER:
            self.method_writes += 1
            method = (
                value >> device_const.CONTROL_COMMAND_METHOD_SHIFT
            ) & device_const.CONTROL_COMMAND_METHOD_MASK
            switch = (
                value >> device_const.CONTROL_COMMAND_SWITCH_SHIFT
            ) & device_const.CONTROL_COMMAND_SWITCH_MASK
            self.switch = take_switch(self.method, self.switch, method, switch)
            self.method = method
        elif address == SETPOINT_REGISTER:
            self.setpoint_writes += 1
            self.setpoint = value - (1 << 32) if value >> 31 else value
            self.interruptions += self.setback > 0
            self.setback = self.setback_polls

    def settle(self) -> None:
        """Obey the standing command, or run self-consumption where there is none."""
        commanded = self.method == BATTERY_LIMITS and self.setpoint != 0
        if commanded and self.setback:
            self.setback -= 1
            target = self.battery
        elif commanded:
            target = float(self.setpoint)
        elif self.method == SYSTEM_FEED and self.system_setpoint != 0:
            # The grid pinned at the setpoint: the battery takes whatever balances.
            target = self.solar + self.system_setpoint - self.house
        else:
            target = self.solar - self.house
            if self.app_reserve is not None and round(self.soc) < self.app_reserve:
                # Below the app's reserve it charges up to it, from the grid if need be.
                target = max(target, self.app_reserve_charge_w)
            elif self.app_reserve is not None and round(self.soc) <= self.app_reserve:
                # At the app's reserve its own self-consumption stops discharging.
                target = max(target, 0.0)
        # The switch is a hard limit on top of whatever else runs the battery.
        if self.switch & device_models.BatterySwitch.NO_CHARGE:
            target = min(target, 0.0)
        if self.switch & device_models.BatterySwitch.NO_DISCHARGE:
            target = max(target, 0.0)
        if self.export_cap is not None:
            # With the solar curtailed to nothing, a discharge still exports only
            # what the export limit lets out.
            target = max(target, -(self.house + self.export_cap))
        if self.ramp_w is not None:
            step = max(-self.ramp_w, min(self.ramp_w, target - self.battery))
            target = self.battery + step
        ceiling = self.charge_max if self.soc < 100.0 else 0.0
        floor = -self.discharge_max if self.soc > 0.0 else 0.0
        self.battery = max(floor, min(ceiling, target))
        moved = self.battery * POLL_S / 36.0 / self.capacity_wh
        self.soc = max(0.0, min(100.0, self.soc + moved))
        export = self.solar - self.house - self.battery
        self.curtailed = (
            max(0.0, export - self.export_cap) if self.export_cap is not None else 0.0
        )

    def frame(self) -> dict[str, float | device_models.GridFeedMode]:
        solar = self.solar - self.curtailed
        frame: dict[str, float | device_models.GridFeedMode] = {
            "solar_power": solar,
            "house_power": self.house,
            "battery_power": self.battery,
            "grid_power": self.house - solar + self.battery,
            # Whole percent, as the inverter reports it.
            "battery_soc": float(round(self.soc)),
        }
        if self.app_reserve is not None:
            frame["min_soc_limit"] = self.app_reserve
        if self.export_cap is not None and math.isinf(self.export_cap):
            frame["grid_feed_mode"] = device_models.GridFeedMode.UNLIMITED
        elif self.export_cap is not None:
            frame["grid_feed_mode"] = device_models.GridFeedMode.LIMITED
            frame[device_const.FEED_IN_POWER_MAX_KEY] = self.export_cap
        return frame


@dataclass
class FakeHeartbeat:
    """The heartbeat, beating on the simulated clock instead of a background task.

    It keeps the inverter following commands as the real one does: a recent beat is
    reused, and an older one is written again before a command, which fails while
    the inverter cannot be reached.
    """

    inverter: FakeInverter
    clock: Callable[[], datetime]
    supported: bool | None = True
    last_success: datetime | None = None
    beating: bool = True

    @property
    def in_control(self) -> bool:
        return self._age() <= device_const.HEARTBEAT_WINDOW_S

    def start(self) -> None:
        self.beating = True

    async def async_stop(self) -> None:
        self.beating = False

    def note_reconnect(self) -> None:
        """Nothing to probe again: the fake inverter always takes the heartbeat."""

    async def async_ensure_fresh(self) -> bool:
        if self._age() <= device_const.HEARTBEAT_REUSE_S:
            return True
        try:
            await self.inverter.async_write(
                device_const.HEARTBEAT_REGISTER,
                [device_const.HEARTBEAT_VALUE],
                what="heartbeat",
            )
        except HomeAssistantError:
            return False
        self.last_success = self.clock()
        return True

    def beat(self) -> None:
        """Write a beat, as the background task does between polls."""
        if self.beating and self.inverter.reachable:
            self.last_success = self.clock()

    def _age(self) -> float:
        if self.last_success is None:
            return float("inf")
        return (self.clock() - self.last_success).total_seconds()


@dataclass
class Run:
    """What the house did over one stretch of weather, one entry per poll."""

    battery: list[float] = field(default_factory=list)
    grid: list[float] = field(default_factory=list)
    soc: list[float] = field(default_factory=list)
    status: list[device_models.ControlStatus] = field(default_factory=list)
    curtailed: list[float] = field(default_factory=list)
    # The method word the inverter was told after each poll.
    method: list[int] = field(default_factory=list)


class Simulation:
    """A control manager wired to the fake inverter and stepped one poll at a time."""

    # How the manager holds the battery: the setpoint, or the battery power switch.
    battery_hold: ClassVar[device_models.HoldSupport] = (
        device_models.HoldSupport.EMULATED
    )

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        soc: float = 50.0,
        charge_limit: float = 100.0,
        reserve: float = 0.0,
        export_cap: float | None = None,
        app_reserve: float | None = None,
        model: device_models.InverterModel = const.DEFAULT_INVERTER_MODEL,
    ) -> None:
        self.inverter = FakeInverter(
            soc=soc, export_cap=export_cap, app_reserve=app_reserve
        )
        self.now = START
        monkeypatch.setattr(dt_util, "now", lambda *_args, **_kwargs: self.now)
        self.heartbeat = FakeHeartbeat(self.inverter, clock=lambda: self.now)
        self.heartbeat.beat()
        # Called when a command with an expiry runs out, as the integration's logbook.
        self.command_expired = Mock()

        blocks = register_map.register_blocks_for(model)
        self.checks = ReadingChecks()
        self.control = ControlManager(
            cast(ModbusClient, self.inverter),
            registers_by_key={
                register.key: register
                for block in blocks
                for register in block.registers
            },
            limits={
                device_const.CONF_MAX_BATTERY_CHARGED_POWER: self.inverter.charge_max,
                device_const.CONF_MAX_BATTERY_DISCHARGED_POWER: (
                    self.inverter.discharge_max
                ),
            },
            inverter_model=model,
            reading_checks=self.checks,
            enabled=True,
            scan_interval_s=POLL_S,
            on_update=Mock(),
            on_refresh=AsyncMock(),
            write_setting=AsyncMock(),
            on_command_expired=self.command_expired,
            heartbeat=cast(Heartbeat, self.heartbeat),
            traits=emulated_traits(model, battery_hold=self.battery_hold.value),
        )
        asyncio.run(self._async_start(charge_limit, reserve))

    async def _async_start(self, charge_limit: float, reserve: float) -> None:
        """Start as the integration does: a first poll, then the limits restored as
        after a restart, so the first decision under them is the next poll's.

        Writes are counted from here, as for a run that is already underway.
        """
        await self._async_poll(self.inverter.frame())
        self.checks.load_state({}, saved_at=None, now=self.now)
        self.control.load_state(
            {"charge_limit_soc": charge_limit, "battery_reserve_soc": reserve}
        )
        self.inverter.method_writes = self.inverter.setpoint_writes = 0
        self.inverter.system_setpoint_writes = self.inverter.interruptions = 0

    async def _async_poll(self, frame: dict[str, Any]) -> None:
        """Hand a frame over as the coordinator does, the checks first."""
        self.checks.run(frame, self.now)
        await self.control.async_poll(frame)

    def run(
        self,
        *,
        polls: int,
        solar: float | Sequence[float],
        house: float | Sequence[float],
        reachable: bool = True,
    ) -> Run:
        return asyncio.run(self._async_run(polls, solar, house, reachable))

    def advance(self, solar: float, house: float) -> None:
        """Let the inverter follow its command until the next poll is due."""
        self.inverter.solar, self.inverter.house = solar, house
        if not self.heartbeat.in_control:
            # Past its deadline the inverter drops the command and runs itself.
            self.inverter.method, self.inverter.setpoint = 0, 0
            self.inverter.switch = 0
        self.inverter.settle()

        self.now += timedelta(seconds=POLL_S)
        self.heartbeat.beat()

    async def _async_run(
        self,
        polls: int,
        solar: float | Sequence[float],
        house: float | Sequence[float],
        reachable: bool,
    ) -> Run:
        self.inverter.reachable = reachable
        self.inverter.solar, self.inverter.house = at(solar, 0), at(house, 0)
        # One command before recording, so the run starts as any other poll would.
        await self._async_poll(self.inverter.frame())

        run = Run()
        for step in range(polls):
            self.advance(at(solar, step), at(house, step))
            frame = self.inverter.frame()
            await self._async_poll(frame)

            run.battery.append(float(frame["battery_power"]))
            run.grid.append(float(frame["grid_power"]))
            run.soc.append(float(frame["battery_soc"]))
            run.status.append(self.control.status)
            run.curtailed.append(self.inverter.curtailed)
            run.method.append(self.inverter.method)
        return run


class SwitchSimulation(Simulation):
    """A simulation of a model with the battery power switch."""

    battery_hold = device_models.HoldSupport.NATIVE


def select(sim: Simulation, feature: device_models.ControlFeature) -> None:
    """Choose a mode by hand between polls, as from the Battery Mode select."""
    asyncio.run(sim.control.async_select_feature(feature))


def sunny_day(polls: int, peak: float) -> list[float]:
    """Return a clear day's solar, rising from nothing to the peak and back."""
    return [peak * math.sin(math.pi * step / polls) for step in range(polls)]
