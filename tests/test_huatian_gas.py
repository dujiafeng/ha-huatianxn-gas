"""Offline unit tests for the 华天新能燃气费统计 integration.

Run with::

    python -m unittest discover -s tests -v

Home Assistant modules are stubbed so the tests run without an HA install.
"""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import types
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "custom_components"))

# ----------------------------------------------------------------- HA stubs
ha = types.ModuleType("homeassistant")
ha_core = types.ModuleType("homeassistant.core")
ha_core.HomeAssistant = object  # type: ignore[attr-defined]
ha_config_entries = types.ModuleType("homeassistant.config_entries")
ha_config_entries.ConfigEntry = object  # type: ignore[attr-defined]
ha_helpers = types.ModuleType("homeassistant.helpers")
ha_helpers.__path__ = []  # type: ignore[attr-defined]
ha.__path__ = []  # type: ignore[attr-defined]
ha_aiohttp = types.ModuleType("homeassistant.helpers.aiohttp_client")
ha_aiohttp.async_get_clientsession = lambda hass: None  # type: ignore[attr-defined]
ha_uc = types.ModuleType("homeassistant.helpers.update_coordinator")


class DataUpdateCoordinator:  # minimal stand-in
    def __class_getitem__(cls, item):
        return cls

    def __init__(self, hass, logger, name, update_interval):
        self.data: dict[str, Any] | None = None
        self.update_interval = update_interval


class UpdateFailed(Exception):
    pass


ha_uc.DataUpdateCoordinator = DataUpdateCoordinator  # type: ignore[attr-defined]
ha_uc.UpdateFailed = UpdateFailed  # type: ignore[attr-defined]
sys.modules.update(
    {
        "homeassistant": ha,
        "homeassistant.core": ha_core,
        "homeassistant.config_entries": ha_config_entries,
        "homeassistant.helpers": ha_helpers,
        "homeassistant.helpers.aiohttp_client": ha_aiohttp,
        "homeassistant.helpers.update_coordinator": ha_uc,
    }
)

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import padding, rsa  # noqa: E402
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes  # noqa: E402
from cryptography.hazmat.primitives.padding import PKCS7  # noqa: E402

from huatian_gas.api import HuatianGasApiClient  # noqa: E402
from huatian_gas.coordinator import (  # noqa: E402
    HuatianGasDataCoordinator,
    _month_readings,
    _owe_records,
    to_number,
)


def _simulate_server(envelope: dict[str, str], server_priv, client_pub) -> dict[str, str]:
    """Decrypt a client envelope and produce an encrypted response envelope."""
    aes_key = server_priv.decrypt(base64.b64decode(envelope["key"]), padding.PKCS1v15()).decode()
    dec = Cipher(algorithms.AES(aes_key.encode()), modes.ECB()).decryptor()
    padded = dec.update(base64.b64decode(envelope["data"])) + dec.finalize()
    unpadder = PKCS7(algorithms.AES.block_size).unpadder()
    plain = unpadder.update(padded) + unpadder.finalize()
    request_json = json.loads(plain.decode())

    resp_aes_key = "".join("abcdefghijklmnop" for _ in range(1))[:16]
    padder = PKCS7(algorithms.AES.block_size).padder()
    resp_bytes = json.dumps({"echo": request_json}, ensure_ascii=False).encode()
    padded_resp = padder.update(resp_bytes) + padder.finalize()
    enc = Cipher(algorithms.AES(resp_aes_key.encode()), modes.ECB()).encryptor()
    ct = enc.update(padded_resp) + enc.finalize()
    enc_key = client_pub.encrypt(resp_aes_key.encode(), padding.PKCS1v15())
    return {
        "key": base64.b64encode(enc_key).decode(),
        "data": base64.b64encode(ct).decode(),
    }


class TestCryptoTransport(unittest.TestCase):
    def test_request_and_response_envelope_roundtrip(self) -> None:
        client = HuatianGasApiClient(session=None)  # type: ignore[arg-type]
        client._ensure_keypair()

        server_priv = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        server_der = server_priv.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        client._server_pub = serialization.load_der_public_key(server_der)
        client._secret = "test-secret"

        envelope = client._wrap_request({"consNo": "3000000008123456", "pageNo": 1})
        self.assertIn("key", envelope)
        self.assertIn("data", envelope)
        self.assertNotIn("consNo", json.dumps(envelope))

        response = _simulate_server(
            envelope, server_priv, client._private_key.public_key()
        )
        unwrapped = client._unwrap(response)
        self.assertEqual(unwrapped["echo"]["consNo"], "3000000008123456")

    def test_plaintext_response_unchanged(self) -> None:
        client = HuatianGasApiClient(session=None)  # type: ignore[arg-type]
        payload = {"success": True, "obj": [{"id": "1"}]}
        self.assertEqual(client._unwrap(payload), payload)

    def test_headers(self) -> None:
        client = HuatianGasApiClient(
            session=None,  # type: ignore[arg-type]
            token="jwt-token",
            secret="header-secret",
            busy_token="busy_token:uuid",
        )
        headers = client._headers()
        self.assertEqual(headers["part"], "WECHAT")
        self.assertEqual(headers["domainId"], "3000000008")
        self.assertEqual(headers["token"], "jwt-token")
        self.assertEqual(headers["secret"], "header-secret")
        self.assertEqual(headers["busyToken"], "busy_token:uuid")


