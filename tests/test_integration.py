"""Tests in einem Test-Home-Assistant. Ohne das HA-Testpaket übersprungen."""
import base64
import json
import ssl
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.rewe_lieferung import api
from custom_components.rewe_lieferung.const import CERT_DIRNAME, DOMAIN

LOGIN = {"email": "a@example.com", "password": "geheim"}
CERT_DIR = Path(__file__).parents[1] / "custom_components" / "rewe_lieferung" / CERT_DIRNAME


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    """HA soll custom_components/ laden."""


def make_tokens(sub="konto-1"):
    payload = json.dumps({"exp": time.time() + 3600, "sub": sub}).encode()
    token = "h." + base64.urlsafe_b64encode(payload).rstrip(b"=").decode() + ".s"
    return {"access_token": token, "refresh_token": "r-" + sub}


def _order(order_id, is_open, status, first, last):
    return {
        "orderId": order_id,
        "subOrders": [
            {
                "isOpen": is_open,
                "status": status,
                "timeSlot": {"firstSlotDate": first, "lastSlotDate": last},
            }
        ],
    }


def patch_api(status="open", orders=None):
    if orders is None:
        orders = [_order("T-1", True, status, "203001021400", "203001021600")]
    history = {"data": {"orderHistory": {"orders": orders}}}
    subs = {o["orderId"]: o["subOrders"][0] for o in orders}

    async def detail(self, order_id):
        return {"data": {"orderDetails": {"subOrders": [subs[order_id]]}}}

    return patch.multiple(
        api.ReweClient,
        async_orders_history=AsyncMock(return_value=history),
        async_order_detail=detail,
        async_trinkgeld=AsyncMock(
            return_value={
                "tipping_method": "PARTNER",
                "tipping_partner": "Tippie",
                "tipping_url": "https://example.com/pay/1",
            }
        ),
        async_wannkommt=AsyncMock(
            return_value={
                "customersBeforeMe": 3,
                "expectedArrivalIntervalStart": "2030-01-02T14:10:00+01:00",
                "expectedArrivalIntervalEnd": "2030-01-02T14:30:00+01:00",
            }
        ),
    )


def make_entry(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="REWE Lieferung",
        version=2,
        unique_id="konto-1",
        data={"zip_code": "12345", **make_tokens()},
    )
    entry.add_to_hass(hass)
    return entry


def patch_login(**kwargs):
    return patch.object(api.ReweLoginSession, "async_start", AsyncMock(**kwargs))


async def start_flow(hass):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"zip_code": "12345"}
    )


def test_bundled_certificate_loads():
    """Das beigelegte Zertifikat muss ohne Passwort als Client-Zertifikat laden."""
    cert, key = CERT_DIR / "cert.pem", CERT_DIR / "key.pem"
    assert cert.is_file() and key.is_file()
    ctx = ssl.create_default_context()
    ctx.load_cert_chain(str(cert), str(key), password="")
    assert (CERT_DIR / "LICENSE").is_file()  # BSD-3-Attribution liegt bei


async def test_setup_creates_sensors(hass):
    await hass.config.async_set_time_zone("Europe/Berlin")
    with patch_api("inDelivery"):
        flow = await start_flow(hass)
        with patch_login(return_value=make_tokens()):
            result = await hass.config_entries.flow.async_configure(
                flow["flow_id"], LOGIN
            )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "password" not in result["data"]
    assert "cert_path" not in result["data"]  # Zertifikat ist beigelegt
    prefix = "sensor.rewe_lieferung_"
    assert hass.states.get(prefix + "status").state == "Unterwegs"
    assert hass.states.get(prefix + "kund_innen_vor_mir").state == "3"
    for name, utc in (
        ("lieferfenster_start", "13:00"),
        ("lieferfenster_ende", "15:00"),
        ("erwartete_ankunft_start", "13:10"),
        ("erwartete_ankunft_ende", "13:30"),
    ):
        assert hass.states.get(prefix + name).state == f"2030-01-02T{utc}:00+00:00"


async def test_detail_sensors_unknown_before_tracking(hass):
    entry = make_entry(hass)
    with patch_api("open"):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get("sensor.rewe_lieferung_status").state == "Bestellt"
    assert hass.states.get("sensor.rewe_lieferung_kund_innen_vor_mir").state == "unknown"


