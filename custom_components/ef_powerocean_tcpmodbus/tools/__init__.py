"""Tools for checking an inverter or a problem with it, run as actions."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers import device_registry

if TYPE_CHECKING:
    from ..coordinator import EcoflowCoordinator


def device_id(coordinator: EcoflowCoordinator) -> str | None:
    devices = device_registry.async_entries_for_config_entry(
        device_registry.async_get(coordinator.hass), coordinator.config_entry.entry_id
    )
    return devices[0].id if devices else None


def device_page(coordinator: EcoflowCoordinator) -> str:
    """Return a link to the device page for a notification that offers a report.

    The diagnostics download needs a signed URL that expires within a minute, so the
    link goes to the page whose menu offers it.
    """
    if (device := device_id(coordinator)) is None:
        return "device page"
    return f"[device page](/config/devices/device/{device})"
