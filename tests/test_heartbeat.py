"""The heartbeat keeps the inverter following us for as long as it is running."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import cast

import pytest
from homeassistant.util import dt as dt_util

from custom_components.ef_powerocean_tcpmodbus.heartbeat import Heartbeat
from custom_components.ef_powerocean_tcpmodbus.modbus import ModbusClient


class FakeClient:
    """Fails with *failures* in turn, then accepts every write."""

    def __init__(self, *failures: BaseException) -> None:
        self.connected = True
        self.writes_allowed = True
        self._failures = list(failures)
        self.accepted = asyncio.Event()
        self.beats = 0

    async def async_write(
        self,
        address: int,  # noqa: ARG002 - matches ModbusClient
        words: list[int],  # noqa: ARG002 - matches ModbusClient
        *,
        what: str,  # noqa: ARG002 - matches ModbusClient
    ) -> None:
        if self._failures:
            raise self._failures.pop(0)
        self.accepted.set()
        self.beats += 1


def test_an_unexpected_error_does_not_stop_the_heartbeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_sleep = asyncio.sleep

    async def no_wait(_delay: float) -> None:
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    client = FakeClient(RuntimeError("bug in one write"))

    async def run() -> Heartbeat:
        heartbeat = Heartbeat(cast(ModbusClient, client), scan_interval_s=5)
        heartbeat.start()
        await asyncio.wait_for(client.accepted.wait(), 5)
        await heartbeat.async_stop()
        return heartbeat

    heartbeat = asyncio.run(run())

    assert heartbeat.in_control


def test_a_clock_set_back_does_not_pause_the_heartbeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The inverter counts on, whatever Home Assistant's clock does."""
    now = dt_util.now()
    monkeypatch.setattr(dt_util, "now", lambda: now)
    client = FakeClient()
    heartbeat = Heartbeat(cast(ModbusClient, client), scan_interval_s=5)

    async def beat_around_the_change() -> None:
        nonlocal now
        await heartbeat.async_ensure_fresh()
        now -= timedelta(minutes=10)
        assert not heartbeat.in_control
        assert heartbeat._delay_before_next_write() < 20
        await heartbeat.async_ensure_fresh()

    asyncio.run(beat_around_the_change())

    assert client.beats == 2
    assert heartbeat.in_control
