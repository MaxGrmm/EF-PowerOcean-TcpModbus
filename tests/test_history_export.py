"""The Export history action, against Home Assistant's own history."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import cast

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components import persistent_notification
from homeassistant.components.recorder import get_instance
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.ef_powerocean_tcpmodbus import const
from custom_components.ef_powerocean_tcpmodbus.coordinator import EcoflowCoordinator
from custom_components.ef_powerocean_tcpmodbus.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean import (
    registers as register_map,
)
from custom_components.ef_powerocean_tcpmodbus.tools.history_export import (
    COLUMNS,
    MAX_ROWS,
    HistoryExport,
)
from tests.fake_inverter import HOST, FakeInverter
from tests.harness import MockConfigEntry

SERIAL = "HJ31ZAS2TEST0001"
START = datetime(2026, 12, 24, 17, 0, tzinfo=dt_util.UTC)


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=const.DOMAIN)
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def export(hass: HomeAssistant, entry: MockConfigEntry) -> HistoryExport:
    await hass.config.async_set_time_zone("UTC")
    coordinator = SimpleNamespace(hass=hass, config_entry=entry)
    return HistoryExport(cast(EcoflowCoordinator, coordinator))


@pytest.fixture
def entities(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    """Register the entities of some columns, under names the user chose."""
    registry = er.async_get(hass)
    entity_ids = {}
    for column in ("solar_power", "battery_soc", "modbus_control", "in_control"):
        platform, key = COLUMNS[column]
        entity = registry.async_get_or_create(
            platform, const.DOMAIN, f"{entry.entry_id}_{key}"
        )
        entity_ids[column] = f"{platform}.mine_{column}"
        registry.async_update_entity(entity.entity_id, new_entity_id=entity_ids[column])
    return entity_ids


async def history(
    hass: HomeAssistant,
    clock: FrozenDateTimeFactory,
    *polls: tuple[datetime, dict[str, str]],
) -> None:
    """Have Home Assistant record states, each poll's a few milliseconds apart."""
    for at, states in polls:
        clock.move_to(at)
        for entity_id, state in states.items():
            hass.states.async_set(entity_id, state)
            clock.tick(0.002)
        await hass.async_block_till_done()
        await get_instance(hass).async_block_till_done()


def table(export: HistoryExport) -> list[dict[str, str]]:
    report = export.last_report
    assert report is not None
    return list(csv.DictReader(report["csv"]))


@pytest.mark.usefixtures("recorder_mock")
async def test_every_poll_of_the_period_is_a_row(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    export: HistoryExport,
    entities: dict[str, str],
) -> None:
    solar, soc = entities["solar_power"], entities["battery_soc"]
    await history(
        hass,
        freezer,
        (START - timedelta(hours=3), {soc: "50"}),
        (START - timedelta(minutes=1), {solar: "900.0"}),
        (START + timedelta(seconds=5), {solar: "1000.123", soc: "51"}),
        (START + timedelta(seconds=10), {solar: "unavailable"}),
        (START + timedelta(hours=1, seconds=5), {solar: "7"}),
    )

    await export.async_run(START, START + timedelta(hours=1))

    assert [
        (row["time"], row["solar_power"], row["battery_soc"]) for row in table(export)
    ] == [
        ("2026-12-24 17:00:00", "900", "50"),
        ("2026-12-24 17:00:05", "1000.1", "51"),
        ("2026-12-24 17:00:10", "unavailable", "51"),
    ]


@pytest.mark.usefixtures("recorder_mock")
async def test_the_switch_and_the_sensor_of_one_key_are_told_apart(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    export: HistoryExport,
    entities: dict[str, str],
) -> None:
    await history(
        hass,
        freezer,
        (START, {entities["modbus_control"]: "on", entities["in_control"]: "off"}),
    )

    await export.async_run(START - timedelta(minutes=1), START + timedelta(seconds=1))

    (row,) = table(export)
    assert (row["modbus_control"], row["in_control"]) == ("on", "off")


@pytest.mark.usefixtures("recorder_mock")
async def test_the_report_says_which_values_are_missing_and_why(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    export: HistoryExport,
    entities: dict[str, str],
) -> None:
    er.async_get(hass).async_update_entity(
        entities["battery_soc"], disabled_by=er.RegistryEntryDisabler.USER
    )
    await history(hass, freezer, (START, {entities["solar_power"]: "1"}))

    await export.async_run(None, None)

    assert export.last_report is not None
    missing = export.last_report["missing"]
    assert missing["house_power"] == "no entity"
    assert missing["battery_soc"] == "disabled"
    assert missing["modbus_control"] == "no history"
    assert "solar_power" not in missing


