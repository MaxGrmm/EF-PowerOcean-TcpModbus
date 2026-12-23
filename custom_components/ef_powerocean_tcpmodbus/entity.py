"""Base entity for EF-PowerOcean-TcpModbus."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import EcoflowCoordinator
from .definitions import (
    ControlNumberEntityDescription,
    ControlSelectEntityDescription,
    shown_keys,
)


@callback
def async_remove_entity(
    hass: HomeAssistant, entry: ConfigEntry, platform: str, key: str
) -> None:
    """Remove an entity that is no longer created, if the registry still has it."""
    registry = er.async_get(hass)
    if entity_id := registry.async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}_{key}"
    ):
        registry.async_remove(entity_id)


class EcoFlowBaseEntity(CoordinatorEntity[EcoflowCoordinator]):
    """An entity of the inverter's device, made from one description."""

    _attr_has_entity_name = True
    # What the last write through _async_write_reading showed. None until then,
    # so the first update always writes over what was shown as the entity was added.
    _last_shown: tuple[object, ...] | None = None

    def __init__(
        self,
        coordinator: EcoflowCoordinator,
        entry: ConfigEntry,
        description: EntityDescription,
    ) -> None:
        # The keys this entity shows, which the coordinator reads on demand.
        super().__init__(coordinator, context=shown_keys(description))
        self._entry_id = entry.entry_id
        self.entity_description = description
        self._attr_unique_id = f"{self._entry_id}_{description.key}"
        self._attr_translation_key = description.key

    @property
    def device_info(self) -> DeviceInfo:
        """Return Home Assistant device info."""
        identity = self.coordinator.identity
        identifiers = {(DOMAIN, self._entry_id)}
        model = self.coordinator.inverter_model.traits.display_name
        # Device infos became dataclasses, and setting a key on one afterwards
        # stops working in Home Assistant 2027.12, so the firmware is passed in.
        # Left out while unknown, so it does not clear a version the registry holds.
        if identity.firmware_version:
            return DeviceInfo(
                identifiers=identifiers,
                name="EcoFlow PowerOcean",
                manufacturer="EcoFlow",
                model=model,
                serial_number=identity.serial_number,
                sw_version=identity.firmware_version,
            )
        return DeviceInfo(
            identifiers=identifiers,
            name="EcoFlow PowerOcean",
            manufacturer="EcoFlow",
            model=model,
            serial_number=identity.serial_number,
        )

    @callback
    def _async_write_reading(self, key: str, *shown: object) -> None:
        """Write the state if the poll brought *key* or what it shows changed.

        A steady reading is written again, as Home Assistant's statistics and
        integral helpers go by when it was last reported (#301). One the poll left
        out is not, since the value shown is then an old one.

        Whether the entity is available is part of what it shows: a value that
        holds steady must still be written as it becomes unavailable on a failed
        read, and as it becomes available again on the next good one (#219).
        """
        available = self.available
        snapshot = (available, *shown)
        reported = available and (self.coordinator.data or {}).get(key) is not None
        if not reported and snapshot == self._last_shown:
            return
        self._last_shown = snapshot
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        # An idle link the inverter closed is no reason: a request reopens it.
        if not super().available:
            return False
        # A reading the checks show to be wrong, such as a system level of 0 while
        # the batteries are full (#200) or one that stopped updating (#227), is not
        # shown as if it were real.
        description = self.entity_description
        if description.key in self.coordinator.control.reading_checks.distrusted:
            return False
        # Controls that only act while the device follows us carry a rule.
        if (
            isinstance(
                description,
                ControlNumberEntityDescription | ControlSelectEntityDescription,
            )
            and description.availability is not None
        ):
            return description.availability(self.coordinator.control.status)
        return True
