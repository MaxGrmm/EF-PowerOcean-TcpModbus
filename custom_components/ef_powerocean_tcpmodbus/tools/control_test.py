"""The control test, run from Home Assistant when the user asks for it.

It does what scripts/control_feature_scan.py does for the control methods: takes
control with the heartbeat, commands each method in each direction, watches what
the inverter does, and hands control back to the EcoFlow app. The decisions and the
report come from control_test_core, so a run here and a run of the script can be
compared. The checks that need someone watching the EcoFlow app, and the ones that
change device settings, stay in the script and show as not tested.

The other modes, from control_test_checks, check the battery power switch, the
grid import limit, the reserve register and the newer control interface. Each puts
back what it wrote: the default method, no switch, the reserve as found, and no
control point or battery limit that was not there before.

Nothing happens unless the run_control_test action is called with the
confirmation set. With Modbus Control on, the test takes over from the control manager,
which refuses every command while it runs and sends the selected mode again after.
It refuses to start only while another controller holds the inverter.

One run can take several modes, one after the other. Each makes a report of its own,
and the last finished report of each mode is kept across restarts.

The readings come from the coordinator's own polls, so the test adds writes but no
reads of its own, except for the newer control registers, which are not polled.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components import persistent_notification
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_integration
from homeassistant.util import dt

from ..const import (
    DOMAIN,
    EVENT_CONTROL_TEST_FINISHED,
    EVENT_CONTROL_TEST_STARTED,
    STORAGE_VERSION,
)
from ..heartbeat import Heartbeat
from ..modbus import (
    TRANSPORT_ERRORS,
    ModbusError,
    ModbusReadRejected,
    ModbusRejected,
)
from ..powerocean import control_test_checks as checks
from ..powerocean.const import (
    BATTERY_RESERVE_REGISTER_KEY,
    CONF_MAX_BATTERY_CHARGED_POWER,
    CONF_MAX_GRID_POWER,
    CONTROL_COMMAND_REGISTER,
    CONTROL_COMMAND_SWITCH_SHIFT,
    CONTROL_COMMAND_UNSAFE_BITS,
    CONTROL_STATUS_DAMPING_POLLS,
    SWITCH_AFTER_METHOD_S,
)
from ..powerocean.control_test_checks import (
    RUN_ORDER,
    CheckResult,
    CheckVerdict,
    ControlTestMode,
)
from ..powerocean.control_test_core import (
    CONTROL_SETTLE_S,
    CORE_TESTS,
    DEFAULT_TEST_POWER_W,
    HANDBACK_WAIT_S,
    MAX_TEST_POWER_W,
    MIN_TEST_POWER_W,
    REQUIRED_KEYS,
    RETURN_SETTLE_S,
    SETPOINT_KEYS,
    STATUS_BIT_WAIT_S,
    ControlTestReport,
    CoreTest,
    FeatureResult,
    Verdict,
    compose_control_word,
    conditions_of,
    judge,
    judge_modes,
    measure,
    plan_test,
    trace_sample,
)
from ..powerocean.models import (
    BatterySwitch,
    ControlMode,
    ControlStatus,
    GridMode,
    deviation_state,
)
from ..powerocean.registers import (
    NEW_CONTROL_REGISTERS,
    REGISTERS_BY_KEY,
    RegisterType,
    encode_register,
)
from ..powerocean.telemetry import decode_register
from . import device_id, device_page

if TYPE_CHECKING:
    from ..coordinator import EcoflowCoordinator

_LOGGER = logging.getLogger(__name__)

REPORT_DIRECTORY: Final = DOMAIN
RESERVE_ADDRESS: Final = REGISTERS_BY_KEY[BATTERY_RESERVE_REGISTER_KEY].address
WRITE_ATTEMPTS: Final = 3
WRITE_RETRY_S: Final = 1.0

# Parts of the script that need the app open or change settings.
SCRIPT_ONLY: Final = {
    "write_order": "not tested here; the integration writes high word first",
    "battery_saver_and_settings": "not tested here; needs the EcoFlow app open",
    "grid_feed_switch": "not tested here; it changes the export settings",
    "reserve_probe": "not tested here; run the script with --reserve-probe",
}


class ControlTestState(StrEnum):
    IDLE = "idle"
    # While it runs, the mode it is at.
    TESTING_METHODS = "testing_methods"
    TESTING_BATTERY_RESERVE = "testing_battery_reserve"
    TESTING_IMPORT_LIMIT = "testing_import_limit"
    TESTING_BATTERY_SWITCH = "testing_battery_switch"
    TESTING_NEW_CONTROL = "testing_new_control"
    DONE = "done"
    ABORTED = "aborted"
    FAILED = "failed"


@dataclass(frozen=True)
class Timing:
    """How long each wait lasts. Tests shorten them; the defaults match the script."""

    settle_s: float = CONTROL_SETTLE_S
    return_s: float = RETURN_SETTLE_S
    status_bit_s: float = STATUS_BIT_WAIT_S
    handback_s: float = HANDBACK_WAIT_S
    # Longest wait for one poll before the connection counts as lost. None for a
    # few poll intervals.
    frame_timeout_s: float | None = None
    phase_s: float = checks.PHASE_S
    phase_settle_s: float = checks.SETTLE_S
    import_s: float = checks.IMPORT_S
    import_ramp_s: float = checks.IMPORT_RAMP_S
    reserve_s: float = checks.RESERVE_S
    release_s: float = checks.RELEASE_S
    switch_after_method_s: float = SWITCH_AFTER_METHOD_S
    target_s: float = checks.TARGET_S
    target_ramp_s: float = checks.TARGET_RAMP_S


def control_test_store(
    hass: HomeAssistant, entry_id: str
) -> Store[dict[str, dict[str, Any]]]:
    """Return the store that keeps an entry's last report of each mode."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.control_tests")


class AbortTest(Exception):
    """Stop the run, hand control back, and report why."""


