"""Checks what a firmware update changed, when the option for it is on.

One rule covers every case: a firmware without a saved register scan gets one, and
one without a saved control test is offered one in repairs. So it makes no difference
whether the option was just turned on, the inverter updated while Home Assistant was
down, or an earlier scan failed.

The scan only reads, and runs by itself. The control test moves the battery, so it
only runs once the user starts it.

The last report of the current and of the previous firmware are kept, whole: the
diagnostics download carries them, and what changed is worked out from them each time.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import quote, urlencode

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from ..const import BUG_REPORT_URL, CONF_FIRMWARE_CHECKS, DOMAIN, STORAGE_VERSION
from ..powerocean.control_test_checks import ControlTestMode
from ..powerocean.control_test_core import compare_reports
from ..powerocean.scan_compare import compare_scans, name_addresses
from . import device_page
from .register_scan import RegisterScanState

if TYPE_CHECKING:
    from ..coordinator import EcoflowCoordinator

_LOGGER = logging.getLogger(__name__)

# An update can restart the inverter more than once, and take a while to settle.
SETTLE_S: Final = 30 * 60
# A scan that fails is tried again after SETTLE_S, then after twice as long each time.
MAX_RETRY_S: Final = 24 * 60 * 60
# The most registers a notification names, each way.
MAX_NAMED: Final = 15

type Report = dict[str, Any]


def firmware_store(
    hass: HomeAssistant, entry_id: str
) -> Store[dict[str, list[Report]]]:
    """Return the store that keeps an entry's reports."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.firmware")


class FirmwareChecks:
    """Scans each new firmware of one inverter, and keeps its reports."""

    def __init__(self, coordinator: EcoflowCoordinator) -> None:
        self._coordinator = coordinator
        # Opened, and what it holds loaded, once the checks start.
        self._store: Store[dict[str, list[Report]]] | None = None
        # Oldest first, one per firmware.
        self._scans: list[Report] = []
        self._tests: list[Report] = []
        # When the last control test looked at ended; the offer waits for a newer one.
        self._test_seen: datetime | None = None
        self._scanning = False
        self._failures = 0
        # The firmware waiting for its scan, and the loop's time to start it at.
        self._waiting_for: str | None = None
        self._scan_at = 0.0

    # ── State shown by the offer and the diagnostics ──────────────────────────

    @property
    def enabled(self) -> bool:
        options = self._coordinator.config_entry.options
        return bool(options.get(CONF_FIRMWARE_CHECKS, False))

    @property
    def scans(self) -> list[Report]:
        return self._scans

    @property
    def tests(self) -> list[Report]:
        return self._tests

    @property
    def control_test_due(self) -> bool:
        """Return whether to offer the control test: after the scan, until it ran."""
        firmware = self._coordinator.identity.firmware_version
        test = self._coordinator.control_test
        return (
            self.enabled
            and _is_latest(self._scans, firmware)
            and not _is_latest(self._tests, firmware)
            and not self._scanning
            and not test.running
            # One that just ended is kept only after the poll that asks this.
            and test.finished_at == self._test_seen
        )

    # ── Following the inverter ────────────────────────────────────────────────

    async def async_start(self) -> Callable[[], None]:
        """Follow the inverter's firmware until the returned callback stops it."""
        coordinator = self._coordinator
        self._store = firmware_store(
            coordinator.hass, coordinator.config_entry.entry_id
        )
        saved = await self._store.async_load() or {}
        self._scans = saved.get("scans", [])
        self._tests = saved.get("control_tests", [])
        stop = coordinator.async_add_listener(self._update_safely)
        self._update_safely()
        return stop

    @callback
    def _update_safely(self) -> None:
        """Update without ever keeping the entities from theirs."""
        try:
            self._update()
        except Exception:
            _LOGGER.exception("Could not check the inverter's firmware")

    @callback
    def _update(self) -> None:
        """Keep a control test that ended, and start a scan once it is due."""
        coordinator = self._coordinator
        firmware = coordinator.identity.firmware_version
        if firmware is None:
            return
        self._keep_control_test(firmware)
        if self._scanning and coordinator.control_test.running:
            # Its requests would skew what the test times. It is due again after.
            coordinator.config_entry.async_create_background_task(
                coordinator.hass,
                coordinator.register_scan.async_cancel(),
                name=f"{DOMAIN} firmware scan cancel",
            )
        if self._scanning:
            return
        if _is_latest(self._scans, firmware):
            self._waiting_for = None
            return
        now = coordinator.hass.loop.time()
        if self._waiting_for != firmware:
            self._waiting_for = firmware
            self._failures = 0
            # Without an earlier scan there was no update to wait for.
            self._scan_at = now + (SETTLE_S if self._scans else 0)
        if (
            now < self._scan_at
            or not coordinator.last_update_success
            or coordinator.is_modbus_disabled
            or coordinator.control_test.running
            or coordinator.register_scan.running
        ):
            return
        self._scanning = True
        coordinator.config_entry.async_create_background_task(
            coordinator.hass,
            self._async_scan(firmware),
            name=f"{DOMAIN} firmware scan",
        )

    @callback
    def _keep_control_test(self, firmware: str) -> None:
        test = self._coordinator.control_test
        if test.running:
            return
        self._test_seen = test.finished_at
        # Only finished ones, and still there after a later run of another mode. Also
        # one saved before a restart that cut off the rest of its run.
        report = test.reports.get(ControlTestMode.METHODS)
        if (
            report is None
            or report["firmware_version"] != firmware
            or any(kept["created_at"] == report["created_at"] for kept in self._tests)
        ):
            return
        self._tests = _with(self._tests, report)
        self._save()
        if self._notify():
            # Its result is part of the notification about the update.
            test.dismiss_notification()

    # ── The scan ─────────────────────────────────────────────────────────────

    async def _async_scan(self, firmware: str) -> None:
        try:
            report = await self._async_confirmed_scan(firmware)
        except HomeAssistantError as err:
            _LOGGER.debug("The scan of firmware %s did not start: %s", firmware, err)
            report = None
        except Exception:
            # Counts as failed too: it would otherwise be due again at once.
            _LOGGER.exception("The scan of firmware %s failed", firmware)
            report = None
        finally:
            self._scanning = False
        if report is None:
            wait = min(SETTLE_S * 2**self._failures, MAX_RETRY_S)
            self._failures += 1
            self._scan_at = self._coordinator.hass.loop.time() + wait
            _LOGGER.info(
                "Firmware %s could not be scanned; trying again in %d minutes",
                firmware,
                wait // 60,
            )
            return
        self._scans = _with(self._scans, report)
        self._save()
        _LOGGER.info("Saved a register scan of firmware %s", firmware)
        self._notify()

    async def _async_confirmed_scan(self, firmware: str) -> Report | None:
        """Return a scan, or None if it failed or a second one disagrees with it.

        The second runs only when something changed since the previous firmware, so a
        register that was refused for a moment is not taken for a change.
        """
        scan = self._coordinator.register_scan
        report = await scan.async_run(quiet=True)
        if report["outcome"] != RegisterScanState.DONE:
            return None
        previous = _before(self._scans, firmware)
        if previous is not None and (changes := compare_scans(previous, report)):
            report = await scan.async_run(quiet=True)
            if compare_scans(previous, report) != changes:
                return None
        done = report["outcome"] == RegisterScanState.DONE
        same = self._coordinator.identity.firmware_version == firmware
        return report if done and same else None

    def _save(self) -> None:
        assert self._store is not None
        self._store.async_delay_save(
            lambda: {"scans": self._scans, "control_tests": self._tests}
        )

    # ── Telling the user ─────────────────────────────────────────────────────

    def _notify(self) -> bool:
        """Say what the update changed, in one notification for scan and test.

        Return whether it did: an update that changed nothing goes without one.
        """
        coordinator = self._coordinator
        firmware = coordinator.identity.firmware_version
        assert firmware is not None
        registers = _register_changes(self._scans, firmware)
        control = _control_changes(self._tests, firmware)
        if not registers and not control:
            return False
        lines = [part for part in (registers, control) if part]
        if not _is_latest(self._tests, firmware):
            lines.append(
                "The control test has not run yet; Settings → Repairs offers it."
            )
        elif not control and _before(self._tests, firmware):
            lines.append("The control test found no change.")
        newest = max((*self._scans, *self._tests), key=lambda r: str(r["created_at"]))
        old = _before(self._scans, firmware) or _before(self._tests, firmware) or {}
        url = self._report_url(old.get("firmware_version"), firmware, newest)
        lines.append(
            f"To share it, open the inverter's {device_page(coordinator)}, choose "
            "**Download diagnostics** from its ⋮ menu, and attach the file to a "
            f"[Control test report]({url}), which is already filled in."
        )
        persistent_notification.async_create(
            coordinator.hass,
            "\n\n".join(lines),
            title=f"Inverter firmware {firmware}",
            notification_id=f"{DOMAIN}_firmware_{coordinator.config_entry.entry_id}",
        )
        return True

    def _report_url(self, old: str | None, new: str, newest: Report) -> str:
        fields = {
            "template": "control_test_report.yml",
            "title": f"Firmware {new}",
            "device_type": self._coordinator.inverter_model.traits.display_name,
            "device_firmware": new,
            "previous_firmware": old or "",
            "integration_version": newest["integration_version"] or "",
        }
        return f"{BUG_REPORT_URL}?{urlencode(fields, quote_via=quote)}"


