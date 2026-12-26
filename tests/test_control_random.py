"""Random days against the control manager, checked against rules that always hold.

Each day is a run of polls with changing solar, house, modes, limits and expiries,
lost connections, power cuts, missing readings and Modbus Control switched off and on.
No expected outcome is written down for any of it: RULES says what must be true after
every poll, whatever happened before it.

A day depends only on its number, so a failure repeats. It prints the last events of
the day. To search further than the test suite does, raise DAYS for a while. A case
found that way is best kept as a test of its own, with a fix.
"""

from __future__ import annotations

import asyncio
import copy
import random
from collections import Counter, deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.ef_powerocean_tcpmodbus.powerocean import const as device_const
from custom_components.ef_powerocean_tcpmodbus.powerocean import models as device_models
from tests.simulation import (
    AUTOMATIC,
    BATTERY_LIMITS,
    POLL_S,
    START,
    Simulation,
    SwitchSimulation,
)

Feature = device_models.ControlFeature
Status = device_models.ControlStatus

DAYS: Final = 50
POLLS: Final = 300
# A small battery, so that a day passes its limits many times.
CAPACITY_WH: Final = 1000.0
# What a hold may move the battery by.
HOLD_W: Final = device_const.HOLD_SETPOINT_W


def polls_in(seconds: float) -> int:
    return int(seconds / POLL_S) + 1


# A mode's own command may wait this long after the last one, and an inverter that no
# longer hears from us drops the command after the other.
DWELL: Final = polls_in(device_const.MIN_CONTROL_DWELL_S)
LAPSE: Final = polls_in(device_const.HEARTBEAT_WINDOW_S)


@dataclass
class Day:
    """A simulated day, and what the rules need to know about how it went."""

    sim: Simulation
    rng: random.Random
    expires_at: datetime | None = None
    # The last poll reached the inverter and had every reading, or lacked only a state
    # of charge that had not changed.
    good_poll: bool = True
    grid_down: bool = False
    # What a command follows from, at the last poll. When that changes, the command
    # that stood is outdated until another one goes out, or until one had time to.
    situation: tuple[object, ...] = ()
    outdated: tuple[int, int, int] | None = None
    outdated_until: datetime = START
    # Setpoints written by the time Modbus Control was switched off.
    writes_when_off: int | None = None
    events: deque[str] = field(default_factory=lambda: deque(maxlen=25))

    @property
    def in_charge(self) -> bool:
        """Whether control has what it needs to decide, and its commands count."""
        control = self.sim.control
        return (
            self.good_poll
            and control.enabled
            and control.in_control
            and not self.grid_down
        )

    @property
    def command(self) -> tuple[int, int, int]:
        inverter = self.sim.inverter
        return inverter.method, inverter.setpoint, inverter.switch

    def note_change(self, command_before: tuple[int, int, int]) -> None:
        """Notice a change that can leave the last command outdated."""
        control, now = self.sim.control, self.sim.now
        situation = (
            control.selected_feature,
            control.charge_limit_soc,
            control.battery_reserve_soc,
            control.reserve_charge,
            self.sim.inverter.app_reserve,
            self.grid_down,
        )
        if situation != self.situation:
            self.situation, self.outdated = situation, command_before
            self.outdated_until = now + timedelta(seconds=POLL_S * DWELL)
        if self.command != self.outdated or now > self.outdated_until:
            self.outdated = None

    @property
    def runs_an_outdated_command(self) -> bool:
        """Whether the inverter still follows what is no longer asked for."""
        control = self.sim.control
        limit = control.charge_limit_soc - device_const.GUARD_SOC_HYSTERESIS
        released = control.status is Status.CHARGE_LIMIT_REACHED and self.soc <= limit
        return self.outdated is not None or released

    @property
    def soc(self) -> int:
        """The state of charge as the inverter reports it."""
        return round(self.sim.inverter.soc)

    @property
    def clear_of_limits(self) -> bool:
        """Whether neither guard can be on."""
        control, margin = self.sim.control, device_const.GUARD_SOC_HYSTERESIS
        above_reserve = (
            control.battery_reserve_soc <= 0
            or self.soc >= control.battery_reserve_soc + margin
        )
        below_limit = (
            control.charge_limit_soc >= 100
            or self.soc <= control.charge_limit_soc - margin
        )
        return above_reserve and below_limit

    def battery_next(self) -> float:
        """Return where the command now in force takes the battery.

        In the weather the poll showed, so without the solar an export limit hid.
        """
        ahead = copy.copy(self.sim.inverter)
        ahead.solar -= ahead.curtailed
        ahead.settle()
        return ahead.battery


# ── The rules ─────────────────────────────────────────────────────────────────
#
# An exception that is a gap in control rather than its intent starts with "Gap:".
# Close it there and the exception can go.


def discharges_below_the_reserve(day: Day) -> bool:
    reserve = day.sim.control.battery_reserve_soc
    # Gap: an outdated command can run on for up to a minute, reserve or not.
    if not day.in_charge or day.runs_an_outdated_command:
        return False
    return 0 < day.soc <= reserve and day.battery_next() < -HOLD_W


