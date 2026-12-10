"""docs/sensors.md lists every sensor and binary sensor, and nothing else."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Final

from custom_components.ef_powerocean_tcpmodbus import const

ROOT: Final = Path(const.__file__).parents[2]
SENSORS_DOC: Final = ROOT / "docs" / "sensors.md"
TRANSLATIONS: Final = Path(const.__file__).parent / "translations" / "en.json"

# A row can stand for several entities, as "PV String 1/2/3 Power" does, or a range
# of numbers joined by an en dash, as for the battery modules.
ALTERNATIVES: Final = re.compile(r"\S+(?:/\S+)+")
RANGE: Final = re.compile(r"(\d+)\u2013(\d+)")


def _expand(name: str) -> set[str]:
    """Return the entity names a table row stands for."""
    if match := RANGE.search(name):
        first, last = int(match[1]), int(match[2])
        return {
            name[: match.start()] + str(number) + name[match.end() :]
            for number in range(first, last + 1)
        }
    if match := ALTERNATIVES.search(name):
        return {
            name[: match.start()] + option + name[match.end() :]
            for option in match[0].split("/")
        }
    return {name}


def _documented() -> set[str]:
    """Return the names in the first column of the doc's tables."""
    names: set[str] = set()
    for table in re.findall(r"(?:^\|.*\n)+", SENSORS_DOC.read_text(), re.MULTILINE):
        for row in table.splitlines()[2:]:
            names |= _expand(row.split("|")[1].strip())
    return names


def _entity_names() -> set[str]:
    """Return the name of every sensor and binary sensor."""
    entities = json.loads(TRANSLATIONS.read_text())["entity"]
    return {
        translation["name"]
        for platform in ("sensor", "binary_sensor")
        for translation in entities[platform].values()
    }


def test_every_sensor_is_documented() -> None:
    missing = sorted(_entity_names() - _documented())

    assert not missing, f"Add these to docs/sensors.md: {missing}"


def test_the_doc_lists_no_sensor_that_is_gone() -> None:
    stale = sorted(_documented() - _entity_names())

    assert not stale, f"Remove or rename these in docs/sensors.md: {stale}"
