"""Tests für api.py ohne Home Assistant (lokales Fake-Keycloak, erfundene Daten)."""
import asyncio
import base64
import importlib
import json
import sys
import time
import types
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web

# api.py direkt laden: das Paket-__init__ würde Home Assistant importieren.
_PKG = "rewe_lieferung_ohne_ha"
_module = types.ModuleType(_PKG)
_module.__path__ = [
    str(Path(__file__).parents[1] / "custom_components" / "rewe_lieferung")
]
sys.modules[_PKG] = _module
api = importlib.import_module(f"{_PKG}.api")

LOGIN_PAGE = """<form id="kc-form-login" action="/login?a=1&amp;b=2" method="post">
<input type="hidden" name="credentialId" value="x">
<input name="username" type="text"><input name="password" type="password"></form>"""
CODE_PAGE = """<p>Bestätigungscode</p><form action="/code" method="post">
<input name="emailCode" type="text">
<button name="cancel" value="1">Abbrechen</button>
<button name="login" value="ok">Weiter</button></form>"""


@pytest.fixture(autouse=True)
def _allow_localhost():
    """Das HA-Testpaket sperrt Sockets, der Fake-Server braucht localhost."""
    try:
        import pytest_socket
    except ImportError:
        return
    pytest_socket.enable_socket()


