"""REWE Lieferung Integration."""
from __future__ import annotations

import logging
import shutil
import ssl
from pathlib import Path

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ReweClient
from .const import (
    CERT_DIR,
    CONF_ACCESS_TOKEN,
    CONF_CERT_PATH,
    CONF_KEY_PATH,
    CONF_REFRESH_TOKEN,
    CONF_ZIP_CODE,
    DOMAIN,
)
from .coordinator import ReweLieferungCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Einträge der Webhook-Version (<= 0.0.9) lassen sich nicht übernehmen.

    Login und Zertifikat fehlen dort. Der Eintrag bleibt absichtlich unverändert,
    damit eine Rückkehr zu 0.0.9 möglich ist.
    """
    if entry.version == 1:
        persistent_notification.async_create(
            hass,
            (
                "Diese Version meldet sich direkt bei REWE an und braucht keine "
                "SMS/Webhook mehr. Bitte die Integration entfernen und neu "
                "hinzufügen."
            ),
            title="REWE Lieferung: Neu einrichten",
            notification_id=f"{DOMAIN}_{entry.entry_id}_migrate",
        )
    return False


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Integration aus einem Config Entry einrichten."""

    def _store_tokens(tokens: dict[str, str]) -> None:
        hass.config_entries.async_update_entry(entry, data={**entry.data, **tokens})

    client = ReweClient(
        async_get_clientsession(hass),
        entry.data[CONF_CERT_PATH],
        entry.data[CONF_KEY_PATH],
        entry.data[CONF_ZIP_CODE],
        entry.data[CONF_ACCESS_TOKEN],
        entry.data[CONF_REFRESH_TOKEN],
        _store_tokens,
    )
    try:
        await client.async_load_certificate()
    except (OSError, ssl.SSLError) as err:
        raise ConfigEntryError(f"Client-Zertifikat nicht ladbar: {err}") from err

    coordinator = ReweLieferungCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Config Entry entladen."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Hochgeladenes Zertifikat löschen, selbst abgelegte Dateien nicht anfassen."""
    folder = Path(entry.data.get(CONF_CERT_PATH, "")).parent
    if folder.parent == Path(hass.config.path(*CERT_DIR)):
        await hass.async_add_executor_job(shutil.rmtree, folder, True)


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Nur bei geänderten Optionen neu laden, nicht bei Token-Updates."""
    coordinator: ReweLieferungCoordinator | None = hass.data.get(DOMAIN, {}).get(
        entry.entry_id
    )
    if coordinator is None or dict(entry.options) == coordinator.options_snapshot:
        return
    await hass.config_entries.async_reload(entry.entry_id)
