"""The history export: what the inverter and its control did around a problem.

Takes the values that explain a problem from Home Assistant's own history, so it also
reaches a problem from days ago. The diagnostics download carries the last export.
"""

from __future__ import annotations

import csv
import io
import logging
import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, cast

from homeassistant.components import persistent_notification
from homeassistant.components.recorder import get_instance, history
from homeassistant.const import (
    COMPRESSED_STATE_LAST_UPDATED,
    COMPRESSED_STATE_STATE,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt

from ..const import DOMAIN
from ..powerocean.const import CONTROL_FEATURES
from . import device_page

if TYPE_CHECKING:
    from ..coordinator import EcoflowCoordinator

_LOGGER = logging.getLogger(__name__)

DEFAULT_PERIOD: Final = timedelta(hours=1)
MAX_PERIOD: Final = timedelta(hours=24)
# Longer periods get fewer rows for the same time, which keeps the download small.
MAX_ROWS: Final = 1000
TIME_FORMAT: Final = "%Y-%m-%d %H:%M:%S"

# The columns, each with the entity it comes from, by platform and entity key.
COLUMNS: Final[dict[str, tuple[Platform, str]]] = {
    **{
        key: (Platform.SENSOR, key)
        for key in (
            "solar_power",
            "house_power",
            "battery_power",
            "grid_power",
            "battery_soc",
        )
    },
    "battery_mode": (Platform.SELECT, "battery_mode"),
    "control_status": (Platform.SENSOR, "control_status"),
    "operating_mode": (Platform.SENSOR, "operating_mode"),
    "modbus_control": (Platform.SWITCH, "modbus_control"),
    "in_control": (Platform.BINARY_SENSOR, "modbus_control"),
    "charge_limit_soc": (Platform.NUMBER, "charge_limit_soc"),
    "battery_reserve_soc": (Platform.NUMBER, "battery_reserve_soc"),
    "battery_reserve_effective": (Platform.SENSOR, "battery_reserve_effective"),
    "grid_feed_mode": (Platform.SENSOR, "grid_feed_mode"),
    "reading_check": (Platform.BINARY_SENSOR, "reading_check"),
    **{
        f"{feature}_power": (Platform.NUMBER, f"{feature}_power")
        for feature, definition in CONTROL_FEATURES.items()
        if definition.default_power is not None
    },
}

type States = Sequence[tuple[float, str]]


class HistoryExport:
    """Exports the history of one inverter."""

    def __init__(self, coordinator: EcoflowCoordinator) -> None:
        self._coordinator = coordinator
        self._report: dict[str, Any] | None = None

    @property
    def last_report(self) -> dict[str, Any] | None:
        return self._report

    async def async_run(self, start: datetime | None, end: datetime | None) -> None:
        """Export a period, or the last hour, and tell the user where it is."""
        start, end = _period(start, end)
        hass = self._coordinator.hass
        if "recorder" not in hass.config.components:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="history_unavailable"
            )

        entity_ids, missing = self._entities()
        states = await get_instance(hass).async_add_executor_job(
            _read, hass, start, end, entity_ids
        )
        for column in entity_ids:
            if column in states:
                missing.pop(column, None)
            else:
                missing.setdefault(column, "no history")
        seconds_per_row = max(1, math.ceil((end - start).total_seconds() / MAX_ROWS))
        rows = _rows(states, seconds_per_row)
        if not rows:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="history_empty",
                translation_placeholders={
                    "start": f"{start:{TIME_FORMAT}}",
                    "end": f"{end:{TIME_FORMAT}}",
                },
            )
        self._report = {
            "created_at": dt.now().isoformat(),
            "start": start.isoformat(),
            "end": end.isoformat(),
            "seconds_per_row": seconds_per_row,
            # The columns left out, and why.
            "missing": missing,
            "csv": rows,
        }
        self._notify(start, end, len(rows) - 1)

    def _entities(self) -> tuple[dict[str, str], dict[str, str]]:
        """Return the entity of each column, and why the other columns have none."""
        registry = er.async_get(self._coordinator.hass)
        entry_id = self._coordinator.config_entry.entry_id
        found: dict[str, str] = {}
        missing: dict[str, str] = {}
        for column, (platform, key) in COLUMNS.items():
            entity_id = registry.async_get_entity_id(
                platform, DOMAIN, f"{entry_id}_{key}"
            )
            if entity_id is None or (entity := registry.async_get(entity_id)) is None:
                missing[column] = "no entity"
                continue
            if entity.disabled_by is not None:
                # It may have history from before it was disabled.
                missing[column] = "disabled"
            found[column] = entity_id
        return found, missing

    def _notify(self, start: datetime, end: datetime, rows: int) -> None:
        persistent_notification.async_create(
            self._coordinator.hass,
            f"{rows} rows from {start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M}.\n\n"
            f"To share them, open the inverter's {device_page(self._coordinator)}, "
            "choose **Download diagnostics** from its ⋮ menu, and attach the file to "
            "an issue. The export is kept until Home Assistant restarts.",
            title="History exported",
            notification_id=(
                f"{DOMAIN}_history_export_{self._coordinator.config_entry.entry_id}"
            ),
        )


