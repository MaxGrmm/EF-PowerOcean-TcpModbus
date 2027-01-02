"""Write the README's table of which feature works on which model.

The table goes between a `<!-- features -->` and a `<!-- featuresstop -->` line, and
comes from the results in the traits of each model (powerocean/models.py). Exits 1
when the file changed, as pre-commit fixers do.
"""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INTEGRATION = next(ROOT.glob("custom_components/*/manifest.json")).parent
START, END = "<!-- features -->", "<!-- featuresstop -->"
ISSUES = "https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues"


def _load() -> types.ModuleType:
    """Import the results without Home Assistant, which the package needs."""
    parent = types.ModuleType("tabled")
    parent.__path__ = [str(INTEGRATION)]
    sys.modules["tabled"] = parent
    return importlib.import_module("tabled.powerocean.special_features")


def table() -> list[str]:
    """Return the table as Prettier formats it, so the two never disagree."""
    results = _load()

    def cell(feature: object, model: object) -> str:
        result = model.traits.results.get(feature.key)
        if result is None:
            return "Unknown"
        if result.issue is None:
            return "Assumed to work"
        if on := getattr(result, "on", None):
            text = f"Does not work on {on}"
        else:
            text = f"Works from {result.since}" if result.since else "Works"
        return f"[{text}]({ISSUES}/{result.issue})"

    rows = [
        ["Model", *(feature.name for feature in results.FEATURES)],
        *(
            [
                model.traits.display_name,
                *(cell(feature, model) for feature in results.FEATURES),
            ]
            for model in results.MODELS
        ),
    ]
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    rows.insert(1, ["-" * width for width in widths])
    return [
        f"| {' | '.join(text.ljust(w) for text, w in zip(row, widths, strict=True))} |"
        for row in rows
    ]


def main(path: Path) -> int:
    original = path.read_text(encoding="utf-8")
    before, _, rest = original.partition(START)
    _, _, after = rest.partition(END)
    updated = "\n".join([f"{before}{START}", "", *table(), "", f"{END}{after}"])
    if updated == original:
        return 0
    path.write_text(updated, encoding="utf-8")
    print(f"Updated the feature table in {path}")
    return 1


if __name__ == "__main__":
    sys.exit(main(ROOT / "README.md"))
