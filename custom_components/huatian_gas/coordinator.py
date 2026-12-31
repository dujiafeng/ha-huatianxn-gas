"""Data update coordinator for the 华天新能燃气费统计 integration.

Field names below come from the shared qjcode 微网厅 platform (the same
backend family as 岷江水务) and are resolved tolerantly via candidate lists.
If 华天新能 returns a different field name, the ``debug`` sensor and the
diagnostics download expose the complete raw JSON for calibration.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import HuatianGasApiClient, HuatianGasError, _record_list
from .const import (
    CONF_BUSY_TOKEN,
    CONF_CONS_NO,
    CONF_COOKIE,
    CONF_PASSWORD,
    CONF_PRIVATE_KEY,
    CONF_SCAN_INTERVAL,
    CONF_SECRET,
    CONF_TOKEN,
    DEFAULT_BASE_URL,
    DEFAULT_DOMAIN_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

# Candidate field names per logical value (case-insensitive, first match wins).
FIELD_CANDIDATES: dict[str, list[str]] = {
    "balance": ["balance", "ye", "zhye", "accountBalance", "availableBalance"],
    "pres_balance": ["presBalance", "presbalance", "deposit", "yajin", "prepay"],
    "owe": ["qfje", "allFee", "arrears", "oweAmount", "yjje", "owedAmount"],
    "period_usage": ["gasAmount", "byyl", "usage", "gasVolume", "yl", "qty"],
    "period_fee": ["byys", "bysf", "gasFee", "fee", "amount", "yfje"],
    "last_reading": ["thisNum", "thisRdNum", "endNum", "reading", "lastReading"],
    "previous_reading": ["lastNum", "startNum", "prevNum"],
    "month": ["ym", "ny", "month", "billMonth", "yearMonth"],
    "read_date": ["thisYmd", "thisYd", "lastMrDate", "readDate", "mrDate"],
    "meter_id": ["meterId", "meterNo", "gasMeterNo"],
    "gas_fee": ["bysf", "gasFee", "gasCharge", "sf"],
    "penalty_fee": ["bywyj", "lateFee", "penalty", "wyj"],
    "payment_amount": [
        "paymentAmount",
        "paymentamount",
        "buyGasMoney",
        "payAmount",
        "amount",
        "money",
        "je",
    ],
    "payment_date": ["paymentDateD", "paymentDate", "payDate", "date", "payTime"],
    "payment_period": ["yearMonth", "month", "ym", "ny"],
    "user_name": ["userName", "consName", "yhmc", "name"],
    "address": ["gasAddress", "consAddr", "yhdz", "address"],
}

_MONTH_KEYS = FIELD_CANDIDATES["month"]
_PAYMENT_AMOUNT_KEYS = FIELD_CANDIDATES["payment_amount"]


class HuatianGasDataCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll the 华天新能 account and expose a normalised snapshot."""

    def __init__(self, hass: HomeAssistant, config: dict[str, Any]) -> None:
        self.api = HuatianGasApiClient(
            session=config["session"],
            base_url=config.get("base_url", DEFAULT_BASE_URL),
            cons_no=str(config.get(CONF_CONS_NO, "")),
            auth_mode=config.get("auth_mode", "password"),
            mobile=config.get("mobile", ""),
            password=config.get("password", ""),
            token=config.get(CONF_TOKEN),
            secret=config.get(CONF_SECRET),
            private_key=config.get(CONF_PRIVATE_KEY),
            busy_token=config.get(CONF_BUSY_TOKEN),
            cookie=config.get(CONF_COOKIE),
            domain_id=config.get("domain_id", DEFAULT_DOMAIN_ID),
        )
        self.cons_no = str(config.get(CONF_CONS_NO, ""))
        interval = int(config.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=interval),
        )

    async def _async_update_data(self) -> dict[str, Any]:
        raw: dict[str, Any] = {}
        errors: dict[str, str] = {}
        for name, fetch in (
            ("account", self.api.get_account_info),
            ("arrearage", self.api.get_arrearage),
            ("readings", self.api.get_meter_readings),
            ("payments", self.api.get_payment_list),
            ("fee_record", self.api.get_fee_record),
        ):
            try:
                raw[name] = await fetch()
            except HuatianGasError as err:
                errors[name] = str(err)
                _LOGGER.debug("%s: %s failed: %s", DOMAIN, name, err)

        if not any(raw.get(key) not in (None, "", [], {}) for key in ("account", "arrearage", "readings")):
            detail = "; ".join(f"{k}: {v}" for k, v in errors.items())
            raise UpdateFailed(f"华天新能核心接口无有效数据: {detail or '空响应'}")

        acc = _as_dict(raw.get("account"))
        ar = _as_dict(raw.get("arrearage"))
        records = _owe_records(ar)
        latest_bill = records[-1] if records else {}
        previous_bill = records[-2] if len(records) > 1 else {}
        month_rows = _month_readings(raw.get("readings"))
        latest_read = month_rows[-1] if month_rows else {}
        previous_read = month_rows[-2] if len(month_rows) > 1 else {}
        payment_rows = _payment_records(raw.get("payments"))
        latest_payment = payment_rows[0] if payment_rows else {}
        fee_rows = _month_readings(raw.get("fee_record"))

        snapshot: dict[str, Any] = {}
        matched: dict[str, str | None] = {}

        # --- balance / arrears ---
        balance, matched["balance"] = _pick_matched(
            ar, FIELD_CANDIDATES["balance"], "arrearage"
        )
        if balance is None:
            balance, matched["balance"] = _pick_matched(
                acc, FIELD_CANDIDATES["pres_balance"], "account"
            )
        snapshot["balance"] = balance
        snapshot["pres_balance"], matched["pres_balance"] = _pick_matched(
            acc, FIELD_CANDIDATES["pres_balance"], "account"
        )
        snapshot["owe"], matched["owe"] = _pick_matched(ar, FIELD_CANDIDATES["owe"], "arrearage")

        # --- current period usage & fee ---
        # Prefer meter-reading history (always available even without arrears);
        # fee prefers the latest unpaid bill record or fee breakdown.
        snapshot["period_usage"], matched["period_usage"] = _pick_matched(
            latest_read, FIELD_CANDIDATES["period_usage"], "readings[-1]"
        )
        if snapshot["period_usage"] is None:
            snapshot["period_usage"], matched["period_usage"] = _pick_matched(
                latest_bill, FIELD_CANDIDATES["period_usage"], "arrearage[-1]"
            )
        snapshot["period_fee"], matched["period_fee"] = _pick_matched(
            latest_bill, FIELD_CANDIDATES["period_fee"], "arrearage[-1]"
        )
        if snapshot["period_fee"] is None:
            snapshot["period_fee"], matched["period_fee"] = _pick_matched(
                fee_rows[-1] if fee_rows else {}, FIELD_CANDIDATES["period_fee"], "fee_record[-1]"
            )
        snapshot["period_month"] = _pick(
            latest_read, _MONTH_KEYS, fallback=_pick(latest_bill, _MONTH_KEYS)
        )

        # --- meter reading ---
        snapshot["last_reading"], matched["last_reading"] = _pick_matched(
            latest_read, FIELD_CANDIDATES["last_reading"], "readings[-1]"
        )
        if snapshot["last_reading"] is None:
            snapshot["last_reading"], matched["last_reading"] = _pick_matched(
                ar, ["lastNum", "thisRdNum", "lastReading"], "arrearage"
            )
        snapshot["previous_reading"] = _pick(previous_read, FIELD_CANDIDATES["last_reading"])
        snapshot["last_read_date"] = _pick(latest_read, FIELD_CANDIDATES["read_date"])
        snapshot["latest_meter_id"] = _pick(latest_read, FIELD_CANDIDATES["meter_id"])

        # --- period-over-period comparison ---
        snapshot["previous_period_month"] = _pick(
            previous_read, _MONTH_KEYS, fallback=_pick(previous_bill, _MONTH_KEYS)
        )
        snapshot["previous_period_usage"] = _pick(
            previous_read,
            FIELD_CANDIDATES["period_usage"],
            fallback=_pick(previous_bill, FIELD_CANDIDATES["period_usage"]),
        )
        snapshot["previous_period_fee"] = _pick(
            previous_bill, FIELD_CANDIDATES["period_fee"]
        )
        snapshot["usage_mom_change"] = _difference(
            snapshot["period_usage"], snapshot["previous_period_usage"]
        )

        # --- latest bill breakdown ---
        snapshot["bill_gas_fee"] = _pick(latest_bill, FIELD_CANDIDATES["gas_fee"])
        snapshot["bill_penalty_fee"] = _pick(latest_bill, FIELD_CANDIDATES["penalty_fee"])

        # --- unpaid bill aggregates ---
        snapshot["unpaid_periods"] = len(records)
        snapshot["unpaid_usage_total"] = _sum_field(records, FIELD_CANDIDATES["period_usage"])
        snapshot["unpaid_fee_total"] = _sum_field(records, FIELD_CANDIDATES["period_fee"])

        # --- identity ---
        snapshot["user_name"] = _pick(
            acc, FIELD_CANDIDATES["user_name"], fallback=_pick(ar, FIELD_CANDIDATES["user_name"])
        )
        snapshot["address"] = _pick(
            acc, FIELD_CANDIDATES["address"], fallback=_pick(ar, FIELD_CANDIDATES["address"])
        )
        matched["user_name"] = "account.userName" if _pick(acc, ["userName"]) else None
        matched["address"] = "account.gasAddress" if _pick(acc, ["gasAddress"]) else None

        # --- payments ---
        snapshot["paid_amount"] = _first_numeric(payment_rows, _PAYMENT_AMOUNT_KEYS)
        snapshot["history_count"] = len(payment_rows)
        snapshot["last_payment_date"] = _pick(latest_payment, FIELD_CANDIDATES["payment_date"])
        snapshot["last_payment_period"] = _pick(latest_payment, FIELD_CANDIDATES["payment_period"])

        # --- 12-month aggregates ---
        recent_usage = month_rows[-12:] if len(month_rows) > 12 else month_rows
        snapshot["usage_12m_total"] = _sum_field(recent_usage, FIELD_CANDIDATES["period_usage"])
        snapshot["usage_12m_average"] = _average_field(
            recent_usage, FIELD_CANDIDATES["period_usage"]
        )
        snapshot["usage_12m_max"] = _max_field(recent_usage, FIELD_CANDIDATES["period_usage"])
        snapshot["usage_12m_min"] = _min_field(recent_usage, FIELD_CANDIDATES["period_usage"])
        snapshot["usage_12m_count"] = len(recent_usage)
        snapshot["paid_12m_total"] = _sum_field(payment_rows[:12], _PAYMENT_AMOUNT_KEYS)
        snapshot["paid_12m_average"] = _average_field(payment_rows[:12], _PAYMENT_AMOUNT_KEYS)
        snapshot["paid_12m_count"] = len(payment_rows[:12])

        # --- attribute payloads ---
        snapshot["_history_list"] = payment_rows
        snapshot["_owe_records"] = records
        snapshot["_usage_history"] = month_rows
        snapshot["_raw"] = raw
        snapshot["_matched"] = matched
        snapshot["_endpoint_errors"] = errors
        snapshot["cons_no"] = self.cons_no
        return snapshot


