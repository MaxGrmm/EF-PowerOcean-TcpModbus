"""Modbus control of the inverter: what to command, and keeping track of what it does.

The coordinator reads; this decides what the inverter should do and commands it.
Everything here is driven by one selected feature plus two state-of-charge guards,
and nothing reaches the wire unless the inverter is currently following us.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from datetime import datetime, timedelta
from enum import Enum, auto
from typing import Any, NamedTuple, Protocol

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt

from .const import DOMAIN
from .heartbeat import Heartbeat, StartTask
from .modbus import ModbusClient
from .powerocean.const import (
    BATTERY_RESERVE_REGISTER_KEY,
    CONTROL_COMMAND_BATTERY_SAVER_BIT,
    CONTROL_COMMAND_METHOD_MASK,
    CONTROL_COMMAND_METHOD_SHIFT,
    CONTROL_COMMAND_REGISTER,
    CONTROL_COMMAND_SWITCH_MASK,
    CONTROL_COMMAND_SWITCH_SHIFT,
    CONTROL_COMMAND_UNSAFE_BITS,
    CONTROL_FEATURES,
    CONTROL_POWER_FALLBACK_MAX,
    CONTROL_STATUS_DAMPING_POLLS,
    DEFAULT_BATTERY_RESERVE_SOC,
    DEFAULT_CHARGE_LIMIT_SOC,
    FEED_IN_POWER_MAX_SETTING_KEY,
    FOLLOW_GRACE_S,
    FOLLOW_RESENDS,
    GUARD_DIRECT_HANDBACK_W,
    GUARD_HANDBACK_MAX_S,
    GUARD_HANDBACK_S,
    GUARD_HANDBACK_W,
    GUARD_POWER_DEADBAND_W,
    GUARD_RETURN_SOC,
    GUARD_SETTLE_S,
    GUARD_SOC_HYSTERESIS,
    GUARD_TRACKING_STEP_W,
    HEARTBEAT_REGISTER,
    HEARTBEAT_WINDOW_S,
    HOLD_SETPOINT_W,
    MIN_CONTROL_DWELL_S,
    SOLAR_EXPORT_CAP_MARGIN_W,
    SWITCH_AFTER_METHOD_S,
    SWITCH_COVERED,
    SWITCH_HOLD,
    SWITCH_IGNORED_S,
    SWITCH_MIN_NET_W,
)
from .powerocean.models import (
    BATTERY_FULL_SOC,
    POWER_TOLERANCE_FRACTION,
    POWER_TOLERANCE_W,
    BatterySwitch,
    ControlFeature,
    ControlFeatureDef,
    ControlMode,
    ControlStatus,
    DeviceReport,
    GridFeedMode,
    HoldSupport,
    InverterModel,
    ModelTraits,
    ReserveSource,
    ReserveSupport,
    battery_coverage,
    deviation_state,
)
from .powerocean.plans import (
    CHARGE,
    DISCHARGE,
    Mode,
    ModeState,
    Step,
    Way,
    battery_power,
)
from .powerocean.reading_checks import ReadingChecks
from .powerocean.registers import RegisterDef, RegisterType, encode_register
from .powerocean.util import parse_datetime

_LOGGER = logging.getLogger(__name__)

# Device states in which control steps aside and leaves the inverter to itself.
_STEPPED_ASIDE = frozenset(
    {
        ControlStatus.OFF_GRID,
        ControlStatus.BATTERY_DISCONNECTED,
        ControlStatus.INCONSISTENT_READINGS,
    }
)

# Latches the next frame alone could bring back wrong, kept across a restart under
# these names: each is its attribute without the leading underscore.
_LATCHES = ("charge_guard", "reserve_guard", "charge_stopped", "reserve_stopped")

# The statuses of the state-of-charge guards, as opposed to a mode's own.
_GUARDS = frozenset(
    {
        ControlStatus.CHARGE_LIMIT_REACHED,
        ControlStatus.RESERVE_REACHED,
        ControlStatus.CHARGING_TO_RESERVE,
    }
)


class NotifyListeners(Protocol):
    """Tells the entities to re-read the manager's state."""

    def __call__(self) -> None: ...


class RequestRefresh(Protocol):
    """Polls the device now, so a write shows without waiting for the next poll."""

    async def __call__(self) -> None: ...


class WriteSetting(Protocol):
    """Writes a register, verifies it and publishes the value, like a number does.

    publish_as replaces the written value in the published data.
    """

    async def __call__(
        self, register: RegisterDef, value: int, *, publish_as: Any = None
    ) -> None: ...


class CommandExpired(Protocol):
    """Announces that a command was not renewed and the mode is back to automatic."""

    def __call__(self, feature: ControlFeature) -> None: ...


@dataclass(frozen=True, slots=True)
class ControlInputs:
    """The values from a poll the control loop acts on.

    The field names are the data keys, so this is also the list of what the loop
    needs read: the coordinator keeps these registers polled whatever entities are
    enabled. Reading anything else is an AttributeError rather than a silent None.
    """

    battery_power: float | None = None
    battery_soc: float | None = None
    grid_power: float | None = None
    house_power: float | None = None
    solar_power: float | None = None
    inverter_rated_power: float | None = None
    # A GridFeedMode once telemetry has decoded it.
    grid_feed_mode: GridFeedMode | float | str | None = None
    # The inverter's own reserve (40536).
    min_soc_limit: float | None = None
    feed_in_power_max: float | None = None
    feed_in_power_max_setting: float | None = None
    feed_in_power_max_percent: float | None = None
    limit_inv_power: float | None = None
    system_modes: float | None = None
    system_state_2: float | None = None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> ControlInputs:
        """Take the fields out of a poll's data; anything else in it is ignored."""
        return cls(**{field.name: data.get(field.name) for field in fields(cls)})

    @classmethod
    def keys(cls) -> frozenset[str]:
        """Return the data keys the control loop reads."""
        return frozenset(field.name for field in fields(cls))

    def value(self, key: str) -> Any:
        """Return the value under a key a feature definition names."""
        return getattr(self, key)


def _reading(value: Any) -> float | None:
    """Return a polled value as a number, or None while it is unknown."""
    return None if value is None else float(value)


def _allows_export(
    mode: GridFeedMode | float | str | None, power: float, percent: float | None = None
) -> bool:
    """Return whether these feed settings let the inverter export at all.

    The watt cap only counts in the watt-limited mode and the percentage only in
    the percentage mode; an unknown percentage is taken to allow some export.
    """
    if mode is GridFeedMode.UNLIMITED:
        return True
    if mode is GridFeedMode.LIMITED_PERCENT:
        return percent is None or int(percent) > 0
    return int(power) > 0


def _device_export_limit(inputs: ControlInputs) -> float | None:
    """Return the most the device lets out, infinity if uncapped, or None if unknown.

    The cap is the one in force where the model reports it, since that is where the
    inverter curtails, and it only counts in the mode that applies it.
    """
    mode = inputs.grid_feed_mode
    if mode is GridFeedMode.UNLIMITED:
        return math.inf
    if mode is GridFeedMode.LIMITED:
        limit = inputs.feed_in_power_max
        return None if limit is None else float(limit)
    if mode is GridFeedMode.LIMITED_PERCENT:
        percent = inputs.feed_in_power_max_percent
        rated = inputs.inverter_rated_power
        if percent is None or not rated:
            return None
        return float(rated) * float(percent) / 100
    return None


def _configured_feed_cap(inputs: ControlInputs) -> float | None:
    """Return the export cap as configured (40538), which is what a restore puts back.

    Deliberately without a fallback: the effective cap (40609) can sit below it after
    the internal safety rules, and writing that back would lower the configured cap
    for good.
    """
    return inputs.feed_in_power_max_setting


class HandbackPhase(Enum):
    """Who runs self-consumption while a guard is on."""

    TRACKING = auto()
    PENDING = auto()
    HANDED_BACK = auto()


@dataclass
class GuardHandback:
    """Progress of handing self-consumption back to the inverter under a guard."""

    phase: HandbackPhase = HandbackPhase.TRACKING
    since: datetime | None = None
    wait_s: float = GUARD_HANDBACK_S

    def elapsed_s(self, now: datetime) -> float:
        return 0.0 if self.since is None else (now - self.since).total_seconds()

    def enter(self, phase: HandbackPhase, now: datetime) -> None:
        self.phase = phase
        self.since = now

    def take_back(self, now: datetime) -> None:
        """Resume tracking, waiting longer next time if the hand-back was brief."""
        if self.phase is HandbackPhase.HANDED_BACK:
            self.wait_s = (
                min(2 * self.wait_s, GUARD_HANDBACK_MAX_S)
                if self.elapsed_s(now) < self.wait_s
                else GUARD_HANDBACK_S
            )
        self.enter(HandbackPhase.TRACKING, now)


class Decision(NamedTuple):
    """What to send the inverter, and the status that explains it, if any."""

    feature: ControlFeature
    power: float
    status: ControlStatus | None = None
    # A guard must not lag the battery, and an adapting mode has its own
    # hysteresis, so neither waits out the dwell between commands.
    bypass_dwell: bool = False
    # The battery power switch sent alongside, where the model has one.
    switch: BatterySwitch = BatterySwitch.ALLOW


