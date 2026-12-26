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
from homeassistant.helpers import entity_registry
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt

from ..const import BUG_REPORT_URL, CONF_BATTERY_HOLD, CONF_CALC_GRID_ENERGY, DOMAIN
from ..powerocean.models import HoldSupport
from . import issues

if TYPE_CHECKING:
    from ..coordinator import EcoflowCoordinator

_LOGGER = logging.getLogger(__name__)

SETTINGS_PAGE: Final = f"/config/integrations/integration/{DOMAIN}"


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

    def __init__(self, coordinator: EcoflowCoordinator) -> None:
        self.coordinator = coordinator

    @property
    @abstractmethod
    def needed(self) -> bool:
        """Return whether the problem is there now."""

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
    def fix(self) -> None:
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

    @callback
    def fix(self) -> None:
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

    @callback
    def fix(self) -> None:
        """Hold the battery with a +1 W setpoint."""
        _LOGGER.warning("Using the emulated Battery Hold, as confirmed in repairs")
        self._save_options(**{CONF_BATTERY_HOLD: HoldSupport.EMULATED.value})


OFFERS: Final[tuple[type[RepairOffer], ...]] = (
    ModbusDisabled,
    HeldTotalsOffer,
    GridEnergyOffer,
    EmulatedHoldOffer,
)


class RepairOffers:
    """Raises each offer's issue when its problem starts, and clears it after."""

    def __init__(self, coordinator: EcoflowCoordinator) -> None:
        self._coordinator = coordinator
        self._offers = [offer(coordinator) for offer in OFFERS]
        # The kinds whose issue is up.
        self._raised: set[str] = set()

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
        needed = offer.needed
        if needed == (offer.kind in self._raised):
            return
        if not needed:
            self._raised.discard(offer.kind)
            self._delete(offer)
            return
        self._raised.add(offer.kind)
        offer.log_raised()
        entry = self._coordinator.config_entry
        ir.async_create_issue(
            self._coordinator.hass,
            DOMAIN,
            issues.issue_id(offer.kind, entry),
            is_fixable=offer.fixable,
            is_persistent=False,
            severity=offer.severity,
            translation_key=offer.kind,
            translation_placeholders={"host": str(self._coordinator.host)},
            learn_more_url=offer.learn_more_url,
            data={"entry_id": entry.entry_id} if offer.fixable else None,
        )

    @callback
    def delete_all(self) -> None:
        """Take down every offer's issue, as the entry unloads."""
        for offer in self._offers:
            self._delete(offer)

    def _delete(self, offer: RepairOffer) -> None:
        ir.async_delete_issue(
            self._coordinator.hass,
            DOMAIN,
            issues.issue_id(offer.kind, self._coordinator.config_entry),
        )