def charges_above_the_charge_limit(day: Day) -> bool:
    limit = day.sim.control.charge_limit_soc
    # Gap: as for the reserve.
    if not day.in_charge or day.runs_an_outdated_command:
        return False
    # Gap: left to itself, the inverter charges to a higher reserve set in the app.
    if (day.sim.inverter.app_reserve or 0) > limit:
        return False
    # A battery reported full takes no more, so there is nothing to stop.
    above = limit <= day.soc < device_models.BATTERY_FULL_SOC
    return above and day.battery_next() > HOLD_W


def keeps_a_mode_past_its_expiry(day: Day) -> bool:
    expired = day.expires_at is not None and day.sim.now >= day.expires_at
    still_selected = day.sim.control.selected_feature is not Feature.AUTOMATIC
    return expired and day.good_poll and still_selected


def keeps_commanding_in_automatic(day: Day) -> bool:
    """Automatic, also after an expiry, is the inverter running itself."""
    return (
        day.in_charge
        and day.sim.control.selected_feature is Feature.AUTOMATIC
        and day.clear_of_limits
        and not _left_to_itself(day)
    )


def keeps_commanding_without_modbus_control(day: Day) -> bool:
    return not day.sim.control.enabled and not _left_to_itself(day)


def writes_without_modbus_control(day: Day) -> bool:
    return (
        day.writes_when_off is not None
        and _setpoint_writes(day.sim) != day.writes_when_off
    )


def commands_during_a_power_cut(day: Day) -> bool:
    cut = day.grid_down and day.good_poll and day.sim.control.enabled
    return cut and not _left_to_itself(day)


def sends_a_battery_setpoint_of_zero(day: Day) -> bool:
    """The inverter reads 0 W as no limit at all, not as a hold."""
    inverter = day.sim.inverter
    return (
        day.in_charge and inverter.method == BATTERY_LIMITS and inverter.setpoint == 0
    )


def exceeds_the_battery_maximum(day: Day) -> bool:
    inverter = day.sim.inverter
    return not -inverter.discharge_max <= inverter.setpoint <= inverter.charge_max


def ignores_a_battery_command(day: Day) -> bool:
    """Without this, doing nothing at all would satisfy the other rules."""
    control = day.sim.control
    feature = control.selected_feature
    if not (day.in_charge and day.clear_of_limits and 0 < day.soc < 100):
        return False
    if feature not in (Feature.CHARGE_BATTERY, Feature.DISCHARGE_BATTERY):
        return False
    power = round(control.feature_power(feature))
    if power == 0:
        return False
    sign = 1 if feature is Feature.CHARGE_BATTERY else -1
    return day.sim.inverter.setpoint != sign * power


# How many polls in a row each may be broken, for a reason given above.
RULES: Final[dict[Callable[[Day], bool], int]] = {
    discharges_below_the_reserve: 0,
    charges_above_the_charge_limit: 0,
    keeps_a_mode_past_its_expiry: 0,
    keeps_commanding_in_automatic: DWELL,
    keeps_commanding_without_modbus_control: LAPSE,
    writes_without_modbus_control: 0,
    # A check is believed after a few polls.
    commands_during_a_power_cut: device_const.CONTROL_STATUS_DAMPING_POLLS,
    sends_a_battery_setpoint_of_zero: 0,
    exceeds_the_battery_maximum: 0,
    ignores_a_battery_command: DWELL,
}
# Until the battery power switch is out, the battery is the inverter's. That takes
# SWITCH_AFTER_METHOD_S. Gap: if the mode wants another command by then, the switch
# is left out until that command may go.
SWITCH_RULES: Final = RULES | {
    discharges_below_the_reserve: DWELL,
    charges_above_the_charge_limit: DWELL,
}


def _left_to_itself(day: Day) -> bool:
    inverter = day.sim.inverter
    return inverter.method == AUTOMATIC and inverter.switch == 0


def _setpoint_writes(sim: Simulation) -> int:
    return sim.inverter.setpoint_writes + sim.inverter.system_setpoint_writes


# ── What happens during a day ─────────────────────────────────────────────────


async def set_a_command(day: Day) -> str:
    feature = day.rng.choice(list(device_const.CONTROL_FEATURES))
    has_power = device_const.CONTROL_FEATURES[feature].has_power
    power = day.rng.choice((0, 50, 800, 3000, 9000)) if has_power else None
    if feature in (Feature.EXPORT_TO_GRID, Feature.IMPORT_FROM_GRID):
        # The fake inverter takes a grid setpoint of zero for none.
        power = max(power or 0, 50)
    expire_in = day.rng.choice((None, 20, 100, 300))
    control = day.sim.control
    if control.enabled:
        # Chosen even if sending it fails, and an expiry leads to Automatic, which
        # does not expire itself.
        day.expires_at = (
            day.sim.now + timedelta(seconds=expire_in)
            if expire_in is not None and feature is not Feature.AUTOMATIC
            else None
        )
    await control.async_set_command(feature, power=power, expire_in_s=expire_in)
    return f"{feature} at {power} W for {expire_in} s"


