"""Print the newest Home Assistant version on PyPI, beta or not.

With --overrides it prints an override file for uv instead: that version plus
every exact pin it declares. The harness pins the dependencies of an older
Home Assistant, so without these the resolver backtracks to an ancient harness
that pins none of them rather than reporting the clash.
"""

import json
import sys
import urllib.request

from packaging.requirements import Requirement
from packaging.version import Version

URL = "https://pypi.org/pypi/homeassistant/json"


def _fetch(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.load(response)


releases = _fetch(URL)["releases"]

# Skip versions whose every file was yanked.
available = [v for v, files in releases.items() if any(not f["yanked"] for f in files)]
newest = max(available, key=Version)

if "--overrides" in sys.argv[1:]:
    info = _fetch(f"https://pypi.org/pypi/homeassistant/{newest}/json")["info"]
    pins = [
        requirement
        for requirement in info.get("requires_dist") or []
        if any(s.operator == "==" for s in Requirement(requirement).specifier)
    ]
    print("\n".join([f"homeassistant=={newest}", *pins]))
else:
    print(newest)
