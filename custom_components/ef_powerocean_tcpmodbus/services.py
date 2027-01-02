"""Actions for EF-PowerOcean-TcpModbus."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_DEVICE_ID, ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import ATTR_MODE, DOMAIN
from .coordinator import EcoflowConfigEntry, EcoflowCoordinator
from .powerocean.const import CONTROL_FEATURES
from .powerocean.control_test_checks import MAX_IMPORT_LIMIT_W, ControlTestMode
from .powerocean.control_test_core import MIN_TEST_POWER_W
from .powerocean.models import ControlFeature

SERVICE_SET_BATTERY_COMMAND: Final = "set_battery_command"
SERVICE_RUN_CONTROL_TEST: Final = "run_control_test"
SERVICE_CANCEL_CONTROL_TEST: Final = "cancel_control_test"
SERVICE_RUN_REGISTER_SCAN: Final = "run_register_scan"
SERVICE_EXPORT_HISTORY: Final = "export_history"
ATTR_CONFIRM: Final = "confirm"
ATTR_POWER: Final = "power"
ATTR_CHARGE_LIMIT_SOC: Final = "charge_limit_soc"
ATTR_EXPIRE_IN: Final = "expire_in"
ATTR_START_TIME: Final = "start_time"
ATTR_END_TIME: Final = "end_time"

# Numbers are coerced because external controllers such as Predbat send templated
# strings.
# The inverter is named by its device or by any of its entities, such as the
# Battery Mode select. Left out, it is the only inverter set up.
INVERTER_NAMED_TWICE: Final = (
    "Name the inverter by its device or by one of its entities, not both"
)
INVERTER_FIELDS: Final = {
    vol.Exclusive(ATTR_DEVICE_ID, "inverter", msg=INVERTER_NAMED_TWICE): cv.string,
    vol.Exclusive(ATTR_ENTITY_ID, "inverter", msg=INVERTER_NAMED_TWICE): cv.entity_id,
}

SET_BATTERY_COMMAND_SCHEMA: Final = vol.Schema(
    {
        **INVERTER_FIELDS,
        vol.Required(ATTR_MODE): vol.In([str(feature) for feature in ControlFeature]),
        vol.Optional(ATTR_POWER): vol.All(vol.Coerce(float), vol.Range(min=0)),
        vol.Optional(ATTR_CHARGE_LIMIT_SOC): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=100)
        ),
        vol.Optional(ATTR_EXPIRE_IN): vol.All(
            vol.Coerce(float), vol.Range(min=60, max=86_400)
        ),
    }
)


# The confirmation is a field of its own, and required, so the action is never
# started by leaving a default in place.
RUN_CONTROL_TEST_SCHEMA: Final = vol.Schema(
    {
        **INVERTER_FIELDS,
        vol.Required(ATTR_CONFIRM): cv.boolean,
        # One mode, or a list of them.
        vol.Optional(ATTR_MODE, default=[str(ControlTestMode.METHODS)]): vol.All(
            cv.ensure_list,
            vol.Length(min=1),
            [vol.In([str(mode) for mode in ControlTestMode])],
        ),
        # Each mode checks its own range when the run starts.
        vol.Optional(ATTR_POWER): vol.All(
            vol.Coerce(float), vol.Range(min=MIN_TEST_POWER_W, max=MAX_IMPORT_LIMIT_W)
        ),
    }
)

CANCEL_CONTROL_TEST_SCHEMA: Final = vol.Schema(INVERTER_FIELDS)

# Read-only, so it needs no confirmation.
RUN_REGISTER_SCAN_SCHEMA: Final = vol.Schema(INVERTER_FIELDS)

EXPORT_HISTORY_SCHEMA: Final = vol.Schema(
    {
        vol.Optional(ATTR_DEVICE_ID): cv.string,
        vol.Optional(ATTR_START_TIME): cv.datetime,
        vol.Optional(ATTR_END_TIME): cv.datetime,
    }
)


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration's actions."""

    async def async_set_battery_command(call: ServiceCall) -> None:
        feature = ControlFeature(call.data[ATTR_MODE])
        definition = CONTROL_FEATURES[feature]
        power = call.data.get(ATTR_POWER)
        placeholders = {"mode": str(feature)}
        # Handle zero specifically, since 0 means no limit at all. A mode whose power
        # is optional keeps the number's value when it is left out.
        if definition.has_power and (
            power == 0 or (power is None and not definition.power_optional)
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="power_required",
                translation_placeholders=placeholders,
            )
        if not definition.has_power and power is not None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="power_not_allowed",
                translation_placeholders=placeholders,
            )

        coordinator = _coordinator_for(hass, call.data)
        if feature is not ControlFeature.AUTOMATIC and not coordinator.control.enabled:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="modbus_control_off"
            )

        await coordinator.control.async_set_command(
            feature,
            power=power,
            charge_limit_soc=call.data.get(ATTR_CHARGE_LIMIT_SOC),
            expire_in_s=call.data.get(ATTR_EXPIRE_IN),
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_BATTERY_COMMAND,
        async_set_battery_command,
        schema=SET_BATTERY_COMMAND_SCHEMA,
    )

    async def async_run_control_test(call: ServiceCall) -> None:
        """Start the control test and return at once.

        A run takes 5 to 30 minutes for each mode. Waiting for it
        here would tie it to the caller: the app's connection drops when the
        phone locks, and Developer Tools then shows an error for a test that is
        in fact still running. The Control Test sensor follows the run, and a
        notification says when the report is ready.
        """
        if not call.data[ATTR_CONFIRM]:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="control_test_not_confirmed"
            )
        control_test = _coordinator_for(hass, call.data).control_test
        control_test.async_start(
            call.data.get(ATTR_POWER),
            [ControlTestMode(mode) for mode in call.data[ATTR_MODE]],
        )

    async def async_cancel_control_test(call: ServiceCall) -> None:
        coordinator = _coordinator_for(hass, call.data)
        coordinator.feature_tests.withdraw()
        await coordinator.control_test.async_cancel()

    hass.services.async_register(
        DOMAIN,
        SERVICE_RUN_CONTROL_TEST,
        async_run_control_test,
        schema=RUN_CONTROL_TEST_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CANCEL_CONTROL_TEST,
        async_cancel_control_test,
        schema=CANCEL_CONTROL_TEST_SCHEMA,
    )

    async def async_run_register_scan(call: ServiceCall) -> None:
        """Start the register scan and return at once, as the control test does.

        It reads a few hundred addresses between the polls, which takes a minute or
        two, and a notification says when the report is in the diagnostics.
        """
        _coordinator_for(hass, call.data).register_scan.async_start()

    hass.services.async_register(
        DOMAIN,
        SERVICE_RUN_REGISTER_SCAN,
        async_run_register_scan,
        schema=RUN_REGISTER_SCAN_SCHEMA,
    )

    async def async_export_history(call: ServiceCall) -> None:
        await _coordinator_for(hass, call.data).history_export.async_run(
            call.data.get(ATTR_START_TIME), call.data.get(ATTR_END_TIME)
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_EXPORT_HISTORY,
        async_export_history,
        schema=EXPORT_HISTORY_SCHEMA,
    )


