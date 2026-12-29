"""Repairs flows for EF-PowerOcean-TcpModbus."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlencode

from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry
from homeassistant.helpers import issue_registry as ir

from .const import BUG_REPORT_URL, DOMAIN
from .coordinator import EcoflowCoordinator
from .health import issues, watchdog
from .health.repair_offers import (
    OFFERS,
    SETTINGS_PAGE,
    ConfirmedOffer,
    HeldTotalsOffer,
)

if TYPE_CHECKING:
    # Only for annotations: Home Assistant 2025.12, the oldest supported, does not
    # export it yet.
    from homeassistant.components.repairs import RepairsFlowResult


def _coordinator_of(hass: HomeAssistant, entry_id: str) -> EcoflowCoordinator | None:
    """Return the entry's coordinator, or None if the entry is gone or not running."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        return None
    coordinator: EcoflowCoordinator | None = getattr(entry, "runtime_data", None)
    return coordinator


class HeldTotalsRepairFlow(RepairsFlow):
    """Continue energy totals held for over a day, or take the inverter's value."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    def _held_coordinator(self) -> EcoflowCoordinator | None:
        coordinator = _coordinator_of(self.hass, self._entry_id)
        if coordinator is None or not coordinator.long_held_totals:
            return None
        return coordinator

    async def async_step_init(
        self,
        user_input: dict[str, str] | None = None,  # noqa: ARG002 - not a choice
    ) -> RepairsFlowResult:
        """Show the held totals and the choices.

        Home Assistant passes the issue id as this step's input, which must never
        count as the user choosing.
        """
        if (coordinator := self._held_coordinator()) is None:
            return self.async_abort(reason="not_held")
        return self.async_show_menu(
            step_id="init",
            menu_options=["keep_shown", "take_device"],
            description_placeholders={
                "totals": HeldTotalsOffer(coordinator).describe(),
                "device_page": self._device_page(),
                "report_url": self._report_url(coordinator),
                "settings_page": SETTINGS_PAGE,
            },
        )

    async def async_step_keep_shown(
        self,
        user_input: dict[str, str] | None = None,  # noqa: ARG002 - a menu choice
    ) -> RepairsFlowResult:
        """Keep each held total at its value in Home Assistant, with an offset."""
        if (coordinator := self._held_coordinator()) is None:
            return self.async_abort(reason="not_held")
        coordinator.async_keep_shown_totals()
        return self.async_create_entry(data={})

    async def async_step_take_device(
        self,
        user_input: dict[str, str] | None = None,  # noqa: ARG002 - a menu choice
    ) -> RepairsFlowResult:
        """Switch each held total to the inverter's value."""
        if (coordinator := self._held_coordinator()) is None:
            return self.async_abort(reason="not_held")
        await coordinator.async_take_device_totals()
        return self.async_create_entry(data={})

    def _device_page(self) -> str:
        """Return the inverter's device page, whose menu offers the diagnostics.

        The diagnostics download itself needs a signed URL that expires within a
        minute, so the link can only lead to the page that offers it.
        """
        devices = device_registry.async_entries_for_config_entry(
            device_registry.async_get(self.hass), self._entry_id
        )
        if devices:
            return f"/config/devices/device/{devices[0].id}"
        return SETTINGS_PAGE

    def _report_url(self, coordinator: EcoflowCoordinator) -> str:
        """Return a bug report with the form's fields filled in from the device."""
        held = sorted(coordinator.long_held_totals)
        fields = {
            "template": "bug_report.yml",
            "title": f"Energy totals held for over a day: {', '.join(held)}",
            "device_type": coordinator.inverter_model.traits.display_name,
            "description": (
                "Repairs reported these energy totals as held for over a day, "
                "which I believe is wrong:\n\n"
                + HeldTotalsOffer(coordinator).describe()
            ),
            "steps": (
                "Repairs showed the issue that energy totals have been held for "
                "over a day."
            ),
        }
        return f"{BUG_REPORT_URL}?{urlencode(fields, quote_via=quote)}"