class TestLogin(unittest.TestCase):
    def test_password_login_extracts_token(self) -> None:
        client = HuatianGasApiClient(
            session=None,  # type: ignore[arg-type]
            auth_mode="password",
            mobile="13800000000",
            password="secret",
        )
        recorded: list[tuple[str, dict]] = []

        async def fake_post(path: str, payload: dict) -> Any:
            recorded.append((path, payload))
            if path == "/login/doLoginByPwd":
                return {"success": True, "obj": {"token": "session.jwt.value"}}
            if path == "/app/busyToken":
                return {"success": True, "obj": "busy_token:123"}
            return {"success": True, "obj": {}}

        client._post = fake_post  # type: ignore[method-assign]
        client._registered = True
        client._server_pub = object()  # type: ignore[assignment]
        asyncio.run(client.login())
        self.assertEqual(client._token, "session.jwt.value")
        self.assertEqual(client._busy_token, "busy_token:123")
        self.assertEqual(recorded[0][1], {"mobile": "13800000000", "password": "secret"})


class TestCoordinatorParsing(unittest.TestCase):
    def setUp(self) -> None:
        self.coordinator = HuatianGasDataCoordinator(
            hass=None,  # type: ignore[arg-type]
            config={"cons_no": "3000000008123456", "scan_interval": 1440, "session": None},
        )

        async def account():
            return {
                "userName": "张三",
                "gasAddress": "示例路 1 号",
                "presBalance": 128.5,
            }

        async def arrearage():
            return {
                "balance": 128.5,
                "qfje": 86.0,
                "oweFeeRecordList": [
                    {"ny": "202610", "byyl": 12, "bysf": 30.0, "byys": 32.0},
                    {"ny": "202611", "byyl": 18, "bysf": 45.0, "byys": 54.0},
                ],
            }

        async def readings():
            return {
                "list": [
                    {"ym": "202609", "thisNum": 100, "gasAmount": 15},
                    {"ym": "202610", "thisNum": 112, "gasAmount": 12},
                    {"ym": "202611", "thisNum": 130, "gasAmount": 18, "thisYmd": "2026-11-28"},
                ]
            }

        async def payments():
            return [
                {"paymentDateD": "2026-11-05", "paymentAmount": 50.0, "yearMonth": "202610"},
                {"paymentDateD": "2026-10-05", "paymentAmount": 40.0, "yearMonth": "202609"},
            ]

        async def fee_record():
            return {}

        self.coordinator.api.get_account_info = account  # type: ignore[method-assign]
        self.coordinator.api.get_arrearage = arrearage  # type: ignore[method-assign]
        self.coordinator.api.get_meter_readings = readings  # type: ignore[method-assign]
        self.coordinator.api.get_payment_list = payments  # type: ignore[method-assign]
        self.coordinator.api.get_fee_record = fee_record  # type: ignore[method-assign]

    def test_full_snapshot(self) -> None:
        data = asyncio.run(self.coordinator._async_update_data())
        self.assertEqual(data["balance"], 128.5)
        self.assertEqual(data["pres_balance"], 128.5)
        self.assertEqual(data["owe"], 86.0)
        self.assertEqual(data["period_usage"], 18)
        self.assertEqual(data["period_fee"], 54.0)
        self.assertEqual(data["period_month"], "202611")
        self.assertEqual(data["last_reading"], 130)
        self.assertEqual(data["previous_reading"], 112)
        self.assertEqual(data["usage_mom_change"], 6)
        self.assertEqual(data["paid_amount"], 50.0)
        self.assertEqual(data["unpaid_periods"], 2)
        self.assertEqual(data["unpaid_usage_total"], 30)
        self.assertEqual(data["unpaid_fee_total"], 86.0)
        self.assertEqual(data["usage_12m_total"], 45)
        self.assertEqual(data["usage_12m_average"], 15)
        self.assertEqual(data["paid_12m_total"], 90.0)
        self.assertEqual(data["user_name"], "张三")
        self.assertEqual(data["address"], "示例路 1 号")
        self.assertEqual(data["_matched"]["balance"], "arrearage.balance")
        self.assertEqual(data["_matched"]["period_usage"], "readings[-1].gasAmount")

    def test_helpers(self) -> None:
        self.assertEqual(to_number("1,234.5元"), 1234.5)
        self.assertIsNone(to_number(True))
        rows = _month_readings([{"ym": "202611", "gasAmount": 5}, {"ym": "202610", "gasAmount": 3}])
        self.assertEqual([r["ym"] for r in rows], ["202610", "202611"])
        bills = _owe_records({"oweFeeRecordList": [{"ny": "202611"}, {"ny": "202610"}]})
        self.assertEqual([b["ny"] for b in bills], ["202610", "202611"])


if __name__ == "__main__":
    unittest.main()
