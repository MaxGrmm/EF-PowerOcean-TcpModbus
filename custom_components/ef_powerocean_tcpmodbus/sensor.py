"""Sensor entities for EF-PowerOcean-TcpModbus."""

from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType

from .const import CONF_BATTERY_COUNT, UNIT_OF_RATIO
from .coordinator import EcoflowConfigEntry, EcoflowCoordinator
from .definitions import (
    BATTERY_SWITCH_SENSOR,
    CONTROL_STATUS_SENSOR,
    CONTROL_TEST_SENSOR,
    DAILY_ENERGY_SENSORS_DEVICE_RAW,
    EFFECTIVE_RESERVE_SENSOR,
    ENERGY_SENSOR_MAP,
    SENSOR_MAP,
    TOTAL_ENERGY_SENSORS_DEVICE_RAW,
    WRITABLE_NUMBERS_MAP,
    EcoflowEnergySensorEntityDescription,
    EcoflowSensorEntityDescription,
)
from .entity import EcoFlowBaseEntity
from .fault_names import async_get_fault_names
from .powerocean.const import (
    BATTERY_RESERVE_REGISTER_KEY,
    BATTERY_SOC_KEYS,
    EXTERNAL_METER_KEYS,
    FAULT_KEYS,
)
from .powerocean.telemetry import active_fault_codes

# The coordinator polls for every entity, so updates need no limit.
PARALLEL_UPDATES = 0

type SensorValue = StateType | date | datetime | Decimal

_LOGGER = logging.getLogger(__name__)

ACTIVE_FAULTS_KEY: Final = "active_faults"


VALUE_PRECISION: Final = {
    UNIT_OF_RATIO: 0,
    UnitOfPower.WATT: 0,
    UnitOfEnergy.KILO_WATT_HOUR: 2,
    UnitOfTemperature.CELSIUS: 1,
    UnitOfFrequency.HERTZ: 2,
    UnitOfElectricPotential.VOLT: 1,
    UnitOfElectricCurrent.AMPERE: 2,
}


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 - required by the platform API
    entry: EcoflowConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[EcoflowSensor] = []

    empty_battery_slots = set(
        BATTERY_SOC_KEYS[coordinator.limits[CONF_BATTERY_COUNT] :]
    )
    # A writable number already shows its register's value, so a read-only twin would
    # only be a second row saying the same thing. One that starts disabled shows
    # nothing until enabled, so its sensor stays.
    controlled_keys = {
        number_def.read_key
        for number_def in WRITABLE_NUMBERS_MAP
        if coordinator.inverter_model not in number_def.unsupported_models
        and not number_def.advanced
    }
    # A native Battery Reserve is that register, so the App Backup Reserve would
    # repeat it.
    if coordinator.control.reserve_native:
        controlled_keys.add(BATTERY_RESERVE_REGISTER_KEY)

    for sensor in SENSOR_MAP:
        if (
            sensor.key in empty_battery_slots
            or sensor.key in controlled_keys
            or coordinator.inverter_model in sensor.unsupported_models
        ):
            continue
        entity_class = (
            EcoFlowActiveFaultsSensor
            if sensor.key == ACTIVE_FAULTS_KEY
            else EcoflowSensor
        )
        entities.append(entity_class(coordinator, entry, sensor))

    energy_sensors: list[
        EcoflowSensorEntityDescription | EcoflowEnergySensorEntityDescription
    ] = [
        *ENERGY_SENSOR_MAP,
        *DAILY_ENERGY_SENSORS_DEVICE_RAW,
        *TOTAL_ENERGY_SENSORS_DEVICE_RAW,
    ]
    entities.extend(
        EcoflowSensor(coordinator, entry, sensor) for sensor in energy_sensors
    )

    async_add_entities(
        [
            *entities,
            EcoFlowControlStatusSensor(coordinator, entry),
            EcoFlowEffectiveReserveSensor(coordinator, entry),
            EcoFlowControlTestSensor(coordinator, entry),
        ]
    )
    if coordinator.control.uses_battery_switch:
        async_add_entities([EcoFlowBatterySwitchSensor(coordinator, entry)])


class EcoFlowControlStatusSensor(EcoFlowBaseEntity, SensorEntity):
    """Whether the selected mode is achieving anything, and why not if it isn't.

    The select says what was asked for; this says what the inverter is managing to
    do about it, which is not the same thing on a device that silently ignores a
    target the battery has no headroom for.
    """

    # Don't record these, since they change every time and it fills up the logbook
    _unrecorded_attributes = frozenset({"expires_at"})

    def __init__(self, coordinator: EcoflowCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, CONTROL_STATUS_SENSOR)

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        return str(self.coordinator.control.status)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        control = self.coordinator.control
        return {
            "mode": str(control.selected_feature),
            "guard": str(guard) if (guard := control.active_guard) else None,
            "commanded_power": control.power,
            "control_method": str(control.method),
            "in_control": control.in_control,
            "expires_at": control.expires_at,
        }


