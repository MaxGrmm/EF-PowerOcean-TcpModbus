"""The flight recorder: what led up to a problem, for the diagnostics download.

Keeps the last minutes of polls and writes in memory. Nothing is saved to disk, so
it starts empty after a reload or restart.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final

from homeassistant.util import dt

RECORDING_TIME: Final = timedelta(minutes=15)
# Only reached if something writes far more often than it should.
MAX_ENTRIES: Final = 3000

# Shown for every poll. Any other value is shown when it changes.
KEY_READINGS: Final = (
    "battery_soc",
    "solar_power",
    "house_power",
    "battery_power",
    "grid_power",
)


@dataclass(frozen=True, slots=True)
class _Entry:
    """A poll or a write."""

    at: datetime
    text: str
    # The readings and control state of a poll, empty for a write.
    values: Mapping[str, Any] = field(default_factory=dict)


class FlightRecorder:
    """Keeps the polls and writes of the last RECORDING_TIME."""

    def __init__(self) -> None:
        self._entries: deque[_Entry] = deque(maxlen=MAX_ENTRIES)

    def record_poll(self, outcome: str, values: Mapping[str, Any]) -> None:
        """Keep a poll. The values end up in a download, so never pass the serial."""
        self._add(_Entry(dt.now(), f"poll {outcome}", dict(values)))

    def record_write(
        self, address: int, words: Sequence[int], what: str, outcome: str
    ) -> None:
        """Keep a write, whether or not it reached the inverter."""
        sent = " ".join(f"0x{word:04X}" for word in words)
        self._add(_Entry(dt.now(), f"write {address} {sent} ({what}): {outcome}"))

    def _add(self, entry: _Entry) -> None:
        self._entries.append(entry)
        while self._entries[0].at < entry.at - RECORDING_TIME:
            self._entries.popleft()

    def lines(self) -> list[str]:
        """Return one line for each poll and write, oldest first.

        The first poll shows every value, the later ones KEY_READINGS and whatever
        changed. A value missing from a failed poll has not changed.
        """
        lines = []
        last: dict[str, Any] = {}
        for entry in self._entries:
            shown = [
                f"{key}={_text(value)}"
                for key, value in entry.values.items()
                if key in KEY_READINGS or value != last.get(key)
            ]
            last.update(entry.values)
            when = entry.at.isoformat(timespec="seconds")
            lines.append(" ".join([when, entry.text, *shown]))
        return lines


def _text(value: Any) -> str:
    if isinstance(value, float):
        return f"{round(value, 1):.10g}"
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    return str(value)