class ControlTest:
    """Runs the control test for one inverter, one run at a time."""

    def __init__(
        self,
        coordinator: EcoflowCoordinator,
        *,
        timing: Timing | None = None,
        heartbeat_factory: Callable[[], Heartbeat] | None = None,
    ) -> None:
        self._coordinator = coordinator
        self._timing = timing or Timing()
        self._heartbeat_factory = heartbeat_factory or (
            lambda: Heartbeat(
                coordinator.modbus_client,
                scan_interval_s=coordinator.scan_interval,
                # As the control manager's: a background task, so a run does not
                # hold up Home Assistant's startup or shutdown.
                start_task=coordinator.hass.async_create_background_task,
            )
        )
        self._task: asyncio.Task[dict[str, Any]] | None = None
        self._state = ControlTestState.IDLE
        self._step = ""
        self._progress = (0, 0)
        # The modes of the run, in order, and the reports it made so far.
        self._modes: list[ControlTestMode] = [ControlTestMode.METHODS]
        self._run_reports: list[ControlTestReport] = []
        # The last finished report of each mode.
        self._reports: dict[str, dict[str, Any]] = {}
        # What the other modes leave to undo, whatever ends the run.
        self._switch_set = False
        # Set once a switch was lifted without a heartbeat, which can leave the
        # battery charging but not discharging; only the clean lift clears it.
        self._needs_clean_lift = False
        self._reserve_original: int | None = None
        # Newer control registers written, with the values to try to put back.
        self._new_control_undo: dict[str, list[int]] = {}
        self._new_control_before: dict[str, list[int]] = {}
        # The sign that charges the battery, once a battery target was followed.
        self._battery_target_sign = 0
        self._started_at: datetime | None = None
        self._finished_at: datetime | None = None
        self._expected_end: datetime | None = None
        self._report: ControlTestReport | None = None
        self._report_path: str | None = None
        # Where the run's report is asked for, None for a new issue.
        self._share_at: str | None = None
        self._heartbeat: Heartbeat | None = None
        self._wrote = False
        self._loop_start = 0.0

    # ── State shown by the sensor and the diagnostics ─────────────────────────

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def state(self) -> ControlTestState:
        return self._state

    @property
    def finished_at(self) -> datetime | None:
        """Return when the last run ended, or None before that."""
        return None if self.running else self._finished_at

    @property
    def last_report(self) -> dict[str, Any] | None:
        return self._report.to_dict() if self._report else None

    @property
    def reports(self) -> dict[str, dict[str, Any]]:
        """Return the last finished report of each mode, from earlier runs too."""
        return self._reports

    @property
    def _store(self) -> Store[dict[str, dict[str, Any]]]:
        coordinator = self._coordinator
        return control_test_store(coordinator.hass, coordinator.config_entry.entry_id)

    async def async_load(self) -> None:
        """Load the reports saved before a restart."""
        self._reports = await self._store.async_load() or {}

    @property
    def attributes(self) -> dict[str, Any]:
        done, total = self._progress
        report = self._report
        found = {c["key"]: c["verdict"] for r in self._run_reports for c in r.checks}
        return {
            "mode": report.mode if report else str(self._modes[0]),
            "modes": [str(mode) for mode in self._modes],
            "checklist": [
                {"check": name, "result": found.get(key)}
                for mode in self._modes
                for key, name in checks.checklist(mode)
            ]
            or None,
            "step": self._step or None,
            "progress": f"{done}/{total}" if total else None,
            "started_at": self._started_at,
            "expected_end": self._expected_end if self.running else None,
            "finished_at": self._finished_at,
            "firmware_version": report.firmware_version if report else None,
            "report_file": self._report_path,
            "abort_reason": report.abort_reason if report else None,
            "verdicts": {
                name: verdict
                for r in self._run_reports
                for name, verdict in r.summary().items()
            }
            or None,
        }

    # ── Starting and stopping ─────────────────────────────────────────────────

    def check_preconditions(self) -> None:
        """Refuse to start, before anything is written, when the test cannot run."""
        coordinator = self._coordinator
        control = coordinator.control
        if self.running:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="control_test_running"
            )
        data = coordinator.data or {}
        if not coordinator.last_update_success or not data:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="control_test_no_data"
            )
        if coordinator.is_modbus_disabled or data.get("system_modes_hex") is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="control_test_no_status"
            )
        # Held by us, the test takes over; held by anything else, it would fight it.
        held = bool(data.get("device_modbus_control")) or data.get(
            "active_control_mode"
        ) not in (str(ControlMode.DEFAULT), None)
        if held and not control.holds_control:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="control_test_other_controller",
            )

    def async_start(
        self,
        power: float | None = None,
        modes: Sequence[ControlTestMode] = (ControlTestMode.METHODS,),
        *,
        share_at: str | None = None,
    ) -> None:
        """Start a run of these modes in the background, in RUN_ORDER.

        share_at is the pull request or issue that asks for the report.
        """
        runs = [(mode, run_power(mode, power)) for mode in RUN_ORDER if mode in modes]
        self.check_preconditions()
        self._share_at = share_at
        self._task = self._coordinator.hass.async_create_background_task(
            self._async_run(runs), name=f"{DOMAIN} control test"
        )

    async def async_run(
        self,
        power: float | None = None,
        modes: Sequence[ControlTestMode] = (ControlTestMode.METHODS,),
    ) -> dict[str, Any]:
        """Run the test to its end and return its last report, for callers that wait."""
        self.async_start(power, modes)
        assert self._task is not None
        return await asyncio.shield(self._task)

    @callback
    def async_start_repair(self) -> None:
        """Undo what a run that was cut off left on the inverter.

        Does nothing unless one was. Until it ends, control stands aside for it as for
        a run.
        """
        control = self._coordinator.control
        left = control.test_repair_needed or control.test_reserve is not None
        if left and not self.running:
            self._task = self._coordinator.hass.async_create_background_task(
                self._async_repair(), name=f"{DOMAIN} control test repair"
            )

    async def _async_repair(self) -> dict[str, Any]:
        control = self._coordinator.control
        self._loop_start = asyncio.get_running_loop().time()
        await self._put_reserve_back()
        if not control.test_repair_needed:
            return {}
        await control.async_begin_test()
        _LOGGER.info("Repairing the battery after a control test that was cut off")
        try:
            saver = bool((await self._next_frame()).get("battery_saver_mode_ena"))
            self._heartbeat = self._heartbeat_factory()
            await self._clean_lift(saver)
        except (AbortTest, HomeAssistantError) as err:
            _LOGGER.debug("The repair stopped: %r", err)
        finally:
            # Cut off as well: at least the hold of the repair must not stay.
            if self._switch_set:
                await self._ensure_fresh()
                await self._write_control_word(
                    compose_control_word(
                        ControlMode.DEFAULT, control.battery_saver_commanded
                    )
                )
            await self._stop_heartbeat()
            control.end_test()
        if control.test_repair_needed:
            _LOGGER.warning(
                "Could not repair the battery after a control test that was cut off; "
                "trying again at the next start. If it does not discharge, set "
                "Battery Mode to Hold battery for a minute and back to Automatic"
            )
        return {}

    async def _put_reserve_back(self) -> None:
        """Put back the reserve of a run that was cut off, unless changed since."""
        control = self._coordinator.control
        if control.test_reserve is None:
            return
        written, original = control.test_reserve
        try:
            words = await self._coordinator.modbus_client.async_read(RESERVE_ADDRESS, 1)
        except ModbusError as err:
            _LOGGER.debug("Could not read the reserve, still noted: %r", err)
            return
        if words[0] == written:
            _LOGGER.info("Putting back the reserve after a control test was cut off")
            if failure := await self._write(RESERVE_ADDRESS, [original], "reserve"):
                _LOGGER.warning(
                    "Could not put the battery reserve back to %s%% after a control "
                    "test that was cut off (%s); trying again at the next start",
                    original,
                    failure,
                )
                return
        control.note_test_reserve(None)

    async def async_cancel(self) -> None:
        """Stop a run; it hands control back before it ends."""
        if not self.running:
            return
        assert self._task is not None
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task

    # ── The run ──────────────────────────────────────────────────────────────

    async def _async_run(
        self, runs: Sequence[tuple[ControlTestMode, float]]
    ) -> dict[str, Any]:
        """Run each mode with its power. One that does not finish ends the run."""
        coordinator = self._coordinator
        loop = asyncio.get_running_loop()
        self._loop_start = loop.time()
        self._started_at, self._finished_at = dt.now(), None
        self._modes = [mode for mode, _ in runs]
        self._run_reports = []
        self._report = None
        self._progress = (0, sum(_step_count(mode) for mode in self._modes))
        self._enter_mode(self._modes[0])
        paths: list[str] = []
        state = ControlTestState.DONE

        self.dismiss_notification()
        # Held across the modes, so the selected battery mode does not resume between
        # them.
        took_over = coordinator.control.enabled
        # One that a beta asked for started by itself, so the user's commands go first.
        await coordinator.control.async_begin_test(
            self.async_cancel if self._share_at else None
        )
        # Polled for the run even with their entities disabled; the next poll
        # follows at once, and is the first one read below.
        release = coordinator.async_require(
            REQUIRED_KEYS | {BATTERY_RESERVE_REGISTER_KEY}
        )
        try:
            for mode, power in runs:
                state = await self._async_run_mode(mode, power, took_over)
                if self._report_path:
                    paths.append(self._report_path)
                if state is not ControlTestState.DONE:
                    break
        except asyncio.CancelledError:
            # Between two modes, where the inverter is already handed back.
            if task := asyncio.current_task():
                task.uncancel()
            state = ControlTestState.ABORTED
        finally:
            release()
            coordinator.control.end_test()

        self._state = state
        self._finished_at = dt.now()
        self._set_step("")
        self._notify(paths)
        return self.last_report or {}

    async def _async_run_mode(
        self, mode: ControlTestMode, power: float, took_over: bool
    ) -> ControlTestState:
        """Run one mode, leave the inverter as found, and save the report."""
        coordinator = self._coordinator
        self._enter_mode(mode)
        self._report_path = None
        self._wrote = self._switch_set = self._needs_clean_lift = False
        self._reserve_original = None
        # What an earlier run could not put back stays to be undone by this one.
        self._new_control_before = {}
        self._battery_target_sign = 0
        tests = list(CORE_TESTS)
        report = self._report = await self._new_report(power, mode)
        self._run_reports.append(report)
        saver = False
        originals: dict[str, int] = {}

        report.parameters["took_over_modbus_control"] = took_over
        self._fire(EVENT_CONTROL_TEST_STARTED, {"power": power, "mode": str(mode)})
        try:
            frame = await self._next_frame()
            report.conditions = conditions_of(frame)
            saver = bool(frame.get("battery_saver_mode_ena"))
            originals = {
                key: int(value)
                for key in SETPOINT_KEYS
                if key in coordinator.registers_by_key
                and (value := frame.get(key)) is not None
            }

            self._set_step("taking control")
            if mode is not ControlTestMode.METHODS:
                await self._run_mode(report, mode, power, saver, originals)
            elif await self._take_control(report):
                self._advance()
                for test in tests:
                    self._set_step(test.name)
                    report.features.append(await self._run_feature(test, power, saver))
                    self._advance()
                self._set_step("handing back")
                await self._hand_back(report, saver, originals)
                self._advance()
            else:
                report.features = [
                    FeatureResult.for_test(
                        test, Verdict.NOT_TESTED, "the heartbeat was refused"
                    )
                    for test in tests
                ]
            state = ControlTestState.DONE
        except asyncio.CancelledError:
            # Taken as the request to stop: what follows still has to run.
            if task := asyncio.current_task():
                task.uncancel()
            report.abort_reason = "cancelled"
            state = ControlTestState.ABORTED
        except AbortTest as reason:
            report.abort_reason = str(reason)
            state = ControlTestState.ABORTED
        except Exception as err:
            _LOGGER.exception("The control test failed")
            report.abort_reason = repr(err)
            state = ControlTestState.FAILED
        finally:
            await self._restore(saver, originals)

        report.outcome = str(state)
        report.finished_at = dt.now().isoformat()
        await self._save(report)
        self._set_step("")
        self._fire(
            EVENT_CONTROL_TEST_FINISHED,
            {
                "mode": report.mode,
                "outcome": report.outcome,
                "abort_reason": report.abort_reason,
                "verdicts": report.summary(),
                "report_file": self._report_path,
            },
        )
        return state

    async def _new_report(
        self, power: float, mode: ControlTestMode
    ) -> ControlTestReport:
        coordinator = self._coordinator
        try:
            version = str(
                (await async_get_integration(coordinator.hass, DOMAIN)).version
            )
        except Exception:
            version = None
        identity = coordinator.identity
        return ControlTestReport(
            source="home_assistant",
            created_at=dt.now().isoformat(),
            mode=str(mode),
            integration_version=version,
            home_assistant_version=HA_VERSION,
            model=str(coordinator.inverter_model),
            firmware_version=identity.firmware_version,
            protocol_version=identity.protocol_version,
            parameters={
                "power_w": power,
                "scan_interval_s": coordinator.scan_interval,
                "settle_s": self._timing.settle_s,
            },
            extra=dict(SCRIPT_ONLY) if mode is ControlTestMode.METHODS else {},
        )

    async def _take_control(self, report: ControlTestReport) -> bool:
        heartbeat = self._heartbeat = self._heartbeat_factory()
        self._wrote = True
        if not await heartbeat.async_ensure_fresh():
            report.heartbeat = (
                "refused as invalid: commands would be stored, never acted on"
                if heartbeat.supported is False
                else "failed"
            )
            return False
        heartbeat.start()
        report.heartbeat = "accepted"
        took = await self._wait_for(
            lambda frame: bool(frame.get("device_modbus_control")),
            self._timing.status_bit_s,
        )
        report.manual_mode_bit_s = None if took is None else round(took, 1)
        report.manual_mode_bit = (
            f"set {took:.0f}s after the first heartbeat"
            if took is not None
            else f"not set within {self._timing.status_bit_s:.0f}s"
        )
        return True

    async def _run_feature(
        self, test: CoreTest, power: float, saver: bool
    ) -> FeatureResult:
        registers = self._coordinator.registers_by_key
        if test.setpoint_key not in registers:
            return FeatureResult.for_test(
                test, Verdict.NOT_TESTED, f"{test.setpoint_key} is not mapped"
            )

        frame = await self._next_frame()
        plan, reason = plan_test(test, frame, power)
        if plan is None:
            return FeatureResult.for_test(test, Verdict.SKIPPED, reason)
        signed_target = plan.signed_target(test)

        if failure := await self._send(test, plan.power, saver):
            await self._return_to_default(saver)
            return FeatureResult.for_test(test, Verdict.WRITE_REFUSED, failure)

        reserve = float(frame.get("min_soc_limit") or 0)
        start = self._now()
        measured: list[float] = []
        modes: list[tuple[float, str]] = []
        samples: list[dict[str, Any]] = []
        state: ControlStatus | None = None
        streak, settle_s = 0, None
        # The first poll may have been read before the command landed.
        await self._next_frame()
        while self._now() - start < self._timing.settle_s:
            frame = await self._next_frame()
            elapsed = self._now() - start
            value, _ = measure(test, frame)
            soc = frame.get("battery_soc")
            battery = frame.get("battery_power")
            state = deviation_state(
                signed_target=signed_target,
                measured=value,
                soc=None if soc is None else float(soc),
                min_soc=reserve,
                battery=None if battery is None else float(battery),
            )
            modes.append((elapsed, str(frame.get("active_control_mode"))))
            samples.append(trace_sample(elapsed, frame))
            if value is not None:
                measured.append(value)
            streak = streak + 1 if state is ControlStatus.ACTIVE else 0
            if streak >= CONTROL_STATUS_DAMPING_POLLS:
                settle_s = elapsed
                break

        verdict, detail, achieved = judge(test, plan, settle_s, state, measured)
        method_ok, status_report = judge_modes(str(test.method), modes)
        result = FeatureResult(
            test.name,
            str(test.method),
            test.setpoint_key,
            test.measure_key,
            verdict,
            detail,
            target_w=signed_target,
            baseline_w=plan.baseline,
            achieved_w=None if achieved is None else round(achieved, 1),
            settle_s=None if settle_s is None else round(settle_s, 1),
            method_reported=method_ok,
            status_report=status_report,
            samples=samples,
        )

        await self._return_to_default(saver)
        await self._sleep_polls(self._timing.return_s)
        back = str((await self._next_frame()).get("active_control_mode"))
        if back != str(ControlMode.DEFAULT):
            result.status_report += (
                f"; still reports {back} {self._timing.return_s:.0f}s after default"
            )
        return result

    async def _hand_back(
        self, report: ControlTestReport, saver: bool, originals: dict[str, int]
    ) -> None:
        await self._return_to_default(saver)
        await self._restore_setpoints(originals)
        last_beat = self._heartbeat.last_success if self._heartbeat else None
        await self._stop_heartbeat()
        # Handed back: nothing is left for the clean-up to undo, and a write from
        # it would renew the window.
        self._wrote = False
        await self._await_handback(report, last_beat)

    async def _await_handback(
        self, report: ControlTestReport, last_beat: datetime | None
    ) -> None:
        """Wait for the app to take over, and note when it did."""
        took = await self._wait_for(
            lambda frame: frame.get("device_modbus_control") is False,
            self._timing.handback_s,
        )
        since = (dt.now() - last_beat).total_seconds() if last_beat else None
        if took is not None and since is not None:
            report.handback_s = round(since, 1)
            report.handback = f"bit 11 cleared {since:.0f}s after the last heartbeat"
        else:
            report.handback = (
                f"bit 11 still set {self._timing.handback_s:.0f}s after the heartbeat "
                "stopped"
            )

    async def _restore(self, saver: bool, originals: dict[str, int]) -> None:
        """Leave the inverter as found, whatever ended the run.

        The battery power switch outlives the heartbeat, so it is lifted without one
        too; so is the reserve, a setting.
        """
        if not (
            self._wrote
            or self._switch_set
            or self._needs_clean_lift
            or self._reserve_original is not None
            or self._new_control_undo
        ):
            return
        try:
            if self._new_control_undo:
                await self._ensure_fresh()
                await self._undo_new_control()
            if self._needs_clean_lift:
                await self._clean_lift(saver)
            elif self._wrote and self._heartbeat and self._heartbeat.in_control:
                await self._return_to_default(saver)
                await self._restore_setpoints(originals)
            elif self._switch_set:
                # Under a heartbeat if the inverter takes one, as the integration does.
                if self._heartbeat is not None:
                    await self._heartbeat.async_ensure_fresh()
                await self._write_control_word(
                    compose_control_word(ControlMode.DEFAULT, saver)
                )
            if self._reserve_original is not None and not await self._write(
                RESERVE_ADDRESS, [self._reserve_original], "reserve back"
            ):
                self._coordinator.control.note_test_reserve(None)
        except Exception as err:
            _LOGGER.warning(
                "Could not restore the inverter after the control test (%r); it "
                "returns to the EcoFlow app within a minute without a heartbeat.",
                err,
            )
        finally:
            await self._stop_heartbeat()
            self._wrote = False

    # ── The other modes ──────────────────────────────────────────────────────

    async def _run_mode(
        self,
        report: ControlTestReport,
        mode: ControlTestMode,
        power: float,
        saver: bool,
        originals: dict[str, int],
    ) -> None:
        if not await self._take_control(report):
            raise AbortTest("the heartbeat was refused")
        if mode is ControlTestMode.BATTERY_SWITCH:
            await self._run_switch(report, power, saver)
        elif mode is ControlTestMode.IMPORT_LIMIT:
            await self._run_import(report, power, saver)
        elif mode is ControlTestMode.NEW_CONTROL:
            await self._run_new_control(report, power, saver)
        else:
            await self._run_reserve(report, saver)
        # The switch check's fail-safe has already handed control back.
        if self._wrote:
            self._set_step("handing back")
            await self._hand_back(report, saver, originals)
        if mode is ControlTestMode.NEW_CONTROL:
            report.parameters["registers_after"] = await self._read_new_control()
            self._record(
                report,
                await self._check_released(
                    "run this mode again, which ends by lifting both battery limits"
                ),
            )

    async def _run_switch(
        self, report: ControlTestReport, power: float, saver: bool
    ) -> None:
        """Try each switch in each context, the integration's way: method first.

        Each switch goes out once the method has settled: the inverter ignores a
        switch that comes right after a method change.
        """
        automatic = ""
        for context in checks.SWITCH_CONTEXTS:
            frame = await self._next_frame()
            room = checks.room_for(frame, charging=context.sign > 0)
            names = [
                (checks.switch_key(context, s), checks.switch_name(context, s), s)
                for s in checks.SWITCHES
            ]
            if room:
                for key, name, _ in names:
                    self._record(
                        report, CheckResult(key, name, CheckVerdict.SKIPPED, room)
                    )
                continue
            self._set_step(f"no switch {context.name}")
            await self._command(context.method, power * context.sign, saver)
            reference = checks.battery_did(await self._watch(self._timing.phase_s))
            if context.sign == 0:
                automatic = reference
            for key, name, switch in names:
                self._set_step(name)
                word = compose_control_word(context.method, saver)
                await self._write_control_word(
                    word | int(switch) << CONTROL_COMMAND_SWITCH_SHIFT
                )
                powers = await self._watch(self._timing.phase_s)
                self._record(
                    report, checks.judge_switch(key, name, reference, switch, powers)
                )
                # Lifted through the default method, as the integration does.
                await self._command(context.method, power * context.sign, saver)
                await self._sleep_polls(self._timing.phase_settle_s)
            await self._return_to_default(saver)
            await self._sleep_polls(self._timing.return_s)
        await self._run_method_change(report, power, saver, automatic)
        await self._run_failsafe(report, saver)
        self._set_step("lifting the switch under a heartbeat")
        await self._clean_lift(saver)
        self._record(report, await self._check_released())

    async def _clean_lift(self, saver: bool) -> None:
        """Set switch 3 and lift it under a heartbeat, then let control lapse.

        After a lift without a heartbeat the PowerOcean Plus charged again but did
        not discharge, and only this cleared it, done as by hand: in control a
        while before the hold, and the hold kept long enough to take effect.
        """
        if self._heartbeat is None or not await self._heartbeat.async_ensure_fresh():
            return
        default = compose_control_word(ControlMode.DEFAULT, saver)
        hold = default | int(BatterySwitch.HOLD) << CONTROL_COMMAND_SWITCH_SHIFT
        await self._write_control_word(default)
        await self._sleep_polls(self._timing.phase_settle_s)
        await self._heartbeat.async_ensure_fresh()
        await self._write_control_word(hold)
        await self._sleep_polls(self._timing.phase_s)
        await self._heartbeat.async_ensure_fresh()
        await self._write_control_word(default)
        await self._stop_heartbeat()
        self._wrote = self._needs_clean_lift = False
        self._coordinator.control.note_test_repair(False)

    async def _check_released(
        self,
        remedy: str = (
            "set Battery Mode to Hold battery for a minute and back to Automatic"
        ),
    ) -> CheckResult:
        """Check the battery covers the house again once the app has it back."""
        key, name = checks.RELEASED_KEY, checks.RELEASED_NAME
        self._set_step(name)
        samples = await self._watch(self._timing.release_s, keep=True)
        tail = checks.settled(samples, self._timing.release_s - self._timing.phase_s)
        did = checks.battery_did(tail)
        grid = checks.mean_of(samples[-len(tail) :] if tail else [], "grid_power")
        reason = checks.room_for(samples[-1] if samples else {}, charging=False)
        if did in (checks.CHARGED, checks.DISCHARGED):
            verdict, detail = CheckVerdict.PASSED, f"the battery {did}"
        elif grid is not None and grid >= checks.MOVE_W and not reason:
            verdict = CheckVerdict.FAILED
            detail = (
                f"the grid covers {grid:.0f} W while the battery stays at 0 W; {remedy}"
            )
        else:
            verdict, detail = CheckVerdict.INCONCLUSIVE, f"the battery {did}"
        return CheckResult(key, name, verdict, detail, {"grid_w": grid})

    async def _run_method_change(
        self, report: ControlTestReport, power: float, saver: bool, automatic: str
    ) -> None:
        """Leave a charge command for a hold, as the integration does: the switch
        SWITCH_AFTER_METHOD_S after the method."""
        key, name = checks.METHOD_CHANGE_KEY, checks.METHOD_CHANGE_NAME
        self._set_step(name)
        if room := checks.room_for(await self._next_frame(), charging=True):
            self._record(report, CheckResult(key, name, CheckVerdict.SKIPPED, room))
            return
        await self._command(ControlMode.BATTERY_LIMITS, power, saver)
        await self._sleep_polls(self._timing.phase_settle_s)
        await self._write_control_word(compose_control_word(ControlMode.DEFAULT, saver))
        await self._sleep_polls(self._timing.switch_after_method_s)
        await self._ensure_fresh()
        await self._write_control_word(
            compose_control_word(ControlMode.DEFAULT, saver)
            | int(BatterySwitch.HOLD) << CONTROL_COMMAND_SWITCH_SHIFT
        )
        powers = await self._watch(self._timing.phase_s)
        # Automatic would charge or discharge; under the hold it should not.
        result = checks.judge_switch(
            key, name, automatic or "not measured", BatterySwitch.HOLD, powers
        )
        self._record(report, result)
        await self._return_to_default(saver)
        await self._sleep_polls(self._timing.return_s)

    async def _run_failsafe(self, report: ControlTestReport, saver: bool) -> None:
        """Hold with switch 3, let the heartbeat lapse, then lift it without one."""
        key, name = checks.FAILSAFE_KEY, checks.FAILSAFE_NAME
        self._set_step(name)
        reference = checks.battery_did(await self._watch(self._timing.phase_s))
        hold = compose_control_word(ControlMode.DEFAULT, saver)
        await self._write_control_word(
            hold | int(BatterySwitch.HOLD) << CONTROL_COMMAND_SWITCH_SHIFT
        )
        held = checks.battery_did(await self._watch(self._timing.phase_s))
        # Charging came back after a lift without a heartbeat while discharging did
        # not, so only a discharging battery shows whether the lift worked.
        if reference != checks.DISCHARGED or held != checks.BLOCKED:
            self._record(
                report,
                CheckResult(
                    key,
                    name,
                    CheckVerdict.INCONCLUSIVE,
                    f"without a switch {reference}, with switch 3 {held}",
                ),
            )
            return
        # The heartbeat stops with the switch set, as after a crash.
        last_beat = self._heartbeat.last_success if self._heartbeat else None
        await self._stop_heartbeat()
        self._wrote = False
        await self._await_handback(report, last_beat)
        kept = checks.battery_did(await self._watch(self._timing.phase_s))
        # From here the battery may charge but not discharge, until the clean lift.
        # Saved first, as stopping Home Assistant leaves no time for that lift.
        self._needs_clean_lift = True
        self._coordinator.control.note_test_repair(True)
        await self._write_control_word(compose_control_word(ControlMode.DEFAULT, saver))
        samples = await self._watch(self._timing.release_s, keep=True)
        moved = next(
            (s["t"] for s in samples if abs(s.get("battery_power") or 0) >= 150), None
        )
        # Judged on the end of the window: the battery can take a while to move.
        lifted = checks.battery_did(
            checks.settled(samples, self._timing.release_s - self._timing.phase_s)
        )
        if lifted == checks.BLOCKED and self._heartbeat is not None:
            # Still held under the app: lift it under a heartbeat instead.
            self._note_switch(True)
            if await self._heartbeat.async_ensure_fresh():
                await self._write_control_word(
                    compose_control_word(ControlMode.DEFAULT, saver)
                )
            await self._stop_heartbeat()
        passed = kept == checks.BLOCKED and lifted == reference
        self._record(
            report,
            CheckResult(
                key,
                name,
                CheckVerdict.PASSED if passed else CheckVerdict.FAILED,
                f"app in control: {kept}; lifted without heartbeat: {lifted}"
                + (f", moving after {moved:.0f}s" if moved is not None else ""),
                {"lift_s": None if moved is None else round(moved, 1)},
            ),
        )

    async def _run_import(
        self, report: ControlTestReport, limit: float, saver: bool
    ) -> None:
        limits = self._coordinator.limits
        limit = min(limit, float(limits.get(CONF_MAX_GRID_POWER) or limit))
        charge_max = float(limits.get(CONF_MAX_BATTERY_CHARGED_POWER) or 0)
        report.parameters["limit_w"] = limit
        steps: list[CheckResult] = []
        for target in checks.import_steps(limit):
            if reason := checks.import_room(
                target, await self._next_frame(), charge_max
            ):
                steps.append(
                    CheckResult(
                        f"grid_draw_{target}",
                        f"Grid draw at {target} W",
                        CheckVerdict.SKIPPED,
                        reason,
                    )
                )
                break
            self._set_step(f"grid draw at {target} W")
            await self._command(ControlMode.SYSTEM_FEED, target, saver)
            samples = await self._watch(self._timing.import_s, keep=True)
            steps.append(
                checks.judge_import(target, samples, self._timing.import_ramp_s)
            )
            await self._return_to_default(saver)
            await self._sleep_polls(self._timing.return_s)
            # Two steps short in a row: a cap, which higher steps only repeat.
            if [s.verdict for s in steps[-2:]] == [CheckVerdict.FAILED] * 2:
                break
        for step in steps:
            report.checks.append(step.to_dict())
        self._record(report, checks.import_ceiling(steps))

    async def _run_reserve(self, report: ControlTestReport, saver: bool) -> None:
        frame = await self._next_frame()
        original = frame.get(BATTERY_RESERVE_REGISTER_KEY)
        if original is None:
            raise AbortTest("the reserve (40536) is unreadable")
        self._reserve_original = int(original)
        report.parameters["reserve_before"] = self._reserve_original
        await self._return_to_default(saver)
        for key, name in checks.RESERVE_CHECKS:
            self._set_step(name)
            frame = await self._next_frame()
            target, reason = checks.reserve_target(key, frame.get("battery_soc"))
            if reason:
                self._record(
                    report, CheckResult(key, name, CheckVerdict.SKIPPED, reason)
                )
                continue
            before = checks.battery_did(await self._watch(self._timing.phase_s))
            await self._ensure_fresh()
            self._coordinator.control.note_test_reserve(
                (target, self._reserve_original)
            )
            await self._write(RESERVE_ADDRESS, [target], f"reserve {target}%")
            after = checks.battery_did(await self._watch(self._timing.reserve_s))
            await self._write(RESERVE_ADDRESS, [self._reserve_original], "reserve back")
            await self._sleep_polls(self._timing.return_s)
            self._record(report, checks.judge_reserve(key, name, before, after))

    # ── The newer control interface ──────────────────────────────────────────

    async def _run_new_control(
        self, report: ControlTestReport, power: float, saver: bool
    ) -> None:
        """Try each target and the battery limits, then let the heartbeat lapse.

        Runs on every model: an inverter without the registers refuses the writes.
        """
        report.parameters["registers_before"] = await self._read_new_control()
        await self._return_to_default(saver)
        # Also clears a control point that a run cut short left behind.
        refused = await self._write_new(checks.CONTROL_POINT_KEY, 0)
        for point in checks.CONTROL_POINTS:
            for sign in (1, -1):
                result = await self._try_target(report, point, power * sign, refused)
                self._record(report, result)
                if point is checks.BATTERY_POINT and "sign" in result.values:
                    self._battery_target_sign = result.values["sign"]
        self._record(report, await self._try_zero_target(refused))

        lifts = {
            key: await self._lift_limit(key)
            for key in (checks.CHARGE_LIMIT_KEY, checks.DISCHARGE_LIMIT_KEY)
        }
        for charging in (True, False):
            await self._try_limits(report, charging, power, saver, lifts)
        self._record(report, await self._try_automatic_limit(lifts, lapse=False))
        self._record(report, await self._try_target_lapse(power))
        self._record(report, await self._try_automatic_limit(lifts, lapse=True))
        self._set_step("putting the new registers back")
        await self._ensure_fresh()
        await self._undo_new_control()

    async def _try_target(
        self,
        report: ControlTestReport,
        point: checks.ControlPoint,
        target: float,
        refused: str,
    ) -> CheckResult:
        key, name = checks.target_check(point, 1 if target > 0 else -1)
        self._set_step(name)
        if refused:
            return CheckResult(key, name, CheckVerdict.REFUSED, refused)
        frame = await self._next_frame()
        # Which sign charges is what this finds out, so both ways need room.
        if room := checks.room_for(frame, True) or checks.room_for(frame, False):
            return CheckResult(key, name, CheckVerdict.SKIPPED, room)
        if failure := await self._set_target(point, target):
            result = CheckResult(key, name, CheckVerdict.REFUSED, failure)
        else:
            samples = await self._watch(self._timing.target_s, keep=True)
            report.extra.setdefault("samples", {})[key] = samples
            result = checks.judge_target(
                point, target, frame, samples, self._timing.target_ramp_s
            )
            status = (self._coordinator.data or {}).get("system_modes_hex")
            result.values["system_modes_hex"] = status
        await self._release_target(point)
        return result

    async def _try_zero_target(self, refused: str) -> CheckResult:
        check, point = checks.ZERO_TARGET, checks.BATTERY_POINT
        self._set_step(check[1])
        if refused:
            return CheckResult(*check, CheckVerdict.REFUSED, refused)
        reference = checks.battery_did(await self._watch(self._timing.phase_s))
        if failure := await self._set_target(point, 0):
            result = CheckResult(*check, CheckVerdict.REFUSED, failure)
        else:
            powers = await self._watch(self._timing.phase_s)
            result = checks.judge_limit(check, reference, 0, powers, "target")
        await self._release_target(point)
        return result

    async def _try_limits(
        self,
        report: ControlTestReport,
        charging: bool,
        power: float,
        saver: bool,
        lifts: dict[str, str],
    ) -> None:
        """Limit a battery told to charge or discharge to half its power, then 0 W."""
        key, half, zero, wanted = (
            (
                checks.CHARGE_LIMIT_KEY,
                checks.CHARGE_LIMIT,
                checks.CHARGE_LIMIT_0,
                checks.CHARGED,
            )
            if charging
            else (
                checks.DISCHARGE_LIMIT_KEY,
                checks.DISCHARGE_LIMIT,
                checks.DISCHARGE_LIMIT_0,
                checks.DISCHARGED,
            )
        )
        limits = ((half, round(power / 2)), (zero, 0))
        self._set_step(half[1])
        room = checks.room_for(await self._next_frame(), charging)
        if lifts[key] or room:
            verdict = CheckVerdict.REFUSED if lifts[key] else CheckVerdict.SKIPPED
            for check, _ in limits:
                self._record(report, CheckResult(*check, verdict, lifts[key] or room))
            return
        signed = power if charging else -power
        if self._battery_target_sign:
            await self._set_target(
                checks.BATTERY_POINT, signed * self._battery_target_sign
            )
        else:
            await self._command(ControlMode.BATTERY_LIMITS, signed, saver)
        reference = checks.battery_did(await self._watch(self._timing.phase_s))
        if reference != wanted:
            reference = f"{reference}, though told to move"
        for check, limit in limits:
            self._set_step(check[1])
            await self._ensure_fresh()
            if failure := await self._write_new(key, limit):
                result = CheckResult(*check, CheckVerdict.REFUSED, failure)
            else:
                powers = await self._watch(self._timing.phase_s)
                result = checks.judge_limit(check, reference, limit, powers)
            self._record(report, result)
        await self._lift_limit(key)
        if self._battery_target_sign:
            await self._release_target(checks.BATTERY_POINT)
        else:
            await self._return_to_default(saver)
            await self._sleep_polls(self._timing.return_s)

    async def _try_automatic_limit(
        self, lifts: dict[str, str], *, lapse: bool
    ) -> CheckResult:
        """Limit to 0 W what the battery does by itself, and with *lapse*, see
        whether that outlives the heartbeat."""
        check = checks.LIMIT_LAPSE if lapse else checks.AUTOMATIC_LIMIT_0
        self._set_step(check[1])
        reference = checks.battery_did(await self._watch(self._timing.phase_s))
        if reference not in (checks.CHARGED, checks.DISCHARGED):
            return checks.judge_limit(check, reference, 0, ())
        key = (
            checks.CHARGE_LIMIT_KEY
            if reference == checks.CHARGED
            else checks.DISCHARGE_LIMIT_KEY
        )
        await self._ensure_fresh()
        failure = lifts[key] or await self._write_new(key, 0)
        if failure:
            return CheckResult(*check, CheckVerdict.REFUSED, failure)
        powers = await self._watch(self._timing.phase_s)
        if lapse:
            result = checks.judge_lapse(
                check,
                (during := checks.battery_did(powers)),
                checks.BLOCKED,
                await self._watch_lapse() if during == checks.BLOCKED else (),
            )
        else:
            result = checks.judge_limit(check, reference, 0, powers)
        await self._ensure_fresh()
        await self._lift_limit(key)
        await self._sleep_polls(self._timing.return_s)
        return result

    async def _try_target_lapse(self, power: float) -> CheckResult:
        check, point = checks.TARGET_LAPSE, checks.BATTERY_POINT
        self._set_step(check[1])
        if not self._battery_target_sign:
            return CheckResult(
                *check, CheckVerdict.SKIPPED, "no battery target was followed"
            )
        if room := checks.room_for(await self._next_frame(), charging=True):
            return CheckResult(*check, CheckVerdict.SKIPPED, room)
        if failure := await self._set_target(point, power * self._battery_target_sign):
            result = CheckResult(*check, CheckVerdict.REFUSED, failure)
        else:
            during = checks.battery_did(await self._watch(self._timing.phase_s))
            after = await self._watch_lapse() if during == checks.CHARGED else ()
            result = checks.judge_lapse(check, during, checks.CHARGED, after)
        await self._release_target(point)
        return result

    async def _watch_lapse(self) -> list[float]:
        """Return the battery powers once the heartbeat has lapsed, then resume it.

        Waits the full window: these registers may not show in the status word.
        """
        await self._stop_heartbeat()
        await self._sleep_polls(self._timing.handback_s)
        powers: list[float] = await self._watch(self._timing.phase_s)
        if self._heartbeat is not None:
            await self._heartbeat.async_ensure_fresh()
            self._heartbeat.start()
        return powers

    async def _set_target(self, point: checks.ControlPoint, watts: float) -> str:
        """Write the target, then select its control point; return why one failed."""
        await self._ensure_fresh()
        return await self._write_new(
            point.target_key, round(watts)
        ) or await self._write_new(checks.CONTROL_POINT_KEY, point.value)

    async def _release_target(self, point: checks.ControlPoint) -> None:
        await self._ensure_fresh()
        if failure := await self._write_new(checks.CONTROL_POINT_KEY, 0):
            raise AbortTest(f"the control point could not be cleared ({failure})")
        await self._write_new(point.target_key, 0)
        await self._sleep_polls(self._timing.return_s)

    async def _lift_limit(self, key: str) -> str:
        """Remove a limit; return why it failed, as then it must not be set."""
        failure = ""
        await self._ensure_fresh()
        for value in (checks.NO_LIMIT_W, checks.HIGHEST_LIMIT_W):
            if not (failure := await self._write_new(key, value)):
                return ""
        return f"cannot be lifted, so it was not set ({failure})"

    async def _write_new(self, key: str, value: int) -> str:
        """Write a newer control register, noting first how to put it back."""
        register = NEW_CONTROL_REGISTERS[key]
        known = key in self._new_control_undo
        if not known:
            self._new_control_undo[key] = self._undo_values(key)
        failure = await self._write(
            register.address,
            encode_register(value, register.data_type),
            f"{key} {value}",
        )
        # Refused outright, nothing changed. A write that got no answer may have landed.
        if failure.startswith("exception code") and not known:
            del self._new_control_undo[key]
        return failure

    def _undo_values(self, key: str) -> list[int]:
        """Return what to write back, in the order to try it."""
        words = self._new_control_before.get(key)
        if key == checks.CONTROL_POINT_KEY:
            return [0]
        if NEW_CONTROL_REGISTERS[key].data_type is RegisterType.INT16:
            before = decode_register(words, RegisterType.INT16) if words else 0
            return [int(before or 0)]
        limit = checks.limit_to_restore(words)
        lifted = [checks.NO_LIMIT_W, checks.HIGHEST_LIMIT_W]
        return lifted if limit is None else [limit, *lifted]

    async def _undo_new_control(self) -> None:
        """Put back every newer register written, the control point first."""
        failures: dict[str, str] = {}
        for key in sorted(
            self._new_control_undo, key=lambda key: key != checks.CONTROL_POINT_KEY
        ):
            register = NEW_CONTROL_REGISTERS[key]
            for value in self._new_control_undo[key]:
                failures[key] = await self._write(
                    register.address,
                    encode_register(value, register.data_type),
                    f"{key} back to {value}",
                )
                if not failures[key]:
                    del self._new_control_undo[key]
                    break
        left = {key: failure for key, failure in failures.items() if failure}
        if self._report is not None:
            self._report.extra["not_restored"] = left
        if left:
            _LOGGER.warning("The control test could not put back %s", left)

    async def _read_new_control(self) -> dict[str, dict[str, Any]]:
        """Read the newer control registers; the first read is what is put back."""
        first = not self._new_control_before
        high_word_first = self._coordinator.inverter_model.traits.high_word_first
        found: dict[str, dict[str, Any]] = {}
        for key, register in NEW_CONTROL_REGISTERS.items():
            entry = found[key] = {"address": register.address}
            try:
                words = await self._coordinator.modbus_client.async_read(
                    register.address, register.size
                )
            except ModbusReadRejected as err:
                # These may only take writes, so a refused read rules nothing out.
                entry["error"] = f"exception code {err.exception_code}"
                continue
            except (*TRANSPORT_ERRORS, HomeAssistantError) as err:
                raise AbortTest(f"connection lost at {register.address}") from err
            entry["value"] = decode_register(words, register.data_type, high_word_first)
            entry["raw"] = words
            if first:
                self._new_control_before[key] = words
        return found

    async def _command(self, method: ControlMode, watts: float, saver: bool) -> None:
        """Select *method* at *watts*, setpoint first, through the default method."""
        await self._ensure_fresh()
        await self._write_control_word(compose_control_word(ControlMode.DEFAULT, saver))
        if method is ControlMode.DEFAULT:
            return
        key = (
            "system_power_setpoint"
            if method is ControlMode.SYSTEM_FEED
            else "battery_power_setpoint"
        )
        register = self._coordinator.registers_by_key[key]
        await self._write(
            register.address,
            encode_register(round(watts), RegisterType.INT32),
            f"{key} {round(watts)} W",
        )
        if failure := await self._write_control_word(
            compose_control_word(method, saver)
        ):
            raise AbortTest(f"control word refused ({failure})")

    async def _watch(self, seconds: float, keep: bool = False) -> Any:
        """Return the settled battery powers over *seconds*, or the samples."""
        samples: list[dict[str, Any]] = []
        start = self._now()
        while self._now() - start < seconds:
            samples.append(trace_sample(self._now() - start, await self._next_frame()))
        return samples if keep else checks.settled(samples, self._timing.phase_settle_s)

    def _record(self, report: ControlTestReport, result: CheckResult) -> None:
        report.checks.append(result.to_dict())
        self._advance()

    # ── Writes ───────────────────────────────────────────────────────────────

    async def _send(self, test: CoreTest, power: float, saver: bool) -> str:
        """Write the setpoint, then the control word; return why one failed."""
        await self._ensure_fresh()
        register = self._coordinator.registers_by_key[test.setpoint_key]
        if failure := await self._write(
            register.address,
            encode_register(round(power) * test.sign, RegisterType.INT32),
            f"{test.setpoint_key} {round(power) * test.sign} W",
        ):
            return f"setpoint write refused ({failure})"
        if failure := await self._write_control_word(
            compose_control_word(test.method, saver)
        ):
            return f"control word refused ({failure})"
        return ""

    async def _return_to_default(self, saver: bool) -> None:
        """Clear the setpoints and select the default method."""
        await self._ensure_fresh()
        registers = self._coordinator.registers_by_key
        for key in SETPOINT_KEYS:
            if key in registers:
                await self._write(
                    registers[key].address, encode_register(0, RegisterType.INT32), key
                )
        await self._write_control_word(compose_control_word(ControlMode.DEFAULT, saver))

    async def _restore_setpoints(self, originals: dict[str, int]) -> None:
        registers = self._coordinator.registers_by_key
        for key, value in originals.items():
            if value:
                await self._write(
                    registers[key].address,
                    encode_register(value, RegisterType.INT32),
                    key,
                )

    async def _write_control_word(self, value: int) -> str:
        if value & CONTROL_COMMAND_UNSAFE_BITS:
            raise AbortTest(f"refused to write control word 0x{value:08X}")
        # Counted as set before the write, as a refused write may still have landed.
        switch = bool(value >> CONTROL_COMMAND_SWITCH_SHIFT & 0b11)
        self._note_switch(self._switch_set or switch)
        failure = await self._write(
            CONTROL_COMMAND_REGISTER,
            encode_register(value, RegisterType.UINT32),
            f"control command 0x{value:08X}",
        )
        if not failure:
            self._note_switch(switch)
        return failure

    def _note_switch(self, may_be_set: bool) -> None:
        """Note whether a switch may be set, also for after a crash."""
        self._switch_set = may_be_set
        self._coordinator.control.note_test_switch(may_be_set)

    async def _write(self, address: int, words: list[int], what: str) -> str:
        """Write, retrying a refusal for the moment; return why it failed, if it did."""
        failure = ""
        for attempt in range(WRITE_ATTEMPTS):
            if attempt:
                await asyncio.sleep(WRITE_RETRY_S)
            try:
                await self._coordinator.modbus_client.async_write(
                    address, words, what=f"control test {what}"
                )
            except ModbusRejected as err:
                failure = f"exception code {err.exception_code}"
                if not err.transient:
                    break
            except HomeAssistantError as err:
                failure = str(err)
            else:
                return ""
        return failure

    async def _ensure_fresh(self) -> None:
        if self._heartbeat is not None:
            await self._heartbeat.async_ensure_fresh()

    async def _stop_heartbeat(self) -> None:
        if self._heartbeat is not None:
            await self._heartbeat.async_stop()

    # ── Readings ─────────────────────────────────────────────────────────────

    def _now(self) -> float:
        return asyncio.get_running_loop().time() - self._loop_start

    def _frame_timeout(self) -> float:
        if self._timing.frame_timeout_s is not None:
            return self._timing.frame_timeout_s
        return self._coordinator.scan_interval * 4 + 30

    async def _next_frame(self) -> dict[str, Any]:
        """Wait for the coordinator's next poll and return it.

        A poll replaces the data with a new dict, which is how a fresh reading is
        told from a listener update that only re-announces the old one.
        """
        coordinator = self._coordinator
        previous = coordinator.data
        fresh = asyncio.Event()

        @callback
        def _updated() -> None:
            if coordinator.data is not previous:
                fresh.set()

        remove: CALLBACK_TYPE = coordinator.async_add_listener(_updated)
        try:
            async with asyncio.timeout(self._frame_timeout()):
                await fresh.wait()
        except TimeoutError as err:
            raise AbortTest("no reading from the inverter; connection lost") from err
        finally:
            remove()

        frame = dict(coordinator.data)
        if frame.get("system_fault"):
            raise AbortTest("the inverter reports a system fault")
        if frame.get("grid_mode") == GridMode.ISLANDED:
            raise AbortTest("the inverter went off-grid")
        return frame

    async def _wait_for(
        self, check: Callable[[dict[str, Any]], bool], seconds: float
    ) -> float | None:
        """Wait for a reading that passes, returning the seconds it took."""
        start = self._now()
        while self._now() - start < seconds:
            if check(await self._next_frame()):
                return self._now() - start
        return None

    async def _sleep_polls(self, seconds: float) -> None:
        """Let at least *seconds* pass, counted in polls so a slow one still counts."""
        start = self._now()
        while self._now() - start < seconds:
            await self._next_frame()

    # ── Reporting ────────────────────────────────────────────────────────────

    def _enter_mode(self, mode: ControlTestMode) -> None:
        """Show the mode the run is at, and when the ones left should be done."""
        self._state = ControlTestState(f"testing_{mode}")
        left = self._modes[self._modes.index(mode) :]
        minutes = sum(checks.MODE_MINUTES[mode] for mode in left)
        self._expected_end = dt.now() + timedelta(minutes=minutes)

    def _set_step(self, step: str) -> None:
        self._step = step
        self._coordinator.async_update_listeners()

    def _advance(self) -> None:
        done, total = self._progress
        self._progress = (done + 1, total)
        self._coordinator.async_update_listeners()

    def _notification_id(self) -> str:
        return f"{DOMAIN}_control_test_{self._coordinator.config_entry.entry_id}"

    @callback
    def dismiss_notification(self) -> None:
        """Take down the last run's notification, once another one covers it."""
        persistent_notification.async_dismiss(
            self._coordinator.hass, self._notification_id()
        )

    def _notify(self, paths: Sequence[str]) -> None:
        """Say the run the user started has ended, as they may have left the page."""
        reports = self._run_reports
        firmware = self._coordinator.identity.firmware_version
        if len(self._modes) == 1:
            lines = [f"Firmware {firmware}: {_result(r)}." for r in reports]
        else:
            done = {report.mode: _result(report) for report in reports}
            lines = [
                f"Firmware {firmware}:",
                "\n".join(
                    f"- `{mode}`: {done.get(str(mode), 'not run')}"
                    for mode in self._modes
                ),
            ]
        if paths:
            files = ", ".join(f"`{path}`" for path in paths)
            what = "report is" if len(paths) == 1 else "reports are"
            lines.append(f"The {what} saved as {files}.")
        # The last to say so: a later mode can put back what an earlier one could not.
        left = next(
            (
                r.extra["not_restored"]
                for r in reversed(reports)
                if "not_restored" in r.extra
            ),
            None,
        )
        if left:
            lines.append(
                f"**Not put back:** {', '.join(left)}. Run the test again with "
                f"the mode `{ControlTestMode.NEW_CONTROL}`, which clears them."
            )
        where = (
            f"a comment on [the request]({self._share_at})"
            if self._share_at
            else "a [Control test report](https://github.com/MaxGrmm/"
            "EF-PowerOcean-TcpModbus/issues/new?template=control_test_report.yml) issue"
        )
        lines.append(
            f"To share it, open the inverter's {device_page(self._coordinator)}, "
            "choose **Download diagnostics** from its ⋮ menu, and attach the file to "
            f"{where}."
        )
        persistent_notification.async_create(
            self._coordinator.hass,
            "\n\n".join(lines),
            title="Control test finished",
            notification_id=self._notification_id(),
        )

    def _fire(self, event: str, data: dict[str, Any]) -> None:
        self._coordinator.hass.bus.async_fire(
            event, {"device_id": device_id(self._coordinator), **data}
        )

    async def _save(self, report: ControlTestReport) -> None:
        """Keep the report beside the configuration, named for what was tested.

        A finished one also replaces the mode's last in the diagnostics.
        """
        hass = self._coordinator.hass
        stamp = dt.now().strftime("%Y%m%d-%H%M%S")
        firmware = (report.firmware_version or "unknown").replace("/", "-")
        name = f"control_test_{report.model}_{firmware}_{report.mode}_{stamp}.json"
        path = Path(hass.config.path(REPORT_DIRECTORY, name))
        content = json.dumps(report.to_dict(), indent=2, default=str)

        if report.outcome == ControlTestState.DONE:
            self._reports = {**self._reports, report.mode: json.loads(content)}
            await self._store.async_save(self._reports)

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

        try:
            await hass.async_add_executor_job(_write)
        except OSError as err:
            _LOGGER.warning("Could not save the control test report: %s", err)
            return
        self._report_path = str(path)


