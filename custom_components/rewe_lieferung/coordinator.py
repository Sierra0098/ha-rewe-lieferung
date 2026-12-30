"""Coordinator für die REWE Lieferung Integration."""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    ReweApiError,
    ReweAuthError,
    ReweClient,
    current_status,
    find_latest_order,
    find_open_orders,
    find_tracking_id,
    parse_articles,
    parse_slot,
)
from .const import (
    DEFAULT_INTERVALS,
    DOMAIN,
    MIN_INTERVAL,
    NOTIFICATION_REAUTH,
    POLL_IDLE,
    POLL_OPEN,
    STATUS_NO_DELIVERY,
    STATUS_TO_POLL_KEY,
    TRINKGELD_STATUSES,
    WANNKOMMT_FROM_STATUSES,
)

_LOGGER = logging.getLogger(__name__)


class ReweLieferungCoordinator(DataUpdateCoordinator[dict]):
    """Fragt die offenen Bestellungen des REWE-Accounts ab.

    Das Abfrageintervall richtet sich nach dem aktuellen Bestellstatus und ist
    in den Optionen pro Status einstellbar.
    """

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: ReweClient) -> None:
        self.entry = entry
        self.client = client
        # Wird vom Update-Listener genutzt, um Token-Updates (data) von
        # Options-Änderungen zu unterscheiden.
        self.options_snapshot: dict = dict(entry.options)
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=self._interval_for(None),
        )

    def _interval_for(self, status: str | None) -> timedelta:
        if status is None:
            key = POLL_IDLE
        else:
            key = STATUS_TO_POLL_KEY.get(status, POLL_OPEN)
        seconds = self.entry.options.get(key, DEFAULT_INTERVALS[key])
        return timedelta(seconds=max(int(seconds), MIN_INTERVAL))

    def _notification_id(self) -> str:
        return NOTIFICATION_REAUTH.format(entry_id=self.entry.entry_id)

    async def _async_update_data(self) -> dict:
        try:
            data = await self._async_fetch()
        except ReweAuthError as err:
            persistent_notification.async_create(
                self.hass,
                (
                    "Die Anmeldung bei REWE ist abgelaufen. Bitte unter "
                    "**Einstellungen → Geräte & Dienste → REWE Lieferung** "
                    "auf **Neu konfigurieren** klicken und erneut anmelden."
                ),
                title="REWE Lieferung: Anmeldung erforderlich",
                notification_id=self._notification_id(),
            )
            raise ConfigEntryAuthFailed(str(err)) from err
        except ReweApiError as err:
            raise UpdateFailed(str(err)) from err

        persistent_notification.async_dismiss(self.hass, self._notification_id())
        status = data.get("order_status") if data.get("upcoming") else None
        self.update_interval = self._interval_for(status)
        data["poll_interval_s"] = int(self.update_interval.total_seconds())
        return data

    async def _async_fetch(self) -> dict:
        history = await self.client.async_orders_history()
        open_orders = find_open_orders(history)
        if open_orders:
            return await self._build(open_orders[0], True, len(open_orders))
        # Keine anstehende Lieferung: die zuletzt gelieferte Bestellung anzeigen.
        latest = find_latest_order(history)
        if latest is None:
            return {
                "status": STATUS_NO_DELIVERY,
                "order_status": None,
                "open_orders": 0,
                "upcoming": False,
            }
        return await self._build(latest, False, 0)

    async def _build(self, order: dict, upcoming: bool, open_count: int) -> dict:
        """Baut die Coordinator-Daten für eine Bestellung.

        `upcoming=False` steht für die zuletzt gelieferte Bestellung, die mangels
        anstehender Lieferung angezeigt wird; dann werden keine
        Tracking-Daten von wannkommt abgefragt, nur der Trinkgeld-Link.
        """
        order_id = order["orderId"]
        sub = (order.get("subOrders") or [{}])[0]
        slot = sub.get("timeSlot") or {}
        tz = dt_util.DEFAULT_TIME_ZONE

        detail = None
        try:
            detail = await self.client.async_order_detail(order_id)
        except ReweApiError as err:
            _LOGGER.debug("Bestelldetails nicht verfügbar, nutze Verlauf: %s", err)
        status, since = current_status(detail, sub.get("status"))
        default = "open" if upcoming else None

        result: dict = {
            "status": status or (default or STATUS_NO_DELIVERY),
            "order_status": status or default,
            "order_id": order_id,
            "open_orders": open_count,
            "upcoming": upcoming,
            "status_since": since,
            "time_slot_start": parse_slot(slot.get("firstSlotDate"), tz),
            "time_slot_end": parse_slot(slot.get("lastSlotDate"), tz),
            "articles": parse_articles(detail),
        }

        if upcoming and result["order_status"] in WANNKOMMT_FROM_STATUSES:
            await self._async_add_wannkommt(result, order_id, detail)
        if result["order_status"] in TRINKGELD_STATUSES:
            tipping = await self.client.async_trinkgeld(
                find_tracking_id(detail) or order_id
            )
            result.update(tipping or {})
        return result

    async def _async_add_wannkommt(self, result: dict, order_id: str, detail: dict | None) -> None:
        """Ergänzt Tracking-Daten (Kunden vor dir, ETA) aus wannkommt.rewe.de."""
        tracking_id = find_tracking_id(detail)
        source = "tracking_link"
        if tracking_id is None:
            tracking_id, source = order_id, "bestellnummer"
        tracking = await self.client.async_wannkommt(tracking_id)
        if not tracking:
            result["wannkommt"] = "nicht verfügbar"
            return
        result["wannkommt"] = "ok"
        result["wannkommt_quelle"] = source
        status_list = tracking.get("orderStatusList") or []
        if status_list:
            result["wannkommt_status"] = status_list[0].get("status")
        if tracking.get("customersBeforeMe") is not None:
            result["customers_before"] = tracking["customersBeforeMe"]
        if tracking.get("expectedArrivalIntervalStart"):
            result["expected_arrival_start"] = tracking["expectedArrivalIntervalStart"]
        if tracking.get("expectedArrivalIntervalEnd"):
            result["expected_arrival_end"] = tracking["expectedArrivalIntervalEnd"]
