"""The control test a beta asks for in repairs, on a set-up entry."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from string import Formatter
from typing import Any
from unittest.mock import Mock, PropertyMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from custom_components.ef_powerocean_tcpmodbus import const
from custom_components.ef_powerocean_tcpmodbus.powerocean.control_test_checks import (
    ControlTestMode,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import InverterModel
from custom_components.ef_powerocean_tcpmodbus.repairs import async_create_fix_flow
from custom_components.ef_powerocean_tcpmodbus.tools import beta_tests
from custom_components.ef_powerocean_tcpmodbus.tools.beta_tests import (
    BetaTest,
    BetaTests,
)
from tests.fake_inverter import HOST, FakeInverter
from tests.harness import MockConfigEntry

MODEL = InverterModel.POWEROCEAN_THREE_PHASE
ASKED = BetaTest(
    "reserve",
    frozenset({MODEL}),
    (ControlTestMode.BATTERY_RESERVE,),
    "https://example.com/pull/1",
)
FIRMWARE = "3.0.20.54"
READY = {
    "battery_soc": 50.0,
    "house_power": 800.0,
    "solar_power": 0.0,
    "min_soc_limit": 10,
}

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


def run_version(monkeypatch: pytest.MonkeyPatch, version: str) -> None:
    monkeypatch.setattr(BetaTests, "version", PropertyMock(return_value=version))


@pytest.fixture
async def coordinator(
    hass: HomeAssistant, inverter: FakeInverter, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Any]:
    monkeypatch.setattr(beta_tests, "BETA_TESTS", (ASKED,))
    run_version(monkeypatch, "2.16.0-beta.1")
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        minor_version=3,
        data={const.CONF_HOST: HOST, const.CONF_PORT: inverter.port},
        options={const.CONF_INVERTER_MODEL: MODEL.value},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    running = entry.runtime_data
    running.identity.firmware_version = FIRMWARE
    running.data = {**running.data, **READY}
    running.repair_offers.update()
    yield running
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


def offers(hass: HomeAssistant) -> list[ir.IssueEntry]:
    return [
        issue
        for (domain, name), issue in ir.async_get(hass).issues.items()
        if domain == const.DOMAIN and name.startswith("beta_test_wanted")
    ]


async def open_dialog(hass: HomeAssistant) -> Any:
    issue = offers(hass)[0]
    flow = await async_create_fix_flow(hass, issue.issue_id, dict(issue.data or {}))
    flow.hass, flow.flow_id, flow.handler = hass, "flow", const.DOMAIN
    return flow


def finish(coordinator: Any, *verdicts: str, firmware: str = FIRMWARE) -> None:
    coordinator.control_test._reports = {
        "battery_reserve": {
            "firmware_version": firmware,
            "features": [],
            "checks": [{"verdict": verdict} for verdict in verdicts],
        }
    }
    coordinator.repair_offers.update()


async def test_the_version_is_the_one_installed(
    hass: HomeAssistant, coordinator: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.undo()
    manifest = Path(const.__file__).parent / "manifest.json"

    assert coordinator.beta_tests.version == json.loads(manifest.read_text())["version"]
    assert hass.config.components >= {const.DOMAIN}


async def test_only_a_beta_on_a_named_model_asks(
    hass: HomeAssistant, coordinator: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert len(offers(hass)) == 1

    run_version(monkeypatch, "2.16.0")
    coordinator.repair_offers.update()
    assert offers(hass) == []

    run_version(monkeypatch, "2.16.0-beta.2")
    coordinator.inverter_model = InverterModel.POWEROCEAN_PLUS
    coordinator.repair_offers.update()
    assert offers(hass) == []


async def test_an_unknown_firmware_is_not_asked(
    hass: HomeAssistant, coordinator: Any
) -> None:
    coordinator.identity.firmware_version = None
    coordinator.repair_offers.update()

    assert offers(hass) == []


async def test_it_asks_until_a_test_of_this_firmware_shows_something(
    hass: HomeAssistant, coordinator: Any
) -> None:
    finish(coordinator, "inconclusive", "skipped")
    assert len(offers(hass)) == 1
    finish(coordinator, "passed", "failed", firmware="3.0.19.1")
    assert len(offers(hass)) == 1

    finish(coordinator, "inconclusive", "failed")
    assert offers(hass) == []

    coordinator.identity.firmware_version = "3.0.21.24"
    coordinator.repair_offers.update()
    assert [issue.issue_id[-9:] for issue in offers(hass)] == ["3.0.21.24"]


async def test_confirming_starts_the_modes_it_asks_for(
    hass: HomeAssistant, coordinator: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    start = Mock()
    monkeypatch.setattr(coordinator.control_test, "async_start", start)
    flow = await open_dialog(hass)

    menu = await flow.async_step_init({"issue_id": "any"})
    assert (menu["type"], menu["menu_options"]) == ("menu", ["fix", "ignore"])
    start.assert_not_called()

    assert (await flow.async_step_fix())["type"] == "create_entry"
    start.assert_called_once_with(
        modes=(ControlTestMode.BATTERY_RESERVE,), share_at=ASKED.url
    )


@pytest.mark.parametrize(
    ("reading", "error"),
    (
        ({"battery_soc": 14.0}, "beta_test_soc"),
        ({"battery_soc": 86.0}, "beta_test_soc"),
        # The inverter stops discharging at its own reserve.
        ({"battery_soc": 32.0, "min_soc_limit": 30}, "beta_test_soc"),
        ({"solar_power": 600.0}, "beta_test_solar"),
        ({"house_power": None}, "control_test_no_data"),
    ),
)
async def test_it_does_not_start_when_nothing_would_show(
    hass: HomeAssistant,
    coordinator: Any,
    monkeypatch: pytest.MonkeyPatch,
    reading: dict[str, Any],
    error: str,
) -> None:
    start = Mock()
    monkeypatch.setattr(coordinator.control_test, "async_start", start)
    coordinator.data = {**coordinator.data, **reading}

    with pytest.raises(HomeAssistantError) as raised:
        coordinator.beta_tests.start(ASKED)
    assert raised.value.translation_key == error
    result = await (await open_dialog(hass)).async_step_fix()

    assert (result["type"], result["reason"]) == ("abort", "cannot_fix")
    start.assert_not_called()
    assert len(offers(hass)) == 1


async def test_every_language_uses_only_what_the_offer_fills_in(
    hass: HomeAssistant, coordinator: Any
) -> None:
    menu = await (await open_dialog(hass)).async_step_init()
    title = offers(hass)[0].translation_placeholders or {}
    assert menu["description_placeholders"]["version"] == coordinator.beta_tests.version

    def used(text: str) -> set[str]:
        return {name for _, name, _, _ in Formatter().parse(text) if name}

    for path in sorted(Path(const.__file__).parent.glob("translations/*.json")):
        issue = json.loads(path.read_text(encoding="utf-8"))["issues"][
            "beta_test_wanted"
        ]
        step = issue["fix_flow"]["step"]["init"]
        assert used(issue["title"]) == set(title), path.name
        assert used(step["description"]) == set(menu["description_placeholders"]), (
            path.name
        )
        assert set(step["menu_options"]) == set(menu["menu_options"]), path.name


def test_the_real_questions_have_their_own_key_and_a_link() -> None:
    asked = beta_tests.BETA_TESTS

    assert len({test.key for test in asked}) == len(asked)
    for test in asked:
        assert test.models
        assert test.modes
        assert test.url.startswith(f"{const.BUG_REPORT_URL.rsplit('/issues', 1)[0]}/")
