"""The scan and the control test offer for each firmware, on a set-up entry."""

from __future__ import annotations

import asyncio
import json
import struct
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import fields, replace
from pathlib import Path
from string import Formatter
from typing import Any
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from homeassistant.components import persistent_notification
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt
from homeassistant.util.yaml import parse_yaml

from custom_components.ef_powerocean_tcpmodbus import const
from custom_components.ef_powerocean_tcpmodbus.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    registers as register_map,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.control_test_core import (
    CORE_TESTS,
    ControlTestReport,
    FeatureResult,
    Verdict,
)
from custom_components.ef_powerocean_tcpmodbus.repairs import async_create_fix_flow
from custom_components.ef_powerocean_tcpmodbus.tools import firmware_checks
from custom_components.ef_powerocean_tcpmodbus.tools.control_test import Timing
from custom_components.ef_powerocean_tcpmodbus.tools.register_scan import RegisterScan
from tests.fake_inverter import HOST, FakeInverter
from tests.harness import MockConfigEntry

SERIAL = "HJ31ZAS2TEST0001"
OLD, NEW = "3.0.20.54", "3.0.21.24"
FORM = Path(__file__).parents[1] / ".github/ISSUE_TEMPLATE/control_test_report.yml"
UNKNOWN = 40650
KNOWN = register_map.CANDIDATE_REGISTERS[0]

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


class Updatable:
    """The fake inverter, with a firmware and addresses it refuses."""

    def __init__(self, inverter: FakeInverter) -> None:
        self.inverter = inverter
        self.refused: set[int] = set()
        self._answer = inverter.answer
        inverter.answer = self.answer
        inverter.serve_serial(SERIAL, register_map.SERIAL_NUMBER.address)
        self.update_to(OLD)

    def update_to(self, firmware: str) -> None:
        number = int.from_bytes(bytes(int(part) for part in firmware.split(".")))
        address = register_map.FIRMWARE_VERSION.address
        self.inverter.registers[address] = number & 0xFFFF
        self.inverter.registers[address + 1] = number >> 16

    def answer(self, pdu: bytes) -> bytes:
        address, count = struct.unpack(">HH", pdu[1:5])
        if pdu[0] == 0x03 and self.refused.intersection(
            range(address, address + count)
        ):
            return bytes([0x83, 0x02])
        return self._answer(pdu)


@pytest.fixture
def device(inverter: FakeInverter) -> Updatable:
    return Updatable(inverter)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(
        RegisterScan.__init__.__kwdefaults__,  # type: ignore[arg-type]
        "request_gap_s",
        0,
    )
    monkeypatch.setattr(firmware_checks, "SETTLE_S", 0)


type SetUp = Callable[..., Awaitable[MockConfigEntry]]


@pytest.fixture
async def set_up(hass: HomeAssistant, device: Updatable) -> AsyncIterator[SetUp]:
    entries: list[MockConfigEntry] = []

    async def set_up_entry(*, checks: bool = True) -> MockConfigEntry:
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            unique_id=SERIAL,
            minor_version=3,
            data={
                const.CONF_HOST: HOST,
                const.CONF_PORT: device.inverter.port,
            },
            options={const.CONF_FIRMWARE_CHECKS: checks},
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        entries.append(entry)
        await scanned(entry)
        return entry

    yield set_up_entry
    for entry in entries:
        if hass.config_entries.async_get_entry(entry.entry_id):
            await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def scanned(entry: MockConfigEntry) -> None:
    """Wait for a scan that is under way."""
    async with asyncio.timeout(20):
        while entry.runtime_data.firmware_checks._scanning:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    entry.runtime_data.repair_offers.update()


async def reload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_reload(entry.entry_id)
    await scanned(entry)


def scans(entry: MockConfigEntry) -> list[str]:
    return [s["firmware_version"] for s in entry.runtime_data.firmware_checks.scans]


def offers(hass: HomeAssistant) -> list[ir.IssueEntry]:
    return [
        issue
        for (domain, name), issue in ir.async_get(hass).issues.items()
        if domain == const.DOMAIN and name.startswith("control_test_due")
    ]


