"""Asks the users of a beta for the control test that it needs from their model.

Each question is one entry in BETA_TESTS. While a beta runs on a model it names, a
repairs issue asks for the test, once for each firmware. Once the user agrees, it waits
for a moment when the test can show something, and starts by itself. Releases never ask.
Remove the entry once the question is answered.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components import persistent_notification
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.loader import async_get_loaded_integration
from homeassistant.util import dt

from ..const import DOMAIN
from ..powerocean.const import CONF_MAX_BATTERY_CHARGED_POWER, CONF_MAX_GRID_POWER
from ..powerocean.control_test_checks import (
    MODE_MINUTES,
    RESERVE_S,
    CheckVerdict,
    ControlTestMode,
)
from ..powerocean.control_test_core import (
    CONTROL_SETTLE_S,
    CORE_TESTS,
    DEFAULT_TEST_POWER_W,
    RETURN_SETTLE_S,
    STATUS_BIT_WAIT_S,
    Verdict,
)
from ..powerocean.models import ControlFeature, GridMode, InverterModel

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
# Verdicts that leave the question open.
NO_RESULT: Final = frozenset(
    {
        CheckVerdict.INCONCLUSIVE,
        CheckVerdict.SKIPPED,
        Verdict.UNREACHABLE,
        Verdict.NOT_TESTED,
    }
)


@dataclass(frozen=True)
class BetaTest:
    """A question that only a test on someone's inverter can answer."""

    # Names it in the issue's id, so that ignoring one does not ignore the next.
    key: str
    models: frozenset[InverterModel]
    modes: tuple[ControlTestMode, ...]
    # The pull request or issue that asks, and where the result goes.
    url: str

    @property
    def minutes(self) -> int:
        return sum(MODE_MINUTES[mode] for mode in self.modes)


BETA_TESTS: Final[tuple[BetaTest, ...]] = (
    # Whether the inverter acts on a written reserve, as the PowerOcean Plus does
    # from 3.0.22.23. Where it does, the model gets a from_firmware entry.
    BetaTest(
        "native_reserve",
        frozenset(
            {
                InverterModel.POWEROCEAN_SINGLE_PHASE,
                InverterModel.OCEAN_2_THREE_PHASE,
                InverterModel.OCEAN_2_SINGLE_PHASE,
                InverterModel.OCEAN_2_PLUS_SINGLE_PHASE,
            }
        ),
        (ControlTestMode.BATTERY_RESERVE,),
        "https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/pull/346",
    ),
)


