"""Async API client for 华天新能微网厅 (wx.huatianxn.qjcode.com).

The H5 client uses the shared qjcode "微网厅" transport, verified against the
live server:

1. ``POST /api/sec/serverKey`` (plaintext body ``{"key": <client RSA-1024
   public key base64 DER>, "data": ""}``) returns
   ``obj = {"key": <headerSecret>, "data": <server RSA-1024 public key>}``.
   ``headerSecret`` is sent back in the ``secret`` header.
2. All other API requests wrap their JSON body in ``{"key", "data"}``:
   * a random 16-char alphanumeric AES key encrypts the JSON payload with
     AES-128-ECB / PKCS7, base64 -> ``data``;
   * the AES key is encrypted with the server RSA public key (PKCS#1 v1.5),
     base64 -> ``key``.
3. Responses are either plaintext JSON or an encrypted envelope
   ``{"key", "data"}``: ``key`` (RSA-encrypted with *our* public key) is
   decrypted with our private key to recover the AES key, then ``data`` is
   AES-128-ECB / PKCS7 decrypted.
4. Login yields a session ``token`` (stored as ``wt_token`` in the browser),
   sent in the ``token`` header together with ``part``, ``secret``,
   ``busyToken``, ``openId``, ``domainId`` and ``fromDomainId``.
"""

from __future__ import annotations

import base64
import json
import logging
import random
import string
from datetime import date
from typing import Any

import aiohttp
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

from .const import DEFAULT_BASE_URL, DEFAULT_DOMAIN_ID, DOMAIN, PART

_LOGGER = logging.getLogger(__name__)

_ALNUM = string.ascii_uppercase + string.ascii_lowercase + string.digits
_NO_ENCRYPT_PATHS = ("/sec/serverKey", "/app/busyToken")

# Endpoints used by the gas bill / meter-reading pages of the H5 client.
PATHS = {
    "server_key": "/sec/serverKey",
    "busy_token": "/app/busyToken",
    "login_pwd": "/login/doLoginByPwd",
    "login_alt": "/login/dologin",
    "accounts": "/gascard/getCarData",
    "account_info": "/micro/bill/accountInfo",
    "arrearage": "/micro/bill/arrearage",
    "meter_readings": "/micro/readMeter/mrInfo",
    "payment_record": "/micro/bill/payMentRecord",
    "gasfee_pay_record": "/gasfee/payRecord",
    "fee_record": "/micro/bill/feeRecord",
}


class HuatianGasError(Exception):
    """Base error for the 华天新能 client."""


class HuatianGasAuthError(HuatianGasError):
    """Raised when login or token validation fails."""


def _load_public_key(text: str) -> rsa.RSAPublicKey:
    """Load an RSA public key from base64 DER (SPKI) or PEM."""
    raw = (text or "").strip()
    if not raw:
        raise HuatianGasError("服务端公钥为空")
    if "-----BEGIN" in raw:
        return serialization.load_pem_public_key(raw.encode())  # type: ignore[return-value]
    der = base64.b64decode(raw)
    try:
        return serialization.load_der_public_key(der)  # type: ignore[return-value]
    except Exception:  # noqa: BLE001
        return serialization.load_pem_public_key(
            ("-----BEGIN PUBLIC KEY-----\n" + raw + "\n-----END PUBLIC KEY-----").encode()
        )  # type: ignore[return-value]


