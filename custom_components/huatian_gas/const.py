"""Constants for the 华天新能燃气费统计 (Huatian New Energy Gas) integration."""

from __future__ import annotations

DOMAIN = "huatian_gas"
PLATFORMS = ["sensor"]

# Configuration keys
CONF_BASE_URL = "base_url"
CONF_MOBILE = "mobile"
CONF_PASSWORD = "password"
CONF_CONS_NO = "cons_no"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_DOMAIN_ID = "domain_id"

# Authentication modes
CONF_AUTH_MODE = "auth_mode"
AUTH_MODE_PASSWORD = "password"
AUTH_MODE_TOKEN = "token"

# Imported-browser-session credentials (token fallback)
CONF_TOKEN = "token"
CONF_SECRET = "secret"
CONF_PRIVATE_KEY = "private_key"
CONF_BUSY_TOKEN = "busy_token"
CONF_COOKIE = "cookie"

# Defaults captured from the 华天新能 微网厅 H5 client
DEFAULT_BASE_URL = "http://wx.huatianxn.qjcode.com"
DEFAULT_DOMAIN_ID = "3000000008"  # state parameter in the WeChat OAuth URL
DEFAULT_SCAN_INTERVAL = 24 * 60  # minutes: gas bills update at most daily
PART = "WECHAT"  # header `part` used by the qjcode 微网厅 platform

# Header secret is obtained per-session from POST /api/sec/serverKey
MIN_SCAN_INTERVAL = 5
MAX_SCAN_INTERVAL = 43200
