"""Sensor platform for the 华天新能燃气费统计 integration."""

from __future__ import annotations

import json
import logging
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_CONS_NO, DOMAIN
from .coordinator import HuatianGasDataCoordinator, to_number

_LOGGER = logging.getLogger(__name__)

# field -> (translation_key, device_class, unit, state_class)
NUMERIC_SENSORS: dict[str, tuple[str, SensorDeviceClass | None, str | None, str | None]] = {
    "balance": ("balance", SensorDeviceClass.MONETARY, "CNY", None),
    "pres_balance": ("pres_balance", SensorDeviceClass.MONETARY, "CNY", None),
    "owe": ("owe", SensorDeviceClass.MONETARY, "CNY", None),
    "period_fee": ("period_fee", SensorDeviceClass.MONETARY, "CNY", None),
    "period_usage": ("period_usage", SensorDeviceClass.GAS, UnitOfVolume.CUBIC_METERS, None),
    "previous_period_usage": (
        "previous_period_usage",
        SensorDeviceClass.GAS,
        UnitOfVolume.CUBIC_METERS,
        None,
    ),
    "usage_mom_change": (
        "usage_mom_change",
        SensorDeviceClass.GAS,
        UnitOfVolume.CUBIC_METERS,
        None,
    ),
    "last_reading": (
        "last_reading",
        SensorDeviceClass.GAS,
        UnitOfVolume.CUBIC_METERS,
        SensorStateClass.TOTAL_INCREASING,
    ),
    "previous_reading": (
        "previous_reading",
        SensorDeviceClass.GAS,
        UnitOfVolume.CUBIC_METERS,
        None,
    ),
    "paid_amount": ("paid_amount", SensorDeviceClass.MONETARY, "CNY", None),
    "previous_period_fee": ("previous_period_fee", SensorDeviceClass.MONETARY, "CNY", None),
    "bill_gas_fee": ("bill_gas_fee", SensorDeviceClass.MONETARY, "CNY", None),
    "bill_penalty_fee": ("bill_penalty_fee", SensorDeviceClass.MONETARY, "CNY", None),
    "unpaid_periods": ("unpaid_periods", None, None, SensorStateClass.MEASUREMENT),
    "unpaid_usage_total": (
        "unpaid_usage_total",
        SensorDeviceClass.GAS,
        UnitOfVolume.CUBIC_METERS,
        None,
    ),
    "unpaid_fee_total": ("unpaid_fee_total", SensorDeviceClass.MONETARY, "CNY", None),
    "history_count": ("history_count", None, None, SensorStateClass.MEASUREMENT),
    "usage_12m_total": (
        "usage_12m_total",
        SensorDeviceClass.GAS,
        UnitOfVolume.CUBIC_METERS,
        None,
    ),
    "usage_12m_average": (
        "usage_12m_average",
        SensorDeviceClass.GAS,
        UnitOfVolume.CUBIC_METERS,
        None,
    ),
    "usage_12m_max": (
        "usage_12m_max",
        SensorDeviceClass.GAS,
        UnitOfVolume.CUBIC_METERS,
        None,
    ),
    "usage_12m_min": (
        "usage_12m_min",
        SensorDeviceClass.GAS,
        UnitOfVolume.CUBIC_METERS,
        None,
    ),
    "usage_12m_count": ("usage_12m_count", None, None, SensorStateClass.MEASUREMENT),
    "paid_12m_total": ("paid_12m_total", SensorDeviceClass.MONETARY, "CNY", None),
    "paid_12m_average": ("paid_12m_average", SensorDeviceClass.MONETARY, "CNY", None),
    "paid_12m_count": ("paid_12m_count", None, None, SensorStateClass.MEASUREMENT),
}

TEXT_SENSORS = (
    "user_name",
    "address",
    "period_month",
    "previous_period_month",
    "last_read_date",
    "latest_meter_id",
    "last_payment_date",
    "last_payment_period",
)

