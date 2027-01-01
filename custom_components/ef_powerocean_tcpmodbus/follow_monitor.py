"""Watches whether the inverter does what it was told.

It judges the measurements and the inverter's own report against the command, and
never writes: where a command should go out again, it says so to the control manager.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING

from homeassistant.util import dt

from .powerocean.const import (
    CONTROL_STATUS_DAMPING_POLLS,
    FOLLOW_RESENDS,
    GUARD_SETTLE_S,
    SWITCH_COVERED,
    SWITCH_IGNORED_S,
    SWITCH_MIN_NET_W,
)
from .powerocean.models import (
    ControlFeatureDef,
    ControlMode,
    ControlStatus,
    DeviceReport,
    battery_coverage,
    deviation_state,
)
from .powerocean.util import seconds_since

if TYPE_CHECKING:
    from .control import ControlInputs

_LOGGER = logging.getLogger(__name__)


def _reading(value: float | None) -> float | None:
    """Return a polled value as a number, or None while it is unknown."""
    return None if value is None else float(value)


class FollowMonitor:
    """Judges how the inverter follows the command it was last sent."""

    def __init__(self, scan_interval_s: float) -> None:
        self._scan_interval_s = scan_interval_s
        # What the inverter reports about itself, judged only once it has proven to
        # report it: a model that never sets a bit must behave as before this check.
        self._report: DeviceReport | None = None
        # The report is only trusted to say a command is not followed once it has
        # shown one being followed.
        self._follow_proven = False
        self._not_followed_polls = 0
        self._resends = 0
        self._not_accepted = False
        self._fault_polls = 0
        # When the inverter was last told to do something new, so a battery still
        # turning around is not mistaken for one the inverter is overruling.
        self._retargeted_at: datetime | None = None
        # How long the battery has covered the net demand under a switch hold, less
        # the time it has not, and whether that says the inverter ignores the switch.
        self._switch_covered_s = 0.0
        self._switch_ignored = False
        # How the commanded setpoint is being met, held over brief excursions.
        self._deviation = ControlStatus.ACTIVE
        self._deviation_candidate: ControlStatus | None = None
        self._deviation_polls = 0

    @property
    def deviation(self) -> ControlStatus:
        """Return how the commanded setpoint is being met, active when it is."""
        return self._deviation

    @property
    def fault(self) -> bool:
        """Return whether the inverter has reported a fault for a few polls."""
        return self._fault_polls >= CONTROL_STATUS_DAMPING_POLLS

    @property
    def not_accepted(self) -> bool:
        """Return whether the inverter ignored the command and its resends."""
        return self._not_accepted

    @property
    def switch_ignored(self) -> bool:
        """Return whether the battery ran self-consumption under a hold by the switch.

        Kept until the entry reloads, so a flicker does not clear what was seen.
        """
        return self._switch_ignored

    def observe(self, inputs: ControlInputs) -> None:
        """Take in what the inverter reports about itself, once per poll."""
        report = self._report = DeviceReport.from_words(
            inputs.system_modes, inputs.system_state_2
        )
        self._fault_polls = self._fault_polls + 1 if report and report.fault else 0

    def note_retargeted(self) -> None:
        """Start over for a new command, which gets its own resends."""
        self._retargeted_at = dt.now()
        self._resends = 0
        self._not_accepted = False

    def reset_deviation(self) -> None:
        """Forget how the last command was going; a new one starts from nothing."""
        self._deviation = ControlStatus.ACTIVE
        self._deviation_candidate = None
        self._deviation_polls = 0

    def update_deviation(
        self,
        inputs: ControlInputs,
        definition: ControlFeatureDef,
        power: float,
        *,
        reserve_soc: float,
        exporting_at_limit: bool,
    ) -> None:
        """Judge the commanded setpoint, ignoring a miss that passes in a poll or two.

        A load switching on pulls the measurement well outside tolerance until the
        battery takes the step up, which is the system working rather than failing.
        """
        measured = (
            inputs.value(definition.measure_key)
            if definition.measure_key is not None
            else None
        )
        inverter_floor = float(inputs.min_soc_limit or 0.0)
        state = deviation_state(
            signed_target=power * definition.sign,
            measured=_reading(measured),
            soc=_reading(inputs.battery_soc),
            min_soc=max(inverter_floor, reserve_soc),
            battery=_reading(inputs.battery_power),
            exporting_at_limit=exporting_at_limit,
        )

        if state is ControlStatus.ACTIVE:
            self.reset_deviation()
            return
        if state is ControlStatus.LIMITED_BY_INVERTER and self._turning_around():
            # A battery reversing direction passes through the far side of zero.
            state = ControlStatus.RAMPING
        if state is not self._deviation_candidate:
            self._deviation_candidate = state
            self._deviation_polls = 0
        self._deviation_polls += 1
        if self._deviation_polls >= CONTROL_STATUS_DAMPING_POLLS:
            self._deviation = state

    def check_followed(self, method: ControlMode, *, just_written: bool) -> bool:
        """Return whether to send the command again, as it is not being followed.

        A restart, a firmware hiccup or Modbus mode toggled in the installer app
        leaves the inverter in its default self-consumption without telling us,
        while the heartbeat writes keep succeeding.
        """
        report = self._report
        if report is None:
            return False
        followed = report.manual and report.method is method
        if followed:
            self._follow_proven = True
        if not self._follow_proven:
            return False
        if followed or just_written:
            if followed:
                self._not_followed_polls = 0
                self._resends = 0
                self._not_accepted = False
            return False
        self._not_followed_polls += 1
        if self._not_followed_polls < CONTROL_STATUS_DAMPING_POLLS:
            return False
        self._not_followed_polls = 0
        if self._resends < FOLLOW_RESENDS:
            self._resends += 1
            _LOGGER.info(
                "The inverter reports method %s and Modbus mode %s instead of %s; "
                "sending the command again",
                report.method,
                report.manual,
                method,
            )
            return True
        self._not_accepted = True
        return False

    def watch_switch_hold(self, inputs: ControlInputs) -> None:
        """Notice an inverter that ignores the battery power switch.

        It runs self-consumption under the hold, so the battery covers the house's
        net demand. One that holds loosely, letting a load step or a few tens of
        watts through (#275), or winds down into the hold (#276), leaves nearly all
        of it to the grid. Only a settled hold the inverter reports following is
        judged, and the time adds up across holds.
        """
        report = self._report
        if self._turning_around() or (
            self._follow_proven and report is not None and not report.manual
        ):
            return
        coverage = battery_coverage(
            battery=_reading(inputs.battery_power),
            grid=_reading(inputs.grid_power),
            soc=_reading(inputs.battery_soc),
            floor_soc=float(inputs.min_soc_limit or 0.0),
            min_net=SWITCH_MIN_NET_W,
        )
        if coverage is None:
            return
        if coverage >= SWITCH_COVERED:
            self._switch_covered_s += self._scan_interval_s
        else:
            drain = self._scan_interval_s * SWITCH_COVERED / (1 - SWITCH_COVERED)
            self._switch_covered_s = max(self._switch_covered_s - drain, 0.0)
        if self._switch_covered_s >= SWITCH_IGNORED_S:
            self._switch_ignored = True

    def _turning_around(self) -> bool:
        """Return whether the current command is too new to call it overruled."""
        if self._retargeted_at is None:
            return False
        return seconds_since(self._retargeted_at, dt.now()) < GUARD_SETTLE_S