class AlertRepairFlow(RepairsFlow):
    """Ignore an alert this time, for a day, until the next release, or for good."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    def _watchdog(self) -> watchdog.Watchdog | None:
        return watchdog.running(str(self._data.get("entry_id", "")))

    async def async_step_init(
        self,
        user_input: dict[str, str] | None = None,  # noqa: ARG002 - not a choice
    ) -> RepairsFlowResult:
        """Show what was seen, and the choices."""
        if self._watchdog() is None:
            return self.async_abort(reason="not_watching")
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "ignore_once",
                "ignore_day",
                "ignore_release",
                "ignore_forever",
            ],
            description_placeholders={
                key: str(self._data.get(key, ""))
                for key in ("title", "message", "count", "first", "last")
            },
        )

    async def async_step_ignore_release(
        self,
        user_input: dict[str, str] | None = None,  # noqa: ARG002 - a menu choice
    ) -> RepairsFlowResult:
        """Ignore the alert until another version of the integration runs."""
        if (running := self._watchdog()) is None:
            return self.async_abort(reason="not_watching")
        running.async_ignore_until_next_release(str(self._data.get("alert", "")))
        return self.async_create_entry(data={})

    async def async_step_ignore_once(
        self,
        user_input: dict[str, str] | None = None,  # noqa: ARG002 - a menu choice
    ) -> RepairsFlowResult:
        """Ignore the alert until what raised it goes away and comes back."""
        if (running := self._watchdog()) is None:
            return self.async_abort(reason="not_watching")
        running.async_ignore_this_time(str(self._data.get("alert", "")))
        return self.async_create_entry(data={})

    async def async_step_ignore_forever(
        self,
        user_input: dict[str, str] | None = None,  # noqa: ARG002 - a menu choice
    ) -> RepairsFlowResult:
        """Ignore the alert until the verbosity is set back to Essential."""
        if (running := self._watchdog()) is None:
            return self.async_abort(reason="not_watching")
        running.async_ignore_permanently(str(self._data.get("alert", "")))
        return self.async_create_entry(data={})

    async def async_step_ignore_day(
        self,
        user_input: dict[str, str] | None = None,  # noqa: ARG002 - a menu choice
    ) -> RepairsFlowResult:
        """Ignore the alert for 24 hours."""
        if (running := self._watchdog()) is None:
            return self.async_abort(reason="not_watching")
        running.async_ignore_for_a_day(str(self._data.get("alert", "")))
        return self.async_create_entry(data={})


class ConfirmRepairFlow(RepairsFlow):
    """Explain a fix, and make it once the user confirms."""

    def __init__(self, offer: type[ConfirmedOffer], entry_id: str) -> None:
        self._offer_type = offer
        self._entry_id = entry_id

    def _offer(self) -> ConfirmedOffer | None:
        """Return the offer while its problem is there."""
        if (coordinator := _coordinator_of(self.hass, self._entry_id)) is None:
            return None
        offer = self._offer_type(coordinator)
        return offer if offer.needed else None

    async def async_step_init(
        self,
        user_input: dict[str, str] | None = None,  # noqa: ARG002 - not a choice
    ) -> RepairsFlowResult:
        """Explain the choice before anything changes.

        Home Assistant passes the issue id as this step's input, which must never
        count as the user confirming.
        """
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        """Make the fix once the user submits the form."""
        if (offer := self._offer()) is None:
            return self.async_abort(reason="not_needed")
        if user_input is None:
            return self.async_show_form(
                step_id="confirm", description_placeholders=offer.placeholders
            )
        try:
            await offer.async_fix()
        except HomeAssistantError as err:
            # Aborting leaves the issue up, to try again later.
            return self.async_abort(
                reason="cannot_fix", description_placeholders={"error": str(err)}
            )
        return self.async_create_entry(data={})


class IgnorableRepairFlow(ConfirmRepairFlow):
    """Make a fix, or ignore the issue, which Home Assistant's own fix dialog can't."""

    def __init__(
        self, offer: type[ConfirmedOffer], entry_id: str, issue_id: str
    ) -> None:
        super().__init__(offer, entry_id)
        self._issue_id = issue_id

    async def async_step_init(
        self,
        user_input: dict[str, str] | None = None,  # noqa: ARG002 - not a choice
    ) -> RepairsFlowResult:
        """Explain the fix, and show the choices."""
        if (offer := self._offer()) is None:
            return self.async_abort(reason="not_needed")
        return self.async_show_menu(
            step_id="init",
            menu_options=["fix", "ignore"],
            description_placeholders=offer.placeholders,
        )

    async def async_step_fix(
        self,
        user_input: dict[str, str] | None = None,  # noqa: ARG002 - a menu choice
    ) -> RepairsFlowResult:
        """Make the fix."""
        return await self.async_step_confirm({})

    async def async_step_ignore(
        self,
        user_input: dict[str, str] | None = None,  # noqa: ARG002 - a menu choice
    ) -> RepairsFlowResult:
        """Ignore the issue this dialog was opened from."""
        if ir.async_get(self.hass).async_get_issue(DOMAIN, self._issue_id) is None:
            return self.async_abort(reason="not_needed")
        ir.async_ignore_issue(self.hass, DOMAIN, self._issue_id, True)
        # Finishing the flow would delete the issue, and with it that it is ignored.
        return self.async_abort(reason="ignored")


async def async_create_fix_flow(
    hass: HomeAssistant,  # noqa: ARG001 - required by the repairs platform
    issue_id: str,
    data: dict[str, Any] | None,
) -> RepairsFlow:
    """Create the fix flow for a repairs issue raised by this integration."""
    data = data or {}
    if data.get("flow") == "alert":
        return AlertRepairFlow(data)
    entry_id = str(data.get("entry_id", ""))
    for offer in OFFERS:
        if issubclass(offer, ConfirmedOffer) and issues.is_kind(offer.kind, issue_id):
            if offer.ignorable:
                return IgnorableRepairFlow(offer, entry_id, issue_id)
            return ConfirmRepairFlow(offer, entry_id)
    return HeldTotalsRepairFlow(entry_id)
