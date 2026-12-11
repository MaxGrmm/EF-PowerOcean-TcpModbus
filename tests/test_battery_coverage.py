"""The share of the house's net demand the battery covers under a switch hold."""

from __future__ import annotations

import pytest

from custom_components.ef_powerocean_tcpmodbus.powerocean.models import (
    battery_coverage,
)


def coverage(
    battery: float | None, grid: float | None, soc: float | None = 50.0
) -> float | None:
    return battery_coverage(battery, grid, soc, floor_soc=10.0, min_net=300.0)


@pytest.mark.parametrize(
    ("battery", "grid", "expected"),
    (
        # Self-consumption: the battery covers the draw or takes the surplus.
        (-2000.0, 0.0, 1.0),
        (1500.0, 0.0, 1.0),
        # Held, the grid takes it.
        (0.0, 2000.0, 0.0),
        (0.0, -1500.0, 0.0),
        # #275: 75 W of 2.8 kW through, and a 400 W load step.
        (-75.0, 2725.0, pytest.approx(75 / 2800)),
        (-400.0, 2400.0, pytest.approx(400 / 2800)),
        # Charging from the grid while the house draws is not covering it.
        (500.0, 2500.0, 0.0),
    ),
    ids=(
        "discharging",
        "charging",
        "held-draw",
        "held-surplus",
        "loose-drift",
        "loose-step",
        "charging-against-draw",
    ),
)
def test_coverage(battery: float, grid: float, expected: float) -> None:
    assert coverage(battery, grid) == expected


@pytest.mark.parametrize(
    ("battery", "grid", "soc"),
    (
        (-100.0, 100.0, 50.0),
        (0.0, 2000.0, 10.5),
        (0.0, -2000.0, 100.0),
        (None, 2000.0, 50.0),
        (0.0, None, 50.0),
        (0.0, 2000.0, None),
    ),
    ids=(
        "little-demand",
        "empty",
        "full",
        "no-battery-power",
        "no-grid-power",
        "no-soc",
    ),
)
def test_a_battery_that_could_not_move_tells_nothing(
    battery: float | None, grid: float | None, soc: float | None
) -> None:
    assert coverage(battery, grid, soc) is None
