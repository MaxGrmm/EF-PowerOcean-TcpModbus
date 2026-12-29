"""The control test's new_control mode, against a fake with the newer registers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant

from custom_components.ef_powerocean_tcpmodbus.coordinator import EcoflowCoordinator
from custom_components.ef_powerocean_tcpmodbus.heartbeat import Heartbeat
from custom_components.ef_powerocean_tcpmodbus.modbus import (
    ModbusReadRejected,
    ModbusRejected,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    control_test_checks as checks,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.control_test_checks import (
    CheckVerdict,
    ControlTestMode,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import (
    ControlMode,
    InverterModel,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.registers import (
    NEW_CONTROL_REGISTERS,
    RegisterType,
    encode_register,
)
from custom_components.ef_powerocean_tcpmodbus.tools.control_test import (
    ControlTest,
    Timing,
)
from tests.test_control_test import FakeCoordinator, FakeHeartbeat, FakeInverter

HOUSE_W = 800.0
FAST = Timing(
    return_s=0.1,
    status_bit_s=0.2,
    handback_s=0.3,
    frame_timeout_s=5,
    phase_s=0.5,
    phase_settle_s=0.1,
    release_s=0.8,
    target_s=0.5,
    target_ramp_s=0.1,
)
BY_ADDRESS = {register.address: register for register in NEW_CONTROL_REGISTERS.values()}
CHARGE, DISCHARGE = checks.CHARGE_LIMIT_KEY, checks.DISCHARGE_LIMIT_KEY
UNLIMITED = {CHARGE: checks.NO_LIMIT_W, DISCHARGE: checks.NO_LIMIT_W}


@dataclass
class NewControlInverter(FakeInverter):
    """Covers the house, and acts on the newer registers as the Ocean 2 should."""

    new: dict[str, int] = field(
        default_factory=lambda: {
            **dict.fromkeys(NEW_CONTROL_REGISTERS, 0),
            **UNLIMITED,
        }
    )
    # +1 when a positive target charges the battery or draws from the grid.
    sign: int = 1
    has_registers: bool = True
    readable: bool = True
    acts_on_targets: bool = True
    zero_is_a_limit: bool = True
    # Whether targets and limits outlive the heartbeat.
    outlives: bool = True
    highest_limit: int = checks.NO_LIMIT_W
    refuse_new: set[str] = field(default_factory=set)
    lowest_limits: dict[str, int] = field(default_factory=dict)

    async def async_read(self, address: int, count: int) -> list[int]:
        register = BY_ADDRESS[address]
        assert count == register.size
        if not (self.has_registers and self.readable):
            raise ModbusReadRejected("refused", exception_code=2)
        return encode_register(self.new[register.key], register.data_type)

    async def async_write(self, address: int, words: list[int], *, what: str) -> None:
        if (register := BY_ADDRESS.get(address)) is None:
            await super().async_write(address, words, what=what)
            return
        if not self.has_registers or register.key in self.refuse_new:
            raise ModbusRejected("refused", exception_code=2)
        value = words[0] if len(words) == 1 else words[0] << 16 | words[1]
        if register.data_type is RegisterType.INT16 and value & 0x8000:
            value -= 0x10000
        if register.data_type is RegisterType.UINT32:
            if value > self.highest_limit:
                raise ModbusRejected("illegal value", exception_code=3)
            self.lowest_limits[register.key] = min(
                value, self.lowest_limits.get(register.key, value)
            )
        self.new[register.key] = value

    def frame(self) -> dict[str, Any]:
        base = super().frame()
        active = self.in_control or self.outlives
        battery = -HOUSE_W
        if self.in_control and self.method is ControlMode.BATTERY_LIMITS:
            battery = float(self.setpoints["battery_power_setpoint"])
        point = self.new[checks.CONTROL_POINT_KEY]
        if active and point and self.acts_on_targets:
            target_key = checks.CONTROL_POINTS[point - 1].target_key
            battery = float(self.new[target_key] * self.sign)
            if point == 2:
                battery -= HOUSE_W
        if active:
            charge, discharge = self.new[CHARGE], self.new[DISCHARGE]
            if charge or self.zero_is_a_limit:
                battery = min(battery, charge)
            if discharge or self.zero_is_a_limit:
                battery = max(battery, -discharge)
        return {
            **base,
            "battery_power": battery,
            "grid_power": HOUSE_W + battery,
            "house_power": HOUSE_W,
            "inverter_output_power": battery,
        }


@pytest.fixture
def inverter() -> NewControlInverter:
    return NewControlInverter(soc=50.0)


@pytest.fixture
async def coordinator(
    hass: HomeAssistant,
    inverter: NewControlInverter,
    tmp_path: Path,
    skip_waiting: None,  # noqa: ARG001 - the runs only wait for polls
):
    hass.config.config_dir = str(tmp_path)
    fake = FakeCoordinator(hass, inverter)
    fake.inverter_model = InverterModel.OCEAN_2_THREE_PHASE
    fake.start_polling()
    yield fake
    await fake.stop_polling()


def new_test(coordinator: FakeCoordinator) -> ControlTest:
    return ControlTest(
        cast(EcoflowCoordinator, coordinator),
        timing=FAST,
        heartbeat_factory=lambda: cast(Heartbeat, FakeHeartbeat(coordinator.inverter)),
    )


async def run(coordinator: FakeCoordinator) -> tuple[dict[str, Any], dict[str, Any]]:
    report = await new_test(coordinator).async_run(None, [ControlTestMode.NEW_CONTROL])
    return report, {check["key"]: check for check in report["checks"]}


async def until(
    coordinator: FakeCoordinator, condition: Callable[[], bool], seconds: float = 20
) -> None:
    reached = asyncio.Event()

    def check() -> None:
        if condition():
            reached.set()

    remove = coordinator.async_add_listener(check)
    try:
        await asyncio.wait_for(reached.wait(), seconds)
    finally:
        remove()


def verdicts(found: dict[str, Any]) -> dict[str, str]:
    return {key: check["verdict"] for key, check in found.items()}


async def test_an_inverter_that_does_as_described_passes(
    coordinator: FakeCoordinator, inverter: NewControlInverter
) -> None:
    report, found = await run(coordinator)

    assert report["outcome"] == "done"
    assert list(found) == [
        key for key, _ in checks.checklist(ControlTestMode.NEW_CONTROL)
    ]
    lapses = {checks.TARGET_LAPSE[0], checks.LIMIT_LAPSE[0]}
    for key, check in found.items():
        want = CheckVerdict.MEASURED if key in lapses else CheckVerdict.PASSED
        assert check["verdict"] == want, check
        if key in lapses:
            assert check["values"]["kept"] is True
    assert found["battery_target_positive"]["values"]["sign"] == 1
    assert report["parameters"]["registers_before"][CHARGE]["value"] == (
        checks.NO_LIMIT_W
    )
    assert set(report["extra"]["samples"]) == {
        checks.target_check(point, sign)[0]
        for point in checks.CONTROL_POINTS
        for sign in (1, -1)
    }
    assert report["extra"]["not_restored"] == {}
    assert inverter.new == {**dict.fromkeys(NEW_CONTROL_REGISTERS, 0), **UNLIMITED}
    assert inverter.beating is False


async def test_a_reversed_sign_is_found_and_used_for_the_limits(
    coordinator: FakeCoordinator, inverter: NewControlInverter
) -> None:
    inverter.sign = -1

    _, found = await run(coordinator)

    assert found["battery_target_positive"]["verdict"] == CheckVerdict.PASSED
    assert found["battery_target_positive"]["values"]["sign"] == -1
    assert found["charge_limit"]["verdict"] == CheckVerdict.PASSED
    assert found["discharge_limit_0"]["verdict"] == CheckVerdict.PASSED


@pytest.mark.parametrize("readable", (True, False))
async def test_an_inverter_without_the_registers_refuses_and_is_left_alone(
    coordinator: FakeCoordinator, inverter: NewControlInverter, readable: bool
) -> None:
    inverter.has_registers, inverter.readable = False, readable

    report, found = await run(coordinator)

    seen = verdicts(found)
    assert report["outcome"] == "done"
    assert seen.pop(checks.TARGET_LAPSE[0]) == CheckVerdict.SKIPPED
    assert seen.pop(checks.RELEASED_KEY) == CheckVerdict.PASSED
    assert set(seen.values()) == {CheckVerdict.REFUSED}
    assert report["extra"]["not_restored"] == {}
    assert report["parameters"]["registers_before"][CHARGE]["error"] == (
        "exception code 2"
    )


async def test_registers_that_only_take_writes_are_tested_and_limits_lifted(
    coordinator: FakeCoordinator, inverter: NewControlInverter
) -> None:
    inverter.readable = False

    _, found = await run(coordinator)

    assert found["discharge_limit_0"]["verdict"] == CheckVerdict.PASSED
    assert {key: inverter.new[key] for key in UNLIMITED} == UNLIMITED


async def test_a_limit_that_cannot_be_lifted_is_never_set(
    coordinator: FakeCoordinator, inverter: NewControlInverter
) -> None:
    inverter.highest_limit = 50_000

    _, found = await run(coordinator)

    assert found["charge_limit"]["verdict"] == CheckVerdict.REFUSED
    assert "cannot be lifted" in found["charge_limit_0"]["detail"]
    assert inverter.lowest_limits == {}


async def test_the_lower_range_of_other_models_is_used_where_needed(
    coordinator: FakeCoordinator, inverter: NewControlInverter
) -> None:
    inverter.highest_limit = checks.HIGHEST_LIMIT_W
    inverter.new |= {CHARGE: 0, DISCHARGE: 4000}
    inverter.zero_is_a_limit = False

    _, found = await run(coordinator)

    assert found["charge_limit"]["verdict"] == CheckVerdict.PASSED
    assert found["charge_limit_0"]["verdict"] == CheckVerdict.FAILED
    # A 0 is lifted rather than written back, a real limit is put back.
    assert inverter.new[CHARGE] == checks.HIGHEST_LIMIT_W
    assert inverter.new[DISCHARGE] == 4000


async def test_targets_that_do_nothing_fail_and_limits_use_the_old_command(
    coordinator: FakeCoordinator, inverter: NewControlInverter
) -> None:
    inverter.acts_on_targets = False

    _, found = await run(coordinator)

    assert found["battery_target_positive"]["verdict"] == CheckVerdict.FAILED
    assert found[checks.ZERO_TARGET[0]]["verdict"] == CheckVerdict.FAILED
    assert found["charge_limit"]["verdict"] == CheckVerdict.PASSED
    assert found["discharge_limit"]["verdict"] == CheckVerdict.PASSED
    assert found[checks.TARGET_LAPSE[0]]["verdict"] == CheckVerdict.SKIPPED


async def test_targets_and_limits_that_end_with_the_heartbeat_say_so(
    coordinator: FakeCoordinator, inverter: NewControlInverter
) -> None:
    inverter.outlives = False

    _, found = await run(coordinator)

    for key, _ in (checks.TARGET_LAPSE, checks.LIMIT_LAPSE):
        assert found[key]["verdict"] == CheckVerdict.MEASURED
        assert found[key]["values"]["kept"] is False


async def test_a_full_battery_skips_what_needs_room(
    coordinator: FakeCoordinator, inverter: NewControlInverter
) -> None:
    inverter.soc = 95.0

    _, found = await run(coordinator)

    seen = verdicts(found)
    assert seen["battery_target_positive"] == CheckVerdict.SKIPPED
    assert seen["charge_limit"] == CheckVerdict.SKIPPED
    assert seen["discharge_limit_0"] == CheckVerdict.PASSED


async def test_a_refused_target_register_is_reported(
    coordinator: FakeCoordinator, inverter: NewControlInverter
) -> None:
    inverter.refuse_new = {"control_battery_target"}

    _, found = await run(coordinator)

    seen = verdicts(found)
    assert seen["battery_target_negative"] == CheckVerdict.REFUSED
    assert seen[checks.ZERO_TARGET[0]] == CheckVerdict.REFUSED
    assert seen["meter_target_negative"] == CheckVerdict.PASSED


@pytest.mark.parametrize(
    "state", ({checks.CONTROL_POINT_KEY: 3}, {CHARGE: 0}, {DISCHARGE: 0})
)
async def test_cancelling_puts_the_registers_back(
    coordinator: FakeCoordinator, inverter: NewControlInverter, state: dict[str, int]
) -> None:
    test = new_test(coordinator)
    test.async_start(None, [ControlTestMode.NEW_CONTROL])
    await until(
        coordinator,
        lambda: all(inverter.new[key] == value for key, value in state.items()),
    )

    await test.async_cancel()

    assert test.last_report is not None
    assert test.last_report["outcome"] == "aborted"
    assert inverter.new[checks.CONTROL_POINT_KEY] == 0
    assert {key: inverter.new[key] for key in UNLIMITED} == UNLIMITED


async def test_what_was_not_put_back_is_named_and_undone_by_the_next_run(
    hass: HomeAssistant, coordinator: FakeCoordinator, inverter: NewControlInverter
) -> None:
    inverter.new[DISCHARGE] = 5000
    test = new_test(coordinator)
    test.async_start(None, [ControlTestMode.NEW_CONTROL])
    await until(coordinator, lambda: inverter.new[DISCHARGE] == 0)
    inverter.refuse_new = {DISCHARGE}

    await test.async_cancel()

    assert test.last_report is not None
    assert set(test.last_report["extra"]["not_restored"]) == {DISCHARGE}
    (notification,) = persistent_notification._async_get_or_create_notifications(
        hass
    ).values()
    assert "Not put back" in notification["message"]

    inverter.refuse_new = set()
    await until(coordinator, lambda: not inverter.in_control)
    await test.async_run(None, [ControlTestMode.NEW_CONTROL])
    assert inverter.new[DISCHARGE] == 5000
    (notification,) = persistent_notification._async_get_or_create_notifications(
        hass
    ).values()
    assert "Not put back" not in notification["message"]


async def test_a_control_point_that_cannot_be_cleared_ends_the_run(
    coordinator: FakeCoordinator, inverter: NewControlInverter
) -> None:
    test = new_test(coordinator)
    test.async_start(None, [ControlTestMode.NEW_CONTROL])
    await until(coordinator, lambda: inverter.new[checks.CONTROL_POINT_KEY] == 1)
    inverter.refuse_new = {checks.CONTROL_POINT_KEY}
    await until(coordinator, lambda: not test.running)

    assert test.last_report is not None
    assert "could not be cleared" in test.last_report["abort_reason"]


async def test_a_connection_lost_while_reading_aborts(
    coordinator: FakeCoordinator, inverter: NewControlInverter
) -> None:
    async def gone(address: int, count: int) -> list[int]:
        raise ConnectionError(address, count)

    inverter.async_read = gone

    report, _ = await run(coordinator)

    assert report["outcome"] == "aborted"
    assert report["abort_reason"].startswith("connection lost at ")


@pytest.mark.parametrize(
    ("words", "limit"),
    (
        (None, None),
        ([0, 0], None),
        ([0, 5000], 5000),
        ([5000, 0], 5000),
        ([0x7FFF, 0xFFFF], checks.NO_LIMIT_W),
        ([0xFFFF, 0x7FFF], checks.NO_LIMIT_W),
        ([0x1234, 0x5678], None),
    ),
)
def test_the_limit_put_back(words: list[int] | None, limit: int | None) -> None:
    assert checks.limit_to_restore(words) == limit


def samples(**powers: float | None) -> list[dict[str, Any]]:
    return [{"t": float(t), **powers} for t in range(5)]


def test_a_target_already_met_is_inconclusive() -> None:
    result = checks.judge_target(
        checks.BATTERY_POINT,
        1500,
        {"battery_power": 1500.0},
        samples(battery_power=1500.0),
        1,
    )
    assert result.verdict is CheckVerdict.INCONCLUSIVE


def test_a_target_without_readings_is_inconclusive() -> None:
    result = checks.judge_target(checks.BATTERY_POINT, 1500, {}, [], 1)
    assert result.detail == "no readings"
    assert (
        checks.judge_limit(checks.CHARGE_LIMIT, checks.CHARGED, 500, []).verdict
        is CheckVerdict.INCONCLUSIVE
    )


def test_an_unreadable_inverter_output_is_battery_minus_solar() -> None:
    sample = {"battery_power": 500.0, "solar_power": 2000.0}
    assert checks.power_of(sample, "inverter_output_power") == -1500.0
    assert checks.power_of({}, "inverter_output_power") is None


def test_a_signed_register_is_written_as_twos_complement() -> None:
    assert encode_register(-1500, RegisterType.INT16) == [0x10000 - 1500]
    assert encode_register(1500, RegisterType.INT16) == [1500]
    with pytest.raises(ValueError, match="INT16"):
        encode_register(40000, RegisterType.INT16)
