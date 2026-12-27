"""Sensor-Plattform für die REWE Lieferung Integration."""
from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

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
    "upcoming",
    "customers_before",
    "expected_arrival_start",
    "expected_arrival_end",
    "wannkommt",
    "wannkommt_status",
    "wannkommt_quelle",
    "tipping_method",
    "tipping_partner",
    "tipping_url",
    "poll_interval_s",
)

# Namen wie in 0.0.9, damit nach dem Neueinrichten dieselben entity_ids entstehen.
# `key` ist zugleich der Schlüssel in den Coordinator-Daten.
DETAIL_SENSORS = (
    SensorEntityDescription(
        key="time_slot_start",
        name="Lieferfenster Start",
        icon="mdi:clock-start",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    SensorEntityDescription(
        key="time_slot_end",
        name="Lieferfenster Ende",
        icon="mdi:clock-end",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    SensorEntityDescription(
        key="expected_arrival_start",
        name="Erwartete Ankunft Start",
        icon="mdi:clock-fast",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    SensorEntityDescription(
        key="expected_arrival_end",
        name="Erwartete Ankunft Ende",
        icon="mdi:clock-fast",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    SensorEntityDescription(
        key="customers_before",
        name="Kund:innen vor mir",
        icon="mdi:account-multiple-outline",
        state_class=SensorStateClass.MEASUREMENT,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: ReweLieferungCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            ReweLieferungSensor(coordinator, entry),
            *(
                ReweLieferungDetailSensor(coordinator, entry, description)
                for description in DETAIL_SENSORS
            ),
            ReweArtikelSensor(coordinator, entry),
        ]
    )


class ReweLieferungBaseSensor(CoordinatorEntity[ReweLieferungCoordinator], SensorEntity):
    """Gemeinsame unique_id und Geräte-Zuordnung."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: ReweLieferungCoordinator, entry: ConfigEntry, key: str
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="REWE Lieferung",
            manufacturer="REWE",
            model="Lieferservice Tracking",
        )


class ReweLieferungSensor(ReweLieferungBaseSensor):
    """Zeigt den aktuellen REWE-Lieferstatus."""

    _attr_name = "Status"
    _attr_icon = "mdi:truck-delivery"

    def __init__(self, coordinator: ReweLieferungCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "status")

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


class ReweLieferungDetailSensor(ReweLieferungBaseSensor):
    """Einzelwert der offenen Bestellung; "unbekannt", solange REWE ihn nicht liefert."""

    def __init__(
        self,
        coordinator: ReweLieferungCoordinator,
        entry: ConfigEntry,
        description: SensorEntityDescription,
    ) -> None:
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> datetime | int | None:
        value = (self.coordinator.data or {}).get(self.entity_description.key)
        if value is None or self.device_class != SensorDeviceClass.TIMESTAMP:
            return value
        return dt_util.parse_datetime(value)


class ReweArtikelSensor(ReweLieferungBaseSensor):
    """Anzahl der bestellten Artikel, die Liste steht im Attribut `articles`."""

    _attr_name = "Artikel"
    _attr_icon = "mdi:basket"
    # Lange Listen sprengen das Limit der Datenbank und gehören nicht in den Verlauf.
    _unrecorded_attributes = frozenset({"articles"})

    def __init__(self, coordinator: ReweLieferungCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "articles")

    @property
    def native_value(self) -> int | None:
        articles = (self.coordinator.data or {}).get("articles")
        return None if articles is None else sum(a["quantity"] for a in articles)

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data or {}
        if data.get("articles") is None:
            return {}
        return {key: data.get(key) for key in ("order_id", "upcoming", "articles")}