def _result(report: ControlTestReport) -> str:
    """Return how many of each verdict a report has, or why it ended early."""
    if report.outcome != ControlTestState.DONE:
        return f"{report.outcome}, {report.abort_reason}"
    counts = Counter(report.summary().values())
    return ", ".join(
        f"{count} {verdict.replace('_', ' ')}"
        for verdict, count in sorted(counts.items())
    )


def _step_count(mode: ControlTestMode) -> int:
    """Return the steps a mode's progress counts."""
    if mode is ControlTestMode.METHODS:
        return len(CORE_TESTS) + 2  # Taking control and handing back.
    return len(checks.checklist(mode))


def run_power(mode: ControlTestMode, power: float | None) -> float:
    """Return the power a run uses, refusing one outside the mode's range."""
    high, default = MAX_TEST_POWER_W, DEFAULT_TEST_POWER_W
    if mode is ControlTestMode.IMPORT_LIMIT:
        high, default = checks.MAX_IMPORT_LIMIT_W, checks.DEFAULT_IMPORT_LIMIT_W
    # The reserve takes no power, so one meant for another mode of the run is fine.
    if power is None or mode is ControlTestMode.BATTERY_RESERVE:
        return float(default)
    if not MIN_TEST_POWER_W <= power <= high:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="control_test_power_range",
            translation_placeholders={
                "mode": str(mode),
                "low": str(MIN_TEST_POWER_W),
                "high": str(high),
            },
        )
    return float(power)