def run(coro):
    """Wie asyncio.run, lässt aber die Event-Loop des HA-Testpakets unberührt."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def make_token(exp_in: int = 3600, sub: str = "konto-1") -> str:
    payload = json.dumps({"exp": time.time() + exp_in, "sub": sub}).encode()
    return "h." + base64.urlsafe_b64encode(payload).rstrip(b"=").decode() + ".s"


def run_login(monkeypatch, scenario, after_code="ok", login_status=200):
    """Startet das Fake-Keycloak und führt scenario(login) aus."""

    async def main():
        async def auth(_):
            return web.Response(
                text=LOGIN_PAGE, content_type="text/html", status=login_status
            )

        async def login(request):
            form = await request.post()
            assert request.query["b"] == "2" and form["credentialId"] == "x"
            page = CODE_PAGE if form["password"] == "richtig" else LOGIN_PAGE
            return web.Response(text=page, content_type="text/html")

        async def code(request):
            form = await request.post()
            assert form["login"] == "ok" and "cancel" not in form
            if after_code == "login":
                return web.Response(text=LOGIN_PAGE, content_type="text/html")
            if form["emailCode"] != "123456":
                return web.Response(text=CODE_PAGE, content_type="text/html")
            return web.Response(
                status=302, headers={"Location": api.REDIRECT_URI + "?code=abc"}
            )

        async def token(request):
            form = await request.post()
            assert form["code"] == "abc" and form["code_verifier"]
            return web.json_response({"access_token": "A", "refresh_token": "R"})

        app = web.Application()
        app.router.add_get("/auth", auth)
        app.router.add_post("/login", login)
        app.router.add_post("/code", code)
        app.router.add_post("/token", token)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        base = "http://127.0.0.1:%d" % runner.addresses[0][1]
        monkeypatch.setattr(api, "AUTH_URL", base + "/auth")
        monkeypatch.setattr(api, "TOKEN_URL", base + "/token")
        try:
            async with aiohttp.ClientSession(
                cookie_jar=aiohttp.CookieJar(unsafe=True)
            ) as session:
                await scenario(api.ReweLoginSession(session))
        finally:
            await runner.cleanup()

    run(main())


def test_login_with_code(monkeypatch):
    async def scenario(login):
        with pytest.raises(api.ReweSecondFactorRequired):
            await login.async_start("a@example.com", "richtig")
        with pytest.raises(api.ReweInvalidCode):
            await login.async_submit_code("000000")
        tokens = await login.async_submit_code(" 123456 ")
        assert tokens == {"access_token": "A", "refresh_token": "R"}

    run_login(monkeypatch, scenario)


def test_wrong_password(monkeypatch):
    async def scenario(login):
        with pytest.raises(api.ReweInvalidCredentials):
            await login.async_start("a@example.com", "falsch")

    run_login(monkeypatch, scenario)


def test_login_page_after_code_means_session_expired(monkeypatch):
    async def scenario(login):
        with pytest.raises(api.ReweSecondFactorRequired):
            await login.async_start("a@example.com", "richtig")
        with pytest.raises(api.ReweSessionExpired):
            await login.async_submit_code("123456")

    run_login(monkeypatch, scenario, after_code="login")


def test_cloudflare_block_leads_to_manual_login(monkeypatch):
    async def scenario(login):
        with pytest.raises(api.ReweLoginNotPossible):
            await login.async_start("a@example.com", "richtig")

    run_login(monkeypatch, scenario, login_status=403)


def test_client_refreshes_expired_token(monkeypatch):
    async def main():
        stored = []
        fresh = make_token()
        client = api.ReweClient(
            None, "c", "k", "12345", make_token(-10), "alt", stored.append
        )

        async def refresh(_session, token):
            assert token == "alt"
            return {"access_token": fresh, "refresh_token": "neu"}

        async def request(_url):
            assert client._headers()["Authorization"] == f"Bearer {fresh}"
            return 200, "{}"

        monkeypatch.setattr(api, "async_refresh_tokens", refresh)
        monkeypatch.setattr(client, "_request", request)
        assert await client.async_orders_history() == {}
        assert stored == [{"access_token": fresh, "refresh_token": "neu"}]

    run(main())


def test_open_orders_sorted_and_closed_ignored():
    def order(oid, is_open, slot):
        return {
            "orderId": oid,
            "subOrders": [{"isOpen": is_open, "timeSlot": {"firstSlotDate": slot}}],
        }

    history = {
        "data": {
            "orderHistory": {
                "orders": [
                    order("spaet", True, "203001051400"),
                    order("zu", False, "203001011400"),
                    order("frueh", True, "203001021400"),
                ]
            }
        }
    }
    assert [o["orderId"] for o in api.find_open_orders(history)] == ["frueh", "spaet"]
    assert api.find_open_orders({}) == []


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("de.rewe.app://redirect?session_state=1&code=abc", "abc"),
        ("de.rewe.app://redirect?error=access_denied", None),
        ("", None),
    ],
)
def test_extract_code(text, code):
    assert api.extract_code(text) == code


def test_find_latest_order_picks_newest_regardless_of_open():
    def order(oid, slot):
        return {"orderId": oid, "subOrders": [{"timeSlot": {"firstSlotDate": slot}}]}

    history = {
        "data": {
            "orderHistory": {
                "orders": [
                    order("mitte", "202512100800"),
                    order("neu", "202512250800"),
                    order("alt", "202501010800"),
                ]
            }
        }
    }
    assert api.find_latest_order(history)["orderId"] == "neu"
    assert api.find_latest_order({}) is None


def test_parse_trinkgeld():
    partner = {"name": "Tippie", "tippingUrl": "https://example.com/pay/1"}
    assert api.parse_trinkgeld({"action": "PARTNER", "partner": partner}) == {
        "tipping_method": "PARTNER",
        "tipping_partner": "Tippie",
        "tipping_url": "https://example.com/pay/1",
    }
    assert api.parse_trinkgeld({"action": "CASH_ONLY", "partner": None}) == {
        "tipping_method": "CASH_ONLY"
    }
    unsafe = {"action": "PARTNER", "partner": {"tippingUrl": "javascript:alert(1)"}}
    assert "tipping_url" not in api.parse_trinkgeld(unsafe)
    assert api.parse_trinkgeld([]) is None


def test_parse_articles():
    items = [
        {"lineItemType": "PRODUCT", "productId": "1", "title": "Testmilch", "quantity": 2, "price": 119, "totalPrice": 238},
        {"lineItemType": "PRODUCT", "productId": "2", "title": "Testbrot", "totalPrice": 299},
        {"lineItemType": "FEE", "title": "Liefergebühr", "totalPrice": 390},
    ]
    detail = {"data": {"orderDetails": {"subOrders": [{"lineItems": items}, {}]}}}
    assert api.parse_articles(detail) == [
        {"name": "Testmilch", "quantity": 2, "price": 1.19, "total": 2.38},
        {"name": "Testbrot", "quantity": 1, "price": None, "total": 2.99},
    ]
    assert api.parse_articles(None) is None
