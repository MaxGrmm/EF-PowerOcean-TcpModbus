"""Real inverters, one file each in tests/inverters, decoded as the integration does.

See "Adding a Real Inverter" in CONTRIBUTING.md.
"""

from __future__ import annotations

import json
import runpy
from pathlib import Path
from typing import Final

import pytest

from custom_components.ef_powerocean_tcpmodbus.powerocean.models import InverterModel
from custom_components.ef_powerocean_tcpmodbus.powerocean.registers import (
    MODBUS_REGISTERS,
    SERIAL_NUMBER,
    register_blocks_for,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.telemetry import (
    TelemetryData,
    calculate_derived_values,
)

SCRIPT: Final = Path(__file__).parents[1] / "scripts" / "summarize_diagnostics.py"
decode: Final = runpy.run_path(str(SCRIPT))["decode"]

INVERTERS: Final = sorted((Path(__file__).parent / "inverters").glob("*.json"))
# Nothing else from a download belongs in the repository.
FIELDS: Final = {"source", "model", "firmware", "raw_registers", "expected"}
# Taken from a register scan, whose reads are not the blocks the integration polls.
SCANS: Final = ("ocean_2_single_phase", "powerocean_three_phase")


@pytest.mark.parametrize("path", INVERTERS, ids=lambda path: path.stem)
def test_a_real_inverter_is_read_as_recorded(path: Path) -> None:
    inverter = json.loads(path.read_text(encoding="utf-8"))
    raw = inverter["raw_registers"]
    model = InverterModel(inverter["model"])
    traits = model.traits

    assert inverter.keys() == FIELDS
    serial = range(SERIAL_NUMBER.address, SERIAL_NUMBER.end)
    assert not [
        address
        for start, words in raw.items()
        for address, word in enumerate(words, int(start))
        if address in serial and word is not None
    ]

    readings = decode(raw, model)
    # Mapped since the recording was made, which holds no words for them. One whose
    # words it does hold is decoded, so it has to be in the expected readings.
    unrecorded = {
        register.key
        for register in MODBUS_REGISTERS
        if register.key not in readings and register.key not in inverter["expected"]
    }
    assert readings.keys() | unrecorded == {
        register.key for register in MODBUS_REGISTERS
    }
    if path.stem not in SCANS:
        assert {int(start): len(words) for start, words in raw.items()} == {
            block.start: block.count
            for block in register_blocks_for(model, exclude=unrecorded)
        }

    derived = calculate_derived_values(
        TelemetryData.from_mapping(readings),
        calculate_solar_power=False,
        startup_voltage=traits.startup_voltage,
        reports_effective_feed_cap=traits.reports_effective_feed_cap,
    )
    cap = {"feed_in_power_max": derived["feed_in_power_max"]}
    assert readings | cap == inverter["expected"]