# ---------------------------------------------------------------------- helpers
def to_number(value: Any) -> float | None:
    """Convert API numeric values (including strings with units) to float."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = value.replace(",", "").replace("元", "").replace("m³", "").replace("方", "").strip()
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                return item
    return {}


def _pick(source: dict[str, Any], keys: list[str], fallback: Any = None) -> Any:
    """Case-insensitive lookup of the first non-empty candidate key."""
    if not isinstance(source, dict):
        return fallback
    exact_lower = {str(k).lower(): v for k, v in source.items()}
    for key in keys:
        value = source.get(key)
        if value not in (None, "", [], {}):
            return value
        value = exact_lower.get(key.lower())
        if value not in (None, "", [], {}):
            return value
    return fallback


def _pick_matched(
    source: dict[str, Any], keys: list[str], source_name: str
) -> tuple[Any, str | None]:
    """Like ``_pick``, but also report which field name matched."""
    if not isinstance(source, dict):
        return None, None
    exact_lower = {str(k).lower(): v for k, v in source.items()}
    for key in keys:
        value = source.get(key)
        if value in (None, "", [], {}):
            value = exact_lower.get(key.lower())
        if value not in (None, "", [], {}):
            return value, f"{source_name}.{key}"
    return None, None


def _owe_records(arrearage: dict[str, Any]) -> list[dict[str, Any]]:
    """Return unpaid bill list sorted oldest -> newest by ``ny``."""
    rows = _pick(arrearage, ["oweFeeRecordList", "feeRecordList", "billList"])
    clean = [r for r in _record_list(rows) if r]
    clean.sort(key=lambda r: str(_pick(r, _MONTH_KEYS, fallback="")))
    return clean


def _month_readings(payload: Any) -> list[dict[str, Any]]:
    """Normalise meter-reading rows, sorted oldest -> newest by ``ym``."""
    rows = _record_list(payload)
    out = [
        r
        for r in rows
        if _pick(r, _MONTH_KEYS) is not None
        or _pick(r, FIELD_CANDIDATES["last_reading"]) is not None
        or _pick(r, FIELD_CANDIDATES["period_usage"]) is not None
    ]
    out.sort(key=lambda r: str(_pick(r, _MONTH_KEYS, fallback="")))
    return out


def _payment_records(payload: Any) -> list[dict[str, Any]]:
    """Payment records sorted newest first."""
    rows = _record_list(payload)
    return sorted(
        rows,
        key=lambda row: str(_pick(row, FIELD_CANDIDATES["payment_date"], fallback="")),
        reverse=True,
    )


def _field_values(rows: list[dict[str, Any]], keys: list[str]) -> list[float]:
    values: list[float] = []
    for row in rows:
        value = to_number(_pick(row, keys))
        if value is not None:
            values.append(value)
    return values


def _first_numeric(rows: list[dict[str, Any]], keys: list[str]) -> float | None:
    values = _field_values(rows, keys)
    return values[0] if values else None


def _sum_field(rows: list[dict[str, Any]], keys: list[str]) -> float | None:
    values = _field_values(rows, keys)
    return sum(values) if values else None


def _average_field(rows: list[dict[str, Any]], keys: list[str]) -> float | None:
    values = _field_values(rows, keys)
    return sum(values) / len(values) if values else None


def _max_field(rows: list[dict[str, Any]], keys: list[str]) -> float | None:
    values = _field_values(rows, keys)
    return max(values) if values else None


def _min_field(rows: list[dict[str, Any]], keys: list[str]) -> float | None:
    values = _field_values(rows, keys)
    return min(values) if values else None


def _difference(current: Any, previous: Any) -> float | None:
    current_number = to_number(current)
    previous_number = to_number(previous)
    if current_number is None or previous_number is None:
        return None
    return current_number - previous_number
