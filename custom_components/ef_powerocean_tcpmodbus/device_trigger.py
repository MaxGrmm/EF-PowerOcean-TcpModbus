"""Device triggers for the events the integration fires.

They let the automation editor offer the events under the inverter, instead of a
manual event trigger with the event type typed in. Each one is an event trigger
for the device's own events underneath.
"""

from __future__ import annotations

from typing import Any, Final

import voluptuous as vol
from homeassistant.components.device_automation import DEVICE_TRIGGER_BASE_SCHEMA
from homeassistant.components.homeassistant.triggers import event as event_trigger
from homeassistant.const import CONF_DEVICE_ID, CONF_DOMAIN, CONF_PLATFORM, CONF_TYPE
from homeassistant.core import CALLBACK_TYPE, HomeAssistant
from homeassistant.helpers.trigger import TriggerActionType, TriggerInfo
from homeassistant.helpers.typing import ConfigType

from .const import (
    DOMAIN,
    EVENT_COMMAND_EXPIRED,
    EVENT_CONTROL_TEST_FINISHED,
    EVENT_CONTROL_TEST_STARTED,
    EVENT_FIRMWARE_CHANGED,
    EVENT_READING_CHECK_CLEARED,
    EVENT_READING_CHECK_FAILED,
)

# The trigger type is the event type without the domain, so the names in the
# translations read like the events.
TRIGGER_EVENTS: Final = {
    event.removeprefix(f"{DOMAIN}_"): event
    for event in (
        EVENT_COMMAND_EXPIRED,
        EVENT_CONTROL_TEST_STARTED,
        EVENT_CONTROL_TEST_FINISHED,
        EVENT_READING_CHECK_FAILED,
        EVENT_READING_CHECK_CLEARED,
        EVENT_FIRMWARE_CHANGED,
    )
}

TRIGGER_SCHEMA: Final = DEVICE_TRIGGER_BASE_SCHEMA.extend(
    {vol.Required(CONF_TYPE): vol.In(TRIGGER_EVENTS)}
)


async def async_get_triggers(
    hass: HomeAssistant,  # noqa: ARG001 - required by the platform API
    device_id: str,
) -> list[dict[str, Any]]:
    """Return the triggers an inverter offers."""
    return [
        {
            CONF_PLATFORM: "device",
            CONF_DOMAIN: DOMAIN,
            CONF_DEVICE_ID: device_id,
            CONF_TYPE: trigger_type,
        }
        for trigger_type in TRIGGER_EVENTS
    ]


async def async_attach_trigger(
    hass: HomeAssistant,
    config: ConfigType,
    action: TriggerActionType,
    trigger_info: TriggerInfo,
) -> CALLBACK_TYPE:
    """Listen for the trigger's event from this device only."""
    event_config = event_trigger.TRIGGER_SCHEMA(
        {
            event_trigger.CONF_PLATFORM: "event",
            event_trigger.CONF_EVENT_TYPE: TRIGGER_EVENTS[config[CONF_TYPE]],
            event_trigger.CONF_EVENT_DATA: {CONF_DEVICE_ID: config[CONF_DEVICE_ID]},
        }
    )
    return await event_trigger.async_attach_trigger(
        hass, event_config, action, trigger_info, platform_type="device"
    )
