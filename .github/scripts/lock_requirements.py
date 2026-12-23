"""Lock the packages CI and developers install, under Home Assistant's own pins.

Home Assistant pins the libraries its integrations share, and users run us with
those versions. Each lock combines our own tools with what the Home Assistant it is
for installs, so tests, type checks and scripts all see what users have.

Usage: uv run --no-project .github/scripts/lock_requirements.py [--upgrade]

Without --upgrade, only what the inputs require changes: the .in files, hacs.json and
manifest.json. With it, everything moves to the newest release the pins allow.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HA_REQUIREMENTS = ROOT / ".github" / "scripts" / "ha_requirements.py"
# The oldest Python each Home Assistant runs on.
CURRENT_PYTHON = "3.14.2"
MINIMUM_PYTHON = "3.13.2"
COMMAND = "uv run --no-project .github/scripts/lock_requirements.py"


def _uv(*args: str) -> str:
    return subprocess.run(
        ["uv", *args], cwd=ROOT, check=True, stdout=subprocess.PIPE, text=True
    ).stdout


def _current_home_assistant(python: str, *, upgrade: bool) -> str:
    """Return the version already locked, or the newest one with a harness."""
    lock = ROOT / "requirements-development.txt"
    text = "" if upgrade or not lock.exists() else lock.read_text()
    pin = r"^pytest-homeassistant==(\S+)"
    if not (match := re.search(pin, text, re.MULTILINE)):
        text = _uv(
            *("pip", "compile", "--quiet", "--python-version", python, "--no-deps"),
            "requirements-development.in",
        )
        match = re.search(pin, text, re.MULTILINE)
    assert match is not None
    return match[1]


def _lock(name: str, home_assistant: str, python: str, *, upgrade: bool) -> None:
    # Home Assistant's requirements and pins are read from an installed copy.
    installed = (
        *("run", "--no-project", "--python", python.rpartition(".")[0]),
        *("--with", f"homeassistant=={home_assistant}", "python", str(HA_REQUIREMENTS)),
    )
    requirements = _uv(*installed)
    constraints = Path(_uv(*installed, "--constraints").strip()).read_text()

    with tempfile.TemporaryDirectory() as directory:
        extra = Path(directory) / "home-assistant.in"
        extra.write_text(requirements)
        pins = Path(directory) / "constraints.txt"
        pins.write_text(constraints)
        _uv(
            *("pip", "compile", "--quiet", "--python-version", python),
            *("--universal", "--no-annotate", "--custom-compile-command", COMMAND),
            *(["--upgrade"] if upgrade else []),
            *("--constraint", str(pins), "--output-file", f"{name}.txt"),
            *(f"{name}.in", str(extra)),
        )
    print(f"{name}.txt: Home Assistant {home_assistant}, Python {python}")


def main() -> None:
    upgrade = "--upgrade" in sys.argv[1:]
    minimum = json.loads((ROOT / "hacs.json").read_text())["homeassistant"]
    current = _current_home_assistant(CURRENT_PYTHON, upgrade=upgrade)
    _lock("requirements-development", current, CURRENT_PYTHON, upgrade=upgrade)
    _lock("requirements-minimum", minimum, MINIMUM_PYTHON, upgrade=upgrade)


if __name__ == "__main__":
    main()
