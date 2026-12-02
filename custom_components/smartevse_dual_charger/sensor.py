"""Sensor entities for SmartEVSE Dual Charger."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass
from homeassistant.const import UnitOfElectricCurrent, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_ACTIVE_SMARTEVSE,
    ATTR_ACTIVE_SMARTEVSE_SINCE,
    ATTR_CHARGE_ALLOWED,
    ATTR_CHARGE_REASON,
    ATTR_CONTROLLER_ERROR,
    ATTR_CONTROLLER_STATE,
    ATTR_DUTY_CYCLE_REMAINING,
    ATTR_LAST_CYCLE_REASON,
    ATTR_LAST_EV_METER_PUSH,
    ATTR_LAST_METER_PUSH,
    ATTR_LAST_NOTIFICATION,
    ATTR_LAST_WLED_PUSH,
    ATTR_SCHEDULE_WINDOW_ACTIVE,
    ATTR_TIMER_REMAINING,
    ATTR_TIMER_UNTIL,
    INTELLIGENT_STATUSES,
)
from .data import SmartEVSEDualChargerConfigEntry
from .entity import SmartEVSEDualChargerEntity


@dataclass(frozen=True, kw_only=True)
class ControllerSensorDescription(SensorEntityDescription):
    """Description for a controller sensor."""

    value_key: str


SENSOR_DESCRIPTIONS: tuple[ControllerSensorDescription, ...] = (
    ControllerSensorDescription(
        key="controller_state",
        translation_key="controller_state",
        value_key=ATTR_CONTROLLER_STATE,
    ),
    ControllerSensorDescription(
        key="charge_reason",
        translation_key="charge_reason",
        value_key=ATTR_CHARGE_REASON,
    ),
    ControllerSensorDescription(
        key="controller_error",
        translation_key="controller_error",
        value_key=ATTR_CONTROLLER_ERROR,
    ),
    ControllerSensorDescription(
        key="active_smartevse",
        translation_key="active_smartevse",
        value_key=ATTR_ACTIVE_SMARTEVSE,
    ),
    ControllerSensorDescription(
        key="duty_cycle_remaining",
        translation_key="duty_cycle_remaining",
        value_key=ATTR_DUTY_CYCLE_REMAINING,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ControllerSensorDescription(
        key="smartevse_1_state",
        translation_key="smartevse_1_state",
        value_key="smartevse_1_state",
    ),
    ControllerSensorDescription(
        key="smartevse_1_plug_state",
        translation_key="smartevse_1_plug_state",
        value_key="smartevse_1_plug_state",
    ),
    ControllerSensorDescription(
        key="smartevse_1_mode",
        translation_key="smartevse_1_mode",
        value_key="smartevse_1_mode",
    ),
    ControllerSensorDescription(
        key="smartevse_1_charge_current",
        translation_key="smartevse_1_charge_current",
        value_key="smartevse_1_charge_current",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ControllerSensorDescription(
        key="smartevse_1_max_current",
        translation_key="smartevse_1_max_current",
        value_key="smartevse_1_max_current",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ControllerSensorDescription(
        key="smartevse_1_override_current",
        translation_key="smartevse_1_override_current",
        value_key="smartevse_1_override_current",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ControllerSensorDescription(
        key="smartevse_1_error",
        translation_key="smartevse_1_error",
        value_key="smartevse_1_error",
    ),
    ControllerSensorDescription(
        key="smartevse_1_connected_ev",
        translation_key="smartevse_1_connected_ev",
        value_key="smartevse_1_connected_ev",
    ),
    ControllerSensorDescription(
        key="smartevse_2_state",
        translation_key="smartevse_2_state",
        value_key="smartevse_2_state",
    ),
    ControllerSensorDescription(
        key="smartevse_2_plug_state",
        translation_key="smartevse_2_plug_state",
        value_key="smartevse_2_plug_state",
    ),
    ControllerSensorDescription(
        key="smartevse_2_mode",
        translation_key="smartevse_2_mode",
        value_key="smartevse_2_mode",
    ),
    ControllerSensorDescription(
        key="smartevse_2_charge_current",
        translation_key="smartevse_2_charge_current",
        value_key="smartevse_2_charge_current",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ControllerSensorDescription(
        key="smartevse_2_max_current",
        translation_key="smartevse_2_max_current",
        value_key="smartevse_2_max_current",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ControllerSensorDescription(
        key="smartevse_2_override_current",
        translation_key="smartevse_2_override_current",
        value_key="smartevse_2_override_current",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ControllerSensorDescription(
        key="smartevse_2_error",
        translation_key="smartevse_2_error",
        value_key="smartevse_2_error",
    ),
    ControllerSensorDescription(
        key="smartevse_2_connected_ev",
        translation_key="smartevse_2_connected_ev",
        value_key="smartevse_2_connected_ev",
    ),
    ControllerSensorDescription(
        key="timer_remaining",
        translation_key="timer_remaining",
        value_key=ATTR_TIMER_REMAINING,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
    ),
)


@dataclass(frozen=True, kw_only=True)
class IntelligentSensorDescription(SensorEntityDescription):
    """Description for an Intelligent charging result sensor (flat cycle-dict keys)."""

    value_key: str
    unit_key: str | None = None


INTELLIGENT_SENSOR_DESCRIPTIONS: tuple[IntelligentSensorDescription, ...] = (
    IntelligentSensorDescription(
        key="intelligent_status",
        translation_key="intelligent_status",
        value_key="intelligent_status",
        device_class=SensorDeviceClass.ENUM,
        options=list(INTELLIGENT_STATUSES),
        icon="mdi:brain",
    ),
    # Money sensors: no state_class (MONETARY allows only TOTAL, and a plan is
    # not a running total); the unit follows the price lists' currency.
    IntelligentSensorDescription(
        key="intelligent_planned_cost",
        translation_key="intelligent_planned_cost",
        value_key="intelligent_planned_cost",
        unit_key="intelligent_currency",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
        icon="mdi:cash-clock",
    ),
    IntelligentSensorDescription(
        key="intelligent_planned_saving",
        translation_key="intelligent_planned_saving",
        value_key="intelligent_planned_saving",
        unit_key="intelligent_currency",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
        icon="mdi:piggy-bank-outline",
    ),
    IntelligentSensorDescription(
        key="intelligent_next_charge",
        translation_key="intelligent_next_charge",
        value_key="intelligent_next_charge",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-start",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SmartEVSEDualChargerConfigEntry,
    async_add_entities,
) -> None:
    """Set up controller sensors."""
    async_add_entities([*(ControllerSensor(entry, description) for description in SENSOR_DESCRIPTIONS),
                        *(ChargingCostSensor(entry, key) for key in ("smartevse_1", "smartevse_2")),
                        *(IntelligentSensor(entry, description) for description in INTELLIGENT_SENSOR_DESCRIPTIONS)])


class ControllerSensor(SmartEVSEDualChargerEntity, SensorEntity):
    """Sensor bound to controller state."""

    # Large, frequently changing structures stay out of the recorder.
    _unrecorded_attributes = frozenset({"charging_costs", "intelligent"})
    entity_description: ControllerSensorDescription

    def __init__(self, entry: SmartEVSEDualChargerConfigEntry, description: ControllerSensorDescription) -> None:
        """Initialize the sensor."""
        super().__init__(entry)
        self.entity_description = description
        self._attr_translation_key = description.translation_key
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"

    @property
    def native_value(self) -> Any:
        """Return the sensor value."""
        value = self.coordinator.data.get(self.entity_description.value_key)
        if self.entity_description.key in {"duty_cycle_remaining", "timer_remaining"}:
            return 0 if value is None else int(value)
        return value

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return useful controller attributes on the state sensor."""
        if self.entity_description.key != "controller_state":
            return None
        return {
            "charging_costs": self.coordinator.data.get("charging_costs"),
            "intelligent": self.coordinator.data.get("intelligent"),
            ATTR_CHARGE_ALLOWED: self.coordinator.data.get(ATTR_CHARGE_ALLOWED),
            ATTR_CHARGE_REASON: self.coordinator.data.get(ATTR_CHARGE_REASON),
            ATTR_CONTROLLER_ERROR: self.coordinator.data.get(ATTR_CONTROLLER_ERROR),
            ATTR_ACTIVE_SMARTEVSE: self.coordinator.data.get(ATTR_ACTIVE_SMARTEVSE),
            ATTR_ACTIVE_SMARTEVSE_SINCE: self.coordinator.data.get(ATTR_ACTIVE_SMARTEVSE_SINCE),
            ATTR_DUTY_CYCLE_REMAINING: self.coordinator.data.get(ATTR_DUTY_CYCLE_REMAINING),
            "charge_policy": self.coordinator.data.get("charge_policy"),
            "duty_cycle_minutes": self.coordinator.data.get("duty_cycle_minutes"),
            "update_interval": self.coordinator.data.get("update_interval"),
            "currents_push_interval": self.coordinator.data.get("currents_push_interval"),
            "ev_meter_push_interval": self.coordinator.data.get("ev_meter_push_interval"),
            ATTR_SCHEDULE_WINDOW_ACTIVE: self.coordinator.data.get(ATTR_SCHEDULE_WINDOW_ACTIVE),
            ATTR_LAST_CYCLE_REASON: self.coordinator.data.get(ATTR_LAST_CYCLE_REASON),
            ATTR_TIMER_UNTIL: self.coordinator.data.get(ATTR_TIMER_UNTIL),
            ATTR_TIMER_REMAINING: self.coordinator.data.get(ATTR_TIMER_REMAINING),
            ATTR_LAST_METER_PUSH: self.coordinator.data.get(ATTR_LAST_METER_PUSH),
            ATTR_LAST_EV_METER_PUSH: self.coordinator.data.get(ATTR_LAST_EV_METER_PUSH),
            ATTR_LAST_WLED_PUSH: self.coordinator.data.get(ATTR_LAST_WLED_PUSH),
            ATTR_LAST_NOTIFICATION: self.coordinator.data.get(ATTR_LAST_NOTIFICATION),
            "wled_visuals": self.coordinator.data.get("wled_visuals"),
            "active_smartevse_raw": self.coordinator.data.get("active_smartevse_raw"),
            "smartevse_1_name": self.coordinator.data.get("smartevse_1_name"),
            "smartevse_1_battery": self.coordinator.data.get("smartevse_1_battery"),
            "smartevse_1_connected_ev": self.coordinator.data.get("smartevse_1_connected_ev"),
            "smartevse_1_connected_ev_raw": self.coordinator.data.get("smartevse_1_connected_ev_raw"),
            "smartevse_1_vehicle_charging_state": self.coordinator.data.get("smartevse_1_vehicle_charging_state"),
            "smartevse_1_available": self.coordinator.data.get("smartevse_1_available"),
            "smartevse_1_state": self.coordinator.data.get("smartevse_1_state"),
            "smartevse_1_plug_state": self.coordinator.data.get("smartevse_1_plug_state"),
            "smartevse_1_mode": self.coordinator.data.get("smartevse_1_mode"),
            "smartevse_1_charge_current": self.coordinator.data.get("smartevse_1_charge_current"),
            "smartevse_1_max_current": self.coordinator.data.get("smartevse_1_max_current"),
            "smartevse_1_override_current": self.coordinator.data.get("smartevse_1_override_current"),
            "smartevse_1_error": self.coordinator.data.get("smartevse_1_error"),
            "smartevse_1_session_complete": self.coordinator.data.get("smartevse_1_session_complete"),
            "smartevse_2_name": self.coordinator.data.get("smartevse_2_name"),
            "smartevse_2_battery": self.coordinator.data.get("smartevse_2_battery"),
            "smartevse_2_connected_ev": self.coordinator.data.get("smartevse_2_connected_ev"),
            "smartevse_2_connected_ev_raw": self.coordinator.data.get("smartevse_2_connected_ev_raw"),
            "smartevse_2_vehicle_charging_state": self.coordinator.data.get("smartevse_2_vehicle_charging_state"),
            "smartevse_2_available": self.coordinator.data.get("smartevse_2_available"),
            "smartevse_2_state": self.coordinator.data.get("smartevse_2_state"),
            "smartevse_2_plug_state": self.coordinator.data.get("smartevse_2_plug_state"),
            "smartevse_2_mode": self.coordinator.data.get("smartevse_2_mode"),
            "smartevse_2_charge_current": self.coordinator.data.get("smartevse_2_charge_current"),
            "smartevse_2_max_current": self.coordinator.data.get("smartevse_2_max_current"),
            "smartevse_2_override_current": self.coordinator.data.get("smartevse_2_override_current"),
            "smartevse_2_error": self.coordinator.data.get("smartevse_2_error"),
            "smartevse_2_session_complete": self.coordinator.data.get("smartevse_2_session_complete"),
        }


