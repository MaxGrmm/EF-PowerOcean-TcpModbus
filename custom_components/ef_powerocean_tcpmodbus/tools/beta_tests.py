"""Asks the users of a beta for the control test that it needs from their model.

Each question is one entry in BETA_TESTS. While a beta runs on a model it names, a
repairs issue offers the test, once for each firmware. Releases never ask. Remove the
entry once the question is answered.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from homeassistant.exceptions import HomeAssistantError
from homeassistant.loader import async_get_loaded_integration

from ..const import DOMAIN
from ..powerocean.control_test_checks import (
    MODE_MINUTES,
    CheckVerdict,
    ControlTestMode,
)
from ..powerocean.control_test_core import Verdict
from ..powerocean.models import InverterModel

if TYPE_CHECKING:
    from ..coordinator import EcoflowCoordinator

# The state of charge every mode has room in, both ways.
SOC_RANGE: Final = (15.0, 85.0)
# Kept between the battery and the inverter's own reserve, where it stops discharging.
RESERVE_MARGIN: Final = 5.0
# What the house must use more than the solar makes, so that the battery discharges.
MIN_DEFICIT_W: Final = 300.0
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
    """Finds the test this inverter is asked for, and starts it."""

    def __init__(self, coordinator: EcoflowCoordinator) -> None:
        self._coordinator = coordinator

    @property
    def version(self) -> str:
        """Return the version of the integration that runs."""
        integration = async_get_loaded_integration(self._coordinator.hass, DOMAIN)
        return str(integration.version)

    @property
    def wanted(self) -> BetaTest | None:
        """Return the first test without an answer from this firmware, if any."""
        coordinator = self._coordinator
        if (
            coordinator.identity.firmware_version is None
            or coordinator.control_test.running
            or "-" not in self.version
        ):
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

    @property
    def soc_range(self) -> tuple[float, float]:
        """Return the state of charge the battery must be in between."""
        reserve = (self._coordinator.data or {}).get("min_soc_limit") or 0
        return max(SOC_RANGE[0], float(reserve) + RESERVE_MARGIN), SOC_RANGE[1]

    def start(self, test: BetaTest) -> None:
        """Start the test, or say what has to change before it can show anything."""
        data = self._coordinator.data or {}
        soc, house = data.get("battery_soc"), data.get("house_power")
        solar = data.get("solar_power")
        if soc is None or house is None or solar is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="control_test_no_data"
            )
        low, high = self.soc_range
        if not low <= soc <= high:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="beta_test_soc",
                translation_placeholders={
                    "soc": f"{soc:.0f}",
                    "low": f"{low:.0f}",
                    "high": f"{high:.0f}",
                },
            )
        if house - solar < MIN_DEFICIT_W:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="beta_test_solar",
                translation_placeholders={
                    "house": f"{house:.0f}",
                    "solar": f"{solar:.0f}",
                    "deficit": f"{MIN_DEFICIT_W:.0f}",
                },
            )
        self._coordinator.control_test.async_start(modes=test.modes, share_at=test.url)


def _shows_something(report: Mapping[str, Any]) -> bool:
    """Return whether any check of a report got as far as a result."""
    # The control methods are judged as features, the other modes as checks.
    return any(
        result["verdict"] not in NO_RESULT
        for result in (*report["features"], *report["checks"])
    )