@pytest.mark.usefixtures("recorder_mock")
async def test_a_long_period_is_thinned_out(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    export: HistoryExport,
    entities: dict[str, str],
) -> None:
    solar = entities["solar_power"]
    for step in range(10):
        freezer.move_to(START + timedelta(seconds=10 * step + 1))
        hass.states.async_set(solar, str(step))
    await get_instance(hass).async_block_till_done()
    freezer.move_to(START + timedelta(hours=24))

    await export.async_run(START, None)
    assert len(table(export)) == 10

    await export.async_run(START, START + timedelta(hours=24))
    assert export.last_report is not None
    assert export.last_report["seconds_per_row"] * MAX_ROWS >= 24 * 3600
    # The last value of the rows' seconds is the one kept.
    assert [row["solar_power"] for row in table(export)] == ["8", "9"]


@pytest.mark.parametrize(
    ("start", "end", "period"),
    (
        (None, None, (-60, 0)),
        (-600, None, (-600, -540)),
        (-30, None, (-30, 0)),
        (None, -120, (-180, -120)),
        (-90, 90, (-90, 0)),
    ),
)
@pytest.mark.usefixtures("recorder_mock")
async def test_a_period_left_open_is_an_hour(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    export: HistoryExport,
    entities: dict[str, str],
    start: int | None,
    end: int | None,
    period: tuple[int, int],
) -> None:
    await history(
        hass, freezer, (START - timedelta(hours=20), {entities["solar_power"]: "1"})
    )
    freezer.move_to(START)

    def local(minutes: int | None) -> datetime | None:
        # Without a time zone, as the action's fields give it.
        if minutes is None:
            return None
        return (START + timedelta(minutes=minutes)).replace(tzinfo=None)

    await export.async_run(local(start), local(end))

    assert export.last_report is not None
    assert (export.last_report["start"], export.last_report["end"]) == tuple(
        (START + timedelta(minutes=minutes)).isoformat() for minutes in period
    )


@pytest.mark.parametrize(
    ("start", "end"),
    ((60, None), (-60, -60), (-60, -120), (-25 * 60, 0)),
)
async def test_an_impossible_period_is_refused(
    freezer: FrozenDateTimeFactory, export: HistoryExport, start: int, end: int | None
) -> None:
    freezer.move_to(START)
    with pytest.raises(ServiceValidationError) as raised:
        await export.async_run(
            START + timedelta(minutes=start),
            None if end is None else START + timedelta(minutes=end),
        )
    assert raised.value.translation_key == "history_period"


@pytest.mark.usefixtures("recorder_mock", "entities")
async def test_a_period_without_history_is_refused(export: HistoryExport) -> None:
    with pytest.raises(ServiceValidationError) as raised:
        await export.async_run(None, None)
    assert raised.value.translation_key == "history_empty"
    assert export.last_report is None


async def test_home_assistant_without_history_is_told(export: HistoryExport) -> None:
    with pytest.raises(ServiceValidationError) as raised:
        await export.async_run(None, None)
    assert raised.value.translation_key == "history_unavailable"


@pytest.mark.usefixtures("recorder_mock")
async def test_the_user_is_told_where_the_export_is(
    hass: HomeAssistant,
    export: HistoryExport,
    entities: dict[str, str],
) -> None:
    hass.states.async_set(entities["solar_power"], "1")
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()

    await export.async_run(None, None)

    notifications = persistent_notification._async_get_or_create_notifications(hass)
    (notification,) = notifications.values()
    assert "1 rows" in notification["message"]
    assert "Download diagnostics" in notification["message"]


@pytest.mark.usefixtures("recorder_mock", "enable_custom_integrations")
async def test_every_column_has_an_entity_and_the_download_carries_them(
    hass: HomeAssistant, inverter: FakeInverter
) -> None:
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
    await get_instance(hass).async_block_till_done()

    await hass.services.async_call(const.DOMAIN, "export_history", blocking=True)
    report = (await async_get_config_entry_diagnostics(hass, entry))["history_export"]
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert "no entity" not in report["missing"].values()
    header = report["csv"][0].split(",")
    assert header == ["time", *(c for c in COLUMNS if c not in report["missing"])]
    assert {"solar_power", "control_status", "charge_battery_power"} <= set(header)
    assert SERIAL not in str(report)
