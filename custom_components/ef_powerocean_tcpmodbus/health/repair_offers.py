"""The problems a poll can find that repairs explains and mostly offers to fix.

Each is one class: when it applies, what it logs and, where there is one, the fix.
RepairOffers raises and clears their issues after every poll. To add one, write
its class, list it in OFFERS and add its texts to the translations. A
ConfirmedOffer also gets its dialog in repairs from there.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, ClassVar, Final

from homeassistant.const import Platform
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt

from ..const import (
    BUG_REPORT_URL,
    CONF_BATTERY_HOLD,
    CONF_BATTERY_RESERVE,
    CONF_CALC_GRID_ENERGY,
    DOMAIN,
)
from ..powerocean.const import BATTERY_RESERVE_REGISTER_KEY
from ..powerocean.control_test_core import DEFAULT_TEST_POWER_W
from ..powerocean.models import HoldSupport
from . import issues

if TYPE_CHECKING:
    from ..coordinator import EcoflowCoordinator

_LOGGER = logging.getLogger(__name__)

SETTINGS_PAGE: Final = f"/config/integrations/integration/{DOMAIN}"
RESERVE_DOCS_URL: Final = (
    "https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/blob/main/docs/"
    "battery-control.md#native-and-emulated-battery-reserve"
)


class RepairOffer(ABC):
    """A problem, and the repairs issue shown while it lasts.

    Keeps no state of its own, so a fix flow can make another for the same inverter.
    """

    # Names the issue and its texts in the translations.
    kind: ClassVar[str]
    # Only with a dialog in repairs.py, which every ConfirmedOffer has.
    fixable: ClassVar[bool] = False
    severity: ClassVar[ir.IssueSeverity] = ir.IssueSeverity.WARNING
    learn_more_url: ClassVar[str | None] = None
    # Whether the dialog offers to ignore the issue, which then outlasts a reload.
    ignorable: ClassVar[bool] = False

    def __init__(self, coordinator: EcoflowCoordinator) -> None:
        self.coordinator = coordinator

    @property
    @abstractmethod
    def needed(self) -> bool:
        """Return whether the problem is there now."""

    @property
    def issue_id(self) -> str:
        """Return the id of the issue, by which Home Assistant knows an ignored one."""
        return issues.issue_id(self.kind, self.coordinator.config_entry)

    @property
    def issue_placeholders(self) -> dict[str, str]:
        """Return what the issue's title fills in."""
        return {"host": str(self.coordinator.host)}

    def log_raised(self) -> None:  # noqa: B027 - an offer need not log
        """Log what was found, when the issue is raised.

        Pass values as arguments, not in the message: the watchdog tells an alert
        the user ignored by the message without them.
        """


class ConfirmedOffer(RepairOffer):
    """A problem with one fix, made once the user has read what it does."""

    fixable = True

    @property
    def placeholders(self) -> dict[str, str]:
        """Return what the dialog's text fills in."""
        return {"settings_page": SETTINGS_PAGE}

    @abstractmethod
    async def async_fix(self) -> None:
        """Make the fix the user confirmed."""

    def _save_options(self, **changes: Any) -> None:
        """Change the entry's options, which its reload applies."""
        entry = self.coordinator.config_entry
        self.coordinator.hass.config_entries.async_update_entry(
            entry, options={**entry.options, **changes}
        )


class ModbusDisabled(RepairOffer):
    """The telemetry looks like Modbus is off, which only the installer can change."""

    kind = "modbus_disabled"
    severity = ir.IssueSeverity.ERROR
    learn_more_url = "https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus#prerequisites"

    @property
    def needed(self) -> bool:
        return self.coordinator.is_modbus_disabled


class HeldTotalsOffer(RepairOffer):
    """Energy totals held for over a day: keep them, or take the inverter's."""

    kind = "energy_totals_held"
    fixable = True

    @property
    def needed(self) -> bool:
        return bool(self.coordinator.long_held_totals)

    def describe(self) -> str:
        """Return one line per long-held total."""
        registry = entity_registry.async_get(self.coordinator.hass)
        entry_id = self.coordinator.config_entry.entry_id
        lines = []
        for key, held in sorted(self.coordinator.long_held_totals.items()):
            entity_id = registry.async_get_entity_id(
                Platform.SENSOR, DOMAIN, f"{entry_id}_{key}"
            )
            since = (
                dt.as_local(held.since).strftime("%Y-%m-%d %H:%M")
                if held.since is not None
                else "?"
            )
            lines.append(
                f"- {entity_id or key}: {held.published:.2f} kWh in Home Assistant, "
                f"{held.device:.2f} kWh on the inverter, held since {since}"
            )
        return "\n".join(lines)


