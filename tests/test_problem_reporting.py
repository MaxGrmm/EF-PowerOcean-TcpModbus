"""Problems are reported the way CONTRIBUTING.md says.

A failure here says which way that is; fix the change, not the test.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import fields
from pathlib import Path
from typing import Any

import pytest

from custom_components.ef_powerocean_tcpmodbus.powerocean.telemetry import (
    TelemetryData,
    calculate_derived_values,
)
from tests.test_coordinator import Build, build  # noqa: F401 - fixture

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "custom_components" / "ef_powerocean_tcpmodbus"
SECTION = "Reporting a Problem"
GUIDE = f"See '{SECTION}' in CONTRIBUTING.md."

# Where an issue may be created: health/, and the guard that stops all reads.
ISSUE_MODULES = ("health/", "identity.py")
# The coordinator's functions that turn an inverter that is away into a failed poll.
FAILING_FUNCTIONS = {
    ("coordinator.py", "_async_setup"),
    ("coordinator.py", "async_get_raw_data"),
    ("coordinator.py", "_async_update_data"),
}
POLL_FAILURES = {"UpdateFailed", "IdentityMismatch"}

INPUTS = [field.name for field in fields(TelemetryData)]


def _nodes(source: str) -> Iterator[tuple[ast.AST, str]]:
    """Yield every node with the name of the function it is in."""

    def walk(node: ast.AST, function: str) -> Iterator[tuple[ast.AST, str]]:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = node.name
        yield node, function
        for child in ast.iter_child_nodes(node):
            yield from walk(child, function)

    return walk(ast.parse(source), "")


def _name(node: ast.AST | None) -> str:
    """Return the last part of the name a call or an exception goes by."""
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def _modules() -> list[tuple[str, str]]:
    return [
        (path.relative_to(INTEGRATION).as_posix(), path.read_text(encoding="utf-8"))
        for path in sorted(INTEGRATION.rglob("*.py"))
    ]


def _issues_created(source: str) -> list[int]:
    return [
        node.lineno
        for node, _ in _nodes(source)
        if isinstance(node, ast.Call) and _name(node) == "async_create_issue"
    ]


def _polls_failed(source: str) -> list[tuple[int, str]]:
    return [
        (node.lineno, function)
        for node, function in _nodes(source)
        if isinstance(node, ast.Raise) and _name(node.exc) in POLL_FAILURES
    ]


def test_repairs_issues_come_from_the_health_package() -> None:
    for module, source in _modules():
        if module.startswith(ISSUE_MODULES):
            continue
        for line in _issues_created(source):
            pytest.fail(
                f"{module}:{line} creates a repairs issue itself. Add a class to "
                "health/repair_offers.py, or a remedy to a check in "
                f"powerocean/reading_checks.py, instead. {GUIDE}"
            )


def test_only_an_inverter_that_is_away_fails_a_poll() -> None:
    for module, source in _modules():
        for line, function in _polls_failed(source):
            assert (module, function) in FAILING_FUNCTIONS, (
                f"{module}:{line} fails the whole poll, which makes every entity "
                "unavailable. Return None for a missing value, or add a check to "
                "powerocean/reading_checks.py for a wrong one, and let errors from "
                f"the Modbus client pass. {GUIDE}"
            )


def test_the_searches_find_what_they_look_for() -> None:
    source = (
        "def f():\n"
        "    ir.async_create_issue(hass)\n"
        "    raise UpdateFailed('x') from err\n"
        "    raise update_coordinator.UpdateFailed\n"
    )

    assert _issues_created(source) == [2]
    assert _polls_failed(source) == [(3, "f"), (4, "f")]


def _derive(missing: str | None) -> dict[str, Any]:
    """Calculate from inputs that all read 200, but for the missing one."""
    values: dict[str, Any] = dict.fromkeys(INPUTS, 200.0) | {"fault_codes": (200.0,)}
    if missing is not None:
        del values[missing]
    return calculate_derived_values(
        TelemetryData(**values), calculate_solar_power=True, startup_voltage=100
    )


@pytest.mark.parametrize("missing", INPUTS)
def test_a_missing_reading_leaves_what_depends_on_it_unknown(missing: str) -> None:
    complete, partial = _derive(None), _derive(missing)

    for key, value in complete.items():
        assert partial.get(key) in (value, None), (
            f"{key} is {partial[key]!r} without {missing}, a value made up for a "
            f"reading that is missing. Return None instead. {GUIDE}"
        )


def test_a_poll_that_read_nothing_makes_up_nothing(build: Build) -> None:  # noqa: F811
    coordinator = build(calc_solar_power=True)

    result = coordinator._process_frame(dict.fromkeys(coordinator.registers_by_key))

    made_up = {key: value for key, value in result.items() if value is not None}
    assert not made_up, (
        f"{made_up} came from a poll without readings. Return None for a value "
        f"that is missing instead. {GUIDE}"
    )


@pytest.mark.parametrize(
    "page", ("AGENTS.md", ".github/pull_request_template.md", "CONTRIBUTING.md")
)
def test_the_guide_the_messages_name_is_there(page: str) -> None:
    text = (ROOT / page).read_text(encoding="utf-8")

    assert SECTION in text
    if page == "CONTRIBUTING.md":
        assert f"### {SECTION}\n" in text
