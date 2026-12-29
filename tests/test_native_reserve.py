"""The offer to leave the Battery Reserve to an inverter whose firmware keeps it."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from string import Formatter
from typing import Any
from unittest.mock import PropertyMock, patch

import pytest
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.ef_powerocean_tcpmodbus import const
from custom_components.ef_powerocean_tcpmodbus.health.repair_offers import (
    RESERVE_DOCS_URL,
    NativeReserveOffer,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    registers as register_map,
)
from custom_components.ef_powerocean_tcpmodbus.tools.control_test import ControlTest
from tests.fake_inverter import HOST, FakeInverter
from tests.harness import MockConfigEntry

SERIAL = "HJ31ZAS2TEST0001"
OLD, NEW = "3.0.21.24", "3.0.22.23"
RESERVE = register_map.REGISTERS_BY_KEY["min_soc_limit"].address

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

type SetUp = Callable[..., Awaitable[MockConfigEntry]]


def update_to(inverter: FakeInverter, firmware: str) -> None:
    number = int.from_bytes(bytes(int(part) for part in firmware.split(".")))
    address = register_map.FIRMWARE_VERSION.address
    inverter.registers[address] = number & 0xFFFF
    inverter.registers[address + 1] = number >> 16


@pytest.fixture
async def set_up(hass: HomeAssistant, inverter: FakeInverter) -> AsyncIterator[SetUp]:
    inverter.serve_serial(SERIAL, register_map.SERIAL_NUMBER.address)
    inverter.registers[RESERVE] = 11
    entries: list[MockConfigEntry] = []

    async def set_up_entry(
        firmware: str = NEW, model: str = "powerocean_plus", **options: Any
    ) -> MockConfigEntry:
        update_to(inverter, firmware)
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            unique_id=SERIAL,
            minor_version=3,
            data={const.CONF_HOST: HOST, const.CONF_PORT: inverter.port},
            options={const.CONF_INVERTER_MODEL: model, **options},
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert await async_setup_component(hass, "repairs", {})
        await hass.async_block_till_done()
        entries.append(entry)
        # The offer needs a reading, which the poll that raises issues sets last.
        await poll(entry)
        return entry

    yield set_up_entry
    for entry in entries:
        await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def poll(entry: MockConfigEntry) -> None:
    """Poll once, as if the poll interval had passed since the last one."""
    entry.runtime_data._energy_processor.last_time = None
    await entry.runtime_data.async_refresh()


def offers(hass: HomeAssistant) -> list[ir.IssueEntry]:
    """Return the offers shown, without the ones the user ignored."""
    return [
        issue
        for issue in ir.async_get(hass).issues.values()
        if issue.translation_key == NativeReserveOffer.kind
        and issue.active
        and issue.dismissed_version is None
    ]


async def choose(hass: HomeAssistant, choice: str) -> dict[str, Any]:
    """Pick *choice* in the dialog, through Home Assistant's own flow manager."""
    manager = repairs_flow_manager(hass)
    assert manager is not None
    issue_id = offers(hass)[0].issue_id
    menu = await manager.async_init(
        const.DOMAIN, context={"issue_id": issue_id}, data={"issue_id": issue_id}
    )
    done = await manager.async_configure(menu["flow_id"], {"next_step_id": choice})
    await hass.async_block_till_done()
    return dict(done)


@pytest.mark.parametrize(
    ("setting", "offered"),
    (
        ({}, True),
        ({"firmware": OLD}, False),
        ({"model": "powerocean_three_phase"}, False),
        ({"battery_reserve": "native"}, False),
    ),
)
async def test_only_an_emulated_reserve_on_a_supporting_firmware_is_offered(
    hass: HomeAssistant, set_up: SetUp, setting: dict[str, str], offered: bool
) -> None:
    entry = await set_up(**setting)

    assert bool(offers(hass)) is offered
    # Nothing changes before the user chose.
    assert entry.options.get(const.CONF_BATTERY_RESERVE) == setting.get(
        "battery_reserve"
    )