class GridEnergyOffer(ConfirmedOffer):
    """The grid energy registers stay at 0 while Grid Power reads.

    Calculating grid energy is never turned on by itself: a register can read a
    bogus 0 for hours, and the integrated totals are an estimate, so the user
    decides.
    """

    kind = "grid_energy_not_counted"

    @property
    def needed(self) -> bool:
        options = self.coordinator.config_entry.options
        return not options.get(CONF_CALC_GRID_ENERGY, False) and (
            self.coordinator.grid_energy.registers_not_counting(dt.now())
        )

    def log_raised(self) -> None:
        grid_energy = self.coordinator.grid_energy
        _LOGGER.warning(
            "The grid energy registers have read 0 since %s while %.2f kWh went "
            "through the grid; grid energy can be calculated from Grid Power instead",
            grid_energy.zero_since,
            grid_energy.kwh_while_zero,
        )

    async def async_fix(self) -> None:
        """Turn grid energy calculation on."""
        _LOGGER.warning(
            "Calculating grid energy from Grid Power, as confirmed in repairs"
        )
        self._save_options(**{CONF_CALC_GRID_ENERGY: True})


class EmulatedHoldOffer(ConfirmedOffer):
    """The inverter ignores the battery power switch: hold with a setpoint instead.

    Never changed by itself, so the user decides. The issue stays until the entry
    reloads, as the control keeps what it saw.
    """

    kind = "battery_switch_ignored"

    @property
    def needed(self) -> bool:
        return self.coordinator.control.battery_switch_ignored

    def log_raised(self) -> None:
        _LOGGER.warning(
            "The battery kept moving under Hold battery with the battery power "
            "switch; the inverter seems to ignore it, so the emulated Battery Hold "
            "is offered in repairs"
        )

    @property
    def placeholders(self) -> dict[str, str]:
        return {**super().placeholders, "report_url": BUG_REPORT_URL}

    async def async_fix(self) -> None:
        """Hold the battery with a +1 W setpoint."""
        _LOGGER.warning("Using the emulated Battery Hold, as confirmed in repairs")
        self._save_options(**{CONF_BATTERY_HOLD: HoldSupport.EMULATED.value})


class FirmwareOffer(ConfirmedOffer):
    """The firmware supports an option that the entry does not use yet.

    Never changed by itself, as it can change what the inverter does. Ignoring the
    issue keeps the option as it is. A subclass names the option of a trait that a
    model has under from_firmware, and its texts say what the change means.
    """

    ignorable = True
    # The option's key, which is the trait's OPTION.
    option: ClassVar[str]

    @property
    def _supported(self) -> str | None:
        """Return the option's value for this firmware, if there is one."""
        coordinator = self.coordinator
        return coordinator.inverter_model.traits.firmware_options(
            coordinator.identity.firmware_version
        ).get(self.option)

    @property
    def needed(self) -> bool:
        supported = self._supported
        return (
            supported is not None
            and supported != self.coordinator.traits.option_values()[self.option]
        )

    @property
    def placeholders(self) -> dict[str, str]:
        return {
            **super().placeholders,
            "firmware": str(self.coordinator.identity.firmware_version),
        }

    async def async_prepare(self) -> None:
        """Do what has to happen before the option changes.

        A HomeAssistantError leaves the option and the issue as they are.
        """

    async def async_fix(self) -> None:
        """Use what the firmware supports."""
        supported = self._supported
        await self.async_prepare()
        _LOGGER.info(
            "Setting %s to %s, as confirmed in repairs", self.option, supported
        )
        self._save_options(**{self.option: supported})


class NativeReserveOffer(FirmwareOffer):
    """The firmware keeps a written reserve, but the entry still emulates it.

    Below a native reserve the inverter charges from the grid, which an automation
    that raises an emulated one does not expect.
    """

    kind = "native_reserve_supported"
    option = CONF_BATTERY_RESERVE

    @property
    def needed(self) -> bool:
        return super().needed and self._app_reserve is not None

    @property
    def _app_reserve(self) -> int | None:
        reserve = (self.coordinator.data or {}).get(BATTERY_RESERVE_REGISTER_KEY)
        return None if reserve is None else round(reserve)

    @property
    def _battery_reserve(self) -> int:
        return round(self.coordinator.control.battery_reserve_soc)

    @property
    def placeholders(self) -> dict[str, str]:
        soc = (self.coordinator.data or {}).get("battery_soc")
        app = self._app_reserve or 0
        return {
            **super().placeholders,
            "battery_reserve": str(self._battery_reserve),
            "app_reserve": str(app),
            "new_reserve": str(max(self._battery_reserve, app)),
            "soc": "?" if soc is None else f"{soc:.0f}",
            "docs_url": RESERVE_DOCS_URL,
        }

    async def async_prepare(self) -> None:
        """Set the inverter's reserve to the higher of the two.

        A native reserve follows the inverter's, so ours would be lost.
        """
        if self.coordinator.control_test.running:
            # It may have the reserve register at a value of its own.
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="control_test_running"
            )
        if self._battery_reserve > (self._app_reserve or 0):
            await self.coordinator.async_write_app_reserve(self._battery_reserve)


