"""Tests in einem Test-Home-Assistant. Ohne das HA-Testpaket übersprungen."""
import base64
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.rewe_lieferung import api, config_flow
from custom_components.rewe_lieferung.const import DOMAIN

LOGIN = {"email": "a@example.com", "password": "geheim"}


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    """HA soll custom_components/ laden."""


def make_certificate(folder: Path, name: str, password: bytes | None = None):
    """Erzeugt ein selbstsigniertes Wegwerf-Zertifikat, gibt (cert, key) zurück."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    encryption = (
        serialization.BestAvailableEncryption(password)
        if password
        else serialization.NoEncryption()
    )
    cert_path, key_path = folder / f"{name}-cert.pem", folder / f"{name}-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption
        )
    )
    return cert_path, key_path


@pytest.fixture(autouse=True)
def pem_files(hass, tmp_path):
    """Eigener Konfigurationsordner und erfundene PEM-Texte zum Einfügen."""
    hass.config.config_dir = str(tmp_path)
    files = {}
    for name, password in (("a", None), ("b", None), ("geheim", b"x")):
        cert, key = make_certificate(tmp_path, name, password)
        files |= {f"{name}-cert": cert, f"{name}-key": key}
    return files


def pem(files, name: str) -> str:
    return files[name].read_text()


def make_tokens(sub="konto-1"):
    payload = json.dumps({"exp": time.time() + 3600, "sub": sub}).encode()
    token = "h." + base64.urlsafe_b64encode(payload).rstrip(b"=").decode() + ".s"
    return {"access_token": token, "refresh_token": "r-" + sub}


def patch_api(status="open"):
    sub = {
        "isOpen": True,
        "status": status,
        "timeSlot": {"firstSlotDate": "203001021400", "lastSlotDate": "203001021600"},
    }
    history = {
        "data": {"orderHistory": {"orders": [{"orderId": "T-1", "subOrders": [sub]}]}}
    }
    return patch.multiple(
        api.ReweClient,
        async_orders_history=AsyncMock(return_value=history),
        async_order_detail=AsyncMock(
            return_value={"data": {"orderDetails": {"subOrders": [sub]}}}
        ),
        async_wannkommt=AsyncMock(
            return_value={
                "customersBeforeMe": 3,
                "expectedArrivalIntervalStart": "2030-01-02T14:10:00+01:00",
                "expectedArrivalIntervalEnd": "2030-01-02T14:30:00+01:00",
            }
        ),
    )


def make_entry(hass, pem_files):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="REWE Lieferung",
        version=2,
        unique_id="konto-1",
        data={
            "zip_code": "12345",
            "cert_path": str(pem_files["a-cert"]),
            "key_path": str(pem_files["a-key"]),
            **make_tokens(),
        },
    )
    entry.add_to_hass(hass)
    return entry


def patch_login(**kwargs):
    return patch.object(api.ReweLoginSession, "async_start", AsyncMock(**kwargs))


async def start_flow(hass, files, cert="a-cert", key="a-key"):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {"zip_code": "12345", "cert_pem": pem(files, cert), "key_pem": pem(files, key)},
    )


async def test_setup_creates_sensors(hass, pem_files):
    await hass.config.async_set_time_zone("Europe/Berlin")
    with patch_api("inDelivery"):
        flow = await start_flow(hass, pem_files)
        with patch_login(return_value=make_tokens()):
            result = await hass.config_entries.flow.async_configure(
                flow["flow_id"], LOGIN
            )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "password" not in result["data"]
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


async def test_detail_sensors_unknown_before_tracking(hass, pem_files):
    entry = make_entry(hass, pem_files)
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


async def test_expired_session_in_code_step_returns_to_login(hass, pem_files, caplog):
    flow = await start_flow(hass, pem_files)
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


async def test_abort_closes_login_session(hass, pem_files):
    flow = await start_flow(hass, pem_files)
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
async def test_reauth_checks_account(hass, pem_files, account, reason):
    entry = make_entry(hass, pem_files)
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


async def test_uploaded_certificate_is_stored_and_removed(hass, pem_files):
    with patch_api():
        flow = await start_flow(hass, pem_files)
        with patch_login(return_value=make_tokens()):
            result = await hass.config_entries.flow.async_configure(
                flow["flow_id"], LOGIN
            )
        await hass.async_block_till_done()
        entry = result["result"]
        cert, key = Path(entry.data["cert_path"]), Path(entry.data["key_path"])
        assert cert.read_bytes() == pem_files["a-cert"].read_bytes()
        assert key.read_bytes() == pem_files["a-key"].read_bytes()
        assert key.stat().st_mode & 0o077 == 0
        await hass.config_entries.async_remove(entry.entry_id)
    assert not cert.parent.exists()


async def test_removing_entry_keeps_own_files(hass, pem_files):
    entry = make_entry(hass, pem_files)
    await hass.config_entries.async_remove(entry.entry_id)
    assert pem_files["a-cert"].exists()


@pytest.mark.parametrize(
    ("cert", "key", "error"),
    [
        ("a-cert", "b-key", "cert_invalid"),
        ("geheim-cert", "geheim-key", "cert_invalid"),
        ("a-key", "a-cert", "cert_invalid"),
    ],
)
async def test_unusable_certificate_is_rejected(hass, pem_files, cert, key, error):
    result = await start_flow(hass, pem_files, cert, key)
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": error}


async def test_pasted_garbage_is_rejected(hass, pem_files):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {"zip_code": "12345", "cert_pem": "kein PEM", "key_pem": "auch nicht"},
    )
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "cert_invalid"}


async def test_leading_bag_attributes_line_is_tolerated(hass, pem_files):
    with patch_api():
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        user = await hass.config_entries.flow.async_configure(
            flow["flow_id"],
            {
                "zip_code": "12345",
                "cert_pem": "Bag Attributes\n" + pem(pem_files, "a-cert"),
                "key_pem": pem(pem_files, "a-key"),
            },
        )
        assert user["step_id"] == "auth"
        with patch_login(return_value=make_tokens()):
            result = await hass.config_entries.flow.async_configure(
                flow["flow_id"], LOGIN
            )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