def _period(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    """Return the period in local time, filled in where one end is left out."""
    now = dt.now()
    start = None if start is None else dt.as_local(start)
    end = None if end is None else dt.as_local(end)
    if start is None:
        start = (end or now) - DEFAULT_PERIOD
    elif end is None:
        end = start + DEFAULT_PERIOD
    end = min(end or now, now)
    if not timedelta() < end - start <= MAX_PERIOD:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="history_period",
            translation_placeholders={"hours": f"{MAX_PERIOD / timedelta(hours=1):g}"},
        )
    return start, end


def _read(
    hass: HomeAssistant, start: datetime, end: datetime, entity_ids: Mapping[str, str]
) -> dict[str, States]:
    """Read the states of each column, the one at the start included. Blocks."""
    found = history.get_significant_states(
        hass,
        dt.as_utc(start),
        dt.as_utc(end),
        list(entity_ids.values()),
        significant_changes_only=False,
        no_attributes=True,
        compressed_state_format=True,
    )
    states: dict[str, States] = {}
    for column, entity_id in entity_ids.items():
        if changes := found.get(entity_id):
            states[column] = [
                (
                    # The first may be from long before the start.
                    max(change[COMPRESSED_STATE_LAST_UPDATED], start.timestamp()),
                    change[COMPRESSED_STATE_STATE],
                )
                for change in cast(list[dict[str, Any]], changes)
            ]
    return states


def _rows(states: Mapping[str, States], seconds_per_row: int) -> list[str]:
    """Return a CSV line for the header and each row, or nothing without states.

    Each row has every value as it stood once the changes of its seconds were in, so
    the entities of one poll share a row.
    """
    if not states:
        return []
    changes = sorted(
        (at, column, state)
        for column, column_states in states.items()
        for at, state in column_states
    )
    current = dict.fromkeys(states, "")
    rows: list[tuple[float, list[str]]] = []
    for at, column, state in changes:
        current[column] = _rounded(state)
        if rows and at < rows[-1][0] + seconds_per_row:
            rows[-1] = (rows[-1][0], list(current.values()))
        else:
            rows.append((at, list(current.values())))
    return [
        _csv_line(["time", *states]),
        *(
            _csv_line([f"{dt.as_local(dt.utc_from_timestamp(at)):{TIME_FORMAT}}", *row])
            for at, row in rows
        ),
    ]


def _csv_line(values: Sequence[str]) -> str:
    line = io.StringIO()
    csv.writer(line, lineterminator="").writerow(values)
    return line.getvalue()


def _rounded(state: str) -> str:
    try:
        return f"{round(float(state), 1):.10g}"
    except ValueError:
        return state
