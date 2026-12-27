"""What two register scans show a firmware update changed."""

from __future__ import annotations

import json
from typing import Any

from custom_components.ef_powerocean_tcpmodbus.powerocean.scan_compare import (
    compare_scans,
    name_addresses,
)

MISSING = "exception code 2"
BUSY = "exception code 6"


def scan(
    words: dict[int, list[int | None]] | None = None,
    refused: dict[int, tuple[int, str]] | None = None,
    **mapped: Any,
) -> dict[str, Any]:
    return {
        "words": words or {},
        "refused": {
            first: {"count": count, "reason": reason}
            for first, (count, reason) in (refused or {}).items()
        },
        "mapped": mapped,
        "candidates": {},
    }


def test_addresses_that_start_or_stop_answering_are_changes() -> None:
    old = scan({100: [1, 2]}, {102: (2, MISSING)})
    new = scan({101: [2, 3, 4]}, {100: (1, MISSING)})

    changes = compare_scans(old, new)

    assert (changes.added, changes.removed) == ((102, 103), (100,))
    assert changes


def test_other_values_are_no_change() -> None:
    assert not compare_scans(scan({100: [1, None]}), scan({100: [0, None]}))


def test_a_register_that_was_only_busy_is_not_compared() -> None:
    answered, busy = scan({100: [1]}), scan(refused={100: (1, BUSY)})

    assert not compare_scans(answered, busy)
    assert not compare_scans(busy, answered)


def test_addresses_only_one_scan_read_are_not_compared() -> None:
    """A release that scans more must not look like a firmware change."""
    assert not compare_scans(scan({100: [1]}), scan({100: [1], 200: [1]}))


def test_a_register_outside_the_ranges_counts_by_its_own_read() -> None:
    entry = {"address": 500, "type": "float32"}
    old = scan(power={**entry, "error": MISSING})
    new = scan(power={**entry, "value": 0.0, "raw": [0, 0]})

    assert compare_scans(old, new).added == (500,)
    assert not compare_scans(scan(power={**entry, "error": BUSY}), new)


def test_a_scan_loaded_from_json_compares_the_same() -> None:
    old, new = scan({100: [1]}), scan(refused={100: (1, MISSING)})

    assert compare_scans(json.loads(json.dumps(old)), new).removed == (100,)


def test_known_registers_are_named_and_others_given_as_ranges() -> None:
    known = scan(power={"address": 100, "type": "float32", "error": MISSING})

    assert name_addresses([205, 101, 100, 203, 204, 300], known) == [
        "power",
        "203-205",
        "300",
    ]


def test_a_file_with_impossible_addresses_is_cut_to_the_real_ones() -> None:
    """The summary reads files anyone can attach to an issue."""
    huge = scan(refused={65535: (10**9, MISSING)})

    assert compare_scans(scan({65535: [1]}), huge).removed == (65535,)
