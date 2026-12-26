"""The flight recorder: the last minutes of polls and writes in the diagnostics."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from custom_components.ef_powerocean_tcpmodbus import const
from custom_components.ef_powerocean_tcpmodbus.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.ef_powerocean_tcpmodbus.modbus import (
    ModbusClient,
    ModbusLink,
    ModbusRejected,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    registers as register_map,
)
from custom_components.ef_powerocean_tcpmodbus.recorder import FlightRecorder
from tests.fake_inverter import HOST, FakeInverter
from tests.harness import MockConfigEntry

SERIAL = "HJ31ZAS2TEST0001"
START = datetime(2026, 9, 21, 9, 0, tzinfo=UTC)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Mock:
    now = Mock(return_value=START)
    monkeypatch.setattr(dt_util, "now", now)
    return now


@pytest.fixture
async def entry(
    hass: HomeAssistant, inverter: FakeInverter
) -> AsyncIterator[MockConfigEntry]:
    inverter.serve_serial(SERIAL, register_map.SERIAL_NUMBER.address)
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id=SERIAL,
        minor_version=3,
        data={const.CONF_HOST: HOST, const.CONF_PORT: inverter.port},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    yield entry
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("clock")
def test_a_poll_shows_the_key_readings_and_what_changed() -> None:
    recording = FlightRecorder()
    recording.record_poll("success", {"battery_soc": 50.0, "control_status": "a"})
    recording.record_poll("success", {"battery_soc": 50.0, "control_status": "a"})
    recording.record_poll("read_failed", {})
    recording.record_poll("success", {"battery_soc": None, "control_status": "b"})

    at = "2026-09-21T09:00:00+00:00"
    assert recording.lines() == [
        f"{at} poll success battery_soc=50 control_status=a",
        f"{at} poll success battery_soc=50",
        f"{at} poll read_failed",
        f"{at} poll success battery_soc=None control_status=b",
    ]


def test_the_first_line_shows_everything_once_older_ones_are_dropped(
    clock: Mock,
) -> None:
    recording = FlightRecorder()
    for minute in range(20):
        clock.return_value = START + timedelta(minutes=minute)
        recording.record_poll("success", {"control_status": "a", "minute": minute})

    lines = recording.lines()

    assert len(lines) == 16
    assert lines[0].endswith("poll success control_status=a minute=4")
    assert lines[-1].endswith("poll success minute=19")


@pytest.mark.parametrize(
    ("error", "outcome"),
    (
        (None, "ok"),
        (ModbusRejected(exception_code=2), "refused (exception 2)"),
        (
            HomeAssistantError(
                "10.0.0.2 is gone",
                translation_domain=const.DOMAIN,
                translation_key="write_failed",
            ),
            "not sent (write_failed)",
        ),
        (asyncio.CancelledError(), "interrupted"),
    ),
)
@pytest.mark.usefixtures("clock")
async def test_a_write_is_kept_however_it_ends(
    monkeypatch: pytest.MonkeyPatch,
    error: BaseException | None,
    outcome: str,
) -> None:
    client = ModbusClient(cast(ModbusLink, Mock()))
    recording = FlightRecorder()
    client.on_write = recording.record_write
    monkeypatch.setattr(client, "_async_write", AsyncMock(side_effect=error))

    if error is None:
        await client.async_write(40534, [0, 0x38], what="control command")
    else:
        with pytest.raises(type(error)):
            await client.async_write(40534, [0, 0x38], what="control command")

    assert recording.lines() == [
        f"2026-09-21T09:00:00+00:00 write 40534 0x0000 0x0038 (control command): "
        f"{outcome}"
    ]


@pytest.mark.usefixtures("clock")
async def test_a_blocked_write_is_kept() -> None:
    client = ModbusClient(cast(ModbusLink, Mock()))
    recording = FlightRecorder()
    client.on_write = recording.record_write
    client.block_writes("identity_unverified")

    with pytest.raises(HomeAssistantError):
        await client.async_write(40608, [1], what="heartbeat")

    assert recording.lines()[0].endswith("(heartbeat): not sent (identity_unverified)")


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_download_tells_what_happened_without_the_serial_or_host(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    coordinator = entry.runtime_data
    await coordinator.control.async_set_enabled(True)
    await coordinator.async_refresh()
    coordinator.async_get_raw_data = AsyncMock(side_effect=UpdateFailed(HOST))
    await coordinator.async_refresh()

    lines = (await async_get_config_entry_diagnostics(hass, entry))["recording"]

    assert "poll success" in lines[0]
    assert "battery_mode=automatic" in lines[0]
    assert any("(heartbeat" in line and line.endswith(": ok") for line in lines)
    assert any(
        "poll success" in line and "modbus_control=True" in line for line in lines
    )
    assert "poll reconnect_failed" in lines[-1]
    assert not any(SERIAL in line or HOST in line for line in lines)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_poll_that_cannot_be_recorded_still_succeeds(
    entry: MockConfigEntry, caplog: pytest.LogCaptureFixture
) -> None:
    coordinator: Any = entry.runtime_data
    coordinator.recorder.record_poll = Mock(side_effect=ValueError)

    await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert "Could not record a poll" in caplog.text