class EcoFlowEffectiveReserveSensor(EcoFlowBaseEntity, SensorEntity):
    """The state of charge the battery is held at, as the control loop keeps it."""

    def __init__(self, coordinator: EcoflowCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, EFFECTIVE_RESERVE_SENSOR)

    @property
    def native_value(self) -> float | None:
        return self.coordinator.control.reserve_in_force[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        source = self.coordinator.control.reserve_in_force[1]
        return {"source": None if source is None else str(source)}


class EcoFlowBatterySwitchSensor(EcoFlowBaseEntity, SensorEntity):
    """The battery power switch the integration last sent, with native Battery Hold.

    The inverter reports no switch, so this is what was sent. A switch that may be
    left set, after a failed lift or a restart, shows in release_pending.
    """

    def __init__(self, coordinator: EcoflowCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, BATTERY_SWITCH_SENSOR)

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        return self.coordinator.control.battery_switch.name.lower()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"release_pending": self.coordinator.control.switch_release_pending}


class EcoFlowControlTestSensor(EcoFlowBaseEntity, SensorEntity):
    """Follows the control test the run_control_test action starts."""

    def __init__(self, coordinator: EcoflowCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, CONTROL_TEST_SENSOR)

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        return str(self.coordinator.control_test.state)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.coordinator.control_test.attributes


class EcoflowSensor(EcoFlowBaseEntity, RestoreSensor):
    """A data key of the coordinator, kept through a poll that leaves it out."""

    entity_description: (
        EcoflowSensorEntityDescription | EcoflowEnergySensorEntityDescription
    )

    def __init__(
        self,
        coordinator: EcoflowCoordinator,
        entry: ConfigEntry,
        description: EcoflowSensorEntityDescription
        | EcoflowEnergySensorEntityDescription,
    ) -> None:
        super().__init__(coordinator, entry, description)
        # Shown while a poll leaves the value out; restored at a restart.
        self._last_written_value: SensorValue = None

        if (unit := description.native_unit_of_measurement) is not None:
            self._attr_suggested_display_precision = VALUE_PRECISION.get(unit)

        # Created disabled without an external meter, like the existing ones.
        if description.key in EXTERNAL_METER_KEYS:
            self._attr_entity_registry_enabled_default = coordinator.has_external_meter

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._last_written_value = self.native_value
        # A reading is reported again even when it holds steady: Home Assistant's
        # statistics and integral helpers go by when it was last reported (#301).
        data = self.coordinator.data or {}
        if self.available and data.get(self.entity_description.key) is not None:
            self._last_shown = None
        self._async_write_if_changed(
            self._last_written_value, self.extra_state_attributes
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (
            last_value := await self.async_get_last_sensor_data()
        ) and last_value.native_value is not None:
            _LOGGER.debug(
                "Restore sensor %s with value %s",
                self.entity_description.key,
                last_value.native_value,
            )
            self._last_written_value = last_value.native_value

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Publish the data keys the description names, such as a raw word."""
        if not isinstance(self.entity_description, EcoflowSensorEntityDescription):
            return None
        keys = self.entity_description.attribute_keys
        if not keys:
            return None
        data = self.coordinator.data or {}
        return {key: data.get(key) for key in keys}

    @property
    def available(self) -> bool:
        """Keep coordinator diagnostics available when normal entities are not."""
        if self.entity_description.key == "coordinator_status":
            return self.coordinator.status is not None
        return super().available

    @property
    def native_value(self) -> SensorValue:
        """Return the value from the coordinator, else the last one shown."""
        if self.entity_description.key == "coordinator_status":
            return self.coordinator.status
        value = (self.coordinator.data or {}).get(self.entity_description.key)
        if value is None:
            return self._last_written_value
        if isinstance(value, datetime | str):
            return value
        if self.entity_description.device_class is SensorDeviceClass.ENUM:
            return str(value)
        number = float(value)
        unit = self.entity_description.native_unit_of_measurement
        precision = VALUE_PRECISION.get(unit) if unit is not None else None
        if precision is None:
            return int(number)
        return round(number, precision) if precision else round(number)


class EcoFlowActiveFaultsSensor(EcoflowSensor):
    """The fault codes the device reports, each named where the code is known."""

    def __init__(
        self,
        coordinator: EcoflowCoordinator,
        entry: ConfigEntry,
        description: EcoflowSensorEntityDescription
        | EcoflowEnergySensorEntityDescription,
    ) -> None:
        super().__init__(coordinator, entry, description)
        self._fault_names: dict[int, str] = {}

    async def async_added_to_hass(self) -> None:
        self._fault_names = await async_get_fault_names(self.hass)
        await super().async_added_to_hass()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Name each active code, or None for a code nobody has named yet."""
        data = self.coordinator.data or {}
        codes = active_fault_codes(data.get(key) for key in FAULT_KEYS)
        return {
            "faults": [
                {"code": code, "name": self._fault_names.get(code)} for code in codes
            ]
        }
