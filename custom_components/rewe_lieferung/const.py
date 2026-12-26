"""Konstanten für die REWE Lieferung Integration."""
from __future__ import annotations

DOMAIN = "rewe_lieferung"

# --- Config-Entry-Daten -----------------------------------------------------
CONF_ZIP_CODE = "zip_code"
CONF_ACCESS_TOKEN = "access_token"
CONF_REFRESH_TOKEN = "refresh_token"

# Unterordner der Integration mit dem beigelegten REWE-Client-Zertifikat
CERT_DIRNAME = "rewe_cert"

# --- REWE-Endpunkte (Mobile-App-API) ---------------------------------------
AUTH_URL = "https://account.rewe.de/realms/sso/protocol/openid-connect/auth"
TOKEN_URL = "https://account.rewe.de/realms/sso/protocol/openid-connect/token"
API_BASE = "https://mobile-clients-api.rewe.de/api"
CLIENT_ID = "reweios"
REDIRECT_URI = "de.rewe.app://redirect"
SCOPE = "openid email customer offline_access profile"
WANNKOMMT_URL = "https://wannkommt.rewe.de/api/delivery/{delivery_id}"
TRINKGELD_URL = "https://wannkommt.rewe.de/api/trinkgeld/{delivery_id}?source=WEB"

# --- Status -----------------------------------------------------------------
STATUS_NO_DELIVERY = "NO_DELIVERY"

# Bestellstatus der Mobile-API (statusTransitions) -> Anzeigetext
ORDER_STATUS_LABELS_DE = {
    "open": "Bestellt",
    "inPicking": "Wird gepackt",
    "pickingCompleted": "Eingepackt",
    "inDelivery": "Unterwegs",
    "delivered": "Geliefert",
    STATUS_NO_DELIVERY: "Keine Lieferung",
}

# Zusatzstatus von wannkommt.rewe.de, die den Text "Unterwegs" verfeinern
WANNKOMMT_STATUS_LABELS_DE = {
    "APPROACHING": "Gleich da",
    "APPROACHING_POSTPONED": "Gleich da",
    "ARRIVED": "Am Haus angekommen",
}

# Ab diesen Bestellstatus wird zusätzlich wannkommt.rewe.de abgefragt
WANNKOMMT_FROM_STATUSES = {"pickingCompleted", "inDelivery"}
# In diesen Bestellstatus wird der Trinkgeld-Link abgefragt
TRINKGELD_STATUSES = {"inDelivery", "delivered"}

# --- Polling je Status (Sekunden) ------------------------------------------
# Options-Schlüssel -> Standardwert. "idle" gilt, wenn keine Bestellung offen
# ist, "open" für alle offenen Status ohne eigene Einstellung.
POLL_IDLE = "poll_idle"
POLL_OPEN = "poll_open"
POLL_IN_PICKING = "poll_inPicking"
POLL_PICKING_COMPLETED = "poll_pickingCompleted"
POLL_IN_DELIVERY = "poll_inDelivery"

DEFAULT_INTERVALS: dict[str, int] = {
    POLL_IDLE: 1800,
    POLL_OPEN: 3600,
    POLL_IN_PICKING: 600,
    POLL_PICKING_COMPLETED: 300,
    POLL_IN_DELIVERY: 120,
}
STATUS_TO_POLL_KEY = {
    "open": POLL_OPEN,
    "inPicking": POLL_IN_PICKING,
    "pickingCompleted": POLL_PICKING_COMPLETED,
    "inDelivery": POLL_IN_DELIVERY,
}
MIN_INTERVAL = 60

NOTIFICATION_REAUTH = f"{DOMAIN}_{{entry_id}}_reauth"
