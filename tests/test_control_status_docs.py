"""docs/battery-control.md lists every Control Status by the name users see."""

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
    documented = {row.split("|")[1].strip() for row in rows[0].splitlines()[2:]}

    entities = json.loads(TRANSLATIONS.read_text())["entity"]

    assert documented == set(entities["sensor"]["control_status"]["state"].values())