class HuatianGasApiClient:
    """Async client implementing the qjcode H5 RSA/AES transport."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str = DEFAULT_BASE_URL,
        cons_no: str = "",
        auth_mode: str = "password",
        mobile: str = "",
        password: str = "",
        token: str | None = None,
        secret: str | None = None,
        private_key: str | None = None,
        busy_token: str | None = None,
        cookie: str | None = None,
        domain_id: str = DEFAULT_DOMAIN_ID,
    ) -> None:
        self._session = session
        self._base = base_url.rstrip("/")
        self._api = f"{self._base}/api"
        self.cons_no = cons_no
        self._auth_mode = auth_mode
        self._mobile = mobile
        self._password = password
        self._domain_id = str(domain_id or DEFAULT_DOMAIN_ID)
        self._cookie = cookie or None
        self._token: str | None = token or None
        self._secret: str | None = secret or None
        self._busy_token: str | None = busy_token or None

        self._private_key: rsa.RSAPrivateKey | None = None
        self._public_b64: str | None = None
        self._server_pub: rsa.RSAPublicKey | None = None
        self._registered = False
        if private_key:
            self._load_private_key(private_key)

    # ------------------------------------------------------------------ crypto
    def _load_private_key(self, pem: str) -> None:
        try:
            self._private_key = serialization.load_pem_private_key(
                pem.encode(), password=None
            )  # type: ignore[assignment]
        except Exception as err:  # noqa: BLE001
            raise HuatianGasAuthError(f"导入的 RSA 私钥无效: {err}") from err
        der = self._private_key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        self._public_b64 = base64.b64encode(der).decode()

    def _ensure_keypair(self) -> None:
        if self._private_key is not None:
            return
        self._private_key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        der = self._private_key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        self._public_b64 = base64.b64encode(der).decode()

    def _rsa_decrypt(self, value_b64: str) -> str:
        if self._private_key is None:
            raise HuatianGasError("尚未生成 RSA 私钥")
        raw = base64.b64decode(value_b64)
        return self._private_key.decrypt(raw, padding.PKCS1v15()).decode("utf-8")

    def _aes_decrypt(self, value_b64: str, key_str: str) -> str:
        raw = base64.b64decode(value_b64)
        decryptor = Cipher(algorithms.AES(key_str.encode()), modes.ECB()).decryptor()
        padded = decryptor.update(raw) + decryptor.finalize()
        unpadder = PKCS7(algorithms.AES.block_size).unpadder()
        return (unpadder.update(padded) + unpadder.finalize()).decode("utf-8", errors="replace")

    def _wrap_request(self, payload: dict[str, Any]) -> dict[str, str]:
        """Encrypt a request body into ``{"key", "data"}`` with the server key."""
        if self._server_pub is None:
            raise HuatianGasError("尚未获取服务端 RSA 公钥")
        aes_key = "".join(random.choice(_ALNUM) for _ in range(16))
        plain = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        padder = PKCS7(algorithms.AES.block_size).padder()
        padded = padder.update(plain) + padder.finalize()
        encryptor = Cipher(algorithms.AES(aes_key.encode()), modes.ECB()).encryptor()
        ct = encryptor.update(padded) + encryptor.finalize()
        enc_key = self._server_pub.encrypt(aes_key.encode(), padding.PKCS1v15())
        return {
            "key": base64.b64encode(enc_key).decode(),
            "data": base64.b64encode(ct).decode(),
        }

    def _unwrap(self, payload: Any) -> Any:
        """Decrypt an ``{key, data}`` envelope if present, else return as-is."""
        if (
            isinstance(payload, dict)
            and isinstance(payload.get("key"), str)
            and isinstance(payload.get("data"), str)
            and payload.get("success") is not False
        ):
            try:
                aes_key = self._rsa_decrypt(payload["key"])
                plain = self._aes_decrypt(payload["data"], aes_key)
                return json.loads(plain)
            except Exception as err:  # noqa: BLE001
                raise HuatianGasError(f"响应解密失败: {err}") from err
        return payload

    # -------------------------------------------------------------------- http
    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json; charset=utf-8",
            "Origin": self._base,
            "Referer": f"{self._base}/page/",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
            ),
            "part": PART,
            "domainId": self._domain_id,
            "fromDomainId": self._domain_id,
            "openId": "null",
            "token": self._token or "null",
            "secret": self._secret or "",
        }
        if self._busy_token:
            headers["busyToken"] = self._busy_token
        if self._cookie:
            headers["Cookie"] = self._cookie
        return headers

    async def _raw_post(self, path: str, body: dict[str, Any]) -> Any:
        url = f"{self._api}{path}"
        try:
            async with self._session.post(
                url, headers=self._headers(), data=json.dumps(body, ensure_ascii=False)
            ) as resp:
                text = await resp.text()
        except aiohttp.ClientError as err:
            raise HuatianGasError(f"{path} 网络错误: {err}") from err
        if resp.status != 200:
            raise HuatianGasError(f"{path} HTTP {resp.status}: {text[:200]}")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as err:
            raise HuatianGasError(f"{path} 非 JSON 响应: {text[:200]}") from err
        return self._unwrap(data)

    async def _post(self, path: str, payload: dict[str, Any]) -> Any:
        """Send a request, encrypting the body for non-public endpoints."""
        if path.startswith(_NO_ENCRYPT_PATHS):
            return await self._raw_post(path, payload)
        await self._ensure_registered()
        return await self._raw_post(path, self._wrap_request(payload))

    # -------------------------------------------------------------------- auth
    async def _ensure_registered(self) -> None:
        """Perform the serverKey handshake once; capture secret + server pubkey."""
        if self._registered and self._server_pub is not None:
            return
        self._ensure_keypair()
        resp = await self._raw_post(
            PATHS["server_key"], {"key": self._public_b64, "data": ""}
        )
        obj = resp.get("obj") if isinstance(resp, dict) else None
        if not isinstance(obj, dict) or not obj.get("key") or not obj.get("data"):
            raise HuatianGasAuthError(f"serverKey 握手异常: {str(resp)[:300]}")
        # When a user imports a browser session, their `secret` belongs to the
        # browser's own keypair. We always adopt the secret tied to our newly
        # generated keypair so we can decrypt responses ourselves.
        self._secret = str(obj["key"])
        self._server_pub = _load_public_key(str(obj["data"]))
        self._registered = True
        _LOGGER.debug("%s: serverKey handshake complete", DOMAIN)

    async def _refresh_busy_token(self) -> None:
        try:
            resp = await self._post(PATHS["busy_token"], {})
            obj = resp.get("obj") if isinstance(resp, dict) else None
            if isinstance(obj, str) and obj:
                self._busy_token = obj
        except HuatianGasError:
            pass

    async def login(self) -> None:
        """Obtain a session token (password mode) or validate an imported token."""
        if self._auth_mode == "token":
            if not self._token:
                raise HuatianGasAuthError("token 模式需要提供有效的 token")
            await self._ensure_registered()
            await self._refresh_busy_token()
            return

        await self._ensure_registered()
        last_msg = ""
        for path in (PATHS["login_pwd"], PATHS["login_alt"]):
            try:
                resp = await self._post(path, {"mobile": self._mobile, "password": self._password})
            except HuatianGasError as err:
                last_msg = str(err)
                continue
            if isinstance(resp, dict) and resp.get("success", False):
                token = _find_token(resp.get("obj"))
                if token:
                    self._token = token
                    await self._refresh_busy_token()
                    _LOGGER.debug("%s: login ok", DOMAIN)
                    return
                last_msg = f"{path} 登录成功但未返回 token"
            elif isinstance(resp, dict):
                last_msg = str(resp.get("msg") or resp.get("code") or resp)
            else:
                last_msg = str(resp)
        raise HuatianGasAuthError(f"登录失败: {last_msg}")

    async def ensure_login(self) -> None:
        if self._token is None:
            await self.login()

    def _reset_session(self) -> None:
        self._token = None
        self._registered = False
        self._server_pub = None

    async def _fetch(self, path: str, payload: dict[str, Any]) -> Any:
        await self.ensure_login()
        resp = await self._post(path, payload)
        if (
            isinstance(resp, dict)
            and resp.get("success") is False
            and self._auth_mode == "password"
            and _looks_like_auth_error(resp)
        ):
            self._reset_session()
            await self.login()
            resp = await self._post(path, payload)
        return _obj_of(resp)

    # -------------------------------------------------------------------- data
    async def get_account_list(self) -> list[dict[str, Any]]:
        """Return gas accounts bound to the logged-in user."""
        payload = await self._fetch(PATHS["accounts"], {"pageNo": 1, "pageSize": 1000})
        accounts: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in _record_list(payload):
            cons_no = _pick_account_value(row, ("consNo", "consno", "consId", "cons_id", "cardNo"))
            if cons_no in (None, ""):
                continue
            cons_no = str(cons_no)
            if cons_no in seen:
                continue
            seen.add(cons_no)
            account = dict(row)
            account["consNo"] = cons_no
            accounts.append(account)
        accounts.sort(key=lambda item: (item.get("isOften") != 1, str(item.get("consNo", ""))))
        return accounts

    async def get_account_info(self) -> Any:
        await self.ensure_login()
        return await self._fetch(PATHS["account_info"], {"consNo": self.cons_no})

    async def get_arrearage(self) -> Any:
        await self.ensure_login()
        return await self._fetch(PATHS["arrearage"], {"consNo": self.cons_no})

    async def get_meter_readings(self, months: int = 12) -> Any:
        end = date.today()
        start = _months_ago(end, months)
        return await self._fetch(
            PATHS["meter_readings"],
            {
                "consNo": self.cons_no,
                "startYm": start.strftime("%Y-%m"),
                "endYm": end.strftime("%Y-%m"),
                "pageSize": max(months * 2, 24),
            },
        )

    async def get_payment_list(self, months: int = 12) -> Any:
        """Try known payment-history endpoints; return the first usable payload."""
        await self.ensure_login()
        base = {"consNo": self.cons_no, "pageNo": 1, "pageSize": max(months * 3, 36)}
        errors: list[str] = []
        for path in (PATHS["payment_record"], PATHS["gasfee_pay_record"], PATHS["fee_record"]):
            payload = {"pageSize": base["pageSize"]}
            if path == PATHS["gasfee_pay_record"]:
                payload = {"consNo": self.cons_no, "pageNo": 1, "pageSize": base["pageSize"]}
            elif path == PATHS["payment_record"]:
                payload = base
            else:
                end = date.today()
                start = _months_ago(end, months)
                payload = {
                    "consNo": self.cons_no,
                    "pageNo": 1,
                    "pageSize": base["pageSize"],
                    "beginTime": start.strftime("%Y-%m-%d"),
                    "endTime": end.strftime("%Y-%m-%d"),
                }
            try:
                resp = await self._post(path, payload)
            except HuatianGasError as err:
                errors.append(f"{path}: {err}")
                continue
            obj = _obj_of(resp)
            if isinstance(resp, dict) and resp.get("success") is False:
                errors.append(f"{path}: {resp.get('msg') or resp.get('code')}")
                continue
            if obj not in (None, "", [], {}):
                return obj
        raise HuatianGasError("缴费记录接口均不可用: " + "; ".join(errors))

    async def get_fee_record(self) -> Any:
        """Optional fee breakdown endpoint, best-effort."""
        await self.ensure_login()
        return await self._fetch(
            PATHS["fee_record"], {"consNo": self.cons_no, "pageNo": 1, "pageSize": 36}
        )


# ---------------------------------------------------------------------- helpers
def _obj_of(resp: Any) -> Any:
    if isinstance(resp, dict) and "obj" in resp:
        return resp["obj"]
    return resp


def _record_list(payload: Any) -> list[dict[str, Any]]:
    """Extract a list of dicts from common API response wrappers."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("list", "records", "rows", "data", "items", "result", "obj"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        for value in payload.values():
            if isinstance(value, list) and value and isinstance(value[0], dict):
                return value
    return []


def _pick_account_value(row: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    lowered = {str(k).lower(): v for k, v in row.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if value not in (None, ""):
            return value
    return None


def _find_token(obj: Any) -> str | None:
    """Recursively locate a session token in the login response."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        for key, value in obj.items():
            if isinstance(value, str) and value.strip():
                lower_key = key.lower()
                if lower_key in ("token", "accesstoken", "wt_token", "jwt", "sessiontoken"):
                    return value.strip()
                if value.count(".") == 2 and len(value) > 30:
                    return value.strip()
        for value in obj.values():
            found = _find_token(value)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_token(item)
            if found:
                return found
    return None


def _looks_like_auth_error(resp: dict[str, Any]) -> bool:
    code = str(resp.get("code") or "")
    msg = str(resp.get("msg") or "").lower()
    return code in {"110", "72b", "507", "401", "403"} or any(
        word in msg for word in ("token", "登录", "过期", "未授权")
    )


def _months_ago(ref: date, months: int) -> date:
    month = ref.month - months
    year = ref.year
    while month <= 0:
        month += 12
        year -= 1
    return date(year, month, min(ref.day, 28))