def _is_latest(reports: list[Report], firmware: str | None) -> bool:
    return bool(reports) and reports[-1]["firmware_version"] == firmware


def _before(reports: list[Report], firmware: str) -> Report | None:
    """Return the last report of another firmware than this one."""
    others = (r for r in reversed(reports) if r["firmware_version"] != firmware)
    return next(others, None)


def _with(reports: list[Report], report: Report) -> list[Report]:
    """Return the previous firmware's report and this one, as JSON can hold them."""
    previous = _before(reports, report["firmware_version"])
    saved = json.loads(json.dumps(report, default=str))
    return [saved] if previous is None else [previous, saved]


def _register_changes(scans: list[Report], firmware: str) -> str | None:
    """Return which registers the update added or removed, or None without any."""
    old = _before(scans, firmware)
    if old is None or not _is_latest(scans, firmware):
        return None
    new = scans[-1]
    changes = compare_scans(old, new)
    lines = []
    for what, addresses in (
        ("now answer", changes.added),
        ("no longer answer", changes.removed),
    ):
        if addresses:
            names = name_addresses(addresses, old, new)
            more = f" and {len(names) - MAX_NAMED} more" * (len(names) > MAX_NAMED)
            named = ", ".join(f"`{name}`" for name in names[:MAX_NAMED])
            lines.append(f"- {what}: {named}{more}")
    if not lines:
        return None
    return "\n".join((f"**Registers since {old['firmware_version']}:**", *lines))


def _control_changes(tests: list[Report], firmware: str) -> str | None:
    """Return what the control test shows the update changed, or None."""
    old = _before(tests, firmware)
    if old is None or not _is_latest(tests, firmware):
        return None
    # The others come from the conditions, such as a full battery.
    changes = [d for d in compare_reports(old, tests[-1]) if d.significant]
    if not changes:
        return None
    lines = (f"- {d.feature}: {d.what} {d.old} → {d.new}" for d in changes)
    return "\n".join((f"**Control since {old['firmware_version']}:**", *lines))