SENSOR_ICONS: dict[str, str] = {
    "balance": "mdi:wallet",
    "pres_balance": "mdi:piggy-bank",
    "owe": "mdi:alert-circle-outline",
    "period_fee": "mdi:currency-cny",
    "period_usage": "mdi:fire",
    "previous_period_usage": "mdi:fire-off",
    "usage_mom_change": "mdi:trending-up",
    "last_reading": "mdi:gauge",
    "previous_reading": "mdi:gauge-low",
    "paid_amount": "mdi:cash-check",
    "previous_period_fee": "mdi:receipt-text-clock-outline",
    "bill_gas_fee": "mdi:receipt-text",
    "bill_penalty_fee": "mdi:alert-decagram-outline",
    "unpaid_periods": "mdi:calendar-alert",
    "unpaid_usage_total": "mdi:fire-alert",
    "unpaid_fee_total": "mdi:cash-remove",
    "history_count": "mdi:file-document-multiple-outline",
    "usage_12m_total": "mdi:chart-line",
    "usage_12m_average": "mdi:chart-bell-curve",
    "usage_12m_max": "mdi:chart-bar",
    "usage_12m_min": "mdi:chart-bar-stacked",
    "usage_12m_count": "mdi:calendar-month-outline",
    "paid_12m_total": "mdi:cash-multiple",
    "paid_12m_average": "mdi:cash-clock",
    "paid_12m_count": "mdi:cash-sync",
    "user_name": "mdi:account",
    "address": "mdi:map-marker",
    "period_month": "mdi:calendar-month",
    "previous_period_month": "mdi:calendar-clock-outline",
    "last_read_date": "mdi:calendar-check",
    "latest_meter_id": "mdi:gauge",
    "last_payment_date": "mdi:cash-check",
    "last_payment_period": "mdi:receipt-text-clock-outline",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensors for a 华天新能 config entry."""
    coordinator: HuatianGasDataCoordinator = hass.data[DOMAIN][entry.entry_id]
    cons_no = str(entry.data.get(CONF_CONS_NO, coordinator.cons_no))
    entities: list[SensorEntity] = []

    for field, (key, dev_class, unit, state_class) in NUMERIC_SENSORS.items():
        entities.append(
            HuatianGasNumericSensor(coordinator, cons_no, field, key, dev_class, unit, state_class)
        )
    for field in TEXT_SENSORS:
        entities.append(HuatianGasTextSensor(coordinator, cons_no, field))
    entities.append(HuatianGasUsageHistorySensor(coordinator, cons_no))
    entities.append(HuatianGasPaymentHistorySensor(coordinator, cons_no))
    entities.append(HuatianGasDebugSensor(coordinator, cons_no))
    async_add_entities(entities)


class HuatianGasBaseEntity(CoordinatorEntity[HuatianGasDataCoordinator], SensorEntity):
    """Base entity that is both a coordinator entity and a sensor entity."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: HuatianGasDataCoordinator, cons_no: str, key: str) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_unique_id = f"huatian_gas_{cons_no}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, cons_no)},
            name=f"华天新能燃气 {cons_no}",
            manufacturer="华天新能",
            model="微网厅",
        )


class HuatianGasNumericSensor(HuatianGasBaseEntity):
    """Numeric sensor resolved from the tolerant field mapping."""

    def __init__(
        self,
        coordinator: HuatianGasDataCoordinator,
        cons_no: str,
        source_field: str,
        key: str,
        dev_class: SensorDeviceClass | None,
        unit: str | None,
        state_class: str | None,
    ) -> None:
        super().__init__(coordinator, cons_no, key)
        self._source_field = source_field
        self._attr_device_class = dev_class
        self._attr_native_unit_of_measurement = unit
        self._attr_state_class = state_class
        self._attr_translation_key = key
        self._attr_icon = SENSOR_ICONS.get(key)

    @property
    def native_value(self) -> float | None:
        return to_number((self.coordinator.data or {}).get(self._source_field))


