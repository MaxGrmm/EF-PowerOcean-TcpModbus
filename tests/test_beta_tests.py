"""The control test a beta asks for in repairs, on a set-up entry."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from string import Formatter
from typing import Any
from unittest.mock import Mock, PropertyMock

import pytest
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt

from custom_components.ef_powerocean_tcpmodbus import const
from custom_components.ef_powerocean_tcpmodbus.powerocean.const import (
    CONF_MAX_BATTERY_CHARGED_POWER,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.control_test_checks import (
    ControlTestMode,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import (
    ControlFeature,
    GridMode,
    InverterModel,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.registers import (
    REGISTERS_BY_KEY,
)
from custom_components.ef_powerocean_tcpmodbus.repairs import async_create_fix_flow
from custom_components.ef_powerocean_tcpmodbus.tools import beta_tests
from custom_components.ef_powerocean_tcpmodbus.tools.beta_tests import (
    STEADY_S,
    UNATTENDED,
    WAIT,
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


@pytest.fixture
def start(coordinator: Any, monkeypatch: pytest.MonkeyPatch) -> Mock:
    started = Mock()
    monkeypatch.setattr(coordinator.control_test, "async_start", started)
    return started


def told(hass: HomeAssistant) -> list[str]:
    shown = persistent_notification._async_get_or_create_notifications(hass)
    return [str(n["title"]) for name, n in shown.items() if "_beta_test_" in name]


def poll(coordinator: Any, seconds: float = 0, **readings: Any) -> None:
    """Let time pass and a poll with these readings come in."""
    if coordinator.beta_tests._steady_since is not None:
        coordinator.beta_tests._steady_since -= seconds
    coordinator.data = {**coordinator.data, **readings}
    coordinator.beta_tests.update()
    coordinator.repair_offers.update()


async def test_a_yes_waits_for_steady_conditions_and_starts_once(
    hass: HomeAssistant, coordinator: Any, start: Mock
) -> None:
    flow = await open_dialog(hass)
    menu = await flow.async_step_init({"issue_id": "any"})
    assert (menu["type"], menu["menu_options"]) == ("menu", ["fix", "ignore"])
    assert coordinator.beta_tests.waiting is None

    assert (await flow.async_step_fix())["type"] == "create_entry"
    poll(coordinator)
    assert offers(hass) == []
    assert told(hass) == ["Beta test waits for the right moment"]

    poll(coordinator, STEADY_S - 1)
    start.assert_not_called()
    # A cloud passes, so the time starts over.
    poll(coordinator, solar_power=700.0)
    poll(coordinator, solar_power=0.0)
    poll(coordinator, STEADY_S - 1)
    start.assert_not_called()

    poll(coordinator, 2)
    start.assert_called_once_with(
        modes=(ControlTestMode.BATTERY_RESERVE,), share_at=ASKED.url
    )
    assert told(hass) == ["Beta test is running"]

    # The run ended without a result: it takes another yes.
    poll(coordinator, STEADY_S + 1)
    start.assert_called_once()
    assert told(hass) == []
    assert len(offers(hass)) == 1


@pytest.mark.parametrize(
    "reading",
    (
        {"battery_soc": 14.0},
        {"battery_soc": 86.0},
        # The inverter stops discharging at its own reserve.
        {"battery_soc": 32.0, "min_soc_limit": 30},
        {"solar_power": 600.0},
        {"house_power": None},
        {"system_fault": 1},
        {"grid_mode": GridMode.ISLANDED},
    ),
)
async def test_it_waits_while_nothing_would_show(
    coordinator: Any, start: Mock, reading: dict[str, Any]
) -> None:
    coordinator.beta_tests.agree()
    poll(coordinator, **reading)
    poll(coordinator, STEADY_S + 1)

    start.assert_not_called()
    assert coordinator.beta_tests.waiting is ASKED


async def test_a_selected_battery_mode_goes_first(
    coordinator: Any, start: Mock
) -> None:
    control = coordinator.control
    control._enabled, control._feature = True, ControlFeature.CHARGE_BATTERY
    coordinator.beta_tests.agree()
    poll(coordinator)
    poll(coordinator, STEADY_S + 1)
    start.assert_not_called()

    control._feature = ControlFeature.AUTOMATIC
    poll(coordinator)
    poll(coordinator, STEADY_S + 1)
    start.assert_called_once()


async def test_it_keeps_waiting_when_the_test_cannot_start(
    coordinator: Any, start: Mock
) -> None:
    start.side_effect = ServiceValidationError("held by another controller")
    coordinator.beta_tests.agree()
    poll(coordinator)
    poll(coordinator, STEADY_S + 1)

    start.assert_called_once()
    assert coordinator.beta_tests.waiting is ASKED


async def test_a_yes_survives_a_restart_but_not_a_week_or_an_update(
    hass: HomeAssistant, coordinator: Any
) -> None:
    coordinator.beta_tests.agree()
    saved = coordinator._persisted_state()["beta_test"]
    restarted = BetaTests(coordinator)
    restarted.load_state(json.loads(json.dumps(saved)))
    assert restarted.waiting is ASKED
    assert restarted.wanted is None

    old = (dt.utcnow() - WAIT).isoformat()
    restarted.load_state({**saved, "at": old})
    assert (restarted.waiting, restarted.wanted) == (None, ASKED)

    coordinator.identity.firmware_version = "3.0.21.24"
    poll(coordinator)
    assert told(hass) == []
    assert len(offers(hass)) == 1


async def test_cancelling_calls_off_a_test_that_waits(
    hass: HomeAssistant, coordinator: Any, start: Mock
) -> None:
    coordinator.beta_tests.agree()
    await hass.services.async_call(const.DOMAIN, "cancel_control_test", blocking=True)
    poll(coordinator)
    poll(coordinator, STEADY_S + 1)

    start.assert_not_called()
    assert told(hass) == []
    assert len(offers(hass)) == 1


async def test_a_command_ends_the_run_and_goes_first(
    hass: HomeAssistant, coordinator: Any, inverter: FakeInverter
) -> None:
    """With nothing replaced: the run hands back and the command reaches the wire."""
    await coordinator.control.async_set_enabled(True)
    coordinator.beta_tests.agree()
    poll(coordinator)
    poll(coordinator, STEADY_S + 1)
    test = coordinator.control_test
    assert test.running
    async with asyncio.timeout(10):
        while coordinator.control._cancel_test is None:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    inverter.writes.clear()

    async with asyncio.timeout(10):
        await hass.services.async_call(
            const.DOMAIN,
            "set_battery_command",
            {"mode": "charge_battery", "power": 1000},
            blocking=True,
        )

    assert not test.running
    assert test.state == "aborted"
    assert coordinator.control.selected_feature is ControlFeature.CHARGE_BATTERY
    setpoint = REGISTERS_BY_KEY["battery_power_setpoint"].address
    assert (setpoint, [0, 1000]) in inverter.writes


async def test_an_error_never_fails_the_poll(
    coordinator: Any, caplog: pytest.LogCaptureFixture
) -> None:
    coordinator.beta_tests.agree()
    coordinator.data["battery_soc"] = "broken"
    coordinator.beta_tests.update()

    assert "Could not follow the test this beta asks for" in caplog.text


@pytest.mark.parametrize(
    ("mode", "kwh"),
    (
        # 5 kW and the house for 99 s, then the house alone for 99 s.
        (ControlTestMode.BATTERY_RESERVE, 0.2),
        # 1500 W and the house, three times for 84 s.
        (ControlTestMode.METHODS, 0.2),
    ),
)
async def test_the_grid_import_is_estimated_at_its_most(
    coordinator: Any, mode: ControlTestMode, kwh: float
) -> None:
    coordinator.limits[CONF_MAX_BATTERY_CHARGED_POWER] = 5000
    coordinator.data["inverter_rated_power"] = 12000
    beta = coordinator.beta_tests

    assert beta.grid_import_kwh(replace(ASKED, modes=(mode,))) == kwh
    # Until the battery's size is known, by what the inverter can do.
    coordinator.limits[CONF_MAX_BATTERY_CHARGED_POWER] = 0
    assert beta.charge_power(ControlTestMode.BATTERY_RESERVE) == 12000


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
        assert UNATTENDED.issuperset(test.modes), "it runs with nobody there"
        assert test.url.startswith(f"{const.BUG_REPORT_URL.rsplit('/issues', 1)[0]}/")