class BetaTests:
    """Finds the test this inverter is asked for, and runs it once agreed to."""

    def __init__(self, coordinator: EcoflowCoordinator) -> None:
        self._coordinator = coordinator
        # What the user agreed to, as saved: the test, the firmware and when.
        self._agreed: dict[str, str] | None = None
        # Since when, on the loop's clock, the conditions have held.
        self._steady_since: float | None = None
        # Which notification is up: "waiting", "running" or none.
        self._told: str | None = None

    # ── What is asked for ─────────────────────────────────────────────────────

    @property
    def version(self) -> str:
        """Return the version of the integration that runs."""
        integration = async_get_loaded_integration(self._coordinator.hass, DOMAIN)
        return str(integration.version)

    @property
    def wanted(self) -> BetaTest | None:
        """Return the test to ask the user for, if any."""
        if self._coordinator.control_test.running or self.waiting is not None:
            return None
        return self._open

    @property
    def waiting(self) -> BetaTest | None:
        """Return the test the user agreed to, until it starts."""
        agreed, test = self._agreed, self._open
        if (
            agreed is None
            or test is None
            or agreed["key"] != test.key
            or agreed["firmware"] != self._coordinator.identity.firmware_version
            or (at := dt.parse_datetime(agreed["at"])) is None
            or dt.utcnow() - at > WAIT
        ):
            return None
        return test

    @property
    def _open(self) -> BetaTest | None:
        """Return the first test without an answer from this firmware, if any."""
        coordinator = self._coordinator
        if coordinator.identity.firmware_version is None or "-" not in self.version:
            return None
        return next(
            (
                test
                for test in BETA_TESTS
                if coordinator.inverter_model in test.models
                and not all(self._answered(mode) for mode in test.modes)
            ),
            None,
        )

    def _answered(self, mode: ControlTestMode) -> bool:
        """Return whether a finished test of this firmware showed anything."""
        report = self._coordinator.control_test.reports.get(mode)
        firmware = self._coordinator.identity.firmware_version
        return (
            report is not None
            and report["firmware_version"] == firmware
            and _shows_something(report)
        )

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

    def grid_import_kwh(self, test: BetaTest) -> float:
        """Return about how much a test imports at most, rounded up to 0.1 kWh."""
        house = float((self._coordinator.data or {}).get("house_power") or 0)
        joules = 0.0
        for mode in test.modes:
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

    def dump_state(self) -> dict[str, str] | None:
        return self._agreed

    def load_state(self, stored: dict[str, str] | None) -> None:
        self._agreed = stored

    @callback
    def agree(self) -> None:
        """Start the wanted test as soon as the conditions are right."""
        if (test := self.wanted) is None:
            return
        self._agreed = {
            "key": test.key,
            "firmware": str(self._coordinator.identity.firmware_version),
            "at": dt.utcnow().isoformat(),
        }
        self._steady_since = None
        self._coordinator.save_state_now()
        self.update()

    @callback
    def withdraw(self) -> None:
        """Call off a test that waits."""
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
            _LOGGER.exception("Could not follow the test this beta asks for")

    def _update(self) -> None:
        coordinator = self._coordinator
        if coordinator.control_test.running:
            return
        if (test := self.waiting) is None:
            self._tell(None)
            return
        self._tell("waiting", test)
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
            coordinator.control_test.async_start(modes=test.modes, share_at=test.url)
        except HomeAssistantError as err:
            _LOGGER.debug("The test this beta asks for did not start yet: %s", err)
            return
        # One yes is one run: a test that shows nothing is asked for again.
        self._agreed = None
        coordinator.save_state_now()
        self._tell("running", test)

    @callback
    def stop(self) -> None:
        """Take down the notification, as the entry unloads."""
        self._tell(None)

    def _tell(self, what: str | None, test: BetaTest | None = None) -> None:
        """Say that the test waits or runs, or take that down again."""
        if what == self._told:
            return
        self._told = what
        hass = self._coordinator.hass
        name = f"{DOMAIN}_beta_test_{self._coordinator.config_entry.entry_id}"
        if what is None or test is None:
            persistent_notification.async_dismiss(hass, name)
            return
        low, high = self.soc_range
        if what == "waiting":
            title = "Beta test waits for the right moment"
            text = (
                f"The test starts by itself once the battery is between {low:.0f} and "
                f"{high:.0f}% and the house has used at least {MIN_DEFICIT_W:.0f} W "
                f"more than the solar makes for {STEADY_S / 60:.0f} minutes. With "
                "Modbus Control on, it also waits until Battery Mode is Automatic.\n\n"
                f"After {WAIT.days} days it stops waiting and asks again. To call it "
                "off, run the **Cancel control test** action."
            )
        else:
            title = "Beta test is running"
            text = (
                f"It takes about {test.minutes} minutes, and another notification says "
                "when it is done. To stop it, run the **Cancel control test** action."
            )
        persistent_notification.async_create(
            hass, text, title=title, notification_id=name
        )


def _shows_something(report: Mapping[str, Any]) -> bool:
    """Return whether any check of a report got as far as a result."""
    # The control methods are judged as features, the other modes as checks.
    return any(
        result["verdict"] not in NO_RESULT
        for result in (*report["features"], *report["checks"])
    )
