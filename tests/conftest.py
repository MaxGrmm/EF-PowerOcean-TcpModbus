from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from tests.fake_inverter import HOST, FakeInverter


@pytest.fixture(autouse=True)
def restore_event_loop() -> Iterator[None]:
    """Give back the loop asyncio.run() unsets; harnesses before 2026.5 need it."""
    loop = asyncio.get_event_loop()
    yield
    asyncio.set_event_loop(loop)


@pytest.fixture(autouse=True)
def reset_shared_modbus(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start each test with the sharing decision unmade, as at a fresh startup."""
    from custom_components.ef_powerocean_tcpmodbus import modbus

    monkeypatch.setattr(modbus, "_shared", None)


@pytest.fixture(autouse=True)
def reset_outages(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start each test with no outage, which would otherwise outlive its entry."""
    from custom_components.ef_powerocean_tcpmodbus.health import outage

    monkeypatch.setattr(outage, "_outages", {})


@pytest.fixture
async def inverter(
    socket_enabled: None,  # noqa: ARG001 - lets the fake inverter listen
) -> AsyncIterator[FakeInverter]:
    """Serve a fake inverter on localhost."""
    fake = FakeInverter()
    server = await asyncio.start_server(fake.serve, HOST, 0)
    fake.port = server.sockets[0].getsockname()[1]
    yield fake
    server.close()
    await server.wait_closed()


@pytest.fixture
async def skip_waiting(
    hass: HomeAssistant,  # noqa: ARG001 - torn down after this, in real time
) -> AsyncIterator[None]:
    """Move the loop's clock to the next timer instead of waiting for it.

    For tests that wait only on timers: a real connection would need real time.
    """
    loop: Any = asyncio.get_running_loop()
    real_time, real_select = loop.time, loop._selector.select
    real_run_in_executor = loop.run_in_executor
    skipped = 0.0
    jobs: set[asyncio.Future[Any]] = set()

    def select(timeout: float | None) -> Any:
        nonlocal skipped
        # A job in a thread, such as saving a file, takes real time.
        if timeout is None or jobs:
            return real_select(timeout)
        events = real_select(0)
        if not events:
            skipped += timeout
        return events

    def run_in_executor(*args: Any) -> asyncio.Future[Any]:
        job: asyncio.Future[Any] = real_run_in_executor(*args)
        jobs.add(job)
        job.add_done_callback(jobs.discard)
        return job

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(loop, "time", lambda: real_time() + skipped)
        patch.setattr(loop, "run_in_executor", run_in_executor)
        patch.setattr(loop._selector, "select", select)
        yield