async def test_old_entry_shows_notice_and_stays_untouched(hass):
    data = {"zip_code": "12345", "webhook_id": "abc"}
    entry = MockConfigEntry(domain=DOMAIN, version=1, data=data)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.MIGRATION_ERROR
    assert (entry.version, dict(entry.data)) == (1, data)
    notices = hass.data["persistent_notification"]
    assert f"{DOMAIN}_{entry.entry_id}_migrate" in notices


async def test_expired_session_in_code_step_returns_to_login(hass, caplog):
    flow = await start_flow(hass)
    with patch_login(side_effect=api.ReweSecondFactorRequired):
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], LOGIN)
    assert result["step_id"] == "code"
    with patch.object(
        api.ReweLoginSession,
        "async_submit_code",
        AsyncMock(side_effect=api.ReweSessionExpired),
    ):
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"code": "1"}
        )
    assert result["step_id"] == "auth"
    assert result["errors"] == {"base": "session_expired"}
    assert "aiohttp session" not in caplog.text


async def test_abort_closes_login_session(hass):
    flow = await start_flow(hass)
    with patch_login(side_effect=api.ReweSecondFactorRequired):
        await hass.config_entries.flow.async_configure(flow["flow_id"], LOGIN)
    session = hass.config_entries.flow._progress[flow["flow_id"]]._http
    assert not session.closed
    hass.config_entries.flow.async_abort(flow["flow_id"])
    assert session.closed


@pytest.mark.parametrize(
    ("account", "reason"),
    [("konto-1", "reauth_successful"), ("konto-2", "wrong_account")],
)
async def test_reauth_checks_account(hass, account, reason):
    entry = make_entry(hass)
    before = dict(entry.data)
    new = {**make_tokens(account), "refresh_token": "neu"}
    with patch_api():
        flow = await entry.start_reauth_flow(hass)
        with patch_login(return_value=new):
            result = await hass.config_entries.flow.async_configure(
                flow["flow_id"], LOGIN
            )
        await hass.async_block_till_done()
    assert result["reason"] == reason
    if account == "konto-1":
        assert entry.data["refresh_token"] == "neu"
    else:
        assert dict(entry.data) == before


async def test_shows_last_order_when_none_upcoming(hass):
    """Ohne anstehende Lieferung wird die zuletzt gelieferte Bestellung gezeigt."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    orders = [
        _order("alt", False, "delivered", "202506010800", "202506011000"),
        _order("neu", False, "delivered", "202512200800", "202512201000"),
    ]
    entry = make_entry(hass)
    with patch_api(orders=orders):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    status = hass.states.get("sensor.rewe_lieferung_status")
    assert status.state == "Geliefert"
    assert status.attributes["order_id"] == "neu"  # die jüngste
    assert status.attributes["upcoming"] is False
    assert status.attributes["open_orders"] == 0
    assert status.attributes["tipping_url"] == "https://example.com/pay/1"
    assert (
        hass.states.get("sensor.rewe_lieferung_lieferfenster_start").state
        == "2025-12-20T07:00:00+00:00"
    )


async def test_upcoming_order_takes_priority_over_last(hass):
    orders = [
        _order("geliefert", False, "delivered", "202512200800", "202512201000"),
        _order("offen", True, "inPicking", "203001050800", "203001051000"),
    ]
    entry = make_entry(hass)
    with patch_api(orders=orders):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    status = hass.states.get("sensor.rewe_lieferung_status")
    assert status.state == "Wird gepackt"
    assert status.attributes["order_id"] == "offen"
    assert status.attributes["upcoming"] is True
    assert "tipping_url" not in status.attributes  # erst ab "Unterwegs"


async def test_articles_of_current_order(hass):
    order = _order("offen", True, "open", "203001050800", "203001051000")
    order["subOrders"][0]["lineItems"] = [
        {"productId": "1", "title": "Testmilch", "quantity": 2, "price": 119, "totalPrice": 238},
        {"productId": "2", "title": "Testbrot", "quantity": 1, "price": 299, "totalPrice": 299},
    ]
    entry = make_entry(hass)
    with patch_api(orders=[order]):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    artikel = hass.states.get("sensor.rewe_lieferung_artikel")
    assert artikel.state == "3"
    assert artikel.attributes["order_id"] == "offen"
    assert artikel.attributes["articles"][0]["name"] == "Testmilch"
    assert "articles" in artikel.state_info["unrecorded_attributes"]
    assert "articles" not in hass.states.get("sensor.rewe_lieferung_status").attributes


async def test_no_delivery_when_history_empty(hass):
    entry = make_entry(hass)
    with patch_api(orders=[]):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get("sensor.rewe_lieferung_status").state == "Keine Lieferung"