class HuatianGasTextSensor(HuatianGasBaseEntity):
    """Text sensor for non-numeric descriptive fields."""

    def __init__(self, coordinator: HuatianGasDataCoordinator, cons_no: str, field: str) -> None:
        super().__init__(coordinator, cons_no, field)
        self._attr_translation_key = field
        self._attr_icon = SENSOR_ICONS.get(field, "mdi:information-outline")

    @property
    def native_value(self) -> str | None:
        value = (self.coordinator.data or {}).get(self._attr_translation_key)
        if value in (None, "", {}, []):
            return None
        return str(value)

    @property
    def available(self) -> bool:
        return bool(self.coordinator.data) and (
            (self.coordinator.data or {}).get(self._attr_translation_key) not in (None, "", {}, [])
        )


class HuatianGasUsageHistorySensor(HuatianGasBaseEntity):
    """12-month gas usage history with a per-month breakdown in attributes."""

    _attr_translation_key = "usage_history"
    _attr_icon = "mdi:fire"
    _attr_device_class = SensorDeviceClass.GAS
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_state_class = None

    def __init__(self, coordinator: HuatianGasDataCoordinator, cons_no: str) -> None:
        super().__init__(coordinator, cons_no, "usage_history")

    @property
    def native_value(self) -> float | None:
        return to_number((self.coordinator.data or {}).get("usage_12m_total"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        from .coordinator import FIELD_CANDIDATES, _pick

        rows = (self.coordinator.data or {}).get("_usage_history") or []
        monthly = [
            {
                "month": _pick(row, FIELD_CANDIDATES["month"]),
                "usage_m3": to_number(_pick(row, FIELD_CANDIDATES["period_usage"])),
                "reading": to_number(_pick(row, FIELD_CANDIDATES["last_reading"])),
            }
            for row in rows
        ]
        return {"months_covered": len(rows), "monthly_usage": monthly}


class HuatianGasPaymentHistorySensor(HuatianGasBaseEntity):
    """Payment history with a per-record breakdown in attributes."""

    _attr_translation_key = "payment_history"
    _attr_icon = "mdi:cash-multiple"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = "CNY"
    _attr_state_class = None

    def __init__(self, coordinator: HuatianGasDataCoordinator, cons_no: str) -> None:
        super().__init__(coordinator, cons_no, "payment_history")

    @property
    def native_value(self) -> float | None:
        return to_number((self.coordinator.data or {}).get("paid_12m_total"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        from .coordinator import FIELD_CANDIDATES, _pick

        rows = (self.coordinator.data or {}).get("_history_list") or []
        payments = [
            {
                "date": _pick(row, FIELD_CANDIDATES["payment_date"]),
                "amount": to_number(_pick(row, FIELD_CANDIDATES["payment_amount"])),
                "year_month": _pick(row, FIELD_CANDIDATES["payment_period"]),
            }
            for row in rows
        ]
        return {"records_count": len(rows), "payments": payments}


class HuatianGasDebugSensor(HuatianGasBaseEntity):
    """Debug sensor: state shows matched keys, attributes carry truncated raw JSON."""

    _attr_translation_key = "debug"
    _attr_icon = "mdi:bug"

    def __init__(self, coordinator: HuatianGasDataCoordinator, cons_no: str) -> None:
        super().__init__(coordinator, cons_no, "debug")

    @property
    def native_value(self) -> str:
        matched = (self.coordinator.data or {}).get("_matched", {})
        unresolved = [field for field, key in matched.items() if not key]
        if unresolved:
            return "未匹配: " + ",".join(unresolved)
        return "全部字段已匹配"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        raw = data.get("_raw", {})
        return {
            "matched_keys": data.get("_matched", {}),
            "endpoint_errors": data.get("_endpoint_errors", {}),
            "history_count": len(data.get("_history_list") or []),
            "usage_history_count": len(data.get("_usage_history") or []),
            "raw_json": _truncate(json.dumps(raw, ensure_ascii=False), 3500),
        }


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "…(truncated)"