class ChargingCostSensor(SmartEVSEDualChargerEntity, SensorEntity):
    """Current/last session estimate, with recorder history and quality metadata."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_icon = "mdi:cash-clock"

    def __init__(self, entry, key):
        super().__init__(entry)
        self.key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}_session_cost"
        self._attr_name = f"SmartEVSE {key[-1]} session cost"

    @property
    def record(self):
        return (self.coordinator.data.get("charging_costs") or {}).get("chargers", {}).get(self.key, {}).get("session")

    @property
    def native_value(self):
        r = self.record
        return round(r["cost"], 4) if r and r["currency"] and (r["priced_kwh"] > 0 or r["energy_kwh"] == 0) else None

    @property
    def native_unit_of_measurement(self):
        return self.record.get("currency") if self.record else None

    @property
    def extra_state_attributes(self):
        r = self.record
        return {"estimated": True, "session_id": r["id"], "started_at": r["started_at"],
                "ended_at": r["ended_at"], "energy_kwh": r["energy_kwh"],
                "partial": r["partial"], "unpriced_kwh": r["unpriced_kwh"],
                "unobserved_seconds": r["unobserved_seconds"],
                # Charger dropouts metered from the EV meter (0.0.20.0).
                "bridged_seconds": r.get("bridged_seconds", 0.0), "issues": r["issues"]} if r else {"estimated": True}


class IntelligentSensor(SmartEVSEDualChargerEntity, SensorEntity):
    """Intelligent charging status, planned cost/saving and next planned start.

    Values are validated before publication: an ENUM state outside its options,
    a non-finite amount, an amount without a currency or a naive timestamp
    reads as unknown instead of raising on every coordinator update.
    """

    entity_description: IntelligentSensorDescription

    def __init__(self, entry: SmartEVSEDualChargerConfigEntry, description: IntelligentSensorDescription) -> None:
        """Initialize the sensor."""
        super().__init__(entry)
        self.entity_description = description
        self._attr_translation_key = description.translation_key
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"

    @property
    def _currency(self) -> str | None:
        unit_key = self.entity_description.unit_key
        if unit_key is None:
            return None
        currency = self.coordinator.data.get(unit_key)
        return currency if isinstance(currency, str) and currency else None

    @property
    def native_value(self) -> Any:
        """Return the validated sensor value."""
        value = self.coordinator.data.get(self.entity_description.value_key)
        device_class = self.entity_description.device_class
        if device_class == SensorDeviceClass.ENUM:
            return value if value in (self.entity_description.options or ()) else None
        if device_class == SensorDeviceClass.MONETARY:
            if self._currency is None or value is None or isinstance(value, bool):
                return None
            try:
                amount = float(value)
            except (TypeError, ValueError):
                return None
            return round(amount, 2) if math.isfinite(amount) else None
        if device_class == SensorDeviceClass.TIMESTAMP:
            if isinstance(value, str):
                value = dt_util.parse_datetime(value)
            if isinstance(value, datetime) and value.tzinfo is not None:
                return value
            return None
        return value

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Currency of the money sensors (None until prices are known)."""
        if self.entity_description.unit_key is not None:
            return self._currency
        return self.entity_description.native_unit_of_measurement
