"""The follow monitor judges the inverter by its readings alone."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from homeassistant.util import dt as dt_util

from custom_components.ef_powerocean_tcpmodbus.control import ControlInputs
from custom_components.ef_powerocean_tcpmodbus.follow_monitor import FollowMonitor
from custom_components.ef_powerocean_tcpmodbus.powerocean.const import (
    CONTROL_FEATURES,
    CONTROL_STATUS_DAMPING_POLLS,
    FOLLOW_RESENDS,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import (
    ControlFeature,
    ControlMode,
    ControlStatus,
)

METHOD = ControlMode.BATTERY_LIMITS
FOLLOWING = 1 << 11 | next(
    bits << 7 for bits in range(16) if ControlMode.from_status(bits) is METHOD
)
IGNORING = 0


@pytest.fixture
def monitor(monkeypatch: pytest.MonkeyPatch) -> FollowMonitor:
    now = datetime(2026, 8, 7, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(dt_util, "now", lambda: now)
    return FollowMonitor(5)


def polls(monitor: FollowMonitor, system_modes: int, count: int) -> list[bool]:
    """Return which of *count* polls ask for the command to be sent again."""
    asked = []
    for _ in range(count):
        monitor.observe(ControlInputs(system_modes=system_modes))
        asked.append(monitor.check_followed(METHOD, just_written=False))
    return asked


def test_a_model_that_never_reports_following_is_not_judged(monitor) -> None:
    assert not any(polls(monitor, IGNORING, 50))
    assert not monitor.not_accepted


def test_a_command_not_followed_is_resent_and_then_given_up_on(monitor) -> None:
    polls(monitor, FOLLOWING, 1)

    asked = polls(
        monitor, IGNORING, CONTROL_STATUS_DAMPING_POLLS * (FOLLOW_RESENDS + 1)
    )

    assert sum(asked) == FOLLOW_RESENDS
    assert monitor.not_accepted

    monitor.note_retargeted()
    assert not monitor.not_accepted, "a new command starts over"


def test_a_missed_setpoint_shows_only_once_it_lasts(monitor) -> None:
    definition = CONTROL_FEATURES[ControlFeature.CHARGE_BATTERY]
    inputs = ControlInputs(battery_power=0.0, battery_soc=50.0)
    seen = []
    for _ in range(CONTROL_STATUS_DAMPING_POLLS):
        monitor.update_deviation(
            inputs, definition, 3000.0, reserve_soc=0.0, exporting_at_limit=False
        )
        seen.append(monitor.deviation)

    assert set(seen[:-1]) <= {ControlStatus.ACTIVE}
    assert seen[-1] is not ControlStatus.ACTIVE
