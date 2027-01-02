"""Asks owners who turned on Help test features for the tests their model lacks.

What is missing follows from the results in powerocean/feature_results.py, less what a
control test on this inverter already answered. A repairs issue asks for the tests that
may run with nobody there. Once the user agrees, they wait for a moment when they can
show something, and start by themselves. Another issue asks for the tests that someone
must watch, which start at once.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components import persistent_notification
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt

from ..const import DOMAIN
from ..powerocean.const import CONF_MAX_BATTERY_CHARGED_POWER, CONF_MAX_GRID_POWER
from ..powerocean.control_test_checks import (
    MODE_MINUTES,
    RESERVE_S,
    RUN_ORDER,
    ControlTestMode,
)
from ..powerocean.control_test_core import (
    CONTROL_SETTLE_S,
    CORE_TESTS,
    DEFAULT_TEST_POWER_W,
    RETURN_SETTLE_S,
    STATUS_BIT_WAIT_S,
)
from ..powerocean.feature_results import FEATURES
from ..powerocean.models import ControlFeature, GridMode

if TYPE_CHECKING:
    from ..coordinator import EcoflowCoordinator

_LOGGER = logging.getLogger(__name__)

# The modes that may run with nobody there. Nothing they leave behind outlasts the
# heartbeat, or the next start puts it back. The others can block the battery, leave a
# limit set or load the main fuse.
UNATTENDED: Final = frozenset(
    {ControlTestMode.METHODS, ControlTestMode.BATTERY_RESERVE}
)
# The state of charge every mode has room in, both ways.
SOC_RANGE: Final = (15.0, 85.0)
# Kept between the battery and the inverter's own reserve, where it stops discharging.
RESERVE_MARGIN: Final = 5.0
# What the house must use more than the solar makes, so that the battery discharges.
MIN_DEFICIT_W: Final = 300.0
# How long the conditions must hold, so that a kettle or a cloud does not start it.
STEADY_S: Final = 5 * 60.0
# How long the user's yes counts. After that the issue asks again.
WAIT: Final = timedelta(days=7)


@dataclass(frozen=True)
class RequestedTests:
    """Control tests that one yes covers."""

    modes: tuple[ControlTestMode, ...]

    @property
    def minutes(self) -> int:
        return sum(MODE_MINUTES[mode] for mode in self.modes)

    @property
    def names(self) -> str:
        """Return what they test, as the README's table names it."""
        return "\n".join(f"- {f.name}" for f in FEATURES if f.mode in self.modes)