async def set_the_charge_limit(day: Day) -> str:
    limit = day.rng.choice((100, 95, 80, 50, day.soc, max(day.soc - 3, 0)))
    await day.sim.control.async_set_charge_limit_soc(limit)
    return f"charge limit {limit} %"


async def set_the_reserve(day: Day) -> str:
    # Gap: never close to 100 %. A hold let go at a full battery can take a minute to
    # return.
    reserve = day.rng.choice((0, 5, 20, 50, min(day.soc, 90), min(day.soc + 3, 90)))
    await day.sim.control.async_set_battery_reserve_soc(reserve)
    return f"reserve {reserve} %"


async def set_reserve_charging(day: Day) -> str:
    charge = day.rng.random() < 0.5
    await day.sim.control.async_set_reserve_charge(charge)
    return f"charge to the reserve: {charge}"


async def set_the_app_reserve(day: Day) -> str:
    reserve = day.rng.choice((None, 0, 10, 30))
    day.sim.inverter.app_reserve = reserve
    return f"app reserve {reserve} %"


async def toggle_modbus_control(day: Day) -> str:
    control = day.sim.control
    enabled = not control.enabled
    await control.async_set_enabled(enabled)
    day.expires_at = None
    day.writes_when_off = None if enabled else _setpoint_writes(day.sim)
    return f"Modbus Control {enabled}"


EVENTS: Final = (
    *(set_a_command,) * 4,
    set_the_charge_limit,
    set_the_reserve,
    set_reserve_charging,
    set_the_app_reserve,
    toggle_modbus_control,
)


async def live_through(day: Day) -> None:
    sim, rng = day.sim, day.rng
    broken: Counter[str] = Counter()
    solar, house = 0.0, 500.0
    rules = SWITCH_RULES if isinstance(sim, SwitchSimulation) else RULES
    away = spoiled = grid_down = 0
    last_soc = -1
    spoil = ""

    for poll in range(POLLS):
        if rng.random() < 0.1:
            solar = rng.choice((0.0, rng.uniform(0, 1000), rng.uniform(0, 10_000)))
        if rng.random() < 0.15:
            house = rng.choice((rng.uniform(100, 800), rng.uniform(100, 9000)))
        if not away and rng.random() < 0.01:
            away = rng.choice((1, 5, 20))
        if not spoiled and rng.random() < 0.02:
            spoiled = rng.randint(1, 4)
            spoil = rng.choice(("battery_soc", "battery_power", "grid_power", "all"))
        if not grid_down and rng.random() < 0.005:
            grid_down = rng.choice((1, 5, 20))

        sim.inverter.reachable = not away
        # A little noise, as readings that stand still are a fault of their own.
        sim.advance(solar + rng.uniform(0, 20), house + rng.uniform(0, 20))
        only_soc_missing = spoiled > 0 and spoil == "battery_soc"
        known = not spoiled or (only_soc_missing and day.soc == last_soc)
        day.good_poll = not away and known
        day.grid_down = grid_down > 0
        command_before = day.command
        if away:
            away -= 1
            if not away:
                sim.control.mark_stale()
        else:
            voltage = 0.0 if grid_down else rng.uniform(225, 240)
            frame = sim.inverter.frame() | {"grid_voltage_l1": voltage}
            if spoiled:
                spoiled -= 1
                frame = {k: v for k, v in frame.items() if spoil not in (k, "all")}
            await sim._async_poll(frame)

        grid_down = max(grid_down - 1, 0)
        if day.good_poll:
            last_soc = day.soc
        day.note_change(command_before)

        inverter = sim.inverter
        day.events.append(
            f"poll {poll}: soc {day.soc} solar {solar:.0f} house {house:.0f} battery "
            f"{inverter.battery:.0f}, sent method {inverter.method} setpoint "
            f"{inverter.setpoint} switch {inverter.switch}, {sim.control.status}"
            f"{'' if day.good_poll else ' (no or bad readings)'}"
        )
        for rule, allowed in rules.items():
            name = rule.__name__
            broken[name] = broken[name] + 1 if rule(day) else 0
            assert broken[name] <= allowed, "\n".join([f"Control {name}", *day.events])

        if rng.random() < 0.08:
            event = rng.choice(EVENTS)
            # Refused while Modbus Control is off or the inverter is away.
            with suppress(HomeAssistantError):
                day.events.append(await event(day))


@pytest.mark.parametrize("number", range(DAYS))
@pytest.mark.parametrize("simulation", (Simulation, SwitchSimulation))
def test_no_random_day_breaks_a_rule(
    monkeypatch: pytest.MonkeyPatch, simulation: type[Simulation], number: int
) -> None:
    rng = random.Random(number)
    sim = simulation(
        monkeypatch,
        soc=rng.uniform(5, 95),
        export_cap=rng.choice((None, 0.0, 3000.0, float("inf"))),
    )
    sim.inverter.capacity_wh = CAPACITY_WH

    asyncio.run(live_through(Day(sim, rng)))
