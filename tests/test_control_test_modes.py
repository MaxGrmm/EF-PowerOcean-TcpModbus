"""The control test's other modes, against a fake inverter that has a switch,
a reserve and an import cap."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt

from custom_components.ef_powerocean_tcpmodbus import const
from custom_components.ef_powerocean_tcpmodbus.coordinator import EcoflowCoordinator
from custom_components.ef_powerocean_tcpmodbus.heartbeat import Heartbeat
from custom_components.ef_powerocean_tcpmodbus.modbus import (
    ModbusError,
    ModbusReadRejected,
    ModbusRejected,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean import const as device_const
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    control_test_checks as checks,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.control_test_checks import (
    CheckResult,
    CheckVerdict,
    ControlTestMode,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import (
    BatterySwitch,
    ControlMode,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.registers import (
    NEW_CONTROL_REGISTERS,
)
from custom_components.ef_powerocean_tcpmodbus.tools.control_test import (
    RESERVE_ADDRESS,
    ControlTest,
    Timing,
    run_power,
)
from tests.test_control_test import (
    SETPOINTS,
    FakeCoordinator,
    FakeHeartbeat,
    FakeInverter,
    int32,
)

HOUSE_W = 800.0
FAST = Timing(
    settle_s=0.2,
    return_s=0.02,
    status_bit_s=0.2,
    handback_s=0.3,
    frame_timeout_s=1,
    phase_s=0.08,
    phase_settle_s=0.03,
    import_s=0.1,
    import_ramp_s=0.03,
    reserve_s=0.1,
    release_s=0.16,
    switch_after_method_s=0.03,
    target_s=0.08,
    target_ramp_s=0.03,
)
NEW_CONTROL_ADDRESSES = {r.address for r in NEW_CONTROL_REGISTERS.values()}
LET_THROUGH = {"switch_1_automatic", "switch_2_charge", "switch_1_discharge"}


@dataclass
class SwitchInverter(FakeInverter):
    """Covers the house unless a command, a switch or the reserve says not."""

    honours: set[BatterySwitch] = field(default_factory=lambda: set(BatterySwitch))
    switch: BatterySwitch = BatterySwitch.ALLOW
    keeps_switch: bool = True
    takes_unbeaten_words: bool = True
    reserve: int = 20
    acts_on_reserve: bool = True
    import_cap: float | None = None
    # Ignores a switch in the first poll after a method change, as the PowerOcean
    # Plus seemed to on 3.0.21.24.
    slow_after_method_change: bool = False
    # Lifted without a heartbeat, switch 3 leaves discharging blocked, and only
    # switch 3 lifted again under one clears it, as on the PowerOcean Plus.
    half_lifts_without_heartbeat: bool = False
    stuck: bool = False
    polls_since_method_change: int = 99

    async def async_read(self, address: int, count: int) -> list[int]:
        # Only the newer control registers are read, and this inverter has none.
        raise ModbusReadRejected(f"refused {count} at {address}", exception_code=2)

    async def async_write(self, address: int, words: list[int], *, what: str) -> None:
        if address in NEW_CONTROL_ADDRESSES:
            raise ModbusRejected("refused", exception_code=2)
        if address == RESERVE_ADDRESS:
            self.writes.append((address, list(words)))
            self.reserve = words[0]
            return
        if address == device_const.CONTROL_COMMAND_REGISTER:
            new = BatterySwitch(int32(words) >> 8 & 0b11)
            if not self.in_control:
                if self.half_lifts_without_heartbeat and new is BatterySwitch.ALLOW:
                    self.stuck = self.stuck or self.switch is BatterySwitch.HOLD
                    self.switch = new
                elif self.takes_unbeaten_words:  # As on a PowerOcean Plus.
                    self.switch = new
                return
            if new is BatterySwitch.HOLD:
                self.stuck = False
            word = int32(words)
            if (word >> 4 & 0xF) != self.method.command_value:
                self.polls_since_method_change = 0
            if not self.slow_after_method_change or self.polls_since_method_change:
                self.switch = BatterySwitch(word >> 8 & 0b11)
        await super().async_write(address, words, what=what)

    def frame(self) -> dict[str, Any]:
        self.polls_since_method_change += 1
        if not self.beating and self.handback_polls:
            self.handback_polls -= 1
        if not self.in_control and not self.keeps_switch:
            self.switch = BatterySwitch.ALLOW
        battery = -HOUSE_W
        if self.in_control and self.method is ControlMode.BATTERY_LIMITS:
            battery = float(self.setpoints["battery_power_setpoint"])
        elif self.in_control and self.method is ControlMode.SYSTEM_FEED:
            battery = float(self.setpoints["system_power_setpoint"]) - HOUSE_W
        if self.acts_on_reserve and self.reserve > self.soc:
            battery = 2000.0
        elif self.acts_on_reserve and self.reserve >= self.soc:
            battery = max(battery, 0.0)
        switch = self.switch if self.switch in self.honours else BatterySwitch.ALLOW
        if self.stuck and switch is BatterySwitch.ALLOW:
            switch = BatterySwitch.NO_DISCHARGE
        if switch in (BatterySwitch.HOLD, BatterySwitch.NO_CHARGE):
            battery = min(battery, 0.0)
        if switch in (BatterySwitch.HOLD, BatterySwitch.NO_DISCHARGE):
            battery = max(battery, 0.0)
        grid = HOUSE_W + battery
        if self.import_cap is not None and grid > self.import_cap:
            battery, grid = battery - (grid - self.import_cap), self.import_cap
        return {
            "battery_power": battery,
            "grid_power": grid,
            "solar_power": 0.0,
            "house_power": HOUSE_W,
            "battery_soc": self.soc,
            "min_soc_limit": self.reserve,
            "battery_saver_mode_ena": False,
            "active_control_mode": str(
                self.method if self.in_control else ControlMode.DEFAULT
            ),
            "device_modbus_control": self.in_control,
            "system_modes_hex": "0x0000501C",
            **self.setpoints,
        }


@pytest.fixture
def inverter() -> SwitchInverter:
    return SwitchInverter(soc=50.0)


@pytest.fixture
async def coordinator(
    hass: HomeAssistant,
    inverter: SwitchInverter,
    tmp_path: Path,
    skip_waiting: None,  # noqa: ARG001 - the runs only wait for polls
):
    hass.config.config_dir = str(tmp_path)
    fake = FakeCoordinator(hass, inverter)
    fake.registers_by_key = dict(SETPOINTS)
    fake.limits = {
        device_const.CONF_MAX_GRID_POWER: 15000,
        device_const.CONF_MAX_BATTERY_CHARGED_POWER: 5228,
    }
    fake.start_polling()
    yield fake
    await fake.stop_polling()


async def until(
    coordinator: FakeCoordinator, condition: Callable[[], bool], seconds: float = 20
) -> None:
    """Wait for a poll that finds *condition* true."""
    reached = asyncio.Event()

    def check() -> None:
        if condition():
            reached.set()

    remove = coordinator.async_add_listener(check)
    try:
        await asyncio.wait_for(reached.wait(), seconds)
    finally:
        remove()


async def run(coordinator: FakeCoordinator, mode: ControlTestMode, power=None):
    test = ControlTest(
        cast(EcoflowCoordinator, coordinator),
        timing=FAST,
        heartbeat_factory=lambda: cast(Heartbeat, FakeHeartbeat(coordinator.inverter)),
    )
    report = await test.async_run(power, [mode])
    return report, {c["key"]: c["verdict"] for c in report["checks"]}, test


@pytest.mark.usefixtures("hass")
async def test_a_switch_that_works_as_described_passes(
    coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    report, verdicts, test = await run(coordinator, ControlTestMode.BATTERY_SWITCH)

    assert report["outcome"] == "done"
    assert {verdicts.pop(key) for key in LET_THROUGH} == {"inconclusive"}
    assert set(verdicts.values()) == {"passed"}, report["checks"]
    assert len(verdicts) == 9
    assert report["handback_s"] is not None
    assert all(item["result"] for item in test.attributes["checklist"])
    assert inverter.switch is BatterySwitch.ALLOW
    assert not inverter.beating


@pytest.mark.usefixtures("hass")
async def test_switches_1_and_2_doing_nothing_fail_only_where_they_should_stop(
    coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    """The PowerOcean Plus on 3.0.21.24."""
    inverter.honours = {BatterySwitch.HOLD}

    _, verdicts, _ = await run(coordinator, ControlTestMode.BATTERY_SWITCH)

    assert verdicts["switch_1_charge"] == "failed"
    assert verdicts["switch_2_discharge"] == "failed"
    assert verdicts["switch_2_automatic"] == "failed"
    assert verdicts["switch_1_discharge"] == "inconclusive"
    assert verdicts["switch_3_charge"] == "passed"


@pytest.mark.usefixtures("hass")
async def test_a_switch_waits_for_the_method_as_the_integration_does(
    coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    inverter.slow_after_method_change = True

    _, verdicts, _ = await run(coordinator, ControlTestMode.BATTERY_SWITCH)

    # Each switch waits for its method to settle, as the integration's does.
    assert verdicts["switch_3_charge"] == "passed"
    assert verdicts["switch_3_discharge"] == "passed"
    assert verdicts[checks.METHOD_CHANGE_KEY] == "passed"


@pytest.mark.usefixtures("hass")
async def test_a_switch_dropped_with_the_heartbeat_fails_the_failsafe(
    coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    inverter.keeps_switch = False

    report, verdicts, _ = await run(coordinator, ControlTestMode.BATTERY_SWITCH)

    assert verdicts[checks.FAILSAFE_KEY] == "failed"
    assert report["outcome"] == "done"
    assert inverter.switch is BatterySwitch.ALLOW


@pytest.mark.usefixtures("hass")
async def test_a_switch_kept_under_the_app_is_lifted_under_a_heartbeat(
    coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    inverter.takes_unbeaten_words = False

    _, verdicts, _ = await run(coordinator, ControlTestMode.BATTERY_SWITCH)

    assert verdicts[checks.FAILSAFE_KEY] == "failed"
    assert inverter.switch is BatterySwitch.ALLOW
    assert not inverter.beating


@pytest.mark.usefixtures("hass")
async def test_a_lift_that_leaves_discharging_blocked_fails_and_is_cleared(
    coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    inverter.half_lifts_without_heartbeat = True

    _, verdicts, _ = await run(coordinator, ControlTestMode.BATTERY_SWITCH)

    assert verdicts[checks.FAILSAFE_KEY] == "failed"
    assert verdicts[checks.RELEASED_KEY] == "passed"
    assert not inverter.stuck
    assert inverter.switch is BatterySwitch.ALLOW
    assert not inverter.beating


@pytest.mark.usefixtures("hass")
async def test_cancelling_after_a_half_lift_still_clears_it(
    coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    inverter.half_lifts_without_heartbeat = True
    test = ControlTest(
        cast(EcoflowCoordinator, coordinator),
        timing=FAST,
        heartbeat_factory=lambda: cast(Heartbeat, FakeHeartbeat(coordinator.inverter)),
    )
    needed_when_noted: list[bool] = []
    coordinator.control.note_test_repair = lambda needed: needed_when_noted.append(
        needed and not inverter.stuck
    )
    test.async_start(None, [ControlTestMode.BATTERY_SWITCH])
    await until(coordinator, lambda: inverter.stuck, seconds=30)

    # Before the lift, so a crash at any moment after it is known to the next start.
    assert needed_when_noted == [True]

    await test.async_cancel()

    assert not inverter.stuck
    assert inverter.switch is BatterySwitch.ALLOW
    assert not inverter.beating


@pytest.mark.usefixtures("hass")
async def test_switch_bits_that_do_nothing_leave_the_failsafe_open(
    coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    inverter.honours = set()

    _, verdicts, _ = await run(coordinator, ControlTestMode.BATTERY_SWITCH)

    assert verdicts["switch_3_automatic"] == "failed"
    assert verdicts[checks.FAILSAFE_KEY] == "inconclusive"


@pytest.mark.usefixtures("hass")
async def test_a_full_battery_skips_the_charge_context(
    coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    inverter.soc = 95

    _, verdicts, _ = await run(coordinator, ControlTestMode.BATTERY_SWITCH)

    assert verdicts["switch_3_charge"] == "skipped"
    assert verdicts["switch_3_automatic"] == "passed"


@pytest.mark.usefixtures("hass")
async def test_a_grid_cap_shows_as_the_ceiling(
    coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    inverter.import_cap = 3300

    report, verdicts, _ = await run(coordinator, ControlTestMode.IMPORT_LIMIT, 5000)

    assert verdicts["grid_draw_3000"] == "passed"
    assert verdicts["grid_draw_4500"] == "failed"
    ceiling = report["checks"][-1]
    assert ceiling["values"]["grid_w"] == pytest.approx(3300)
    assert "stopped at about 3300 W" in ceiling["detail"]
    assert inverter.method is ControlMode.DEFAULT
    assert set(inverter.setpoints.values()) == {0}


@pytest.mark.usefixtures("hass")
async def test_the_import_limit_stays_under_the_grid_power_max_option(
    coordinator: FakeCoordinator,
) -> None:
    coordinator.limits[device_const.CONF_MAX_GRID_POWER] = 3000

    report, verdicts, _ = await run(coordinator, ControlTestMode.IMPORT_LIMIT, 6000)

    assert report["parameters"]["limit_w"] == 3000
    assert "grid_draw_4500" not in verdicts


@pytest.mark.usefixtures("hass")
async def test_the_import_steps_stop_at_the_battery_charge_limit(
    coordinator: FakeCoordinator,
) -> None:
    _, verdicts, _ = await run(coordinator, ControlTestMode.IMPORT_LIMIT, 10000)

    assert verdicts["grid_draw_4500"] == "passed"
    assert verdicts["grid_draw_6000"] == "skipped"
    assert "grid_draw_7500" not in verdicts


@pytest.mark.usefixtures("hass")
async def test_a_full_battery_skips_the_reserve_above_it(
    coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    inverter.soc = 92

    _, verdicts, _ = await run(coordinator, ControlTestMode.BATTERY_RESERVE)

    assert verdicts["reserve_charge"] == "skipped"


@pytest.mark.usefixtures("hass")
@pytest.mark.parametrize(("acts", "verdict"), ((True, "passed"), (False, "failed")))
async def test_the_reserve_checks_and_the_reserve_is_put_back(
    coordinator: FakeCoordinator, inverter: SwitchInverter, acts: bool, verdict: str
) -> None:
    inverter.acts_on_reserve = acts

    _, verdicts, _ = await run(coordinator, ControlTestMode.BATTERY_RESERVE)

    assert verdicts == {"reserve_charge": verdict, "reserve_floor": verdict}
    assert inverter.reserve == 20
    # Noted before each write for after a crash, and cleared at the end.
    noted = [call.args[0] for call in coordinator.control.note_test_reserve.mock_calls]
    assert [note and note[1] for note in noted] == [20, 20, None]


@pytest.mark.parametrize(
    ("reference", "switch", "want"),
    (
        ("charged", BatterySwitch.NO_CHARGE, "blocked"),
        ("discharged", BatterySwitch.NO_CHARGE, "discharged"),
        ("discharged", BatterySwitch.NO_DISCHARGE, "blocked"),
        ("charged", BatterySwitch.HOLD, "blocked"),
    ),
)
def test_each_switch_stops_only_its_own_direction(
    reference: str, switch: BatterySwitch, want: str
) -> None:
    assert checks.expected(reference, switch) == want


def test_a_reference_that_did_not_move_is_inconclusive() -> None:
    result = checks.judge_switch("k", "n", "blocked", BatterySwitch.HOLD, [0.0])

    assert result.verdict is CheckVerdict.INCONCLUSIVE


def test_one_short_step_is_no_cap() -> None:
    steps = [
        CheckResult("a", "a", CheckVerdict.PASSED, values={"grid_w": 1500}),
        CheckResult("b", "b", CheckVerdict.FAILED, values={"grid_w": 2900}),
    ]

    assert checks.import_ceiling(steps).detail == "2900 W"


@pytest.mark.parametrize(
    ("mode", "power", "expected"),
    (
        (ControlTestMode.METHODS, None, 1500),
        (ControlTestMode.IMPORT_LIMIT, None, 5000),
        (ControlTestMode.IMPORT_LIMIT, 10000, 10000),
    ),
)
def test_each_mode_has_its_own_power(
    mode: ControlTestMode, power: float | None, expected: float
) -> None:
    assert run_power(mode, power) == expected


def test_a_power_for_the_import_limit_does_not_bother_the_reserve() -> None:
    assert run_power(ControlTestMode.BATTERY_RESERVE, 8000) == 1500


def test_a_power_above_the_mode_range_is_refused() -> None:
    with pytest.raises(ServiceValidationError):
        run_power(ControlTestMode.BATTERY_SWITCH, 5000)


@pytest.mark.parametrize(
    ("powers", "did"),
    (([], "unread"), ([120.0, -120.0, 90.0], "in between"), ([5.0, -5.0], "blocked")),
)
def test_what_the_battery_did(powers: list[float], did: str) -> None:
    assert checks.battery_did(powers) == did


def test_no_samples_settle_to_nothing() -> None:
    assert checks.settled([], 15) == []


@pytest.mark.parametrize(
    ("frame", "charging", "reason"),
    (
        ({}, True, ""),
        ({"battery_soc": 22, "min_soc_limit": 20}, False, "too close to its reserve"),
        ({"battery_soc": 95}, True, "too full"),
    ),
)
def test_room_for_the_battery(frame: dict, charging: bool, reason: str) -> None:
    assert reason in checks.room_for(frame, charging)
    assert bool(reason) == bool(checks.room_for(frame, charging))


def test_a_grid_draw_beyond_the_charge_limit_has_no_room() -> None:
    frame = {"battery_soc": 50, "house_power": 500}

    assert "above its limit" in checks.import_room(6000, frame, 5228)
    assert "too full" in checks.import_room(1500, {"battery_soc": 95}, 5228)


def test_steps_without_readings_leave_the_ceiling_open() -> None:
    assert checks.judge_import(1500, [{"t": 0}], 0).verdict is (
        CheckVerdict.INCONCLUSIVE
    )
    assert checks.import_ceiling([]).verdict is CheckVerdict.INCONCLUSIVE


@pytest.mark.parametrize(
    ("key", "soc", "target"),
    (
        ("reserve_charge", None, 0),
        ("reserve_charge", 90, 0),
        ("reserve_floor", 10, 0),
        ("reserve_floor", 50.6, 50),
    ),
)
def test_the_reserve_written(key: str, soc: float | None, target: int) -> None:
    assert checks.reserve_target(key, soc)[0] == target


@pytest.mark.parametrize(
    ("key", "before"), (("reserve_charge", "charged"), ("reserve_floor", "blocked"))
)
def test_a_reserve_with_nothing_to_change_is_inconclusive(
    key: str, before: str
) -> None:
    result = checks.judge_reserve(key, "n", before, before)

    assert result.verdict is CheckVerdict.INCONCLUSIVE


def test_the_methods_mode_has_no_checklist() -> None:
    assert checks.checklist(ControlTestMode.METHODS) == []


# ── Several modes in one run ─────────────────────────────────────────────────


def combined(coordinator: FakeCoordinator) -> ControlTest:
    return ControlTest(
        cast(EcoflowCoordinator, coordinator),
        timing=FAST,
        heartbeat_factory=lambda: cast(Heartbeat, FakeHeartbeat(coordinator.inverter)),
    )


async def test_several_modes_run_in_order_and_are_all_kept(
    hass: HomeAssistant, coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    test = combined(coordinator)
    finished: list[str] = []
    hass.bus.async_listen(
        const.EVENT_CONTROL_TEST_FINISHED,
        lambda event: finished.append(event.data["mode"]),
    )

    shown: list[str] = []
    ends = []

    def follow() -> None:
        if test.running and test.state not in shown:
            shown.append(str(test.state))
            ends.append(test.attributes["expected_end"])

    coordinator.async_add_listener(follow)

    await test.async_run(None, list(reversed(checks.RUN_ORDER)))
    await hass.async_block_till_done()

    modes = len(checks.RUN_ORDER)
    assert shown[:modes] == [f"testing_{mode}" for mode in checks.RUN_ORDER]
    # The fake runs take no time, so each mode done brings the end closer.
    assert ends[:modes] == sorted(ends[:modes], reverse=True)
    assert ends[0] > dt.now() + timedelta(minutes=70)
    assert test.attributes["expected_end"] is None

    assert finished == list(test.reports) == list(checks.RUN_ORDER)
    assert test.state == "done"
    assert not inverter.beating
    assert inverter.reserve == 20
    # One takeover for the whole run: the battery mode does not resume in between.
    coordinator.control.async_begin_test.assert_awaited_once()
    coordinator.control.end_test.assert_called_once()

    attributes = test.attributes
    done, total = attributes["progress"].split("/")
    assert done == total
    assert len(attributes["checklist"]) == sum(
        len(checks.checklist(mode)) for mode in checks.RUN_ORDER
    )
    assert all(check["result"] for check in attributes["checklist"])
    (notification,) = persistent_notification._async_get_or_create_notifications(
        hass
    ).values()
    assert all(f"`{mode}`" in notification["message"] for mode in checks.RUN_ORDER)

    restarted = combined(coordinator)
    await restarted.async_load()
    assert restarted.reports == test.reports


async def test_a_mode_that_ends_early_ends_the_run_and_keeps_the_older_report(
    hass: HomeAssistant, coordinator: FakeCoordinator, inverter: SwitchInverter
) -> None:
    test = combined(coordinator)
    await test.async_run(None, [ControlTestMode.BATTERY_RESERVE])
    kept = test.reports
    test.async_start(
        None, [ControlTestMode.BATTERY_RESERVE, ControlTestMode.IMPORT_LIMIT]
    )
    await until(coordinator, lambda: inverter.beating)

    await test.async_cancel()

    assert test.state == "aborted"
    assert test.reports == kept
    assert test.last_report is not None
    assert test.last_report["mode"] == "battery_reserve"
    assert test.last_report["outcome"] == "aborted"
    coordinator.control.end_test.assert_called()
    (notification,) = persistent_notification._async_get_or_create_notifications(
        hass
    ).values()
    assert "`import_limit`: not run" in notification["message"]


async def test_cancelling_between_two_modes_ends_the_run(
    coordinator: FakeCoordinator, monkeypatch: pytest.MonkeyPatch
) -> None:
    test = combined(coordinator)
    saving = asyncio.Event()

    async def save(_report: object) -> None:
        saving.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(test, "_save", save)
    test.async_start(
        None, [ControlTestMode.BATTERY_RESERVE, ControlTestMode.IMPORT_LIMIT]
    )
    await asyncio.wait_for(saving.wait(), 20)

    await test.async_cancel()

    assert test.state == "aborted"
    assert not test.running
    coordinator.control.end_test.assert_called_once()


@pytest.mark.usefixtures("hass")
@pytest.mark.parametrize(
    ("refused", "error"),
    (
        ("async_read", ModbusError("lost")),
        ("async_write", ModbusRejected("no", exception_code=2)),
    ),
)
async def test_a_reserve_that_cannot_be_put_back_stays_noted(
    coordinator: FakeCoordinator,
    inverter: SwitchInverter,
    refused: str,
    error: Exception,
) -> None:
    inverter.reserve = 60
    coordinator.control.test_reserve = (60, 20)
    coordinator.control.test_repair_needed = False
    inverter.async_read = AsyncMock(return_value=[60])
    setattr(inverter, refused, AsyncMock(side_effect=error))
    test = ControlTest(cast(EcoflowCoordinator, coordinator), timing=FAST)

    test.async_start_repair()
    assert test._task is not None
    await test._task

    coordinator.control.note_test_reserve.assert_not_called()
    coordinator.control.async_begin_test.assert_not_called()
