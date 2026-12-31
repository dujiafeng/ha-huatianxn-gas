"""Config flow for the 华天新能燃气费统计 integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import HuatianGasApiClient, HuatianGasAuthError, HuatianGasError
from .const import (
    AUTH_MODE_PASSWORD,
    AUTH_MODE_TOKEN,
    CONF_AUTH_MODE,
    CONF_BASE_URL,
    CONF_BUSY_TOKEN,
    CONF_CONS_NO,
    CONF_COOKIE,
    CONF_MOBILE,
    CONF_PASSWORD,
    CONF_PRIVATE_KEY,
    CONF_SCAN_INTERVAL,
    CONF_SECRET,
    CONF_TOKEN,
    DEFAULT_BASE_URL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)
_SCAN = vol.All(vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL))


class HuatianGasConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for 华天新能燃气."""

    VERSION = 1

    def __init__(self) -> None:
        self._pending: dict[str, Any] = {}
        self._accounts: list[dict[str, Any]] = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry):
        return HuatianGasOptionsFlow(config_entry)

    # ------------------------------------------------------------------ menu
    async def async_step_user(self, user_input=None):
        """Let the user choose an authentication mode."""
        return self.async_show_menu(
            step_id="user", menu_options=[AUTH_MODE_PASSWORD, AUTH_MODE_TOKEN]
        )

    # -------------------------------------------------------------- password
    async def async_step_password(self, user_input=None):
        errors: dict[str, str] = {}
        ui = user_input or self._pending
        if user_input is not None:
            user_input[CONF_AUTH_MODE] = AUTH_MODE_PASSWORD
            accounts, errors = await self._load_accounts(user_input)
            if not errors:
                self._pending = dict(user_input)
                self._accounts = accounts
                return await self.async_step_account()
        return self.async_show_form(
            step_id="password",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_MOBILE, default=ui.get(CONF_MOBILE, "")): str,
                    vol.Required(CONF_PASSWORD, default=ui.get(CONF_PASSWORD, "")): str,
                    vol.Optional(CONF_BASE_URL, default=ui.get(CONF_BASE_URL, DEFAULT_BASE_URL)): str,
                    vol.Optional(
                        CONF_SCAN_INTERVAL,
                        default=ui.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    ): _SCAN,
                }
            ),
            errors=errors,
        )

    # --------------------------------------------------------------- account
    async def async_step_account(self, user_input=None):
        """Let the user choose one of the accounts bound to their login."""
        errors: dict[str, str] = {}
        if user_input is not None:
            selected = str(user_input.get(CONF_CONS_NO, ""))
            account = next(
                (item for item in self._accounts if str(item.get("consNo")) == selected), None
            )
            if account is None:
                errors[CONF_CONS_NO] = "invalid_account"
            else:
                data = dict(self._pending)
                data[CONF_CONS_NO] = selected
                return await self._create_entry(data, f"华天新能燃气 {selected}")
        labels = {
            str(account.get("consNo")): _account_label(account) for account in self._accounts
        }
        return self.async_show_form(
            step_id="account",
            data_schema=vol.Schema({vol.Required(CONF_CONS_NO): vol.In(labels)}),
            errors=errors,
        )

    # ----------------------------------------------------------------- token
    async def async_step_token(self, user_input=None):
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input[CONF_AUTH_MODE] = AUTH_MODE_TOKEN
            ok, errors = await self._validate_token(user_input)
            if ok:
                return await self._create_entry(
                    user_input, f"华天新能燃气 {user_input[CONF_CONS_NO]} (token)"
                )
        ui = user_input or {}
        return self.async_show_form(
            step_id="token",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TOKEN, default=ui.get(CONF_TOKEN, "")): str,
                    vol.Required(CONF_CONS_NO, default=ui.get(CONF_CONS_NO, "")): str,
                    vol.Optional(CONF_SECRET, default=ui.get(CONF_SECRET, "")): str,
                    vol.Optional(CONF_BUSY_TOKEN, default=ui.get(CONF_BUSY_TOKEN, "")): str,
                    vol.Optional(CONF_COOKIE, default=ui.get(CONF_COOKIE, "")): str,
                    vol.Optional(CONF_PRIVATE_KEY, default=ui.get(CONF_PRIVATE_KEY, "")): str,
                    vol.Optional(CONF_BASE_URL, default=ui.get(CONF_BASE_URL, DEFAULT_BASE_URL)): str,
                    vol.Optional(
                        CONF_SCAN_INTERVAL,
                        default=ui.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    ): _SCAN,
                }
            ),
            errors=errors,
        )

    # ------------------------------------------------------------- validation
    def _build_client(self, user_input: dict[str, Any]) -> HuatianGasApiClient:
        return HuatianGasApiClient(
            session=async_get_clientsession(self.hass),
            base_url=user_input.get(CONF_BASE_URL, DEFAULT_BASE_URL),
            cons_no=user_input.get(CONF_CONS_NO, ""),
            auth_mode=user_input[CONF_AUTH_MODE],
            mobile=user_input.get(CONF_MOBILE, ""),
            password=user_input.get(CONF_PASSWORD, ""),
            token=user_input.get(CONF_TOKEN) or None,
            secret=user_input.get(CONF_SECRET) or None,
            private_key=user_input.get(CONF_PRIVATE_KEY) or None,
            busy_token=user_input.get(CONF_BUSY_TOKEN) or None,
            cookie=user_input.get(CONF_COOKIE) or None,
        )

    async def _load_accounts(
        self, user_input: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """Login and fetch the bound gas-account list for selection."""
        client = self._build_client(user_input)
        try:
            await client.login()
            accounts = await client.get_account_list()
        except HuatianGasAuthError as err:
            _LOGGER.error("huatian_gas 登录失败: %s", err)
            return [], {"base": "invalid_auth"}
        except HuatianGasError as err:
            _LOGGER.error("huatian_gas 户号查询失败: %s", err)
            return [], {"base": "cannot_connect"}
        if not accounts:
            return [], {"base": "no_accounts"}
        return accounts, {}

    async def _validate_token(self, user_input: dict[str, Any]) -> tuple[bool, dict[str, str]]:
        client = self._build_client(user_input)
        try:
            await client.login()
            await client.get_account_info()
        except HuatianGasAuthError as err:
            _LOGGER.error("huatian_gas token 校验失败: %s", err)
            return False, {"base": "invalid_auth"}
        except HuatianGasError as err:
            _LOGGER.error("huatian_gas token 校验异常: %s", err)
            return False, {"base": "cannot_connect"}
        return True, {}

    async def _create_entry(self, user_input: dict[str, Any], title: str):
        await self.async_set_unique_id(f"huatian_gas_{user_input[CONF_CONS_NO]}")
        self._abort_if_unique_id_configured()
        # Drop empty optional fields so the entry stays clean; never log secrets.
        data = {k: v for k, v in user_input.items() if v not in ("", None)}
        return self.async_create_entry(title=title, data=data)


def _account_label(account: dict[str, Any]) -> str:
    """Build a readable label for the account selection dropdown."""
    cons_no = str(account.get("consNo") or "")
    name = str(account.get("consName") or account.get("userName") or "未命名户")
    address = str(account.get("consAddr") or account.get("gasAddress") or "").strip()
    default = "（默认）" if account.get("isOften") == 1 else ""
    label = f"{name} · {cons_no}{default}"
    return f"{label} · {address}" if address else label


class HuatianGasOptionsFlow(config_entries.OptionsFlow):
    """Allow adjusting the scan interval without re-entering credentials."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self.config_entry = config_entry

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        current = self.config_entry.options.get(
            CONF_SCAN_INTERVAL,
            self.config_entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({vol.Optional(CONF_SCAN_INTERVAL, default=current): _SCAN}),
        )