class FeatureTests:
    """Finds the tests this inverter is asked for, and runs them once agreed to."""

    def __init__(self, coordinator: EcoflowCoordinator) -> None:
        self._coordinator = coordinator
        # What the user agreed to, as saved: the modes, the firmware and when.
        self._agreed: dict[str, Any] | None = None
        # Since when, on the loop's clock, the conditions have held.
        self._steady_since: float | None = None
        # Which notification is up: "waiting", "running" or none.
        self._told: str | None = None

    # ── What is asked for ─────────────────────────────────────────────────────

    @property
    def wanted(self) -> RequestedTests | None:
        """Return the tests to ask for that run by themselves, if any."""
        return None if self._busy else _tests(self._missing & UNATTENDED)

    @property
    def wanted_watched(self) -> RequestedTests | None:
        """Return the tests to ask for that someone must watch, if any.

        Only once no other test is asked for, so there is one question at a time.
        """
        missing = self._missing
        return None if self._busy or missing & UNATTENDED else _tests(missing)

    @property
    def waiting(self) -> RequestedTests | None:
        """Return the tests the user agreed to, until they start."""
        agreed = self._agreed
        if (
            agreed is None
            or agreed["firmware"] != self._coordinator.identity.firmware_version
            or (at := dt.parse_datetime(agreed["at"])) is None
            or dt.utcnow() - at > WAIT
        ):
            return None
        # A release or a test run by hand can have answered some since.
        return _tests(self._missing & UNATTENDED & set(agreed["modes"]))

    @property
    def _busy(self) -> bool:
        return self._coordinator.control_test.running or self.waiting is not None

    @property
    def _missing(self) -> frozenset[ControlTestMode]:
        """Return the modes without an answer from this firmware.

        None until the scan of a new firmware is done: a test would stop it.
        """
        coordinator = self._coordinator
        firmware = coordinator.identity.firmware_version
        if firmware is None or not coordinator.firmware_checks.settled:
            return frozenset()
        reports = {
            mode: report
            for mode, report in coordinator.control_test.reports.items()
            if report["firmware_version"] == firmware
        }
        missing = {
            feature.mode
            for feature in FEATURES
            if feature.wanted(coordinator.inverter_model, firmware)
            and feature.judge(reports.get(feature.mode, {})) is None
        }
        # Once for each firmware on every model, to see what an update changed.
        if ControlTestMode.METHODS not in reports:
            missing.add(ControlTestMode.METHODS)
        return frozenset(missing)

    # ── What it takes ─────────────────────────────────────────────────────────

    @property
    def soc_range(self) -> tuple[float, float]:
        """Return the state of charge the battery must be in between."""
        reserve = (self._coordinator.data or {}).get("min_soc_limit") or 0
        return max(SOC_RANGE[0], float(reserve) + RESERVE_MARGIN), SOC_RANGE[1]

    def charge_power(self, mode: ControlTestMode) -> float:
        """Return the most the battery charges with during a mode, in W."""
        if mode is ControlTestMode.METHODS:
            return float(DEFAULT_TEST_POWER_W)
        # The inverter picks the power up to a reserve, so count what it can do at most.
        limits = self._coordinator.limits
        bounds = (
            limits[CONF_MAX_BATTERY_CHARGED_POWER],
            (self._coordinator.data or {}).get("inverter_rated_power"),
            limits[CONF_MAX_GRID_POWER],
        )
        return float(min(bound for bound in bounds if bound))

    def grid_import_kwh(self, tests: RequestedTests) -> float:
        """Return about how much these tests import at most, rounded up to 0.1 kWh."""
        house = float((self._coordinator.data or {}).get("house_power") or 0)
        joules = 0.0
        for mode in tests.modes:
            if mode is ControlTestMode.METHODS:
                each = STATUS_BIT_WAIT_S + CONTROL_SETTLE_S + RETURN_SETTLE_S
                charging = float(each * sum(core.charges for core in CORE_TESTS))
                covering = 0.0
            else:
                charging = covering = float(RESERVE_S + RETURN_SETTLE_S)
            # The grid also covers the house while the battery charges or is held.
            joules += (self.charge_power(mode) + house) * charging + house * covering
        return max(0.1, math.ceil(joules / 360_000) / 10)

    def _ready(self) -> bool:
        """Return whether a test would show something now and disturb nobody."""
        coordinator = self._coordinator
        data = coordinator.data or {}
        control = coordinator.control
        soc, house = data.get("battery_soc"), data.get("house_power")
        solar = data.get("solar_power")
        if soc is None or house is None or solar is None:
            return False
        low, high = self.soc_range
        return bool(
            low <= soc <= high
            and house - solar >= MIN_DEFICIT_W
            and not data.get("system_fault")
            and data.get("grid_mode") != GridMode.ISLANDED
            and not coordinator.reading_checks.suspect
            and not coordinator.register_scan.running
            # A battery mode the user or an automation selected goes first.
            and (
                not control.enabled
                or control.selected_feature is ControlFeature.AUTOMATIC
            )
        )

    # ── Waiting and starting ──────────────────────────────────────────────────

    def dump_state(self) -> dict[str, Any] | None:
        return self._agreed

    def load_state(self, stored: dict[str, Any] | None) -> None:
        self._agreed = stored

    @callback
    def agree(self) -> None:
        """Start the wanted tests as soon as the conditions are right."""
        if (tests := self.wanted) is None:
            return
        self._agreed = {
            "modes": [str(mode) for mode in tests.modes],
            "firmware": str(self._coordinator.identity.firmware_version),
            "at": dt.utcnow().isoformat(),
        }
        self._steady_since = None
        self._coordinator.save_state_now()
        self.update()

    @callback
    def withdraw(self) -> None:
        """Call off tests that wait."""
        if self._agreed is None:
            return
        self._agreed = None
        self._coordinator.save_state_now()
        self.update()

    @callback
    def update(self) -> None:
        """Follow the conditions after each poll, without ever failing it."""
        try:
            self._update()
        except Exception:
            _LOGGER.exception("Could not follow the feature tests")

    def _update(self) -> None:
        coordinator = self._coordinator
        if coordinator.control_test.running:
            return
        if (tests := self.waiting) is None:
            self._tell(None)
            return
        self._tell("waiting", tests)
        now = coordinator.hass.loop.time()
        if not self._ready():
            self._steady_since = None
            return
        if self._steady_since is None:
            self._steady_since = now
        if now - self._steady_since < STEADY_S:
            return
        self._steady_since = None
        try:
            coordinator.control_test.async_start(modes=tests.modes, unattended=True)
        except HomeAssistantError as err:
            _LOGGER.debug("The feature tests did not start yet: %s", err)
            return
        # One yes is one run: tests that show nothing are asked for again.
        self._agreed = None
        coordinator.save_state_now()
        self._tell("running", tests)

    @callback
    def stop(self) -> None:
        """Take down the notification, as the entry unloads."""
        self._tell(None)

    def _tell(self, what: str | None, tests: RequestedTests | None = None) -> None:
        """Say that the test waits or runs, or take that down again."""
        if what == self._told:
            return
        self._told = what
        hass = self._coordinator.hass
        name = f"{DOMAIN}_feature_test_{self._coordinator.config_entry.entry_id}"
        if what is None or tests is None:
            persistent_notification.async_dismiss(hass, name)
            return
        low, high = self.soc_range
        if what == "waiting":
            title = "Control test waits for the right moment"
            text = (
                f"The test starts by itself once the battery is between {low:.0f} and "
                f"{high:.0f}% and the house has used at least {MIN_DEFICIT_W:.0f} W "
                f"more than the solar makes for {STEADY_S / 60:.0f} minutes. With "
                "Modbus Control on, it also waits until Battery Mode is Automatic.\n\n"
                f"After {WAIT.days} days it stops waiting and asks again. To call it "
                "off, run the **Cancel control test** action."
            )
        else:
            title = "Control test is running"
            text = (
                f"It takes about {tests.minutes} minutes. Another notification says "
                "when it is done. To stop it, run the **Cancel control test** action."
            )
        persistent_notification.async_create(
            hass, text, title=title, notification_id=name
        )


def _tests(modes: frozenset[ControlTestMode]) -> RequestedTests | None:
    return (
        RequestedTests(tuple(mode for mode in RUN_ORDER if mode in modes))
        if modes
        else None
    )
