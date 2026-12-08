"""The integration's events, offered as device triggers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from homeassistant.components import automation
from homeassistant.components.device_automation import (
    DeviceAutomationType,
    async_get_device_automations,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component

from custom_components.ef_powerocean_tcpmodbus import const, device_trigger
from tests.harness import MockConfigEntry, async_capture_events

INTEGRATION = Path(const.__file__).parent


def _device(hass: HomeAssistant, serial: str) -> str:
    entry = MockConfigEntry(domain=const.DOMAIN, state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    return (
        dr.async_get(hass)
        .async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, serial)}
        )
        .id
    )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_inverter_offers_a_trigger_for_each_event(
    hass: HomeAssistant,
) -> None:
    device_id = _device(hass, "HJ31")

    triggers = (
        await async_get_device_automations(
            hass, DeviceAutomationType.TRIGGER, [device_id]
        )
    )[device_id]

    assert {
        trigger["type"] for trigger in triggers if trigger["domain"] == const.DOMAIN
    } == {
        "command_expired",
        "control_test_started",
        "control_test_finished",
        "reading_check_failed",
        "reading_check_cleared",
        "firmware_changed",
    }


@pytest.mark.parametrize("language", ("en", "de"))
def test_every_trigger_has_a_name(language: str) -> None:
    translations = json.loads(
        (INTEGRATION / "translations" / f"{language}.json").read_text()
    )

    assert set(translations["device_automation"]["trigger_type"]) == set(
        device_trigger.TRIGGER_EVENTS
    )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_trigger_fires_for_its_own_inverter_only(
    hass: HomeAssistant,
) -> None:
    device_id = _device(hass, "HJ31")
    other_id = _device(hass, "HJ32")
    fired = async_capture_events(hass, "test_triggered")
    assert await async_setup_component(
        hass,
        automation.DOMAIN,
        {
            automation.DOMAIN: {
                "triggers": {
                    "trigger": "device",
                    "domain": const.DOMAIN,
                    "device_id": device_id,
                    "type": "firmware_changed",
                },
                "actions": {
                    "event": "test_triggered",
                    "event_data": {"to": "{{ trigger.event.data.to }}"},
                },
            }
        },
    )

    hass.bus.async_fire(
        const.EVENT_FIRMWARE_CHANGED, {"device_id": other_id, "to": "6.50.99.170"}
    )
    hass.bus.async_fire(const.EVENT_COMMAND_EXPIRED, {"device_id": device_id})
    hass.bus.async_fire(
        const.EVENT_FIRMWARE_CHANGED, {"device_id": device_id, "to": "6.50.99.171"}
    )
    await hass.async_block_till_done()

    assert [event.data["to"] for event in fired] == ["6.50.99.171"]
