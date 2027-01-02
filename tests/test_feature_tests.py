"""The control tests asked for in repairs, on a set-up entry."""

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
    SpecialFeature,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.registers import (
    REGISTERS_BY_KEY,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.special_features import (
    Feature,
)
from custom_components.ef_powerocean_tcpmodbus.repairs import async_create_fix_flow
from custom_components.ef_powerocean_tcpmodbus.tools import feature_tests
from custom_components.ef_powerocean_tcpmodbus.tools.feature_tests import (
    STEADY_S,
    WAIT,
    FeatureTests,
    RequestedTests,
)
from custom_components.ef_powerocean_tcpmodbus.tools.firmware_checks import (
    FirmwareChecks,
)
from tests.fake_inverter import HOST, FakeInverter
from tests.harness import MockConfigEntry

KIND = "feature_test_wanted"
MODEL = InverterModel.POWEROCEAN_THREE_PHASE
# The model has no result for it, and the checks are made up.
RESERVE = Feature(
    SpecialFeature.ONE_WAY_SWITCHES,
    "Reserve",
    ControlTestMode.BATTERY_RESERVE,
    ("one", "two"),
)
ASKED = RequestedTests((ControlTestMode.BATTERY_RESERVE,))
METHODS_DONE = {"mode": "methods", "firmware_version": "", "features": [], "checks": []}
FIRMWARE = "3.0.20.54"
READY = {
    "battery_soc": 50.0,
    "house_power": 800.0,
    "solar_power": 0.0,
    "min_soc_limit": 10,
}

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture
async def coordinator(
    hass: HomeAssistant, inverter: FakeInverter, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Any]:
    monkeypatch.setattr(feature_tests, "FEATURES", (RESERVE,))
    settled = PropertyMock(return_value=True)
    monkeypatch.setattr(FirmwareChecks, "settled", settled)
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
    leave_reports(running)
    running.repair_offers.update()
    yield running
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


def offers(hass: HomeAssistant, kind: str = KIND) -> list[ir.IssueEntry]:
    return [
        issue
        for (domain, name), issue in ir.async_get(hass).issues.items()
        if domain == const.DOMAIN and name.startswith(kind)
    ]


async def open_dialog(hass: HomeAssistant, kind: str = KIND) -> Any:
    issue = offers(hass, kind)[0]
    flow = await async_create_fix_flow(hass, issue.issue_id, dict(issue.data or {}))
    flow.hass, flow.flow_id, flow.handler = hass, "flow", const.DOMAIN
    return flow


def leave_reports(coordinator: Any, *verdicts: str, firmware: str = FIRMWARE) -> None:
    """Leave the control methods done, and the reserve test with these verdicts."""
    reports: dict[str, Any] = {
        "methods": {**METHODS_DONE, "firmware_version": FIRMWARE}
    }
    if verdicts:
        reports["battery_reserve"] = {
            "mode": "battery_reserve",
            "firmware_version": firmware,
            "features": [],
            "checks": [
                {"key": key, "verdict": verdict}
                for key, verdict in zip(("one", "two"), verdicts, strict=True)
            ],
        }
    coordinator.control_test._reports = reports
    coordinator.repair_offers.update()


async def test_nothing_is_asked_with_the_option_off(
    hass: HomeAssistant, coordinator: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert len(offers(hass)) == 1

    monkeypatch.undo()
    coordinator.repair_offers.update()

    assert not coordinator.firmware_checks.enabled
    assert offers(hass) == []


async def test_an_unknown_firmware_is_not_asked(
    hass: HomeAssistant, coordinator: Any
) -> None:
    coordinator.identity.firmware_version = None
    coordinator.repair_offers.update()

    assert offers(hass) == []


async def test_a_known_result_is_not_asked_for(
    hass: HomeAssistant, coordinator: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = replace(RESERVE, key=SpecialFeature.NATIVE_RESERVE)
    assert known.key in MODEL.traits.results
    monkeypatch.setattr(feature_tests, "FEATURES", (known,))
    coordinator.repair_offers.update()

    assert offers(hass) == []


async def test_the_control_methods_are_asked_for_once_per_firmware(
    hass: HomeAssistant, coordinator: Any
) -> None:
    coordinator.control_test._reports = {}
    coordinator.repair_offers.update()

    assert coordinator.feature_tests.wanted.modes == ("methods", "battery_reserve")
    assert len(offers(hass)) == 1


async def test_one_that_needs_someone_there_comes_last_and_starts_at_once(
    hass: HomeAssistant,
    coordinator: Any,
    start: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    switch = replace(RESERVE, name="Switch", mode=ControlTestMode.BATTERY_SWITCH)
    monkeypatch.setattr(feature_tests, "FEATURES", (RESERVE, switch))
    coordinator.repair_offers.update()
    assert offers(hass, "watched_test_wanted") == []

    leave_reports(coordinator, "passed", "passed")
    assert offers(hass) == []
    flow = await open_dialog(hass, "watched_test_wanted")
    menu = await flow.async_step_init()
    assert menu["description_placeholders"]["features"] == "- Switch"
    start.assert_not_called()

    start.side_effect = ServiceValidationError("held by another controller")
    failed = await flow.async_step_fix()
    assert (failed["type"], failed["reason"]) == ("abort", "cannot_fix")
    start.side_effect = None
    assert (await flow.async_step_fix())["type"] == "create_entry"
    start.assert_called_with(modes=(ControlTestMode.BATTERY_SWITCH,))


async def test_it_asks_until_a_test_of_this_firmware_shows_something(
    hass: HomeAssistant, coordinator: Any
) -> None:
    leave_reports(coordinator, "inconclusive", "skipped")
    assert len(offers(hass)) == 1
    leave_reports(coordinator, "passed", "failed", firmware="3.0.19.1")
    assert len(offers(hass)) == 1

    leave_reports(coordinator, "inconclusive", "failed")
    assert offers(hass) == []

    coordinator.identity.firmware_version = "3.0.21.24"
    coordinator.repair_offers.update()
    assert [issue.issue_id.split("_", 4)[-1] for issue in offers(hass)] == [
        "3.0.21.24_methods_battery_reserve"
    ]


@pytest.fixture
def start(coordinator: Any, monkeypatch: pytest.MonkeyPatch) -> Mock:
    started = Mock()
    monkeypatch.setattr(coordinator.control_test, "async_start", started)
    return started


def told(hass: HomeAssistant) -> list[str]:
    shown = persistent_notification._async_get_or_create_notifications(hass)
    return [str(n["title"]) for name, n in shown.items() if "_feature_test_" in name]


def poll(coordinator: Any, seconds: float = 0, **readings: Any) -> None:
    """Let time pass and a poll with these readings come in."""
    if coordinator.feature_tests._steady_since is not None:
        coordinator.feature_tests._steady_since -= seconds
    coordinator.data = {**coordinator.data, **readings}
    coordinator.feature_tests.update()
    coordinator.repair_offers.update()


async def test_a_yes_waits_for_steady_conditions_and_starts_once(
    hass: HomeAssistant, coordinator: Any, start: Mock
) -> None:
    flow = await open_dialog(hass)
    menu = await flow.async_step_init({"issue_id": "any"})
    assert (menu["type"], menu["menu_options"]) == ("menu", ["fix", "ignore"])
    assert coordinator.feature_tests.waiting is None

    assert (await flow.async_step_fix())["type"] == "create_entry"
    poll(coordinator)
    assert offers(hass) == []
    assert told(hass) == ["Control test waits for the right moment"]

    poll(coordinator, STEADY_S - 1)
    start.assert_not_called()
    # A cloud passes, so the time starts over.
    poll(coordinator, solar_power=700.0)
    poll(coordinator, solar_power=0.0)
    poll(coordinator, STEADY_S - 1)
    start.assert_not_called()

    poll(coordinator, 2)
    start.assert_called_once_with(
        modes=(ControlTestMode.BATTERY_RESERVE,), unattended=True
    )
    assert told(hass) == ["Control test is running"]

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
    coordinator.feature_tests.agree()
    poll(coordinator, **reading)
    poll(coordinator, STEADY_S + 1)

    start.assert_not_called()
    assert coordinator.feature_tests.waiting == ASKED


async def test_a_selected_battery_mode_goes_first(
    coordinator: Any, start: Mock
) -> None:
    control = coordinator.control
    control._enabled, control._feature = True, ControlFeature.CHARGE_BATTERY
    coordinator.feature_tests.agree()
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
    coordinator.feature_tests.agree()
    poll(coordinator)
    poll(coordinator, STEADY_S + 1)

    start.assert_called_once()
    assert coordinator.feature_tests.waiting == ASKED


async def test_a_yes_survives_a_restart_but_not_a_week_or_an_update(
    hass: HomeAssistant, coordinator: Any
) -> None:
    coordinator.feature_tests.agree()
    saved = coordinator._persisted_state()["feature_test"]
    restarted = FeatureTests(coordinator)
    restarted.load_state(json.loads(json.dumps(saved)))
    assert restarted.waiting == ASKED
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
    coordinator.feature_tests.agree()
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
    coordinator.feature_tests.agree()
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
    coordinator.feature_tests.agree()
    coordinator.data["battery_soc"] = "broken"
    coordinator.feature_tests.update()

    assert "Could not follow the feature tests" in caplog.text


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
    beta = coordinator.feature_tests

    assert beta.grid_import_kwh(RequestedTests((mode,))) == kwh
    # Until the battery's size is known, by what the inverter can do.
    coordinator.limits[CONF_MAX_BATTERY_CHARGED_POWER] = 0
    assert beta.charge_power(ControlTestMode.BATTERY_RESERVE) == 12000


@pytest.mark.parametrize("kind", (KIND, "watched_test_wanted"))
async def test_every_language_uses_only_what_the_offer_fills_in(
    hass: HomeAssistant, coordinator: Any, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    if kind != KIND:
        switch = replace(RESERVE, mode=ControlTestMode.BATTERY_SWITCH)
        monkeypatch.setattr(feature_tests, "FEATURES", (switch,))
        coordinator.repair_offers.update()
    menu = await (await open_dialog(hass, kind)).async_step_init()
    title = offers(hass, kind)[0].translation_placeholders or {}

    def used(text: str) -> set[str]:
        return {name for _, name, _, _ in Formatter().parse(text) if name}

    for path in sorted(Path(const.__file__).parent.glob("translations/*.json")):
        issue = json.loads(path.read_text(encoding="utf-8"))["issues"][kind]
        step = issue["fix_flow"]["step"]["init"]
        assert used(issue["title"]) == set(title), path.name
        assert used(step["description"]) == set(menu["description_placeholders"]), (
            path.name
        )
        assert set(step["menu_options"]) == set(menu["menu_options"]), path.name
        assert used(issue["fix_flow"]["abort"]["cannot_fix"]) == {"error"}
        assert "ignored" in issue["fix_flow"]["abort"]