class ControlTestOffer(ConfirmedOffer):
    """The inverter runs a firmware the control test has not run on."""

    kind = "control_test_due"
    ignorable = True

    @property
    def needed(self) -> bool:
        return self.coordinator.firmware_checks.control_test_due

    @property
    def _firmware(self) -> str:
        return str(self.coordinator.identity.firmware_version)

    @property
    def issue_id(self) -> str:
        """Return an id per firmware, so ignoring it skips only this one."""
        return f"{super().issue_id}_{self._firmware}"

    @property
    def issue_placeholders(self) -> dict[str, str]:
        return {**super().issue_placeholders, "firmware": self._firmware}

    @property
    def placeholders(self) -> dict[str, str]:
        soc = (self.coordinator.data or {}).get("battery_soc")
        return {
            **super().placeholders,
            "firmware": self._firmware,
            "soc": "?" if soc is None else f"{soc:.0f}",
            "power": str(DEFAULT_TEST_POWER_W),
        }

    async def async_fix(self) -> None:
        """Start the control test, which goes on in the background."""
        self.coordinator.control_test.async_start()


class BetaTestOffer(ConfirmedOffer):
    """This beta needs a control test from the inverter's model: see beta_tests.py."""

    kind = "beta_test_wanted"
    ignorable = True

    @property
    def needed(self) -> bool:
        return self.coordinator.beta_tests.wanted is not None

    @property
    def issue_id(self) -> str:
        """Return an id per test and firmware, so ignoring it skips only this one."""
        test = self.coordinator.beta_tests.wanted
        firmware = self.coordinator.identity.firmware_version
        return f"{super().issue_id}_{test.key if test else None}_{firmware}"

    @property
    def issue_placeholders(self) -> dict[str, str]:
        model = self.coordinator.inverter_model.traits.display_name
        return {**super().issue_placeholders, "model": model}

    @property
    def placeholders(self) -> dict[str, str]:
        beta = self.coordinator.beta_tests
        test = beta.wanted
        assert test is not None
        low, high = beta.soc_range
        soc = (self.coordinator.data or {}).get("battery_soc")
        return {
            "version": beta.version,
            "model": self.coordinator.inverter_model.traits.display_name,
            "url": test.url,
            "minutes": str(test.minutes),
            "energy": f"{beta.grid_import_kwh(test):.1f}",
            "power": f"{max(map(beta.charge_power, test.modes)) / 1000:.1f}",
            "low": f"{low:.0f}",
            "high": f"{high:.0f}",
            "soc": "?" if soc is None else f"{soc:.0f}",
        }

    async def async_fix(self) -> None:
        """Let the test start by itself when the conditions are right."""
        self.coordinator.beta_tests.agree()


OFFERS: Final[tuple[type[RepairOffer], ...]] = (
    ModbusDisabled,
    HeldTotalsOffer,
    GridEnergyOffer,
    EmulatedHoldOffer,
    NativeReserveOffer,
    ControlTestOffer,
    BetaTestOffer,
)


class RepairOffers:
    """Raises each offer's issue when its problem starts, and clears it after."""

    def __init__(self, coordinator: EcoflowCoordinator) -> None:
        self._coordinator = coordinator
        self._offers = [offer(coordinator) for offer in OFFERS]
        # The id of each issue that is up, by its kind.
        self._raised: dict[str, str] = {}

    @callback
    def update(self) -> None:
        """Raise and clear issues without ever failing the poll this follows.

        The issues are a convenience; an error in one must not make every entity
        unavailable, or keep the others from showing.
        """
        for offer in self._offers:
            try:
                self._update(offer)
            except Exception:
                _LOGGER.exception("Could not update the %s issue", offer.kind)

    def _update(self, offer: RepairOffer) -> None:
        raised = self._raised.get(offer.kind)
        if (offer.issue_id if offer.needed else None) == raised:
            return
        if raised is not None:
            # Over, or now about something else, such as a newer firmware.
            self._delete(self._raised.pop(offer.kind))
        if not offer.needed:
            return
        self._raised[offer.kind] = offer.issue_id
        offer.log_raised()
        entry = self._coordinator.config_entry
        ir.async_create_issue(
            self._coordinator.hass,
            DOMAIN,
            offer.issue_id,
            is_fixable=offer.fixable,
            is_persistent=False,
            severity=offer.severity,
            translation_key=offer.kind,
            translation_placeholders=offer.issue_placeholders,
            learn_more_url=offer.learn_more_url,
            data={"entry_id": entry.entry_id} if offer.fixable else None,
        )

    @callback
    def delete_all(self) -> None:
        """Take down every offer's issue, as the entry unloads."""
        for offer in self._offers:
            # Deleting an ignored issue forgets that the user ignored it.
            if not (offer.ignorable and offer.needed and self._ignored(offer)):
                self._delete(self._raised.get(offer.kind, offer.issue_id))

    def _ignored(self, offer: RepairOffer) -> bool:
        registry = ir.async_get(self._coordinator.hass)
        issue = registry.async_get_issue(DOMAIN, offer.issue_id)
        return issue is not None and issue.dismissed_version is not None

    def _delete(self, issue_id: str) -> None:
        ir.async_delete_issue(self._coordinator.hass, DOMAIN, issue_id)