def notification(hass: HomeAssistant, entry: MockConfigEntry) -> str | None:
    shown = persistent_notification._async_get_or_create_notifications(hass)
    found = shown.get(f"{const.DOMAIN}_firmware_{entry.entry_id}")
    return found["message"] if found else None


def finish_test(
    entry: MockConfigEntry,
    firmware: str,
    verdict: Verdict = Verdict.FOLLOWED,
    **changes: Any,
) -> None:
    """End a control test with this result, as the coordinator's listeners see it."""
    coordinator = entry.runtime_data
    values: dict[str, Any] = {
        "source": "home_assistant",
        "created_at": f"2026-12-27T12:00:00 {firmware} {changes}",
        "mode": "methods",
        "integration_version": "2.15.0",
        "home_assistant_version": "2026.12.3",
        "model": "powerocean_plus",
        "firmware_version": firmware,
        "protocol_version": 1,
        "parameters": {},
        "outcome": "done",
        **changes,
    }
    report = ControlTestReport(**values)
    report.features = [FeatureResult.for_test(CORE_TESTS[0], verdict, "for the test")]
    coordinator.control_test._report = report
    if report.outcome == "done":
        coordinator.control_test._reports[report.mode] = report.to_dict()
    coordinator.control_test._finished_at = dt.now()
    coordinator.async_update_listeners()
    coordinator.repair_offers.update()


# ── The scan ──────────────────────────────────────────────────────────────────


