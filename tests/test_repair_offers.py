"""The offers' repairs issues: raised with their problem, cleared after it."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.ef_powerocean_tcpmodbus.const import DOMAIN
from custom_components.ef_powerocean_tcpmodbus.health import issues
from custom_components.ef_powerocean_tcpmodbus.health.repair_offers import (
    OFFERS,
    ConfirmedOffer,
    FirmwareOffer,
    HeldTotalsOffer,
    RepairOffer,
    RepairOffers,
)
from custom_components.ef_powerocean_tcpmodbus.health.watchdog import log_alert
from custom_components.ef_powerocean_tcpmodbus.powerocean.control_test_checks import (
    ControlTestMode,
)
from custom_components.ef_powerocean_tcpmodbus.powerocean.models import (
    HoldSupport,
    InverterModel,
)
from custom_components.ef_powerocean_tcpmodbus.tools.feature_tests import RequestedTests

KINDS = {
    "feature_test_wanted",
    "battery_switch_ignored",
    "watched_test_wanted",
    "energy_totals_held",
    "grid_energy_not_counted",
    "modbus_disabled",
    "native_reserve_supported",
}


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    created, deleted = Mock(), Mock()
    monkeypatch.setattr(ir, "async_create_issue", created)
    monkeypatch.setattr(ir, "async_delete_issue", deleted)
    return SimpleNamespace(created=created, deleted=deleted)


def _coordinator() -> Any:
    """An inverter with none of the problems."""
    return SimpleNamespace(
        hass=None,
        host="192.0.2.10",
        config_entry=SimpleNamespace(entry_id="entry", options={}),
        is_modbus_disabled=False,
        long_held_totals={},
        grid_energy=SimpleNamespace(
            registers_not_counting=lambda _: False, zero_since=None, kwh_while_zero=1.0
        ),
        control=SimpleNamespace(battery_switch_ignored=False),
        feature_tests=SimpleNamespace(wanted=None, wanted_watched=None),
        identity=SimpleNamespace(firmware_version="3.0.22.23"),
        inverter_model=InverterModel.POWEROCEAN_PLUS,
        traits=InverterModel.POWEROCEAN_PLUS.traits,
        data=None,
    )


def _start(coordinator: Any, kind: str, there: bool = True) -> None:
    """Make the problem of this kind start, or end."""
    match kind:
        case "modbus_disabled":
            coordinator.is_modbus_disabled = there
        case "energy_totals_held":
            coordinator.long_held_totals = {"grid_export_total": 1} if there else {}
        case "grid_energy_not_counted":
            coordinator.grid_energy.registers_not_counting = lambda _: there
        case "battery_switch_ignored":
            coordinator.control.battery_switch_ignored = there
        case "feature_test_wanted":
            coordinator.feature_tests.wanted = (
                RequestedTests((ControlTestMode.METHODS,)) if there else None
            )
        case "watched_test_wanted":
            coordinator.feature_tests.wanted_watched = (
                RequestedTests((ControlTestMode.BATTERY_SWITCH,)) if there else None
            )
        case "native_reserve_supported":
            coordinator.data = {"min_soc_limit": 10} if there else None


def _id(kind: str) -> str:
    """The tests are offered per firmware, so their issues name one."""
    about = {
        "feature_test_wanted": "_3.0.22.23_methods",
        "watched_test_wanted": "_3.0.22.23_battery_switch",
    }
    return f"{kind}_entry{about.get(kind, '')}"


def _ids(mock: Mock) -> list[str]:
    return [call.args[2] for call in mock.call_args_list]


def test_every_offer_is_covered_here() -> None:
    assert {offer.kind for offer in OFFERS} == KINDS


def test_every_firmware_rule_is_offered_to_existing_entries() -> None:
    """A new entry starts with it; without an offer, an existing one never hears."""
    ruled = {
        option
        for model in InverterModel
        for since in model.traits.from_firmware
        for option in model.traits.firmware_options(since)
    }
    offered = {offer.option for offer in OFFERS if issubclass(offer, FirmwareOffer)}

    assert ruled <= offered, "add a FirmwareOffer for the option, see repair_offers"


def test_a_firmware_offer_needs_only_its_option() -> None:
    """Without preparation or placeholders of its own."""

    class HoldOffer(FirmwareOffer):
        kind = "hold"
        option = "battery_hold"

    coordinator = _coordinator()
    emulated = InverterModel.OCEAN_2_THREE_PHASE.traits
    native = {"battery_hold": HoldSupport.NATIVE}
    coordinator.traits = emulated
    coordinator.inverter_model = SimpleNamespace(
        traits=replace(emulated, from_firmware={"3.0.22.23": native})
    )
    coordinator.hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_update_entry=Mock())
    )
    offer = HoldOffer(coordinator)

    assert offer.needed
    asyncio.run(offer.async_fix())
    saved = coordinator.hass.config_entries.async_update_entry.call_args.kwargs
    assert saved["options"] == {"battery_hold": "native"}

    coordinator.traits = emulated.with_options(saved["options"])
    assert not offer.needed


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_an_issue_is_raised_once_and_cleared_once(
    registry: SimpleNamespace, kind: str
) -> None:
    coordinator = _coordinator()
    offers = RepairOffers(coordinator)
    offers.update()
    registry.created.assert_not_called()

    _start(coordinator, kind)
    offers.update()
    offers.update()

    assert _ids(registry.created) == [_id(kind)]
    registry.deleted.assert_not_called()

    _start(coordinator, kind, there=False)
    offers.update()
    offers.update()

    assert _ids(registry.deleted) == [_id(kind)]
    registry.created.assert_called_once()


def test_an_offer_about_something_else_replaces_its_issue(
    registry: SimpleNamespace,
) -> None:
    coordinator = _coordinator()
    offers = RepairOffers(coordinator)
    _start(coordinator, "feature_test_wanted")
    offers.update()
    coordinator.identity.firmware_version = "3.0.23.1"
    offers.update()

    assert _ids(registry.deleted) == [_id("feature_test_wanted")]
    assert _ids(registry.created)[1:] == ["feature_test_wanted_entry_3.0.23.1_methods"]


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_an_issue_that_can_be_fixed_names_its_entry(
    registry: SimpleNamespace, kind: str
) -> None:
    coordinator = _coordinator()
    _start(coordinator, kind)

    RepairOffers(coordinator).update()

    kwargs = registry.created.call_args.kwargs
    fixable = kind != "modbus_disabled"
    assert kwargs["is_fixable"] is fixable
    assert kwargs["data"] == ({"entry_id": "entry"} if fixable else None)
    assert kwargs["translation_key"] == kind
    assert kwargs["translation_placeholders"]["host"] == "192.0.2.10"
    assert kwargs["is_persistent"] is False
    assert kwargs["severity"] is (
        ir.IssueSeverity.WARNING if fixable else ir.IssueSeverity.ERROR
    )
    assert (kwargs["learn_more_url"] is None) is fixable


@pytest.mark.parametrize("broken", sorted(KINDS))
def test_an_error_in_one_issue_neither_escapes_nor_stops_the_others(
    registry: SimpleNamespace, broken: str
) -> None:
    def create(*args: Any, **_: Any) -> None:
        if args[2] == _id(broken):
            raise RuntimeError("issue registry unavailable")

    registry.created.side_effect = create
    coordinator = _coordinator()
    for kind in KINDS:
        _start(coordinator, kind)

    RepairOffers(coordinator).update()

    assert set(_ids(registry.created)) == {_id(kind) for kind in KINDS}


@pytest.mark.usefixtures("registry")
def test_an_ignored_warning_is_the_same_alert_with_other_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The watchdog tells alerts apart by the message without its values."""
    alerts = set()
    for kwh in (5.0, 5.4):
        coordinator = _coordinator()
        coordinator.grid_energy.kwh_while_zero = kwh
        _start(coordinator, "grid_energy_not_counted")
        caplog.clear()
        RepairOffers(coordinator).update()
        (record,) = caplog.records
        assert f"{kwh:.2f} kWh" in record.getMessage()
        alerts.add(log_alert(record.name, str(record.msg)))

    assert len(alerts) == 1


def test_only_an_offer_with_a_dialog_is_fixable() -> None:
    """Without one, its issue would open the held totals dialog."""
    for offer in OFFERS:
        has_dialog = offer is HeldTotalsOffer or issubclass(offer, ConfirmedOffer)
        assert offer.fixable is has_dialog, offer.kind
    assert not RepairOffer.fixable


def test_unloading_takes_down_every_issue_of_the_entry(
    registry: SimpleNamespace,
) -> None:
    coordinator = _coordinator()

    issues.async_delete_all(cast(Any, None), coordinator.config_entry)
    RepairOffers(coordinator).delete_all()

    # Its id names the test that is wanted, so without one there is nothing to delete.
    kinds = KINDS - {"feature_test_wanted", "watched_test_wanted"}
    assert {_id(kind) for kind in kinds} <= set(_ids(registry.deleted))
    assert "identity_mismatch_entry" in _ids(registry.deleted)
    assert {call.args[1] for call in registry.deleted.call_args_list} == {DOMAIN}