class ControlManager:
    """Manages the control of the inverter."""

    def __init__(
        self,
        modbus_client: ModbusClient,
        *,
        registers_by_key: dict[str, RegisterDef],
        limits: dict[str, Any],
        inverter_model: InverterModel,
        enabled: bool,
        scan_interval_s: float,
        on_update: NotifyListeners,
        on_refresh: RequestRefresh,
        write_setting: WriteSetting,
        on_command_expired: CommandExpired,
        heartbeat: Heartbeat | None = None,
        start_task: StartTask | None = None,
        traits: ModelTraits,
    ) -> None:
        self._modbus_client = modbus_client
        self._registers_by_key = registers_by_key
        self._limits = limits
        self._inverter_model = inverter_model
        # The model's traits with the user's choices, such as the Battery Hold.
        self._traits = traits
        self._on_update = on_update
        self._on_refresh = on_refresh
        self._write_setting = write_setting
        self._on_command_expired = on_command_expired
        # Where the reserve is native, the inverter keeps it and _battery_reserve_soc
        # mirrors its register; otherwise the reserve guard keeps it.
        self._reserve_native = traits.battery_reserve is ReserveSupport.NATIVE
        # Whether holding the battery is the battery power switch's job (bits 8-9
        # of 40534) rather than a +1 W battery setpoint's.
        self._battery_switch = traits.battery_hold is HoldSupport.NATIVE

        self._enabled = enabled
        # One beating on another clock can be passed in, as for a simulation.
        self._heartbeat = heartbeat or Heartbeat(
            modbus_client, scan_interval_s=scan_interval_s, start_task=start_task
        )

        # A restart stops the heartbeat, so the inverter has already handed control
        # back to the app by the time we get here: automatic is the truth, not a
        # guess. The parameters are restored from disk, the mode deliberately is not.
        self._feature = ControlFeature.AUTOMATIC
        self._feature_power: dict[ControlFeature, float] = {
            feature: definition.default_power
            for feature, definition in CONTROL_FEATURES.items()
            if definition.default_power is not None
        }
        self._charge_limit_soc = DEFAULT_CHARGE_LIMIT_SOC
        self._battery_reserve_soc = DEFAULT_BATTERY_RESERVE_SOC
        self._charge_guard = False
        self._reserve_guard = False
        # Whether the battery is stopped at a guard's limit (see _at_limit).
        self._charge_stopped = False
        self._reserve_stopped = False
        # Whether the Battery Reserve also charges from the grid up to it, as the
        # app's backup reserve does, and whether it is doing so now.
        self._reserve_charge = False
        self._reserve_charging = False
        # Whether the app's backup reserve is above the SOC, which charges the
        # battery up to it whatever Charge to Battery Reserve is set to.
        self._app_reserve_charges = False
        # When a command sent with an expiry returns to automatic, unless renewed.
        self._expires_at: datetime | None = None
        # Which guard, if any, is forcing the current command.
        self._command_status: ControlStatus | None = None
        self._handback = GuardHandback()
        self._mode_state = ModeState(ControlFeature.AUTOMATIC)
        # The step held because it would move the battery a forbidden way, and that
        # way, kept until the step clearly would not.
        self._stopped: tuple[Step, Way] | None = None
        # The hand-back belongs to one set of forbidden ways and starts over with
        # another.
        self._handback_for: frozenset[Way] = frozenset()
        self._one_way_ran = False

        self._commanded_feature = ControlFeature.AUTOMATIC
        self._commanded_power = 0.0
        self._commanded_switch = BatterySwitch.ALLOW
        # A switch to lift at the next poll: one that failed to lift, or one that may
        # be left from before a restart, which the inverter keeps even under the app.
        # Only Modbus Control sets one, so without it there is nothing to lift.
        self._release_pending = self._battery_switch and self._enabled
        # The last control word written, so an unchanged one is not sent again.
        self._written_word: int | None = None
        # The setpoint that the latest small correction replaced.
        self._retuned_from: float | None = None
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
        # What each poll's readings say about the inverter. Control steps aside
        # while a check has failed, and a frame whose readings contradict each other
        # never moves the guards, so a single bad read cannot latch one.
        self._checks = ReadingChecks()
        # When the inverter was last told to do something new, so a battery still
        # turning around is not mistaken for one the inverter is overruling.
        self._retargeted_at: datetime | None = None
        self._battery_saver = False
        # The export settings to put back, taken from the device itself whenever it
        # allows an export at all.
        self._grid_feed_restore: dict[str, int] | None = None
        # While the switch holds the export off, readings are ours, not the device's.
        self._grid_feed_stopped = False
        self._last_control_write_time: datetime | None = None
        # When the method bits last changed in a written word; a switch waits
        # SWITCH_AFTER_METHOD_S after it, sent by a later poll.
        self._method_changed_at: datetime | None = None
        # A restart within the inverter's control window leaves it still following the
        # method it was last told, so the first poll re-asserts rather than assuming
        # control lapsed. Nothing is written at all while the gate is off.
        self._control_stale = enabled
        # How long the battery has covered the net demand under a switch hold, less
        # the time it has not, and whether that says the inverter ignores the switch.
        self._scan_interval_s = scan_interval_s
        self._switch_covered_s = 0.0
        self._switch_ignored = False
        # How the commanded setpoint is being met, held over brief excursions.
        self._deviation = ControlStatus.ACTIVE
        self._deviation_candidate: ControlStatus | None = None
        self._deviation_polls = 0
        # The last frame read, so a ceiling can be quoted between polls.
        self._inputs = ControlInputs()
        # While the control test drives the inverter itself, nothing here writes.
        self._test_running = False

    @property
    def test_running(self) -> bool:
        """Return whether the control test owns the inverter right now."""
        return self._test_running

    @property
    def battery_switch_ignored(self) -> bool:
        """Return whether the battery ran self-consumption under a hold by the switch.

        Kept until the entry reloads, so a flicker does not clear what was seen.
        """
        return self._switch_ignored

    @property
    def holds_control(self) -> bool:
        """Return whether our heartbeat is what holds the inverter, on or handing back.

        Bit 11 of the System Status says only that some controller holds it; this
        says the controller is us.
        """
        return self._heartbeat.in_control

    async def async_begin_test(self) -> None:
        """Stand aside for the control test: refuse commands and write nothing.

        The heartbeat stops too, as the test beats on its own; it starts within the
        inverter's window, so control is not handed back in between. The selected
        mode, its power and its expiry stay as they are, to resume after the test.
        """
        self._test_running = True
        await self._async_release_switch()
        await self._heartbeat.async_stop()
        self._on_update()

    def end_test(self) -> None:
        """Take over again from the control test, if Modbus Control is still on.

        The test leaves the inverter on the default method, so the next poll sends
        the selected mode again, as after a restart.
        """
        self._test_running = False
        if self._enabled:
            self._control_stale = True
            self._reset_deviation()
            self._heartbeat.start()
        self._on_update()

    def _require_no_test(self) -> None:
        if self._test_running:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="control_test_has_inverter"
            )

    @property
    def enabled(self) -> bool:
        """Return whether the user has switched Modbus control on."""
        return self._enabled

    @property
    def heartbeat_supported(self) -> bool | None:
        """Return whether the inverter accepts the heartbeat, or None if untested."""
        return self._heartbeat.supported

    @property
    def last_heartbeat_time(self) -> datetime | None:
        return self._heartbeat.last_success

    @property
    def in_control(self) -> bool:
        """Return whether the inverter is currently accepting our commands."""
        return self._enabled and self._heartbeat.in_control

    @property
    def handing_back(self) -> bool:
        """Return whether the inverter still obeys us after control was turned off."""
        return not self._enabled and self._heartbeat.in_control

    @property
    def hands_back_at(self) -> datetime | None:
        """Return when the inverter returns to the app, while it is handing back."""
        last_beat = self._heartbeat.last_success
        if not self.handing_back or last_beat is None:
            return None
        return last_beat + timedelta(seconds=HEARTBEAT_WINDOW_S)

    @property
    def selected_feature(self) -> ControlFeature:
        """Return the mode the user selected, running or merely waiting."""
        return self._feature

    @property
    def method(self) -> ControlMode:
        """Return the protocol control method currently being commanded."""
        return self._definition(self._commanded_feature).method

    @property
    def battery_switch(self) -> BatterySwitch:
        """Return the battery power switch last written, which a wait can delay."""
        return _switch_of(self._written_word)

    @property
    def uses_battery_switch(self) -> bool:
        """Return whether Battery Hold uses the battery power switch (native)."""
        return self._battery_switch

    @property
    def switch_release_pending(self) -> bool:
        """Return whether a switch may still be set and waits to be lifted."""
        return self._release_pending

    @property
    def power(self) -> float:
        """Return the power magnitude currently being commanded."""
        return self._commanded_power

    @property
    def command(self) -> int:
        """Return the control command word that the commanded state composes to."""
        return self._compose_control_command()

    @property
    def expires_at(self) -> datetime | None:
        """Return when the running command returns to automatic, if it expires."""
        return self._expires_at

    @property
    def charge_limit_soc(self) -> float:
        return self._charge_limit_soc

    @property
    def battery_reserve_soc(self) -> float:
        return self._battery_reserve_soc

    @property
    def reserve_native(self) -> bool:
        """Return whether the inverter keeps the Battery Reserve itself."""
        return self._reserve_native

    @property
    def reserve_in_force(self) -> tuple[float | None, ReserveSource | None]:
        """Return the state of charge the battery is held at, and what holds it.

        Follows who keeps the reserve in the control loop (see _reserve_guards):

        - Without Modbus control, the inverter runs itself and keeps its own
          reserve, which is the app's and, where native, the Battery Reserve.
        - In control and running Automatic, it still does, and an emulated Battery
          Reserve above it is kept by the guard on top.
        - Under any other command, the command outranks the inverter's reserve and
          only the guard keeps the Battery Reserve, even below the app's.

        Unknown while the control test drives the inverter, as its commands outrank
        both. Handing back counts as without control: nothing is sent any more and
        the inverter returns to the app's settings within its window.
        """
        if self._test_running:
            return None, None
        app = self._inputs.min_soc_limit
        app_reserve = None if app is None else float(app)
        inverter = (app_reserve, None if app_reserve is None else ReserveSource.APP)
        if not self.in_control:
            return inverter
        ours = self._battery_reserve_soc
        if self._commanded_feature is not ControlFeature.AUTOMATIC:
            return ours, ReserveSource.BATTERY_RESERVE
        if self._reserve_native or ours <= 0.0:
            return inverter
        if app_reserve is None or ours > app_reserve:
            return ours, ReserveSource.BATTERY_RESERVE
        return inverter

    @property
    def reserve_charge(self) -> bool:
        """Return whether the Battery Reserve charges from the grid up to itself."""
        return self._reserve_charge

    @property
    def reserve_charge_forced(self) -> bool:
        """Return whether the app's backup reserve charges the battery anyway.

        Below it the inverter charges up to it from the grid by itself, so with an
        emulated reserve Charge to Battery Reserve is on, whatever it is set to,
        until the battery gets there.
        """
        return self._app_reserve_charges

    @property
    def battery_saver_commanded(self) -> bool:
        """Return whether battery saver mode is being commanded."""
        return self._battery_saver

    @property
    def grid_feed_restore(self) -> dict[str, int] | None:
        """Return the settings to restore, or None while the export is not allowed."""
        return self._grid_feed_restore

    @property
    def grid_feed_restore_attributes(self) -> dict[str, Any]:
        """Return the settings to restore, with the mode as its enum."""
        restore = self._grid_feed_restore or {}
        return {
            "restores_feed_mode": GridFeedMode.from_register(restore.get("mode")),
            "restores_feed_in_power_max": restore.get("power"),
        }

    @staticmethod
    def grid_feed_allowed(data: Mapping[str, Any] | None) -> bool:
        """Return whether a frame shows the inverter allowed to export."""
        inputs = ControlInputs.from_mapping(data or {})
        return _allows_export(
            inputs.grid_feed_mode,
            _configured_feed_cap(inputs) or 0,
            inputs.feed_in_power_max_percent,
        )

    @property
    def grid_feed_supported(self) -> bool:
        """Return whether the inverter is in a mode the switch knows how to restore."""
        mode = self._inputs.grid_feed_mode
        return mode is None or (isinstance(mode, GridFeedMode) and mode.switchable)

    @property
    def grid_feed_switchable(self) -> bool:
        """Return whether stopping the export could be undone again.

        With nothing but a limited mode and a zero cap to restore the switch would
        be a one-way door: it could only ever turn the export off.
        """
        original = self._grid_feed_restore
        return (
            self.grid_feed_supported
            and original is not None
            and _allows_export(
                GridFeedMode.from_register(original["mode"]), original["power"]
            )
        )

    @property
    def active_guard(self) -> ControlStatus | None:
        """Return the guard that is on, even while the status shows a problem.

        Export Solar First explains its commands the same way a guard does, but it
        is the mode at work rather than a limit, so it is left out.
        """
        guard = self._command_status if self.in_control else None
        return guard if guard in _GUARDS else None

    def feature_power(self, feature: ControlFeature) -> float:
        """Return the configured power, or zero for a mode that has none."""
        return self._feature_power.get(feature, 0.0)

    def feature_power_max(self, feature: ControlFeature) -> float:
        """Return the most *feature* can be set to, which only settings move."""
        return self._control_power_ceiling(feature, live=False)

    @property
    def status(self) -> ControlStatus:
        """Explain, in one word, what the selected mode is achieving."""
        if self._test_running:
            return ControlStatus.CONTROL_TEST
        if not self.in_control:
            if self.handing_back:
                return ControlStatus.HANDING_BACK
            return ControlStatus.NO_MODBUS_CONTROL
        if self._command_status in _STEPPED_ASIDE:
            return self._command_status
        if self._fault_polls >= CONTROL_STATUS_DAMPING_POLLS:
            return ControlStatus.INVERTER_FAULT
        if self._not_accepted:
            return ControlStatus.NOT_ACCEPTED
        if self._command_status is not None:
            if self._deviation is not ControlStatus.ACTIVE:
                return self._deviation
            return self._command_status
        # Only a hold the battery cannot need leaves a selected mode uncommanded.
        if (
            self._feature is not ControlFeature.AUTOMATIC
            and self._commanded_feature is ControlFeature.AUTOMATIC
        ):
            return ControlStatus.HOLD_NOT_NEEDED
        if (
            not self._definition(self._commanded_feature).commands_power
            and self._commanded_switch is BatterySwitch.ALLOW
        ):
            return ControlStatus.AUTOMATIC
        return self._deviation

    @property
    def reading_checks(self) -> ReadingChecks:
        """Return the checks run on every poll, whether or not control is on."""
        return self._checks

    def dump_state(self) -> dict[str, Any]:
        """Return what must survive a restart, in a JSON-serializable form."""
        return {
            "modbus_control": self._enabled,
            "feature_power": {
                str(feature): power for feature, power in self._feature_power.items()
            },
            "charge_limit_soc": self._charge_limit_soc,
            "battery_reserve_soc": self._battery_reserve_soc,
            "reserve_charge": self._reserve_charge,
            "battery_saver": self._battery_saver,
            "grid_feed_restore": self._grid_feed_restore,
            "grid_feed_stopped": self._grid_feed_stopped,
            "latches": {name: getattr(self, f"_{name}") for name in _LATCHES},
            "switch_may_be_set": self._commanded_switch is not BatterySwitch.ALLOW
            or self._release_pending,
            "reading_checks": self._checks.dump_state(),
            "saved_at": dt.now().isoformat(),
        }

    def load_state(self, stored: dict[str, Any]) -> None:
        """Restore what each mode would command, but never which one was selected."""
        if (enabled := stored.get("modbus_control")) is not None:
            self._enabled = bool(enabled)
            self._control_stale = self._enabled
        for feature in self._feature_power:
            if (
                power := (stored.get("feature_power") or {}).get(str(feature))
            ) is not None:
                self._feature_power[feature] = float(power)
        if (charge := stored.get("charge_limit_soc")) is not None:
            self._charge_limit_soc = float(charge)
        if (reserve := stored.get("battery_reserve_soc")) is not None:
            self._battery_reserve_soc = float(reserve)
        self._reserve_charge = bool(stored.get("reserve_charge"))
        # A restart does not turn battery saver off on the inverter, so reporting it
        # off would be a lie until the user toggled it twice.
        if (saver := stored.get("battery_saver")) is not None:
            self._battery_saver = bool(saver)
        # Lifting takes control for a moment, so it is left out when the integration
        # stopped with no switch set. A store from before this was saved goes by
        # Modbus Control, the only way a switch gets set.
        # Also with an emulated hold, as the hold may have been native before.
        self._release_pending = bool(
            stored.get("switch_may_be_set", stored.get("modbus_control", False))
        )
        self._grid_feed_restore = stored.get("grid_feed_restore") or None
        self._grid_feed_stopped = bool(stored.get("grid_feed_stopped"))
        # Inside a guard's band the next frame cannot tell whether it was on, so it
        # comes back as it was; outside it, the next frame decides as ever.
        for name, latched in (stored.get("latches") or {}).items():
            if name in _LATCHES:
                setattr(self, f"_{name}", bool(latched))
        # Which readings the model reports at all, so an outage or a dropped battery
        # that outlasts a restart is still caught.
        self._checks.load_state(
            stored.get("reading_checks") or {},
            saved_at=parse_datetime(stored.get("saved_at")),
            now=dt.now(),
        )

    def start(self) -> None:
        """Begin holding control authority, if the user switched control on."""
        if self._enabled:
            self._heartbeat.start()

    async def async_stop(self) -> None:
        await self._async_release_switch()
        await self._heartbeat.async_stop()

    async def async_set_enabled(self, enabled: bool) -> None:
        """Take control from the app, or hand it back.

        Handing back writes nothing but a battery power switch to release: stopping
        the heartbeat is enough, and the inverter returns to its app settings once
        its 60 s window runs out.
        """
        if enabled == self._enabled:
            return
        if enabled:
            self._require_no_test()
        self._enabled = enabled
        if enabled:
            # We cannot know what the inverter follows now, so the next poll re-sends.
            self._control_stale = True
            self._heartbeat.start()
        else:
            await self._async_release_switch()
            await self._heartbeat.async_stop()
            # Start over as if freshly loaded, so no mode comes back by itself.
            self._feature = ControlFeature.AUTOMATIC
            self._commanded_feature = ControlFeature.AUTOMATIC
            self._commanded_power = 0.0
            self._commanded_switch = BatterySwitch.ALLOW
            self._retuned_from = None
            self._command_status = None
            self._handback = GuardHandback()
            self._expires_at = None
            self._control_stale = False
            self._reset_deviation()
        self._on_update()

    def mark_stale(self) -> None:
        """Take stock of the inverter after a connection outage.

        Only an outage that outlasted the inverter's 60 s window handed it back to
        the app; a shorter one left it following the command it already has. The
        verdict is reached here, before the reconnected heartbeat refreshes the
        window, because afterwards the two are indistinguishable. With Modbus
        Control off there is nothing to re-send: the inverter was never ours.
        """
        if self._enabled and not self._heartbeat.in_control:
            self._control_stale = True
        self._heartbeat.note_reconnect()

    def _require_modbus_control(self) -> None:
        """Refuse a command the inverter would store and ignore."""
        self._require_no_test()
        if not self._enabled:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="modbus_control_off"
            )

    async def _async_require_control_authority(self) -> None:
        """Confirm the inverter is still following us before the write that follows.

        The inverter stores every write but only acts on it while the heartbeat is
        current, so a command sent without one looks successful and does nothing.
        """
        self._require_modbus_control()

        if not await self._heartbeat.async_ensure_fresh():
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="heartbeat_failed",
                translation_placeholders={"register": str(HEARTBEAT_REGISTER)},
            )

    async def async_select_feature(self, feature: ControlFeature) -> None:
        """Select a control feature."""
        if feature is not ControlFeature.AUTOMATIC:
            self._require_modbus_control()

        self._feature = feature
        self._handback = GuardHandback()
        self._expires_at = None
        await self.async_apply(force=True)

    async def async_set_command(
        self,
        feature: ControlFeature,
        *,
        power: float | None = None,
        charge_limit_soc: float | None = None,
        expire_in_s: float | None = None,
    ) -> None:
        """Set a mode, its power and the Charge Limit together, before anything is sent.

        With expire_in_s the mode returns to automatic unless the command is sent
        again in time. Sending the same command again only moves that time.
        """
        if feature is not ControlFeature.AUTOMATIC:
            self._require_modbus_control()

        if power is not None:
            self._feature_power[feature] = self._clamp_power(power, feature, live=False)
        if charge_limit_soc is not None:
            self._update_limits(charge_limit_soc, self._battery_reserve_soc)
        if feature is not self._feature:
            self._feature = feature
            self._handback = GuardHandback()
        # Automatic is where an expiry would return to, so it has nothing to expire.
        self._expires_at = (
            None
            if expire_in_s is None or feature is ControlFeature.AUTOMATIC
            else dt.now() + timedelta(seconds=expire_in_s)
        )
        await self.async_apply(force=True)

    async def async_set_feature_power(
        self, feature: ControlFeature, watts: float
    ) -> None:
        """Set a mode's power. Editable whether or not that mode is selected."""
        self._feature_power[feature] = self._clamp_power(watts, feature, live=False)
        await self.async_apply(force=True)

    async def async_set_charge_limit_soc(self, soc: float) -> None:
        """Set the state of charge above which the battery must not be charged."""
        if self._update_limits(soc, self._battery_reserve_soc):
            await self.async_apply(force=True)

    async def async_set_battery_reserve_soc(self, soc: float) -> None:
        """Set the state of charge below which the battery must not be drained.

        A native reserve is written to the inverter, which keeps it whatever runs
        it, and needs no Modbus control for that, like any other setting.
        """
        if self._reserve_native:
            # The register holds whole percent, which is then the reserve.
            soc = round(max(0.0, min(100.0, soc)))
            await self._write_setting(
                self._registers_by_key[BATTERY_RESERVE_REGISTER_KEY], soc
            )
            self._inputs = replace(self._inputs, min_soc_limit=soc)
        if self._update_limits(self._charge_limit_soc, soc):
            await self.async_apply(force=True)

    async def async_set_reserve_charge(self, enabled: bool) -> None:
        """Set whether a Battery Reserve above the SOC charges from the grid to it.

        Like the backup reserve in the EcoFlow app, which on the PowerOcean Plus
        cannot be set over Modbus: its register takes a write but the inverter
        keeps acting on the app's value.
        """
        if not enabled and self._app_reserve_charges:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="app_reserve_charges"
            )
        if enabled == self._reserve_charge:
            return
        self._reserve_charge = enabled
        self._handback = GuardHandback()
        await self.async_apply(force=True)

    def _update_limits(
        self, charge_limit_soc: float, battery_reserve_soc: float
    ) -> bool:
        """Store new limits and return whether either one changed.

        A changed limit starts its hysteresis afresh, but only where the last frame
        can work the latch out again. The hand-back survives a change that leaves
        both guards as they were, since who should run the house is then the same.
        """
        charge_limit_soc = max(0.0, min(100.0, charge_limit_soc))
        battery_reserve_soc = max(0.0, min(100.0, battery_reserve_soc))
        if (charge_limit_soc, battery_reserve_soc) == (
            self._charge_limit_soc,
            self._battery_reserve_soc,
        ):
            return False

        latched = (self._charge_guard, self._reserve_guard)
        if self._inputs.battery_soc is not None:
            if charge_limit_soc != self._charge_limit_soc:
                self._charge_guard = False
            if battery_reserve_soc != self._battery_reserve_soc:
                self._reserve_guard = False
        self._charge_limit_soc = charge_limit_soc
        self._battery_reserve_soc = battery_reserve_soc
        self._update_guards(self._inputs)
        if (self._charge_guard, self._reserve_guard) != latched:
            self._handback = GuardHandback()
        return True

    async def async_set_battery_saver(self, enabled: bool) -> None:
        """Command battery saver mode without disturbing the control intent."""
        # It writes the control word, which the test is using.
        self._require_no_test()
        previous = self._battery_saver
        self._battery_saver = enabled
        try:
            await self._async_apply_control_command()
        except HomeAssistantError:
            self._battery_saver = previous
            raise

    async def async_set_grid_feed(self, allow: bool) -> None:
        """Stop the export, or put back the inverter's own last export settings.

        The power cap only applies in limited mode, so the two registers are written
        in the order that never leaves the export briefly uncapped.
        """
        restore = self._grid_feed_restore
        if not self.grid_feed_supported:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="grid_feed_mode_unsupported"
            )
        if restore is None or not self.grid_feed_switchable:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="grid_feed_nothing_to_restore",
            )
        # The PowerOcean stores both registers but only acts on them under control.
        await self._async_require_control_authority()

        mode = self._registers_by_key["grid_feed_mode"]
        power = self._registers_by_key[FEED_IN_POWER_MAX_SETTING_KEY]
        mode_value = restore["mode"] if allow else GridFeedMode.LIMITED.register_value
        # Readers expect the enum a poll derives, never the register's raw 0/1.
        mode_state = GridFeedMode.from_register(mode_value)
        if allow:
            await self._write_setting(power, restore["power"])
            await self._write_setting(mode, mode_value, publish_as=mode_state)
            self._grid_feed_stopped = False
        else:
            # Set before writing, so a half-done stop cannot be adopted either.
            self._grid_feed_stopped = True
            await self._write_setting(mode, mode_value, publish_as=mode_state)
            await self._write_setting(power, 0)

    def _track_grid_feed_restore(self, inputs: ControlInputs) -> None:
        """Remember the export settings to put back, while there are any to keep.

        Nothing is adopted while the switch holds the export off, since what the
        device reports then is our own write and adopting it would lose the setting
        the switch has to put back. Any other reading is the inverter's own, so
        raising the cap in the EcoFlow app - an installer lifting an export limit,
        say - is picked up on the next poll.

        The cap kept is the configured one, never the effective one: the two differ
        once the safety rules derate the export, and restoring the effective cap
        would write the derating in for good. A mode the switch cannot restore, such
        as the percentage limit, is not adopted either.
        """
        if self._grid_feed_stopped:
            return
        mode = inputs.grid_feed_mode
        power = _configured_feed_cap(inputs)
        if (
            not isinstance(mode, GridFeedMode)
            or not mode.switchable
            or power is None
            or not _allows_export(mode, power)
        ):
            return

        updated = {"mode": mode.register_value, "power": int(power)}
        if updated != self._grid_feed_restore:
            _LOGGER.debug("Grid feed settings to restore are now %s", updated)
        self._grid_feed_restore = updated

    def _control_power_ceiling(
        self, feature: ControlFeature, *, live: bool = True
    ) -> float:
        """Return the lowest ceiling that applies to *feature*.

        Without *live*, the inverter capacity is left out: it moves with the
        battery from poll to poll, so it caps what is sent but not what can be set.

        Nothing that passes the inverter can exceed its AC rating, and a ceiling the
        firmware publishes caps it further. Import from Grid targets the meter, which
        the house adds to, so the configured grid connection bounds it instead. The
        battery modes are bounded by the battery's size instead: the
        inverter's charge and discharge limit registers report the limit set in the
        EcoFlow app, which Modbus control ignores, so honouring them would cap the
        user below what the hardware accepts.
        """
        definition = CONTROL_FEATURES[feature]
        ceilings = [float(CONTROL_POWER_FALLBACK_MAX)]

        if definition.limit_key is not None and (
            limit := self._inputs.value(definition.limit_key)
        ):
            ceilings.append(float(limit))
        # Zero means it was not configured, e.g. no battery count, which bounds nothing.
        if definition.config_limit_key is not None and (
            limit := self._limits.get(definition.config_limit_key)
        ):
            ceilings.append(float(limit))
        # Power that has to pass the inverter's DC to AC stage cannot exceed it. Zero
        # or missing means the firmware did not report it, which bounds nothing.
        if (
            live
            and definition.capacity_key is not None
            and (capacity := self._inputs.value(definition.capacity_key))
        ):
            ceilings.append(float(capacity))
        if definition.bounded_by_rating and (
            rated := self._inputs.inverter_rated_power
        ):
            ceilings.append(float(rated))
        # The export cap only binds in the feed mode that applies it. One too small to
        # keep the margin under bounds nothing here, so a Solar Export Limit set while
        # the export is off is not lowered for good; the command handles that case.
        if (
            feature is ControlFeature.EXPORT_SOLAR_FIRST
            and (limit := _device_export_limit(self._inputs))
            and limit > SOLAR_EXPORT_CAP_MARGIN_W
        ):
            ceilings.append(limit)

        return min(ceilings)

    def _clamp_power(
        self, watts: float, feature: ControlFeature, *, live: bool = True
    ) -> float:
        """Clamp a magnitude to zero and the inverter's own ceiling for *feature*."""
        ceiling = self._control_power_ceiling(feature, live=live)
        return max(0.0, min(float(watts), ceiling))

    def _update_guards(self, inputs: ControlInputs) -> None:
        """Latch both guards, each releasing well clear of where it engaged.

        A ceiling of 100 and a floor of 0 mean the guard is off, so an untouched
        install never takes control away from the app.
        """
        soc = inputs.battery_soc
        if soc is None:
            return
        soc = float(soc)

        if self._charge_limit_soc >= 100.0:
            self._charge_guard = False
        elif soc >= self._charge_limit_soc:
            self._charge_guard = True
        elif soc <= self._charge_limit_soc - GUARD_SOC_HYSTERESIS:
            self._charge_guard = False

        if self._battery_reserve_soc <= 0.0:
            self._reserve_guard = False
        elif soc <= self._battery_reserve_soc:
            self._reserve_guard = True
        elif soc >= self._battery_reserve_soc + GUARD_SOC_HYSTERESIS:
            self._reserve_guard = False

        if not self._charge_guard or soc <= self._charge_limit_soc - GUARD_RETURN_SOC:
            self._charge_stopped = False
        elif soc >= self._charge_limit_soc:
            self._charge_stopped = True
        if (
            not self._reserve_guard
            or soc >= self._battery_reserve_soc + GUARD_RETURN_SOC
        ):
            self._reserve_stopped = False
        elif soc <= self._battery_reserve_soc:
            self._reserve_stopped = True

        # Charging stops at the reserve itself, where the reserve guard's floor
        # takes over, as the app does. The Charge Limit outranks it.
        # A native reserve charges up to itself in the inverter, as the app's does.
        app_reserve = inputs.min_soc_limit
        self._app_reserve_charges = (
            not self._reserve_native
            and app_reserve is not None
            and float(app_reserve) > soc
        )
        # In Automatic, an app reserve at or above ours is reached by the inverter
        # itself, which the reserve guard leaves it to; a manual command outranks
        # the app's reserve, so the integration still charges under one.
        inverter_charges = (
            self._feature is ControlFeature.AUTOMATIC
            and app_reserve is not None
            and float(app_reserve) >= self._battery_reserve_soc
        )
        self._reserve_charging = (
            (self._reserve_charge or self._app_reserve_charges)
            and not self._reserve_native
            and not self._charge_guard
            and not inverter_charges
            and soc < self._battery_reserve_soc
        )

    def _follow_native_reserve(self, inputs: ControlInputs) -> None:
        """Take a native reserve from the inverter, where the app may also change it."""
        if not self._reserve_native:
            return
        if (reserve := inputs.min_soc_limit) is None:
            return
        if float(reserve) == self._battery_reserve_soc:
            return
        _LOGGER.debug(
            "Battery Reserve follows the inverter's: %s%% -> %s%%",
            self._battery_reserve_soc,
            reserve,
        )
        self._update_limits(self._charge_limit_soc, float(reserve))

    def _natural_battery_power(self, inputs: ControlInputs) -> float | None:
        """Estimate the battery power the inverter would reach without us.

        The guard logic hands control back when natural power flows the way the guard
        allows, so this must reconstruct that natural point whether the device is
        following us or running its own self-consumption. Measuring it on the grid
        side is preferred because it carries the conversion losses the panels do not.
        """
        from_grid_side = self._natural_from_grid_side(inputs)
        if from_grid_side is not None:
            return from_grid_side
        return self._natural_from_solar_side(inputs)

    def _natural_from_grid_side(self, inputs: ControlInputs) -> float | None:
        """Return the natural battery power read from the battery and the grid."""
        battery, grid = inputs.battery_power, inputs.grid_power
        if battery is None or grid is None:
            return None
        return float(battery) - float(grid)

    def _natural_from_solar_side(self, inputs: ControlInputs) -> float | None:
        """Return the natural battery power read from the solar and the house."""
        solar, house = inputs.solar_power, inputs.house_power
        if solar is None or house is None:
            return None
        return float(solar) - float(house)

    def _one_way_automatic(
        self,
        inputs: ControlInputs,
        forbidden: frozenset[Way],
        latched: frozenset[Way],
        blocked: ControlStatus,
    ) -> Decision:
        """Reproduce Automatic on the battery setpoint, the allowed way only.

        The battery setpoint is a target and zero means no limit, so no single value
        says "do not charge, but discharge freely". We therefore clamp the natural
        battery power to the allowed direction.

        *latched* are the ways the guards on forbid, which decide when the
        inverter is left to run itself; *forbidden* are those the battery is at the
        limit of, which are clamped. Inside a guard's band nothing is clamped.
        """
        self._one_way_ran = True
        if latched != self._handback_for:
            self._handback = GuardHandback()
            self._handback_for = latched
        natural = self._natural_battery_power(inputs)
        if natural is None:
            self._handback.take_back(dt.now())
            return self._hold(inputs, blocked)

        tracks = self._traits.guard_tracks_setpoints
        if not tracks:
            # The two sides of the balance agree in a frame that balances, which the
            # device does not always publish. Where they disagree, believe the smaller
            # surplus. That hands back sooner under a charge limit, where holding draws
            # from the grid, and later under a reserve, where handing back drains the
            # battery below it.
            from_grid_side = self._natural_from_grid_side(inputs)
            from_solar_side = self._natural_from_solar_side(inputs)
            if from_grid_side is not None and from_solar_side is not None:
                natural = min(from_grid_side, from_solar_side)

        if self._advance_handback(natural, latched):
            return Decision(ControlFeature.AUTOMATIC, 0.0, blocked, bypass_dwell=True)

        if not tracks:
            if not forbidden:
                # Holding is all these can do, and inside the band nothing needs it.
                return Decision(
                    ControlFeature.AUTOMATIC, 0.0, blocked, bypass_dwell=True
                )
            return self._hold(inputs, blocked)

        if CHARGE in forbidden:
            natural = min(natural, 0.0)
        if DISCHARGE in forbidden:
            natural = max(natural, 0.0)

        if natural == 0.0:
            return self._hold(inputs, blocked)

        # Never import from the grid while the battery can cover the demand.
        if natural > 0:
            feature = ControlFeature.CHARGE_BATTERY
            watts = float(math.floor(natural))
        else:
            feature = ControlFeature.DISCHARGE_BATTERY
            watts = float(math.ceil(-natural))

        # Small changes wait for the battery to settle, and tiny ones that only
        # export a little are skipped.
        held = self._commanded_power
        slack = watts - held if natural > 0 else held - watts
        if self._commanded_feature is feature and (
            0.0 <= slack < GUARD_TRACKING_STEP_W
            or (abs(slack) < POWER_TOLERANCE_W and not self._battery_settled(inputs))
        ):
            watts = held

        if watts <= 0.0:
            return self._hold(inputs, blocked)
        return Decision(
            feature, self._clamp_power(watts, feature), blocked, bypass_dwell=True
        )

    def _battery_settled(self, inputs: ControlInputs) -> bool:
        """Return whether the battery has reached the current setpoint.

        Some inverters start over on every new setpoint, so correcting before the
        battery gets there can keep it from ever arriving. After GUARD_SETTLE_S we
        correct anyway.
        """
        definition = self._definition(self._commanded_feature)
        measured = (
            inputs.value(definition.measure_key) if definition.measure_key else None
        )
        if measured is not None:
            target = self._commanded_power * definition.sign
            off_by = abs(float(measured) - target)
            close_enough = max(
                GUARD_TRACKING_STEP_W, abs(target) * POWER_TOLERANCE_FRACTION
            )
            # A battery that has not moved yet can already look close to a slightly
            # changed setpoint.
            off_from_previous = (
                abs(float(measured) - self._retuned_from * definition.sign)
                if self._retuned_from is not None
                else None
            )
            if off_by <= close_enough and (
                off_from_previous is None or off_by < off_from_previous
            ):
                return True
        return not self._control_written_within(GUARD_SETTLE_S)

    def _advance_handback(self, natural: float, forbidden: frozenset[Way]) -> bool:
        """Advance the hand-back by one poll; return whether the inverter runs itself.

        Under a charge limit, a house that clearly uses more than the solar can only
        be served by discharging, which the limit allows. The inverter does that by
        itself and faster than we can, so after a while we let it. The same goes for
        a clear surplus above the battery reserve.
        """
        handback = self._handback
        now = dt.now()
        if CHARGE in forbidden and DISCHARGE in forbidden:
            handback.take_back(now)
            return False

        allowed = -1.0 if CHARGE in forbidden else 1.0
        wanted = natural * allowed

        if not self._traits.guard_tracks_setpoints:
            if handback.phase is HandbackPhase.HANDED_BACK:
                if (
                    handback.elapsed_s(now) >= GUARD_SETTLE_S
                    and wanted <= -GUARD_DIRECT_HANDBACK_W
                ):
                    handback.take_back(now)
                    return False
                return True

            if self._control_written_within(GUARD_SETTLE_S):
                return False

            if wanted > GUARD_DIRECT_HANDBACK_W:
                handback.enter(HandbackPhase.HANDED_BACK, now)
                return True
            return False

        match handback.phase:
            case HandbackPhase.TRACKING:
                if wanted > GUARD_HANDBACK_W:
                    handback.enter(HandbackPhase.PENDING, now)
                return False
            case HandbackPhase.PENDING:
                if wanted <= GUARD_HANDBACK_W:
                    handback.enter(HandbackPhase.TRACKING, now)
                    return False
                if handback.elapsed_s(now) < handback.wait_s:
                    return False
                handback.enter(HandbackPhase.HANDED_BACK, now)
                return True
            case HandbackPhase.HANDED_BACK:
                if wanted < GUARD_POWER_DEADBAND_W:
                    handback.take_back(now)
                    return False
                return True

    def _observe_device(self, inputs: ControlInputs) -> None:
        """Take in what the inverter reports about itself, once per poll."""
        report = self._report = DeviceReport.from_words(
            inputs.system_modes, inputs.system_state_2
        )
        self._fault_polls = self._fault_polls + 1 if report and report.fault else 0

    def _stepped_aside(self) -> ControlStatus | None:
        """Return why control leaves the inverter to itself now, if it does.

        Off-grid the inverter powers the house during an outage, without its battery
        no battery command can work, and with readings that contradict each other
        nothing can be decided from them; either way it knows best.
        """
        active = self._checks.active
        return active.status if active else None

    def _check_followed(self) -> None:
        """Send the command again if the inverter does not report following it.

        A restart, a firmware hiccup or Modbus mode toggled in the installer app
        leaves the inverter in its default self-consumption without telling us,
        while the heartbeat writes keep succeeding.
        """
        report = self._report
        if report is None or not self.in_control:
            return
        followed = report.manual and report.method is self.method
        if followed:
            self._follow_proven = True
        if not self._follow_proven:
            return
        if followed or self._control_written_within(FOLLOW_GRACE_S):
            if followed:
                self._not_followed_polls = 0
                self._resends = 0
                self._not_accepted = False
            return
        self._not_followed_polls += 1
        if self._not_followed_polls < CONTROL_STATUS_DAMPING_POLLS:
            return
        self._not_followed_polls = 0
        if self._resends < FOLLOW_RESENDS:
            self._resends += 1
            _LOGGER.info(
                "The inverter reports method %s and Modbus mode %s instead of %s; "
                "sending the command again",
                report.method,
                report.manual,
                self.method,
            )
            self._control_stale = True
            return
        self._not_accepted = True

    def _charge_to_reserve(self) -> Decision | None:
        """Charge from the grid towards the reserve, whatever mode is selected.

        At the Charge Battery power, so that power is prepared in one place. None
        when it is zero, which leaves the reserve as a floor only.
        """
        feature = ControlFeature.CHARGE_BATTERY
        power = self._clamp_power(self.feature_power(feature), feature)
        if power <= 0.0:
            return None
        self._stopped = None
        return Decision(
            feature, power, ControlStatus.CHARGING_TO_RESERVE, bypass_dwell=True
        )

    def _hold(self, inputs: ControlInputs, blocked: ControlStatus | None) -> Decision:
        """Hold the battery, unless holding it could only limit solar.

        A full battery cannot charge, so a battery limit set against a surplus
        forbids nothing the inverter could do anyway and leaves limiting the
        solar as its only way to balance. Stepping aside is safe because anything
        short of a clear surplus counts as a draw, so the hold is back before the
        house can reach the battery.

        A native Battery Hold holds it with the battery power switch instead of
        the setpoint.
        """
        # A guard's hold goes out at once, a hold the mode asks for after the dwell.
        urgent = blocked is not None
        soc = inputs.battery_soc
        surplus = self._natural_battery_power(inputs) or 0.0
        if (
            soc is not None
            and float(soc) >= BATTERY_FULL_SOC
            and surplus > GUARD_POWER_DEADBAND_W
        ):
            return Decision(ControlFeature.AUTOMATIC, 0.0, blocked, bypass_dwell=urgent)
        if self._battery_switch:
            return self._switch_hold(blocked, urgent)
        return Decision(
            ControlFeature.HOLD_BATTERY, HOLD_SETPOINT_W, blocked, bypass_dwell=urgent
        )

    @staticmethod
    def _switch_hold(status: ControlStatus | None, bypass_dwell: bool) -> Decision:
        """Hold the battery with the battery power switch, the setpoint released."""
        return Decision(
            ControlFeature.HOLD_BATTERY,
            0.0,
            status,
            bypass_dwell=bypass_dwell,
            switch=BatterySwitch.HOLD,
        )

    def _desired_command(self, inputs: ControlInputs) -> Decision:
        """Decide what to send for the selected mode; plans.py says what each runs."""
        if self._mode_state.feature is not self._feature or not self._enabled:
            self._mode_state = ModeState(self._feature)
            self._stopped = None
        if not self._enabled:
            return Decision(ControlFeature.AUTOMATIC, 0.0)
        if (aside := self._stepped_aside()) is not None:
            return Decision(ControlFeature.AUTOMATIC, 0.0, aside, bypass_dwell=True)
        if self._reserve_charging and (decision := self._charge_to_reserve()):
            return decision

        mode = self._mode_state.mode
        power = self._mode_power(inputs)
        surplus = self._natural_battery_power(inputs)
        step = self._choose_step(mode, inputs, surplus, power)
        return self._carry_out(mode, step, surplus, power, inputs)

    def _choose_step(
        self,
        mode: Mode,
        inputs: ControlInputs,
        surplus: float | None,
        limit: float | None,
    ) -> Step:
        if not mode.adapts:
            return mode.deficit
        soc = inputs.battery_soc
        return self._mode_state.choose(
            surplus,
            limit,
            dt.now(),
            GUARD_POWER_DEADBAND_W,
            battery_full=soc is not None and float(soc) >= BATTERY_FULL_SOC,
        )

    def _carry_out(
        self,
        mode: Mode,
        step: Step,
        surplus: float | None,
        power: float | None,
        inputs: ControlInputs,
    ) -> Decision:
        """Send *step*, holding the battery wherever it would move a forbidden way."""
        command = step.command
        latched = self._forbidden_ways(step)
        forbidden = self._stopping_now(latched, step)
        guard = self._engaged_guard(step)

        if command is ControlFeature.AUTOMATIC and guard is not None:
            # The inverter has no Automatic that only goes one way, so under a guard
            # it is reproduced on the battery setpoint. That rewrites the setpoint as
            # the house changes, which a guard near its limit can afford but a mode
            # running all day cannot, so a step's own never holds instead, below.
            self._stopped = None
            return self._one_way_automatic(
                inputs, frozenset(forbidden), frozenset(latched), guard
            )

        if command is ControlFeature.HOLD_BATTERY:
            self._stopped = None
            if not mode.adapts:
                return self._hold(inputs, None)
            if self._battery_switch:
                return self._switch_hold(guard or step.status, True)
            return Decision(
                command, HOLD_SETPOINT_W, guard or step.status, bypass_dwell=True
            )

        power = power or 0.0
        if power <= 0.0 and command in (
            ControlFeature.CHARGE_BATTERY,
            ControlFeature.DISCHARGE_BATTERY,
        ):
            # The inverter reads a zero battery setpoint as no limit at all and runs
            # itself, guards or not.
            self._stopped = None
            return self._hold(inputs, None)

        way = self._forbidden_way_moved(step, surplus, power, forbidden)
        if (
            way is CHARGE
            and not self._charge_guard
            and self._grid_cannot_take(inputs, surplus)
        ):
            # A step's own never only keeps a surplus for the grid, so it gives way
            # where holding could only curtail solar. A guard never does.
            way = None
        self._stopped = None if way is None else (step, way)
        if way is not None:
            # A command is stopped, never turned around.
            return self._hold(inputs, forbidden[way] or ControlStatus.ACTIVE)

        if command is ControlFeature.AUTOMATIC:
            status = ControlStatus.AUTOMATIC if mode.adapts else None
            return Decision(command, 0.0, status, bypass_dwell=mode.adapts)
        status = (guard or ControlStatus.ACTIVE) if mode.adapts else None
        return Decision(command, power, status, bypass_dwell=mode.adapts)

    def _forbidden_ways(self, step: Step) -> dict[Way, ControlStatus | None]:
        """Return the ways the battery may not move, each with the status to show."""
        forbidden: dict[Way, ControlStatus | None] = {}
        if step.never is not None:
            forbidden[step.never] = step.status
        if self._charge_guard:
            forbidden[CHARGE] = ControlStatus.CHARGE_LIMIT_REACHED
        if self._reserve_guards(step):
            forbidden[DISCHARGE] = ControlStatus.RESERVE_REACHED
        return forbidden

    def _stopping_now(
        self, forbidden: dict[Way, ControlStatus | None], step: Step
    ) -> dict[Way, ControlStatus | None]:
        """Return the forbidden ways the battery may not move in right now.

        A step's own never always applies; a guard's only once the battery is at
        its limit (see _at_limit).
        """
        return {
            way: status
            for way, status in forbidden.items()
            if way == step.never or self._at_limit(way)
        }

    def _at_limit(self, way: Way) -> bool:
        """Return whether the battery is stopped at the limit of the guard on *way*.

        A guard stays on until the battery has moved well clear of its limit, so
        that it does not engage and release with every percent. In between, the
        battery may still move back towards the limit: a battery that charged a
        little above the reserve can use that again, and one that discharged a
        little below the charge limit can refill. Once stopped at the limit, it
        only may again after moving GUARD_RETURN_SOC away, so a state of charge
        flickering by a percent does not charge and discharge it in turn.
        """
        return self._charge_stopped if way is CHARGE else self._reserve_stopped

    def _reserve_guards(self, step: Step) -> bool:
        """Return whether the reserve guard has to hold *step* back.

        A native reserve is the inverter's to keep while it runs itself, which it
        does faster and even with Home Assistant down. So is an emulated one once
        the battery is at the backup reserve set in the app, which the inverter keeps
        the same way. A manual command outranks it there, as a hold outranks the
        reserve on the PowerOcean Plus, so the guard still keeps it under one.
        """
        if not self._reserve_guard:
            return False
        if step.command is not ControlFeature.AUTOMATIC:
            return True
        return not (self._reserve_native or self._at_app_reserve())

    def _at_app_reserve(self) -> bool:
        """Return whether the battery is at the backup reserve set in the app.

        The guard being on means the battery is at or below the Battery Reserve, so
        with the app's reserve at or above it, it is at the app's too. Judged on the
        two reserves rather than the state of charge, so it lasts as long as the
        guard does instead of turning with each percent. An app reserve below ours
        is no help: the inverter would discharge past ours to reach it.

        Not while the Charge Limit is on too: Automatic is then reproduced on the
        battery setpoint, and a commanded discharge outranks the app's reserve.
        """
        if self._charge_guard:
            return False
        app_reserve = self._inputs.min_soc_limit
        return app_reserve is not None and self._battery_reserve_soc <= float(
            app_reserve
        )

    def _grid_cannot_take(self, inputs: ControlInputs, surplus: float | None) -> bool:
        """Return whether holding the battery would export more than the device lets
        out, with the same margin Export Solar First keeps under the cap."""
        device_limit = _device_export_limit(inputs)
        if surplus is None or device_limit is None:
            return False
        return surplus > device_limit - SOLAR_EXPORT_CAP_MARGIN_W

    def _mode_power(self, inputs: ControlInputs) -> float | None:
        """Return the selected mode's power, which an adapting mode uses as its limit.

        None for a mode without one, or for Export Solar First while the device
        exports nothing.
        """
        if self._feature is ControlFeature.EXPORT_SOLAR_FIRST:
            return self._solar_export_target(inputs)
        if CONTROL_FEATURES[self._feature].has_power:
            return self._clamp_power(self.feature_power(self._feature), self._feature)
        return None

    def _engaged_guard(self, step: Step) -> ControlStatus | None:
        """Return the guard that is on for *step*, the Charge Limit first."""
        if self._charge_guard:
            return ControlStatus.CHARGE_LIMIT_REACHED
        if self._reserve_guards(step):
            return ControlStatus.RESERVE_REACHED
        return None

    def _forbidden_way_moved(
        self,
        step: Step,
        surplus: float | None,
        power: float,
        forbidden: dict[Way, ControlStatus | None],
    ) -> Way | None:
        """Return the forbidden way *step* would move the battery, if any."""
        battery = battery_power(step.command, surplus, power)
        if battery is None:
            return next((way for way in (CHARGE, DISCHARGE) if way in forbidden), None)
        for way, watts in ((CHARGE, battery), (DISCHARGE, -battery)):
            if way not in forbidden:
                continue
            # Automatic, Export and Import move the battery with the surplus, so near
            # their turning point they would be stopped and released every poll.
            # Stopped from the first watt, they are released only once clearly clear.
            if self._stopped == (step, way):
                if watts > -GUARD_POWER_DEADBAND_W:
                    return way
            elif watts > 0.0:
                return way
        return None

    def _solar_export_target(self, inputs: ControlInputs) -> float | None:
        """Return the export to hold the meter at, or None if there is none.

        The Solar Export Limit, kept just under the device's cap when it is set at
        it. None when the device exports nothing, such as with the Grid Feed-in
        switch off, or when its cap cannot be told.
        """
        device_limit = _device_export_limit(inputs)
        if device_limit is None or device_limit <= SOLAR_EXPORT_CAP_MARGIN_W:
            return None
        feature = ControlFeature.EXPORT_SOLAR_FIRST
        return min(
            self._clamp_power(self.feature_power(feature), feature),
            device_limit - SOLAR_EXPORT_CAP_MARGIN_W,
        )

    def _control_written_within(self, seconds: float) -> bool:
        """Return whether the last command went out less than *seconds* ago."""
        if self._last_control_write_time is None:
            return False
        age = (dt.now() - self._last_control_write_time).total_seconds()
        return age < seconds

    def _reset_deviation(self) -> None:
        """Forget how the last command was going; a new one starts from nothing."""
        self._deviation = ControlStatus.ACTIVE
        self._deviation_candidate = None
        self._deviation_polls = 0

    def _update_deviation(self, inputs: ControlInputs) -> None:
        """Judge the commanded setpoint, ignoring a miss that passes in a poll or two.

        A load switching on pulls the measurement well outside tolerance until the
        battery takes the step up, which is the system working rather than failing.
        """
        definition = self._definition(self._commanded_feature)
        # A switch hold is judged too: its target is 0 W on the battery, once the
        # switch has gone out.
        if not definition.commands_power and (
            self._commanded_switch is BatterySwitch.ALLOW or self._switch_unsent()
        ):
            self._reset_deviation()
            return

        measured = (
            inputs.value(definition.measure_key)
            if definition.measure_key is not None
            else None
        )
        target = self._commanded_power * definition.sign
        inverter_floor = float(inputs.min_soc_limit or 0.0)
        state = deviation_state(
            signed_target=target,
            measured=None if measured is None else float(measured),
            soc=None if (soc := inputs.battery_soc) is None else float(soc),
            min_soc=max(inverter_floor, self._battery_reserve_soc),
            battery=None
            if (battery := inputs.battery_power) is None
            else float(battery),
            exporting_at_limit=self._exporting_at_limit(inputs),
        )

        if state is ControlStatus.ACTIVE:
            self._reset_deviation()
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

    def _watch_switch(self, inputs: ControlInputs) -> None:
        """Notice an inverter that ignores the battery power switch.

        It runs self-consumption under the hold, so the battery covers the house's
        net demand. One that holds loosely, letting a load step or a few tens of
        watts through (#275), or winds down into the hold (#276), leaves nearly all
        of it to the grid. Only a settled hold the inverter reports following is
        judged, and the time adds up across holds.
        """
        report = self._report
        if (
            self._commanded_switch is not BatterySwitch.HOLD
            or self._switch_unsent()
            or self._control_stale
            or self._turning_around()
            or self._control_written_within(FOLLOW_GRACE_S)
            or (self._follow_proven and report is not None and not report.manual)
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

    def _exporting_at_limit(self, inputs: ControlInputs) -> bool:
        """Return whether the grid takes all the export the device lets out."""
        limit = _device_export_limit(inputs)
        if limit is None or math.isinf(limit) or inputs.grid_power is None:
            return False
        return -float(inputs.grid_power) >= limit - POWER_TOLERANCE_W

    def _turning_around(self) -> bool:
        """Return whether the current command is too new to call it overruled."""
        if self._retargeted_at is None:
            return False
        age = (dt.now() - self._retargeted_at).total_seconds()
        return age < GUARD_SETTLE_S

    async def async_poll(self, data: Mapping[str, Any]) -> None:
        """Run from a poll, where a write failure must not stop the read."""
        # Before anything that may return early, so they run whoever is in control.
        self._checks.run(data, dt.now())
        self._track_grid_feed_restore(ControlInputs.from_mapping(data))
        try:
            if self._release_pending and not self._test_running:
                await self._async_release_switch()
            await self.async_apply(data, notify=False)
        except HomeAssistantError as err:
            _LOGGER.debug("Could not apply %s this poll: %r", self._feature, err)

    async def async_apply(
        self,
        data: Mapping[str, Any] | None = None,
        *,
        notify: bool = True,
        force: bool = False,
    ) -> None:
        """Send what the mode and guards add up to, if it differs from the last send."""
        if self._test_running:
            if notify:
                self._on_update()
            return
        # Only a poll brings data; a user action re-applies the last poll's.
        polled = data is not None
        if data is not None:
            self._inputs = ControlInputs.from_mapping(data)
        inputs = self._inputs
        self._expire_command()
        if polled:
            self._observe_device(inputs)
        self._follow_native_reserve(inputs)
        if not self._checks.suspect:
            self._update_guards(inputs)

        # A lapsed window hands the inverter back to its app settings, so the command
        # is sent again rather than assumed to have survived.
        if self._enabled and not self.in_control:
            self._control_stale = True

        self._one_way_ran = False
        decision = self._desired_command(inputs)
        if not self._one_way_ran:
            self._handback = GuardHandback()
            self._handback_for = frozenset()
        feature, power, switch = decision.feature, decision.power, decision.switch
        changed = (feature, round(power), switch) != (
            self._commanded_feature,
            round(self._commanded_power),
            self._commanded_switch,
        )

        if (
            changed
            and not force
            and not decision.bypass_dwell
            and not self._control_stale
            and self._control_written_within(MIN_CONTROL_DWELL_S)
        ):
            if notify:
                self._on_update()
            return

        try:
            if changed or self._control_stale:
                await self._async_send_control(feature, power, switch)
            elif self._switch_unsent():
                await self._async_send_waiting_switch()
            # Committed only once the inverter has been told: recording a command the
            # write never delivered would look settled and never be retried.
            retargeted = (
                feature is not self._commanded_feature
                or switch is not self._commanded_switch
            )
            if retargeted:
                self._retargeted_at = dt.now()
                # A new command gets its own resends.
                self._resends = 0
                self._not_accepted = False
            if changed:
                self._retuned_from = None if retargeted else self._commanded_power
            self._commanded_feature = feature
            self._commanded_power = power
            self._commanded_switch = switch
            self._command_status = decision.status
            # A guard changes its power nearly every poll, and judging each new value
            # from scratch would hide a battery that never catches up.
            if retargeted or (changed and decision.status is None):
                self._reset_deviation()
            self._update_deviation(inputs)
            if polled:
                self._check_followed()
                self._watch_switch(inputs)
        finally:
            if notify:
                self._on_update()

    def _expire_command(self) -> None:
        """Return to automatic once a command's time runs out, leaving the limits."""
        if self._expires_at is None or dt.now() < self._expires_at:
            return
        _LOGGER.debug(
            "The %s command was not renewed in time, returning to automatic",
            self._feature,
        )
        expired = self._feature
        self._feature = ControlFeature.AUTOMATIC
        self._handback = GuardHandback()
        self._expires_at = None
        self._on_command_expired(expired)

    def _definition(self, feature: ControlFeature) -> ControlFeatureDef:
        """Return what *feature* sends on this model."""
        if self._battery_switch and feature is ControlFeature.HOLD_BATTERY:
            return SWITCH_HOLD
        return CONTROL_FEATURES[feature]

    def _compose_control_command(
        self,
        feature: ControlFeature | None = None,
        switch: BatterySwitch | None = None,
    ) -> int:
        """Build the control word for *feature* and *switch*, the commanded by default.

        System control command (40534)
        """
        if feature is None:
            feature = self._commanded_feature
        if switch is None:
            switch = self._commanded_switch
        method = self._definition(feature).method.command_value
        word = (method & CONTROL_COMMAND_METHOD_MASK) << CONTROL_COMMAND_METHOD_SHIFT
        if self._battery_saver:
            word |= 1 << CONTROL_COMMAND_BATTERY_SAVER_BIT
        word |= (switch & CONTROL_COMMAND_SWITCH_MASK) << CONTROL_COMMAND_SWITCH_SHIFT
        return word

    async def _async_send_control(
        self,
        feature: ControlFeature,
        power: float,
        switch: BatterySwitch = BatterySwitch.ALLOW,
    ) -> None:
        """Send *feature* at *power* with *switch*, as a few control words in order.

        A setpoint goes out before its method, so the method never acts on a stale
        one, and is released only once the method no longer acts on it. Measured on
        a PowerOcean Plus, a battery power switch is ignored in the same word as a new
        method, so it follows in a word of its own; it outlives the heartbeat, and
        lifting it under a battery setpoint overshot 5 kW, so it is lifted on the
        default method, which a switch hold runs. A word the inverter already has
        is not sent again, unless control went stale.
        """
        if not self._modbus_client.reachable:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_connected"
            )

        definition = self._definition(feature)
        if definition.commands_power or switch is not BatterySwitch.ALLOW:
            await self._async_require_control_authority()
        if (
            self._commanded_switch is not BatterySwitch.ALLOW
            and switch is not self._commanded_switch
        ):
            await self._async_write_new_word(self._default_word())

        method_word = self._compose_control_command(feature, BatterySwitch.ALLOW)
        if definition.commands_power:
            await self._async_write_setpoint(feature, power)
            await self._async_write_new_word(method_word)
        else:
            await self._async_write_new_word(method_word)
            await self._async_clear_setpoint(self._commanded_feature)
        # Right after a method change the switch would be ignored; a later poll
        # sends it.
        if switch is not BatterySwitch.ALLOW and self._switch_may_follow():
            await self._async_write_new_word(
                self._compose_control_command(feature, switch)
            )
        self._note_control_written()

    def _switch_may_follow(self) -> bool:
        """Return whether the method has run long enough to take a switch."""
        if self._method_changed_at is None:
            return True
        age = (dt.now() - self._method_changed_at).total_seconds()
        return age >= SWITCH_AFTER_METHOD_S

    def _switch_unsent(self) -> bool:
        """Return whether the commanded switch still waits to be written."""
        return (
            self._commanded_switch is not BatterySwitch.ALLOW
            and _switch_of(self._written_word) is not self._commanded_switch
        )

    async def _async_send_waiting_switch(self) -> None:
        """Send the switch a method change held back, once the method has settled."""
        if not self._switch_may_follow():
            return
        await self._async_require_control_authority()
        await self._async_write_new_word(
            self._compose_control_command(
                self._commanded_feature, self._commanded_switch
            )
        )
        self._note_control_written()

    async def _async_write_new_word(self, value: int) -> None:
        """Write a control word, unless the inverter already has it."""
        if value != self._written_word or self._control_stale:
            await self._async_write_control_word(value)

    def _default_word(self) -> int:
        """Return the control word for the default method with no switch."""
        return self._compose_control_command(
            ControlFeature.AUTOMATIC, BatterySwitch.ALLOW
        )

    async def _async_release_switch(self) -> None:
        """Let the battery move both ways again, on the default method.

        The inverter keeps a switch after the heartbeat lapses, even under the app,
        so it is never left to the lapse. With Modbus Control on it is lifted under
        a heartbeat: on a PowerOcean Plus a lift written without one let the battery
        charge again but not discharge. Giving up control lifts it before the
        heartbeat stops. Control is never taken only to lift: a lift left over with
        Modbus Control off, after a failed one, goes out without a heartbeat. A lift
        that fails is tried again at every poll until one succeeds.
        """
        if self._commanded_switch is BatterySwitch.ALLOW and not self._release_pending:
            return
        word = self._default_word()
        failure: object = "not connected"
        if self._modbus_client.reachable:
            failure = "the heartbeat was refused"
            try:
                if not self._enabled or await self._heartbeat.async_ensure_fresh():
                    await self._async_write_control_word(word)
                    failure = None
            except HomeAssistantError as err:
                failure = err
            if failure is None:
                self._commanded_switch = BatterySwitch.ALLOW
                # The inverter is on the default method now, whatever was commanded.
                if self._enabled:
                    self._control_stale = True
                return
        if not self._release_pending:
            _LOGGER.warning(
                "Could not release the battery power switch (0x%08X), "
                "trying again at the next poll: %s",
                word,
                failure,
            )
        self._release_pending = True

    async def _async_apply_control_command(self) -> None:
        """Write the control word once and refresh so the read-back shows it."""
        value = self._compose_control_command()
        if not self._modbus_client.reachable:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_connected"
            )

        # Battery saver applies on its own, like the LED brightness does. Only a
        # control method or switch needs the app locked out, so only they take
        # control.
        if (
            self._definition(self._commanded_feature).commands_power
            or self._commanded_switch is not BatterySwitch.ALLOW
        ):
            await self._async_require_control_authority()

        await self._async_write_control_word(value)
        self._note_control_written()
        self._on_update()
        await self._on_refresh()

    async def _async_clear_setpoint(self, feature: ControlFeature) -> None:
        """Release the limit feature left in its register.

        Selecting the default method does not undo a setpoint the inverter still
        holds, and zero is the value that means no limit to it.
        """
        if not self._definition(feature).commands_power:
            return
        await self._async_require_control_authority()
        await self._async_write_setpoint(feature, 0.0)

    async def _async_write_setpoint(
        self, feature: ControlFeature, watts: float
    ) -> None:
        """Write the register the feature's method acts on, with the feature's sign."""
        definition = CONTROL_FEATURES[feature]
        if definition.setpoint_key is None:
            return
        try:
            register = self._registers_by_key[definition.setpoint_key]
        except KeyError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="setpoint_not_mapped",
                translation_placeholders={
                    "setpoint": definition.setpoint_key,
                    "model": str(self._inverter_model),
                },
            ) from err
        value = round(watts) * definition.sign

        try:
            words = encode_register(value, RegisterType.INT32)
        except ValueError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="value_out_of_range",
                translation_placeholders={
                    "value": str(value),
                    "what": definition.setpoint_key,
                },
            ) from err

        await self._modbus_client.async_write(
            register.address, words, what=f"setpoint {value} W"
        )

    async def _async_write_control_word(self, value: int) -> None:
        """Write a control word, refusing one that reaches an unsafe bit."""
        if value & CONTROL_COMMAND_UNSAFE_BITS:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="unsafe_control_command",
                translation_placeholders={"value": f"0x{value:08X}"},
            )
        await self._modbus_client.async_write(
            CONTROL_COMMAND_REGISTER,
            encode_register(value, RegisterType.UINT32),
            what=f"control command 0x{value:08X}",
        )
        if self._written_word is not None and _method_of(value) != _method_of(
            self._written_word
        ):
            self._method_changed_at = dt.now()
        self._written_word = value
        # Whatever switch the inverter had, it now has the one written.
        self._release_pending = False

    def _note_control_written(self) -> None:
        """Record a command as delivered, so polling neither repeats nor drops it."""
        self._last_control_write_time = dt.now()
        self._control_stale = False


def _method_of(word: int) -> int:
    return (word >> CONTROL_COMMAND_METHOD_SHIFT) & CONTROL_COMMAND_METHOD_MASK


def _switch_of(word: int | None) -> BatterySwitch:
    if word is None:
        return BatterySwitch.ALLOW
    return BatterySwitch(
        (word >> CONTROL_COMMAND_SWITCH_SHIFT) & CONTROL_COMMAND_SWITCH_MASK
    )