async def test_nothing_is_scanned_or_offered_by_default(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    entry = await set_up(checks=False)

    assert scans(entry) == []
    assert offers(hass) == []


async def test_turning_it_on_scans_at_once_and_quietly(
    hass: HomeAssistant, set_up: SetUp, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(firmware_checks, "SETTLE_S", 1800)

    entry = await set_up()

    assert scans(entry) == [OLD]
    assert not persistent_notification._async_get_or_create_notifications(hass)
    assert [issue.translation_placeholders for issue in offers(hass)] == [
        {"host": HOST, "firmware": OLD}
    ]


async def test_a_firmware_is_scanned_only_once(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    entry = await set_up()
    created = entry.runtime_data.firmware_checks.scans[0]["created_at"]

    await reload(hass, entry)

    assert [s["created_at"] for s in entry.runtime_data.firmware_checks.scans] == [
        created
    ]


async def test_an_update_during_a_restart_is_scanned_and_compared(
    hass: HomeAssistant, set_up: SetUp, device: Updatable
) -> None:
    device.refused = {KNOWN.address}
    entry = await set_up()

    device.update_to(NEW)
    device.refused = {UNKNOWN, UNKNOWN + 1}
    await reload(hass, entry)

    assert scans(entry) == [OLD, NEW]
    message = notification(hass, entry)
    assert message is not None
    assert f"now answer: `{KNOWN.key}`" in message
    assert f"no longer answer: `{UNKNOWN}-{UNKNOWN + 1}`" in message
    assert "has not run yet" in message
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert len(diagnostics["firmware_checks"]["scans"]) == 2
    assert SERIAL not in json.dumps(diagnostics, default=str)


async def test_the_result_links_to_a_report_with_fields_of_the_form(
    hass: HomeAssistant, set_up: SetUp, device: Updatable
) -> None:
    entry = await set_up()
    device.update_to(NEW)
    device.refused = {UNKNOWN}
    await reload(hass, entry)

    message = notification(hass, entry)
    assert message is not None
    url = message.split("[Control test report](")[1].split(")")[0]
    fields = {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}
    form: Any = parse_yaml(FORM.read_text(encoding="utf-8"))
    assert fields.pop("template") == FORM.name
    assert fields.pop("title") == f"Firmware {NEW}"
    assert set(fields) <= {block.get("id") for block in form["body"]}
    assert (fields["previous_firmware"], fields["device_firmware"]) == (OLD, NEW)


async def test_an_update_that_changed_nothing_goes_without_a_notification(
    hass: HomeAssistant,
    set_up: SetUp,
    device: Updatable,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = await set_up()
    finish_test(entry, OLD)
    device.update_to(NEW)
    await reload(hass, entry)
    assert scans(entry) == [OLD, NEW]
    assert notification(hass, entry) is None

    dismiss = Mock()
    monkeypatch.setattr(
        entry.runtime_data.control_test, "dismiss_notification", dismiss
    )
    finish_test(entry, NEW)

    assert len(entry.runtime_data.firmware_checks.tests) == 2
    assert notification(hass, entry) is None
    # The user started the test, so its own notification stays.
    dismiss.assert_not_called()


async def test_a_control_test_without_a_change_is_added_to_the_registers(
    hass: HomeAssistant, set_up: SetUp, device: Updatable
) -> None:
    entry = await set_up()
    finish_test(entry, OLD)
    device.update_to(NEW)
    device.refused = {UNKNOWN}
    await reload(hass, entry)

    finish_test(entry, NEW)

    message = notification(hass, entry)
    assert message is not None
    assert "no longer answer" in message
    assert "The control test found no change." in message
    assert "has not run yet" not in message


async def test_a_new_firmware_settles_before_its_scan(
    hass: HomeAssistant,
    set_up: SetUp,
    device: Updatable,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = await set_up()
    monkeypatch.setattr(firmware_checks, "SETTLE_S", 1800)
    device.update_to(NEW)
    await reload(hass, entry)
    checks = entry.runtime_data.firmware_checks
    assert scans(entry) == [OLD]
    assert offers(hass) == []

    now = hass.loop.time()
    assert now + 1700 < checks._scan_at <= now + 1800
    checks._scan_at = now
    entry.runtime_data.async_update_listeners()
    await scanned(entry)

    assert scans(entry) == [OLD, NEW]


async def test_a_firmware_that_comes_back_settles_again(
    set_up: SetUp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An update can fall back to the old firmware, then be tried again."""
    entry = await set_up()
    monkeypatch.setattr(firmware_checks, "SETTLE_S", 1800)
    coordinator = entry.runtime_data
    checks = coordinator.firmware_checks
    coordinator.identity.firmware_version = NEW
    coordinator.async_update_listeners()
    coordinator.identity.firmware_version = OLD
    coordinator.async_update_listeners()
    checks._scan_at = 0

    coordinator.identity.firmware_version = NEW
    coordinator.async_update_listeners()

    assert not checks._scanning


async def test_a_change_the_second_scan_does_not_show_is_not_saved(
    hass: HomeAssistant,
    set_up: SetUp,
    device: Updatable,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = await set_up()
    device.update_to(NEW)
    device.refused = {UNKNOWN}
    real = RegisterScan.async_run
    runs = 0

    async def run(self: RegisterScan, *, quiet: bool = False) -> dict[str, Any]:
        nonlocal runs
        runs += 1
        report = await real(self, quiet=quiet)
        device.refused = set()
        monkeypatch.setattr(firmware_checks, "SETTLE_S", 1800)
        return report

    monkeypatch.setattr(RegisterScan, "async_run", run)
    await reload(hass, entry)

    assert runs == 2
    assert scans(entry) == [OLD]
    assert notification(hass, entry) is None
    checks = entry.runtime_data.firmware_checks
    checks._scan_at = 0
    entry.runtime_data.async_update_listeners()
    await scanned(entry)
    assert scans(entry) == [OLD, NEW]


async def test_a_failed_scan_waits_longer_each_time(
    hass: HomeAssistant,
    set_up: SetUp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(firmware_checks, "SETTLE_S", 1800)
    monkeypatch.setattr(
        RegisterScan, "async_run", AsyncMock(return_value={"outcome": "aborted"})
    )
    entry = await set_up()
    checks = entry.runtime_data.firmware_checks
    waits = []
    for _ in range(8):
        waits.append(round(checks._scan_at - hass.loop.time(), -2))
        checks._scan_at = 0
        entry.runtime_data.async_update_listeners()
        await scanned(entry)

    assert waits[:3] == [1800, 3600, 7200]
    assert waits[-1] == 86400
    assert scans(entry) == []


async def test_a_control_test_stops_the_scan(
    set_up: SetUp, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = await set_up(checks=False)
    coordinator = entry.runtime_data
    coordinator.register_scan._request_gap_s = 0.05
    stop = await coordinator.firmware_checks.async_start()
    await asyncio.sleep(0.1)
    assert coordinator.register_scan.running

    task = Mock(done=Mock(return_value=False), cancel=Mock())
    monkeypatch.setattr(coordinator.control_test, "_task", task)
    coordinator.async_update_listeners()
    await scanned(entry)

    assert scans(entry) == []
    assert not coordinator.register_scan.running
    task.done.return_value = True
    stop()


async def test_removing_the_entry_deletes_its_reports(
    hass: HomeAssistant, set_up: SetUp, hass_storage: dict[str, Any]
) -> None:
    entry = await set_up()
    checks = entry.runtime_data.firmware_checks
    await checks._store.async_save({"scans": checks.scans, "control_tests": []})
    key = f"{const.DOMAIN}.{entry.entry_id}.firmware"
    assert key in hass_storage

    await hass.config_entries.async_remove(entry.entry_id)

    assert key not in hass_storage


# ── The control test offer ────────────────────────────────────────────────────


async def test_a_finished_control_test_ends_the_offer_and_is_kept(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    entry = await set_up()

    finish_test(entry, OLD)

    assert offers(hass) == []
    assert notification(hass, entry) is None
    await reload(hass, entry)
    assert offers(hass) == []


async def test_a_run_of_several_modes_keeps_its_control_methods(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    entry = await set_up()
    test = entry.runtime_data.control_test
    # As a run leaves them that did the control methods first, then another mode.
    test._reports["methods"] = {
        "mode": "methods",
        "outcome": "done",
        "firmware_version": OLD,
        "created_at": "2026-12-29T12:00:00",
        "features": [],
    }

    finish_test(entry, OLD, mode="battery_switch")
    assert offers(hass) == []

    # A later run of another mode does not count the old one again.
    kept = entry.runtime_data.firmware_checks.tests
    finish_test(entry, OLD, mode="import_limit")
    assert entry.runtime_data.firmware_checks.tests is kept


async def test_a_restart_during_a_later_mode_keeps_the_control_methods(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    """Stopping ends the run after the last poll, so nothing looked at it."""
    entry = await set_up()
    coordinator = entry.runtime_data
    assert len(offers(hass)) == 1
    listeners = coordinator.async_update_listeners
    coordinator.async_update_listeners = Mock()
    finish_test(entry, OLD)
    finish_test(entry, OLD, mode="battery_switch", outcome="aborted")
    await coordinator.control_test._store.async_save(coordinator.control_test.reports)
    coordinator.async_update_listeners = listeners
    assert coordinator.firmware_checks.tests == []

    await reload(hass, entry)

    assert offers(hass) == []
    kept = entry.runtime_data.firmware_checks.tests
    assert [test["firmware_version"] for test in kept] == [OLD]


async def test_a_saved_test_of_another_firmware_leaves_the_offer(
    hass: HomeAssistant, set_up: SetUp, device: Updatable
) -> None:
    entry = await set_up()
    test = entry.runtime_data.control_test
    finish_test(entry, OLD)
    await test._store.async_save(test.reports)
    device.update_to(NEW)

    await reload(hass, entry)

    assert len(offers(hass)) == 1


async def test_saved_reports_it_cannot_read_never_stop_the_updates(
    hass: HomeAssistant, set_up: SetUp, hass_storage: dict[str, Any]
) -> None:
    entry = await set_up(checks=False)
    key = f"{const.DOMAIN}.{entry.entry_id}.firmware"
    hass_storage[key] = {"version": 1, "key": key, "data": {"scans": [{}]}}

    await entry.runtime_data.firmware_checks.async_start()
    entry.runtime_data.async_update_listeners()

    assert offers(hass) == []


async def test_an_error_in_the_scan_counts_as_a_failed_one(
    set_up: SetUp, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(firmware_checks, "SETTLE_S", 1800)
    scan = AsyncMock(side_effect=KeyError("words"))
    monkeypatch.setattr(RegisterScan, "async_run", scan)

    entry = await set_up()
    entry.runtime_data.async_update_listeners()
    await scanned(entry)

    scan.assert_awaited_once()


@pytest.mark.parametrize(
    "changes",
    (
        {"outcome": "aborted"},
        {"mode": "import_limit"},
        {"firmware_version": "1.0.0.0"},
    ),
)
async def test_other_control_tests_leave_the_offer(
    hass: HomeAssistant, set_up: SetUp, changes: dict[str, Any]
) -> None:
    entry = await set_up()

    finish_test(entry, OLD, **changes)

    assert len(offers(hass)) == 1
    assert entry.runtime_data.firmware_checks.tests == []


async def test_a_control_test_is_kept_only_after_it_told_its_own_result(
    set_up: SetUp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its notification comes last, and would otherwise show next to ours."""
    entry = await set_up()
    task = Mock(done=Mock(return_value=False), cancel=Mock())
    monkeypatch.setattr(entry.runtime_data.control_test, "_task", task)

    finish_test(entry, OLD)
    assert entry.runtime_data.firmware_checks.tests == []

    task.done.return_value = True
    entry.runtime_data.async_update_listeners()
    assert len(entry.runtime_data.firmware_checks.tests) == 1


async def test_the_offer_does_not_come_back_while_a_test_waits_to_be_kept(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    """The poll after a test updates the offers before the listeners keep the test."""
    entry = await set_up()
    coordinator = entry.runtime_data
    coordinator.repair_offers._raised.clear()
    ir.async_delete_issue(hass, const.DOMAIN, offers(hass)[0].issue_id)
    listeners = coordinator.async_update_listeners
    coordinator.async_update_listeners = Mock()
    finish_test(entry, OLD)

    assert offers(hass) == []
    coordinator.async_update_listeners = listeners


async def test_a_test_after_an_update_shows_what_control_lost(
    hass: HomeAssistant, set_up: SetUp, device: Updatable
) -> None:
    entry = await set_up()
    finish_test(entry, OLD)
    device.update_to(NEW)
    await reload(hass, entry)
    assert [issue.issue_id for issue in offers(hass)] == [
        f"control_test_due_{entry.entry_id}_{NEW}"
    ]

    finish_test(entry, NEW, Verdict.NOT_FOLLOWED)

    message = notification(hass, entry)
    assert message is not None
    assert "Registers since" not in message
    assert f"**Control since {OLD}:**" in message
    assert "verdict followed → not_followed" in message
    assert offers(hass) == []


async def test_ignoring_the_offer_skips_only_this_firmware(
    hass: HomeAssistant, set_up: SetUp, device: Updatable
) -> None:
    """Through Home Assistant's own flow manager, which deletes a fixed issue."""
    entry = await set_up()
    assert await async_setup_component(hass, "repairs", {})
    await hass.async_block_till_done()
    manager = repairs_flow_manager(hass)
    issue_id = offers(hass)[0].issue_id
    menu = await manager.async_init(
        const.DOMAIN,
        context={"issue_id": issue_id},
        data={"issue_id": issue_id},
    )
    done = await manager.async_configure(menu["flow_id"], {"next_step_id": "ignore"})
    assert (done["type"], done["reason"]) == ("abort", "ignored")

    await reload(hass, entry)
    assert [issue.dismissed_version is None for issue in offers(hass)] == [False]

    device.update_to(NEW)
    await reload(hass, entry)
    shown = [issue for issue in offers(hass) if issue.dismissed_version is None]
    assert [issue.issue_id.endswith(NEW) for issue in shown] == [True]


async def test_turning_it_off_removes_even_an_ignored_offer(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    entry = await set_up()
    ir.async_ignore_issue(hass, const.DOMAIN, offers(hass)[0].issue_id, True)

    hass.config_entries.async_update_entry(
        entry, options={const.CONF_FIRMWARE_CHECKS: False}
    )
    await hass.async_block_till_done()

    assert offers(hass) == []


async def _flow(hass: HomeAssistant) -> Any:
    issue = offers(hass)[0]
    flow = await async_create_fix_flow(hass, issue.issue_id, dict(issue.data or {}))
    flow.hass, flow.flow_id, flow.handler = hass, "flow", const.DOMAIN
    return flow


async def test_the_control_test_starts_only_once_confirmed(
    hass: HomeAssistant, set_up: SetUp, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = await set_up()
    start = Mock()
    monkeypatch.setattr(entry.runtime_data.control_test, "async_start", start)
    flow = await _flow(hass)

    menu = await flow.async_step_init({"issue_id": offers(hass)[0].issue_id})
    assert (menu["type"], menu["menu_options"]) == ("menu", ["fix", "ignore"])
    start.assert_not_called()

    done = await flow.async_step_fix()
    assert done["type"] == "create_entry"
    start.assert_called_once_with()


async def test_a_dialog_left_open_does_nothing_once_the_offer_is_gone(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    entry = await set_up()
    flow = await _flow(hass)
    hass.config_entries.async_update_entry(
        entry, options={const.CONF_FIRMWARE_CHECKS: False}
    )
    await hass.async_block_till_done()

    for step in (flow.async_step_init, flow.async_step_fix, flow.async_step_ignore):
        result = await step()
        assert (result["type"], result["reason"]) == ("abort", "not_needed")


async def test_a_control_test_that_cannot_start_says_why(
    hass: HomeAssistant, set_up: SetUp, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = await set_up()
    start = Mock(side_effect=ServiceValidationError("held by another controller"))
    monkeypatch.setattr(entry.runtime_data.control_test, "async_start", start)

    result = await (await _flow(hass)).async_step_fix()

    assert (result["type"], result["reason"]) == ("abort", "cannot_fix")
    assert result["description_placeholders"] == {"error": "held by another controller"}
    assert len(offers(hass)) == 1


async def test_every_language_uses_only_what_the_offer_fills_in(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    await set_up()
    menu = await (await _flow(hass)).async_step_init()
    title = offers(hass)[0].translation_placeholders or {}

    def used(text: str) -> set[str]:
        return {name for _, name, _, _ in Formatter().parse(text) if name}

    for path in sorted(Path(const.__file__).parent.glob("translations/*.json")):
        issue = json.loads(path.read_text(encoding="utf-8"))["issues"][
            "control_test_due"
        ]
        assert used(issue["title"]) == set(title), path.name
        step = issue["fix_flow"]["step"]["init"]
        assert used(step["description"]) == set(menu["description_placeholders"])
        assert set(step["menu_options"]) == set(menu["menu_options"])
        assert "ignored" in issue["fix_flow"]["abort"]
        assert used(issue["fix_flow"]["abort"]["cannot_fix"]) == {"error"}


async def test_the_offered_test_runs_and_ends_the_offer_for_good(
    hass: HomeAssistant, set_up: SetUp
) -> None:
    """The real control test, from the dialog to the saved report."""
    entry = await set_up()
    coordinator = entry.runtime_data
    test = coordinator.control_test
    test._timing = Timing(**dict.fromkeys((f.name for f in fields(Timing)), 0.05))
    test._timing = replace(test._timing, frame_timeout_s=5)
    raised = []
    hass.bus.async_listen(
        ir.EVENT_REPAIRS_ISSUE_REGISTRY_UPDATED,
        lambda event: raised.append((event.data["action"], event.data["issue_id"])),
    )

    await (await _flow(hass)).async_step_fix()
    async with asyncio.timeout(30):
        while test.running:
            await coordinator.async_refresh()
            await asyncio.sleep(0.01)
    await coordinator.async_refresh()
    await coordinator.async_refresh()

    assert test.last_report["outcome"] == "done", test.last_report["abort_reason"]
    assert [t["firmware_version"] for t in coordinator.firmware_checks.tests] == [OLD]
    assert offers(hass) == []
    # Never raised again in between, not even for the poll right after the test.
    offered = [action for action, issue in raised if "control_test_due" in issue]
    assert offered == ["remove"]
