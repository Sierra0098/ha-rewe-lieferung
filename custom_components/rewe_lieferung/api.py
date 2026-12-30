"""REWE-API-Client (Login per PKCE, Bestellungen, wannkommt). Ohne HA-Imports."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import html as html_lib
import json
import re
import secrets
import ssl
import time
import urllib.parse
from collections.abc import Callable
from datetime import datetime
from typing import Any

import aiohttp

from .const import (
    API_BASE,
    AUTH_URL,
    CLIENT_ID,
    REDIRECT_URI,
    SCOPE,
    TOKEN_URL,
    TRINKGELD_URL,
    WANNKOMMT_URL,
)

TRACKING_ID_RE = re.compile(r"wannkommt\.rewe\.de/([A-Za-z0-9\-_]+)")
UUID_LIKE_RE = re.compile(r"^[A-Za-z0-9_\-\.]{20,}$")
TIMEOUT = aiohttp.ClientTimeout(total=30)


class ReweError(Exception):
    """Basisfehler."""


class ReweAuthError(ReweError):
    """Anmeldung abgelaufen oder abgelehnt -> neuer Login nötig."""


class ReweApiError(ReweError):
    """Temporärer Fehler (Netzwerk, Cloudflare, Server)."""


class ReweInvalidCredentials(ReweError):
    """E-Mail oder Passwort falsch."""


class ReweSecondFactorRequired(ReweError):
    """REWE verlangt den Code aus der E-Mail."""


class ReweInvalidCode(ReweError):
    """Der eingegebene E-Mail-Code wurde abgelehnt."""


class ReweSessionExpired(ReweError):
    """Die Login-Sitzung bei REWE ist abgelaufen -> von vorn anmelden."""


class ReweLoginNotPossible(ReweError):
    """Automatischer Login geht nicht (Zwei-Faktor, Captcha, unbekannte Seite)."""


# --- PKCE / Token-Helfer ----------------------------------------------------
def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def generate_pkce() -> tuple[str, str]:
    """Gibt (verifier, challenge) zurück."""
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


def build_login_url(challenge: str) -> str:
    params = {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "scope": SCOPE,
        "redirect_uri": REDIRECT_URI,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return AUTH_URL + "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def extract_code(text: str) -> str | None:
    """Zieht den Auth-Code aus der eingefügten Redirect-URL (oder dem nackten Code)."""
    text = (text or "").strip()
    if not text:
        return None
    if "code=" in text:
        query = urllib.parse.urlparse(text).query or text.split("?", 1)[-1]
        codes = urllib.parse.parse_qs(query).get("code")
        return codes[0] if codes else None
    if "error=" in text:
        return None
    return text if UUID_LIKE_RE.match(text) else None


def jwt_payload(token: str) -> dict[str, Any]:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError):
        return {}


def token_expired(token: str, margin: int = 60) -> bool:
    exp = jwt_payload(token).get("exp")
    return exp is None or time.time() >= float(exp) - margin


async def _token_request(session: aiohttp.ClientSession, fields: dict[str, str]) -> dict:
    try:
        async with session.post(TOKEN_URL, data=fields, timeout=TIMEOUT) as resp:
            body = await resp.text()
            if resp.status in (400, 401):
                raise ReweAuthError(f"Token abgelehnt: {body[:200]}")
            if resp.status >= 400:
                raise ReweApiError(f"Token-Endpoint HTTP {resp.status}")
            data = json.loads(body)
    except (aiohttp.ClientError, asyncio.TimeoutError) as err:
        raise ReweApiError(f"Token-Endpoint nicht erreichbar: {err}") from err
    except json.JSONDecodeError as err:
        raise ReweApiError("Token-Endpoint lieferte kein JSON") from err
    if "access_token" not in data or "refresh_token" not in data:
        raise ReweAuthError("Token-Antwort unvollständig")
    return {"access_token": data["access_token"], "refresh_token": data["refresh_token"]}


async def async_exchange_code(
    session: aiohttp.ClientSession, code: str, verifier: str
) -> dict[str, str]:
    return await _token_request(
        session,
        {
            "grant_type": "authorization_code",
            "client_id": CLIENT_ID,
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "code_verifier": verifier,
        },
    )


async def async_refresh_tokens(
    session: aiohttp.ClientSession, refresh_token: str
) -> dict[str, str]:
    return await _token_request(
        session,
        {
            "grant_type": "refresh_token",
            "client_id": CLIENT_ID,
            "refresh_token": refresh_token,
        },
    )


# --- Automatischer Login mit E-Mail und Passwort ---------------------------
LOGIN_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_FORM_RE = re.compile(r"<form\b([^>]*)>(.*?)</form>", re.DOTALL | re.IGNORECASE)
_INPUT_RE = re.compile(r"<input\b([^>]*)>", re.IGNORECASE)
_ATTR_RE = re.compile(r"([a-zA-Z_:-]+)\s*=\s*(\"([^\"]*)\"|'([^']*)')")
_MAX_HOPS = 10


def _attrs(tag: str) -> dict[str, str]:
    return {
        m.group(1).lower(): html_lib.unescape(m.group(3) if m.group(3) is not None else m.group(4))
        for m in _ATTR_RE.finditer(tag)
    }


def parse_login_form(page: str) -> tuple[str, dict[str, str], str, str] | None:
    """Findet das Keycloak-Passwortformular.

    Gibt (action, versteckte_felder, name_des_benutzerfelds, name_des_passwortfelds)
    zurück oder None.
    """
    for form_attrs, body in _FORM_RE.findall(page):
        inputs = [_attrs(m) for m in _INPUT_RE.findall(body)]
        password = next((i for i in inputs if i.get("type", "").lower() == "password"), None)
        if not password or not password.get("name"):
            continue
        user = next(
            (
                i
                for i in inputs
                if i.get("type", "text").lower() in ("text", "email")
                and i.get("name")
            ),
            None,
        )
        action = _attrs(f"<form {form_attrs}>").get("action")
        if not user or not action:
            continue
        hidden = {
            i["name"]: i.get("value", "")
            for i in inputs
            if i.get("type", "").lower() == "hidden" and i.get("name")
        }
        return action, hidden, user["name"], password["name"]
    return None


_CODE_HINTS = ("code", "otp", "bestätig", "verifi", "einmal", "sicherheit")
_BUTTON_RE = re.compile(r"<button\b([^>]*)>", re.IGNORECASE)
_HEADERS = {"User-Agent": LOGIN_USER_AGENT, "Accept": "text/html,*/*"}


def page_is_blocked(page: str) -> bool:
    low = page.lower()
    return any(k in low for k in ("recaptcha", "hcaptcha", "turnstile", "captcha"))


def parse_code_form(page: str) -> tuple[str, dict[str, str], str] | None:
    """Findet das Formular für den E-Mail-Code (Seite ohne Passwortfeld).

    Gibt (action, felder_inkl_versteckte_und_submit, name_des_codefelds) zurück.
    """
    low = page.lower()
    if not any(hint in low for hint in _CODE_HINTS):
        return None
    for form_attrs, body in _FORM_RE.findall(page):
        inputs = [_attrs(m) for m in _INPUT_RE.findall(body)]
        if any(i.get("type", "").lower() == "password" for i in inputs):
            continue
        code_input = next(
            (
                i
                for i in inputs
                if i.get("type", "text").lower() in ("text", "number", "tel")
                and i.get("name")
            ),
            None,
        )
        action = _attrs(f"<form {form_attrs}>").get("action")
        if not code_input or not action:
            continue
        fields = {
            i["name"]: i.get("value", "")
            for i in inputs
            if i.get("type", "").lower() == "hidden" and i.get("name")
        }
        submits = [i for i in inputs if i.get("type", "").lower() == "submit"]
        submits += [_attrs(m) for m in _BUTTON_RE.findall(body)]
        for sub in submits:
            name = sub.get("name", "")
            if name and not any(x in name.lower() for x in ("cancel", "resend", "abbr")):
                fields[name] = sub.get("value", "")
                break
        return action, fields, code_input["name"]
    return None


class ReweLoginSession:
    """Browser-Login in mehreren Schritten: Passwort, dann E-Mail-Code.

    `session` braucht einen eigenen Cookie-Jar und muss zwischen den Schritten
    am Leben bleiben.
    """

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session
        self._verifier, self._challenge = generate_pkce()
        self._page_url = ""
        self._pending: tuple[str, dict[str, str], str] | None = None

    async def async_start(self, email: str, password: str) -> dict[str, str]:
        """Passwort absenden. Gibt Tokens zurück oder wirft ReweSecondFactorRequired."""
        try:
            async with self._session.get(
                build_login_url(self._challenge), headers=_HEADERS, timeout=TIMEOUT
            ) as resp:
                page = await resp.text()
                self._page_url = str(resp.url)
                if resp.status >= 400:
                    raise ReweLoginNotPossible(f"Login-Seite HTTP {resp.status}")
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise ReweApiError(f"REWE-Login nicht erreichbar: {err}") from err
        form = parse_login_form(page)
        if form is None:
            raise ReweLoginNotPossible(
                "kein Passwort-Formular" + (" (Captcha)" if page_is_blocked(page) else "")
            )
        action, fields, user_field, pass_field = form
        fields[user_field] = email
        fields[pass_field] = password
        return await self._submit(urllib.parse.urljoin(self._page_url, action), fields, False)

    async def async_submit_code(self, code: str) -> dict[str, str]:
        """E-Mail-Code absenden."""
        if self._pending is None:
            raise ReweSessionExpired("kein offener Code-Schritt")
        action, fields, code_field = self._pending
        return await self._submit(action, {**fields, code_field: code.strip()}, True)

    async def _submit(self, url: str, fields: dict[str, str], from_code: bool) -> dict[str, str]:
        method = "POST"
        try:
            for _ in range(_MAX_HOPS):
                async with self._session.request(
                    method,
                    url,
                    data=fields if method == "POST" else None,
                    headers={**_HEADERS, "Referer": self._page_url},
                    allow_redirects=False,
                    timeout=TIMEOUT,
                ) as resp:
                    if resp.status in (301, 302, 303, 307, 308):
                        location = urllib.parse.urljoin(
                            str(resp.url), resp.headers.get("Location", "")
                        )
                        if location.startswith(REDIRECT_URI):
                            code = extract_code(location)
                            if code is None:
                                raise ReweSessionExpired("Redirect ohne Code")
                            return await async_exchange_code(
                                self._session, code, self._verifier
                            )
                        url, method = location, "GET"
                        continue
                    body = await resp.text()
                    self._page_url = str(resp.url)
                    self._analyze(body, from_code)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise ReweApiError(f"REWE-Login nicht erreichbar: {err}") from err
        raise ReweLoginNotPossible("zu viele Weiterleitungen")

    def _analyze(self, body: str, from_code: bool) -> None:
        """Antwortseite auswerten; wirft immer eine Exception."""
        if page_is_blocked(body):
            raise ReweLoginNotPossible("Captcha / Sicherheitsprüfung")
        if parse_login_form(body) is not None:
            if from_code:
                # Statt der Code-Seite kommt wieder der Login: Sitzung abgelaufen
                raise ReweSessionExpired("Login-Seite nach dem Code-Schritt")
            raise ReweInvalidCredentials("E-Mail oder Passwort falsch")
        code_form = parse_code_form(body)
        if code_form is not None:
            action, fields, field = code_form
            self._pending = (
                urllib.parse.urljoin(self._page_url, action),
                fields,
                field,
            )
            if from_code:
                raise ReweInvalidCode("Code abgelehnt")
            raise ReweSecondFactorRequired("Code per E-Mail nötig")
        raise ReweLoginNotPossible("unbekannte Login-Seite")


# --- Zertifikat -------------------------------------------------------------
def load_ssl_context(cert_path: str, key_path: str) -> ssl.SSLContext:
    """Blockierend! Im Executor aufrufen."""
    ctx = ssl.create_default_context()
    # Leeres Passwort: ein verschlüsselter Schlüssel führt zu einem Fehler statt
    # zu einer blockierenden Passwortabfrage im Terminal.
    ctx.load_cert_chain(cert_path, key_path, password="")
    return ctx


# --- Zeit / Bestellauswahl --------------------------------------------------
def parse_slot(value: str | None, tz) -> str | None:
    """'202612211400' -> ISO-String in lokaler Zeitzone."""
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y%m%d%H%M").replace(tzinfo=tz).isoformat()
    except ValueError:
        return None


def find_open_orders(history: dict) -> list[dict]:
    """Offene Bestellungen, die früheste Lieferung zuerst."""
    orders = (
        (history.get("data") or {}).get("orderHistory", {}).get("orders") or []
    )
    open_orders = [
        o for o in orders if any(s.get("isOpen") for s in o.get("subOrders") or [])
    ]

    def slot(order: dict) -> str:
        subs = order.get("subOrders") or [{}]
        return (subs[0].get("timeSlot") or {}).get("firstSlotDate") or "9"

    return sorted(open_orders, key=slot)


def _all_orders(history: dict) -> list[dict]:
    return (history.get("data") or {}).get("orderHistory", {}).get("orders") or []


def find_latest_order(history: dict) -> dict | None:
    """Jüngste Bestellung insgesamt (späteste Lieferung zuerst), egal ob offen."""
    def slot(order: dict) -> str:
        subs = order.get("subOrders") or [{}]
        return (subs[0].get("timeSlot") or {}).get("firstSlotDate") or ""

    orders = _all_orders(history)
    return max(orders, key=slot) if orders else None


def current_status(detail: dict | None, fallback: str | None) -> tuple[str | None, str | None]:
    """(Status, Zeitstempel seit) aus den Bestelldetails."""
    try:
        sub = detail["data"]["orderDetails"]["subOrders"][0]
    except (KeyError, IndexError, TypeError):
        return fallback, None
    transitions = sub.get("statusTransitions") or []
    since = transitions[-1].get("timestamp") if transitions else None
    status = sub.get("status") or (transitions[-1].get("status") if transitions else None)
    return status or fallback, since


def parse_articles(detail: dict | None) -> list[dict] | None:
    """Bestellte Artikel mit Menge und Preisen in Euro; None ohne Bestelldetails.

    Gebühren und Rabatte stehen bei REWE ebenfalls als Positionen in der Bestellung,
    haben aber keine Produktnummer und zählen nicht als Artikel.
    """
    try:
        subs = detail["data"]["orderDetails"]["subOrders"]
    except (KeyError, TypeError):
        return None

    def euro(cents: Any) -> float | None:
        return round(cents / 100, 2) if isinstance(cents, (int, float)) else None

    return [
        {
            "name": item["title"],
            "quantity": item.get("quantity") or 1,
            "price": euro(item.get("price")),
            "total": euro(item.get("totalPrice")),
        }
        for sub in subs or []
        for item in sub.get("lineItems") or []
        if item.get("productId") and item.get("title")
    ]


def parse_trinkgeld(data: Any) -> dict | None:
    """Liest Trinkgeld-Art, Partner und Link; nur https-Links werden übernommen."""
    if not isinstance(data, dict) or not data.get("action"):
        return None
    result = {"tipping_method": data["action"]}
    partner = data.get("partner")
    if isinstance(partner, dict):
        if partner.get("name"):
            result["tipping_partner"] = partner["name"]
        url = partner.get("tippingUrl")
        if isinstance(url, str) and url.startswith("https://"):
            result["tipping_url"] = url
    return result


def find_tracking_id(obj: Any) -> str | None:
    """Sucht rekursiv einen wannkommt-Link in den Bestelldetails."""
    if isinstance(obj, str):
        match = TRACKING_ID_RE.search(obj)
        return match.group(1) if match else None
    if isinstance(obj, dict):
        for value in obj.values():
            found = find_tracking_id(value)
            if found:
                return found
    if isinstance(obj, list):
        for value in obj:
            found = find_tracking_id(value)
            if found:
                return found
    return None


# --- Client -----------------------------------------------------------------
class ReweClient:
    """Fragt die Mobile-API mit Client-Zertifikat und Bearer-Token ab."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        cert_path: str,
        key_path: str,
        zip_code: str,
        access_token: str,
        refresh_token: str,
        on_tokens: Callable[[dict[str, str]], None],
    ) -> None:
        self._session = session
        self._cert_path = cert_path
        self._key_path = key_path
        self._zip = zip_code
        self._access = access_token
        self._refresh = refresh_token
        self._on_tokens = on_tokens
        self._ssl: ssl.SSLContext | None = None
        self._refresh_lock = asyncio.Lock()

    async def async_load_certificate(self) -> None:
        loop = asyncio.get_running_loop()
        self._ssl = await loop.run_in_executor(
            None, load_ssl_context, self._cert_path, self._key_path
        )

    async def _async_refresh(self) -> None:
        async with self._refresh_lock:
            tokens = await async_refresh_tokens(self._session, self._refresh)
            self._access = tokens["access_token"]
            self._refresh = tokens["refresh_token"]
            self._on_tokens(tokens)

    def _headers(self) -> dict[str, str]:
        return {
            "rd-is-pickup-station": "false",
            "rd-is-lsfk": "false",
            "rd-user-consent": '{"conversionOptimization": 1}',
            "rd-postcode": self._zip,
            "rd-service-types": "DELIVERY",
            "Authorization": f"Bearer {self._access}",
        }

    async def _get_json(self, path: str) -> dict:
        if token_expired(self._access):
            await self._async_refresh()
        for attempt in (1, 2):
            status, body = await self._request(API_BASE + path)
            if status == 401 and attempt == 1:
                await self._async_refresh()
                continue
            if status in (401,):
                raise ReweAuthError("API lehnt das Token ab (401)")
            if status >= 400:
                raise ReweApiError(f"API HTTP {status}: {body[:120]}")
            try:
                return json.loads(body)
            except json.JSONDecodeError as err:
                raise ReweApiError("API lieferte kein JSON") from err
        raise ReweApiError("unerreichbar")  # pragma: no cover

    async def _request(self, url: str) -> tuple[int, str]:
        """aiohttp mit Client-Zertifikat; bei 403 (Cloudflare) Fallback auf curl."""
        try:
            async with self._session.get(
                url, headers=self._headers(), ssl=self._ssl, timeout=TIMEOUT
            ) as resp:
                text = await resp.text()
                if resp.status != 403:
                    return resp.status, text
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise ReweApiError(f"API nicht erreichbar: {err}") from err
        return await self._curl_get(url)

    async def _curl_get(self, url: str) -> tuple[int, str]:
        header_lines = "\n".join(f"{k}: {v}" for k, v in self._headers().items())
        cmd = [
            "curl", "-sS", "--max-time", "30",
            "--cert", self._cert_path, "--key", self._key_path,
            "-H", "@-", "-w", "\n%{http_code}", url,
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out, err = await proc.communicate(header_lines.encode())
        except FileNotFoundError as err:
            raise ReweApiError("API verweigert (403) und curl fehlt") from err
        if proc.returncode != 0:
            raise ReweApiError(f"curl-Fehler {proc.returncode}: {err.decode()[:150]}")
        body, _, status = out.decode().rpartition("\n")
        return int(status or 0), body

    async def async_orders_history(self) -> dict:
        return await self._get_json("/orders/history")

    async def async_order_detail(self, order_id: str) -> dict:
        return await self._get_json(f"/orders/{urllib.parse.quote(order_id)}")

    async def async_wannkommt(self, delivery_id: str) -> dict | None:
        """Öffentliche Tracking-API; None, wenn nicht verfügbar."""
        url = WANNKOMMT_URL.format(delivery_id=urllib.parse.quote(delivery_id))
        try:
            async with self._session.post(
                url,
                headers={"Accept": "application/json, text/plain, */*"},
                json={"zipCode": self._zip},
                timeout=TIMEOUT,
            ) as resp:
                if resp.status >= 400:
                    return None
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return None

    async def async_trinkgeld(self, delivery_id: str) -> dict | None:
        """Trinkgeld-Angaben zur Lieferung; None, wenn nicht verfügbar."""
        url = TRINKGELD_URL.format(delivery_id=urllib.parse.quote(delivery_id))
        try:
            async with self._session.get(
                url, headers={"Accept": "application/json"}, timeout=TIMEOUT
            ) as resp:
                if resp.status >= 400:
                    return None
                return parse_trinkgeld(await resp.json(content_type=None))
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return None
