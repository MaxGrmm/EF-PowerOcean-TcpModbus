"""Compares two register scans, to show what a firmware update changed.

Only which addresses answer is compared. What they hold changes with the sun, the
house and the battery, so a value that differs says nothing about the firmware.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

from .registers import REGISTER_SIZES, RegisterType

# Illegal address, how the inverter answers for a register it does not have. Any
# other refusal, such as device busy, can pass and is not compared.
MISSING: Final = "exception code 2"


@dataclass(frozen=True)
class ScanChanges:
    """The addresses that answer in one scan and are refused in the other."""

    added: tuple[int, ...]
    removed: tuple[int, ...]

    def __bool__(self) -> bool:
        return bool(self.added or self.removed)


def compare_scans(old: Mapping[str, Any], new: Mapping[str, Any]) -> ScanChanges:
    """Return what changed among the addresses both scans read."""
    before, after = _answers(old), _answers(new)
    both = sorted(before.keys() & after.keys())
    return ScanChanges(
        added=tuple(a for a in both if after[a] and not before[a]),
        removed=tuple(a for a in both if before[a] and not after[a]),
    )


def name_addresses(addresses: Iterable[int], *scans: Mapping[str, Any]) -> list[str]:
    """Return the registers at *addresses* by key, and the unknown ones as ranges."""
    known = {
        entry["address"] + offset: key
        for scan in scans
        for key, entry in _registers(scan)
        for offset in range(REGISTER_SIZES[RegisterType(entry["type"])])
    }
    names: list[str] = []
    unknown: list[list[int]] = []
    for address in sorted(addresses):
        if key := known.get(address):
            if key not in names:
                names.append(key)
        elif unknown and unknown[-1][1] == address - 1:
            unknown[-1][1] = address
        else:
            unknown.append([address, address])
    return names + [
        str(first) if first == last else f"{first}-{last}" for first, last in unknown
    ]


def _registers(scan: Mapping[str, Any]) -> Iterator[tuple[str, Mapping[str, Any]]]:
    for part in ("mapped", "candidates"):
        yield from scan.get(part, {}).items()


def _addresses(start: int | str, count: int) -> range:
    """Return a run of addresses, within what Modbus can address.

    The diagnostics summary reads files from anyone, who could claim a huge count.
    """
    return range(max(int(start), 0), min(int(start) + count, 0x10000))


def _answers(scan: Mapping[str, Any]) -> dict[int, bool]:
    """Return whether each address answered, without those that were only busy."""
    answers: dict[int, bool] = {}
    # A scan loaded from JSON has its addresses as strings.
    for start, words in scan.get("words", {}).items():
        answers |= dict.fromkeys(_addresses(start, len(words)), True)
    for start, run in scan.get("refused", {}).items():
        if run["reason"] == MISSING:
            answers |= dict.fromkeys(_addresses(start, run["count"]), False)
    # Registers outside the scanned ranges are only known by their own read.
    for _, entry in _registers(scan):
        error = entry.get("error")
        if error in (None, MISSING):
            answers.setdefault(entry["address"], error is None)
    return answers