def _entry_ids(device: dr.DeviceEntry | dr.ChildDeviceEntry) -> set[str]:
    """Return the config entries of a device.

    Home Assistant 2026.10 gives a device a single config_entry_id and deprecates
    config_entries, which older versions still need.
    """
    if hasattr(device, "config_entry_id"):
        return {device.config_entry_id} if device.config_entry_id else set()
    return set(device.config_entries)


def _coordinator_for(
    hass: HomeAssistant, data: Mapping[str, Any]
) -> EcoflowCoordinator:
    """Return the coordinator of the inverter an action names.

    By its device, by one of its entities, or, named by neither, the only inverter
    set up.
    """
    if (device_id := data.get(ATTR_DEVICE_ID)) is not None:
        return _coordinator_for_device(hass, device_id)
    if (entity_id := data.get(ATTR_ENTITY_ID)) is not None:
        return _coordinator_for_entity(hass, entity_id)
    loaded = _loaded_entries(hass)
    if not loaded:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_inverter"
        )
    if len(loaded) > 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="inverter_required"
        )
    return loaded[0].runtime_data


def _loaded_entries(hass: HomeAssistant) -> list[EcoflowConfigEntry]:
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]


def _loaded_entry(hass: HomeAssistant, entry_id: str) -> EcoflowConfigEntry | None:
    entry: EcoflowConfigEntry | None = hass.config_entries.async_get_entry(entry_id)
    if (
        entry is not None
        and entry.domain == DOMAIN
        and entry.state is ConfigEntryState.LOADED
    ):
        return entry
    return None


def _coordinator_for_device(hass: HomeAssistant, device_id: str) -> EcoflowCoordinator:
    """Return the coordinator of a device this integration has set up."""
    if device := dr.async_get(hass).async_get(device_id):
        for entry_id in _entry_ids(device):
            if entry := _loaded_entry(hass, entry_id):
                return entry.runtime_data
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="unknown_device",
        translation_placeholders={"device_id": device_id},
    )


def _coordinator_for_entity(hass: HomeAssistant, entity_id: str) -> EcoflowCoordinator:
    """Return the coordinator of an entity this integration has set up."""
    registered = er.async_get(hass).async_get(entity_id)
    if (
        registered is not None
        and registered.platform == DOMAIN
        and registered.config_entry_id is not None
        and (entry := _loaded_entry(hass, registered.config_entry_id))
    ):
        return entry.runtime_data
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="unknown_entity",
        translation_placeholders={"entity_id": entity_id},
    )
