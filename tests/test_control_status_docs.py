"""docs/battery-control.md lists every Control Status by its name and raw value."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Final

from custom_components.ef_powerocean_tcpmodbus import const

ROOT: Final = Path(const.__file__).parents[2]
CONTROL_DOC: Final = ROOT / "docs" / "battery-control.md"
TRANSLATIONS: Final = Path(const.__file__).parent / "translations" / "en.json"


def test_the_doc_lists_every_control_status_and_no_other() -> None:
    section = CONTROL_DOC.read_text().split("\n## Control Status\n")[1]
    rows = re.search(r"(?:^\|.*\n)+", section, re.MULTILINE)
    assert rows is not None
    cells = [row.split("|") for row in rows[0].splitlines()[2:]]
    documented = {raw.strip(" `"): name.strip() for _, name, raw, *_ in cells}

    entities = json.loads(TRANSLATIONS.read_text())["entity"]

    assert documented == entities["sensor"]["control_status"]["state"]
