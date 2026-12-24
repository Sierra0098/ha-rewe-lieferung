"""Sensor-Plattform für die REWE Lieferung Integration."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    ORDER_STATUS_LABELS_DE,
    STATUS_NO_DELIVERY,
    WANNKOMMT_STATUS_LABELS_DE,
)
from .coordinator import ReweLieferungCoordinator

ATTRIBUTE_KEYS = (
    "order_id",
    "order_status",
    "status_since",
    "time_slot_start",
    "time_slot_end",
    "open_orders",
    "customers_before",
    "expected_arrival_start",
    "expected_arrival_end",
    "wannkommt",
    "wannkommt_status",
    "wannkommt_quelle",
    "poll_interval_s",
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: ReweLieferungCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([ReweLieferungSensor(coordinator, entry)])


class ReweLieferungSensor(CoordinatorEntity[ReweLieferungCoordinator], SensorEntity):
    """Zeigt den aktuellen REWE-Lieferstatus."""

    _attr_has_entity_name = True
    _attr_name = "Status"
    _attr_icon = "mdi:truck-delivery"

    def __init__(self, coordinator: ReweLieferungCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_status"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="REWE Lieferung",
            manufacturer="REWE",
            model="Lieferservice Tracking",
        )

    @property
    def native_value(self) -> str:
        data = self.coordinator.data or {}
        status = data.get("status", STATUS_NO_DELIVERY)
        if status == "inDelivery":
            refined = WANNKOMMT_STATUS_LABELS_DE.get(data.get("wannkommt_status", ""))
            if refined:
                return refined
        return ORDER_STATUS_LABELS_DE.get(status, status)

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data or {}
        return {key: data[key] for key in ATTRIBUTE_KEYS if data.get(key) is not None}