async def test_an_update_while_running_brings_the_offer(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    entry = await set_up(OLD)
    assert offers(hass) == []

    update_to(inverter, NEW)
    await entry.runtime_data.async_read_device_info()
    await poll(entry)

    assert len(offers(hass)) == 1


@pytest.mark.parametrize(("ours", "after"), ((16, 16), (0, 11), (11, 11)))
async def test_switching_keeps_the_higher_reserve(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter, ours: int, after: int
) -> None:
    entry = await set_up()
    await entry.runtime_data.control.async_set_battery_reserve_soc(ours)

    done = await choose(hass, "fix")

    assert done["type"] == "create_entry"
    assert entry.options[const.CONF_BATTERY_RESERVE] == "native"
    assert inverter.registers[RESERVE] == after
    await poll(entry)
    control = entry.runtime_data.control
    assert control.reserve_native
    assert control.battery_reserve_soc == after
    assert offers(hass) == []
    # What only the emulated reserve needs goes, rather than stay as unavailable.
    entities = er.async_get(hass)
    for platform, key in (
        ("sensor", "min_soc_limit"),
        ("switch", "battery_reserve_charge"),
    ):
        unique_id = f"{entry.entry_id}_{key}"
        assert not entities.async_get_entity_id(platform, const.DOMAIN, unique_id)


async def test_keeping_emulated_does_not_ask_again(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    entry = await set_up()
    # Shows that the names used for the entities that go away exist.
    assert er.async_get(hass).async_get_entity_id(
        "sensor", const.DOMAIN, f"{entry.entry_id}_min_soc_limit"
    )

    done = await choose(hass, "ignore")
    assert (done["type"], done["reason"]) == ("abort", "ignored")

    update_to(inverter, "3.0.23.1")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await poll(entry)
    assert NativeReserveOffer(entry.runtime_data).needed
    assert offers(hass) == []
    assert not entry.runtime_data.control.reserve_native
    assert inverter.registers[RESERVE] == 11


async def test_a_running_control_test_puts_the_switch_off(
    hass: HomeAssistant, set_up: SetUp, inverter: FakeInverter
) -> None:
    """The test writes the reserve register itself and sets it back."""
    entry = await set_up()
    await entry.runtime_data.control.async_set_battery_reserve_soc(16)

    with patch.object(
        ControlTest, "running", new_callable=PropertyMock, return_value=True
    ):
        done = await choose(hass, "fix")

    assert (done["type"], done["reason"]) == ("abort", "cannot_fix")
    assert const.CONF_BATTERY_RESERVE not in entry.options
    assert inverter.registers[RESERVE] == 11
    assert len(offers(hass)) == 1


async def test_every_language_uses_only_what_the_offer_fills_in(
    set_up: SetUp,
) -> None:
    offer = NativeReserveOffer((await set_up()).runtime_data)

    def used(text: str) -> set[str]:
        return {name for _, name, _, _ in Formatter().parse(text) if name}

    for path in sorted(Path(const.__file__).parent.glob("translations/*.json")):
        issue = json.loads(path.read_text(encoding="utf-8"))["issues"][offer.kind]
        assert used(issue["title"]) == set(offer.issue_placeholders), path.name
        step = issue["fix_flow"]["step"]["init"]
        assert used(step["description"]) == set(offer.placeholders), path.name
        assert set(step["menu_options"]) == {"fix", "ignore"}


def test_the_docs_link_leads_to_its_section() -> None:
    page, anchor = RESERVE_DOCS_URL.split("/blob/main/")[1].split("#")
    text = (Path(__file__).parents[1] / page).read_text(encoding="utf-8")
    headings = re.findall(r"^#+ (.+)$", text, re.MULTILINE)
    assert anchor in {heading.lower().replace(" ", "-") for heading in headings}
