"""Config Flow für die REWE Lieferung Integration."""
from __future__ import annotations

import logging
import ssl
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import uuid4

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import (
    async_create_clientsession,
    async_get_clientsession,
)
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig

from .api import (
    ReweApiError,
    ReweAuthError,
    ReweInvalidCode,
    ReweInvalidCredentials,
    ReweLoginNotPossible,
    ReweLoginSession,
    ReweSecondFactorRequired,
    ReweSessionExpired,
    async_exchange_code,
    build_login_url,
    extract_code,
    generate_pkce,
    jwt_payload,
    load_ssl_context,
)
from .const import (
    CERT_DIR,
    CONF_ACCESS_TOKEN,
    CONF_CERT_PEM,
    CONF_CERT_PATH,
    CONF_KEY_PEM,
    CONF_KEY_PATH,
    CONF_REFRESH_TOKEN,
    CONF_ZIP_CODE,
    DEFAULT_INTERVALS,
    DOMAIN,
    MIN_INTERVAL,
    POLL_IDLE,
    POLL_IN_DELIVERY,
    POLL_IN_PICKING,
    POLL_OPEN,
    POLL_PICKING_COMPLETED,
)

_LOGGER = logging.getLogger(__name__)

_PEM_FIELD = TextSelector(TextSelectorConfig(multiline=True))

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_ZIP_CODE): str,
        vol.Required(CONF_CERT_PEM): _PEM_FIELD,
        vol.Required(CONF_KEY_PEM): _PEM_FIELD,
    }
)


def _normalize_pem(text: str) -> bytes:
    """Eingefügten Text säubern: eine mögliche 'Bag Attributes'-Zeile vor dem
    PEM-Block entfernen und mit genau einem Zeilenumbruch abschließen."""
    marker = text.find("-----BEGIN")
    if marker > 0:
        text = text[marker:]
    return text.strip().encode() + b"\n"


def _validate_pem(cert_text: str, key_text: str) -> tuple[bytes, bytes]:
    """Blockierend: eingefügtes Zertifikat/Schlüssel prüfen.

    Schreibt den Text in temporäre Dateien und lädt ihn. Wirft ssl.SSLError
    (unbrauchbar/verschlüsselt) oder OSError.
    """
    cert, key = _normalize_pem(cert_text), _normalize_pem(key_text)
    with tempfile.TemporaryDirectory() as tmp:
        cert_path = Path(tmp) / "cert.pem"
        key_path = Path(tmp) / "key.pem"
        cert_path.write_bytes(cert)
        key_path.write_bytes(key)
        load_ssl_context(str(cert_path), str(key_path))
    return cert, key


def _store_certificate(base: str, cert: bytes, key: bytes) -> dict[str, str]:
    """Blockierend: Dateien nur für HA lesbar ablegen, gibt die Pfade zurück."""
    folder = Path(base) / uuid4().hex
    folder.mkdir(parents=True, mode=0o700)
    paths = {CONF_CERT_PATH: folder / "cert.pem", CONF_KEY_PATH: folder / "key.pem"}
    for path, content in zip(paths.values(), (cert, key), strict=True):
        path.touch(mode=0o600)
        path.write_bytes(content)
    return {name: str(path) for name, path in paths.items()}


class ReweLieferungConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config Flow: PLZ + Zertifikat, dann REWE-Login (PKCE), Reauth analog."""

    VERSION = 2

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._certificate: tuple[bytes, bytes] | None = None
        self._verifier: str | None = None
        self._challenge: str | None = None
        self._reauth_entry: ConfigEntry | None = None
        self._http: aiohttp.ClientSession | None = None
        self._login: ReweLoginSession | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                self._certificate = await self.hass.async_add_executor_job(
                    _validate_pem,
                    user_input[CONF_CERT_PEM],
                    user_input[CONF_KEY_PEM],
                )
            except ssl.SSLError:
                errors["base"] = "cert_invalid"
            except OSError:
                errors["base"] = "cert_not_found"
            else:
                self._data = {CONF_ZIP_CODE: user_input[CONF_ZIP_CODE].strip()}
                return await self.async_step_auth()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_SCHEMA, user_input or {}
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> FlowResult:
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_auth()

    @callback
    def _async_close_login(self) -> None:
        if self._http is not None:
            # HA teilt den Connector zwischen Sessions: detach() statt close()
            self._http.detach()
        self._http = None
        self._login = None

    @callback
    def async_remove(self) -> None:
        """Flow wurde beendet oder abgebrochen: Login-Session schließen."""
        self._async_close_login()

    async def async_step_auth(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Schritt 1: E-Mail und Passwort (das Passwort wird nicht gespeichert)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._async_close_login()
            # Eigene Session mit eigenem Cookie-Jar, bleibt bis zum Code-Schritt offen
            self._http = async_create_clientsession(
                self.hass,
                auto_cleanup=False,
                cookie_jar=aiohttp.CookieJar(unsafe=True),
            )
            self._login = ReweLoginSession(self._http)
            try:
                tokens = await self._login.async_start(
                    user_input["email"].strip(), user_input["password"]
                )
            except ReweSecondFactorRequired:
                return await self.async_step_code()
            except ReweInvalidCredentials:
                errors["base"] = "invalid_auth"
            except ReweLoginNotPossible as err:
                _LOGGER.info("Automatischer REWE-Login nicht möglich: %s", err)
                self._async_close_login()
                return await self.async_step_auth_manual()
            except ReweAuthError:
                errors["base"] = "auth_failed"
            except ReweApiError:
                errors["base"] = "cannot_connect"
            else:
                self._async_close_login()
                return await self._async_finish(tokens)

        return self.async_show_form(
            step_id="auth",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {vol.Required("email"): str, vol.Required("password"): str}
                ),
                {"email": (user_input or {}).get("email")},
            ),
            errors=errors,
        )

    async def async_step_code(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Schritt 2: Code aus der REWE-E-Mail."""
        errors: dict[str, str] = {}
        if user_input is not None and self._login is not None:
            try:
                tokens = await self._login.async_submit_code(user_input["code"])
            except ReweInvalidCode:
                errors["base"] = "invalid_code"
            except ReweSessionExpired:
                self._async_close_login()
                errors["base"] = "session_expired"
                return self.async_show_form(
                    step_id="auth",
                    data_schema=vol.Schema(
                        {vol.Required("email"): str, vol.Required("password"): str}
                    ),
                    errors=errors,
                )
            except ReweLoginNotPossible as err:
                _LOGGER.info("REWE-Code-Schritt nicht möglich: %s", err)
                self._async_close_login()
                return await self.async_step_auth_manual()
            except ReweAuthError:
                errors["base"] = "auth_failed"
            except ReweApiError:
                errors["base"] = "cannot_connect"
            else:
                self._async_close_login()
                return await self._async_finish(tokens)

        return self.async_show_form(
            step_id="code",
            data_schema=vol.Schema({vol.Required("code"): str}),
            errors=errors,
        )

    async def async_step_auth_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Rückfall: Login im Browser, Redirect-Adresse einfügen."""
        errors: dict[str, str] = {}
        if self._verifier is None:
            self._verifier, self._challenge = generate_pkce()

        if user_input is not None:
            code = extract_code(user_input["redirect_url"])
            if code is None:
                errors["base"] = "invalid_url"
            else:
                try:
                    tokens = await async_exchange_code(
                        async_get_clientsession(self.hass), code, self._verifier
                    )
                except ReweAuthError:
                    errors["base"] = "auth_failed"
                    # Code ist verbraucht -> neuer Login-Link
                    self._verifier, self._challenge = generate_pkce()
                except ReweApiError:
                    errors["base"] = "cannot_connect"
                else:
                    return await self._async_finish(tokens)

        return self.async_show_form(
            step_id="auth_manual",
            data_schema=vol.Schema({vol.Required("redirect_url"): str}),
            errors=errors,
            description_placeholders={"login_url": build_login_url(self._challenge)},
        )

    async def _async_finish(self, tokens: dict[str, str]) -> FlowResult:
        subject = jwt_payload(tokens[CONF_ACCESS_TOKEN]).get("sub")
        if self._reauth_entry is not None:
            known = self._reauth_entry.unique_id
            if known and subject and subject != known:
                return self.async_abort(reason="wrong_account")
            self.hass.config_entries.async_update_entry(
                self._reauth_entry, data={**self._reauth_entry.data, **tokens}
            )
            await self.hass.config_entries.async_reload(self._reauth_entry.entry_id)
            return self.async_abort(reason="reauth_successful")

        if subject:
            await self.async_set_unique_id(subject)
            self._abort_if_unique_id_configured()
        assert self._certificate is not None
        paths = await self.hass.async_add_executor_job(
            _store_certificate, self.hass.config.path(*CERT_DIR), *self._certificate
        )
        return self.async_create_entry(
            title="REWE Lieferung",
            data={
                **self._data,
                **paths,
                CONF_ACCESS_TOKEN: tokens[CONF_ACCESS_TOKEN],
                CONF_REFRESH_TOKEN: tokens[CONF_REFRESH_TOKEN],
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return ReweLieferungOptionsFlow(entry)


class ReweLieferungOptionsFlow(OptionsFlow):
    """Optionen: Abfrageintervall je Bestellstatus."""

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        interval = vol.All(vol.Coerce(int), vol.Range(min=MIN_INTERVAL))
        fields = {}
        for key in (
            POLL_IDLE,
            POLL_OPEN,
            POLL_IN_PICKING,
            POLL_PICKING_COMPLETED,
            POLL_IN_DELIVERY,
        ):
            current = self._entry.options.get(key, DEFAULT_INTERVALS[key])
            fields[vol.Required(key, default=current)] = interval
        return self.async_show_form(step_id="init", data_schema=vol.Schema(fields))
