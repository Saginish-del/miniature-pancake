"""Lead extraction, relevance scoring, and bilingual draft reply generation.

Uses only the Python standard library and enforces IPv4-only HTTP(S) connections
when calling the local LLM router for draft replies.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import re
import socket
import ssl
import time
from typing import Any, Literal, Sequence
import urllib.parse

from contracts import (
    DEFAULT_FILTER_TPM_LIMIT,
    DEFAULT_LLM_FILTER_MODEL,
    DEFAULT_ROUTER_MODEL,
    DEFAULT_ROUTER_URL,
    Lead,
    LeadAnalysis,
    PostFilterResult,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_TELEGRAM,
    SourceType,
)

NOT_SPECIFIED = "не указан"
CONTACT_FALLBACK = "в посте (см. ссылку)"
MAX_DRAFT_REPLY_CHARS = 240

_KZT_PAYMENT_RE = re.compile(
    r"(?:₸|\bтенге\b|\bkzt\b|\bkaspi\b|\bкаспи\b|"
    r"\d[\d\s.,]*[кk]?\s*тг\b|"
    r"\b(?:оплат[аыеу]|бюджет|цена|стоимость|перевод)\s+(?:в\s+)?тг\b)",
    re.IGNORECASE,
)


def detect_kzt_payment(text: str) -> bool:
    """Detect whether text mentions payment in KZT / Kaspi (ignoring bare 'тг' = Telegram)."""
    if not text:
        return False
    return bool(_KZT_PAYMENT_RE.search(text))


# ---------------------------------------------------------------------------
# Crypto / bounty detection
# ---------------------------------------------------------------------------

_CRYPTO_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("usdt", re.compile(r"(?<![a-zа-яё0-9])(?:usdt|tether|тезер\w*)(?![a-zа-яё0-9])", re.IGNORECASE)),
    ("usdc", re.compile(r"(?<![a-zа-яё0-9])usdc(?![a-zа-яё0-9])", re.IGNORECASE)),
    (
        "btc",
        re.compile(
            r"(?<![a-zа-яё0-9])(?:btc|bitcoin|биткоин\w*|биток|битком|sats|satoshi\w*)(?![a-zа-яё0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "eth",
        re.compile(
            r"(?<![a-zа-яё0-9])(?:eth|ethereum|эфириум\w*)(?![a-zа-яё0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "sol",
        re.compile(
            r"(?:(?<![a-zа-яё0-9])(?:solana|солан\w*)(?![a-zа-яё0-9])"
            r"|(?<![A-Za-z0-9])SOL(?![A-Za-z0-9])"
            r"|(?:\d[\d.,]*|\bpay(?:ing|ment)?\s+(?:in|with)?\s*)\bsol\b)",
            re.UNICODE,
        ),
    ),
    (
        "ltc",
        re.compile(r"(?<![a-zа-яё0-9])(?:ltc|litecoin|лайткоин\w*)(?![a-zа-яё0-9])", re.IGNORECASE),
    ),
    (
        "xmr",
        re.compile(r"(?<![a-zа-яё0-9])(?:xmr|monero|монеро)(?![a-zа-яё0-9])", re.IGNORECASE),
    ),
    (
        "ton",
        re.compile(
            r"(?:(?<![a-zа-яё0-9])(?:toncoin|тонкоин\w*)(?![a-zа-яё0-9])"
            r"|(?<![A-Za-z0-9])TON(?![A-Za-z0-9])"
            r"|\b\d[\d.,]*\s*ton\b"
            r"|\b(?:pay(?:ing|ment|able)?|paid|budget|wallet|send|reward|bounty)\s+(?:in\s+|via\s+|with\s+)?ton\b)",
            re.UNICODE,
        ),
    ),
    (
        "trx",
        re.compile(
            r"(?:(?<![A-Za-z0-9])TRX(?![A-Za-z0-9])"
            r"|\b\d[\d.,]*\s*trx\b"
            r"|\b(?:tron|трон)\s+(?:wallet|network|trc[-\s]?20|pay\w*)\b"
            r"|\btrc[-\s]?20\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "lightning",
        re.compile(
            r"(?:\blightning\s+network\b|\blnurl\b|\bln\s+invoice\b|\bpay\w*\s+(?:via|with|in)\s+lightning\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "crypto",
        re.compile(
            r"(?<![a-zа-яё0-9])(?:crypto|cryptocurrenc\w*|крипт(?:а|е|у|ой|ою|ы|овалют\w*)|"
            r"erc[-\s]?20|bep[-\s]?20|trc[-\s]?20)(?![a-zа-яё0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "algora",
        re.compile(r"(?<![a-zа-яё0-9])algora(?![a-zа-яё0-9])", re.IGNORECASE),
    ),
    (
        "opire",
        re.compile(r"(?<![a-zа-яё0-9])opire(?![a-zа-яё0-9])", re.IGNORECASE),
    ),
    (
        "polar",
        re.compile(r"(?<![a-zа-яё0-9])polar\.sh(?![a-zа-яё0-9])", re.IGNORECASE),
    ),
    (
        "gitcoin",
        re.compile(r"(?<![a-zа-яё0-9])gitcoin(?![a-zа-яё0-9])", re.IGNORECASE),
    ),
    (
        "bounty",
        re.compile(r"(?<![a-zа-яё0-9])(?:bounty|bounties|баунти)(?![a-zа-яё0-9])", re.IGNORECASE),
    ),
)

_CRYPTO_NON_SOL_LOWER_RE = re.compile(
    r"(?<![a-zа-яё0-9])(?:pay(?:ing|ment)?|paid|reward|bounty)\s+(?:in|with|via)\s+sol(?![a-zа-яё0-9])",
    re.IGNORECASE,
)


def detect_crypto_payment(text: str, source_key: str = "") -> tuple[bool, list[str]]:
    """Detect crypto/bounty payment signals and return (is_crypto, normalized_methods)."""
    methods: list[str] = []
    seen: set[str] = set()

    def _add(method: str) -> None:
        low = method.strip().lower()
        if low and low not in seen:
            seen.add(low)
            methods.append(low)

    src_low = (source_key or "").strip().lower()
    if "jobs4bitcoins" in src_low:
        _add("btc")

    if text:
        for method, pattern in _CRYPTO_PATTERNS:
            if method == "sol":
                if pattern.search(text) or _CRYPTO_NON_SOL_LOWER_RE.search(text):
                    _add(method)
            elif method == "ton":
                if pattern.search(text) or re.search(
                    r"\b(?:toncoin|тонкоин\w*)\b|\b\d[\d.,]*\s*ton\b|"
                    r"\b(?:pay(?:ing|ment|able)?|paid|budget|wallet|send|reward|bounty)\s+"
                    r"(?:in\s+|via\s+|with\s+)?ton\b",
                    text,
                    re.IGNORECASE,
                ):
                    _add(method)
            else:
                if pattern.search(text):
                    _add(method)

    return (bool(methods), methods)


# ---------------------------------------------------------------------------
# Budget extraction (display text + USD normalization)
# ---------------------------------------------------------------------------

_HOURLY_SUFFIX = r"(?:\s*(?:/|per\s+)\s*(?:hr|hrs|hour|hours|h|час|ч\.?))?"

_CURRENCY_UNIT = (
    r"(?:usdt|usdc|busd|usd|eur|gbp|btc|eth|sol|ltc|xmr|ton|trx|"
    r"руб(?:лей|ля|ль|л)?\.?|₽|р\.|(?<![а-яёa-z])р(?![а-яёa-z])"
    r"|\$|€|£|тенге|₸|kzt"
    r"|тыс(?:яч[аи]?)?\.?\s*(?:руб\w*|₽|р\.?|тенге|₸|kzt)?"
    r"|(?<!\w)[кk](?![а-яёa-z]))"
)

_NUM_CORE = r"\d+(?:[ \u00a0]\d{3})*(?:[.,]\d+)?|\d+(?:[.,]\d+)*"
_AMOUNT = rf"(?:{_NUM_CORE})(?:[кk](?![а-яёa-z]))?"

_BUDGET_PATTERNS: tuple[re.Pattern[str], ...] = (
    # English symbol range: $50-$100, $15 - $30/hr, €100-€200, £50-£120
    re.compile(
        rf"([\$€£₸]\s*{_AMOUNT}\s*(?:[-–—]|to)\s*[\$€£₸]?\s*{_AMOUNT}{_HOURLY_SUFFIX})",
        re.IGNORECASE,
    ),
    # Labeled range: budget: 5000-10000 руб / budget: 50 - 150 USD
    re.compile(
        rf"(?:бюджет|оплата|цена|ставка|budget|pay|paying|reward|bounty|rate)\s*[:—\-–]?\s*"
        rf"((?:от\s+|from\s+)?{_AMOUNT}\s*(?:[-–—]|до|to)\s*{_AMOUNT}\s*{_CURRENCY_UNIT}{_HOURLY_SUFFIX})",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(от\s+{_AMOUNT}\s*(?:{_CURRENCY_UNIT}\s*)?до\s+{_AMOUNT}\s*{_CURRENCY_UNIT})",
        re.IGNORECASE,
    ),
    re.compile(
        rf"({_AMOUNT}\s*(?:[-–—]|to)\s*{_AMOUNT}\s*{_CURRENCY_UNIT}{_HOURLY_SUFFIX})",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?:бюджет|оплата|цена|ставка|budget|pay|paying|reward|bounty|rate)\s*[:—\-–]?\s*"
        rf"((?:от\s+|до\s+|up\s+to\s+)?[\$€£₸]\s*{_AMOUNT}{_HOURLY_SUFFIX})",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?:бюджет|оплата|цена|ставка|budget|pay|paying|reward|bounty|rate)\s*[:—\-–]?\s*"
        rf"((?:от\s+|до\s+|up\s+to\s+)?{_AMOUNT}\s*{_CURRENCY_UNIT}{_HOURLY_SUFFIX})",
        re.IGNORECASE,
    ),
    re.compile(
        rf"((?:от\s+|до\s+)?[\$€£₸]\s*{_AMOUNT}(?:\s*[-–—]\s*{_AMOUNT})?{_HOURLY_SUFFIX})",
        re.IGNORECASE,
    ),
    re.compile(
        rf"((?:от\s+|до\s+)?{_AMOUNT}\s*{_CURRENCY_UNIT}{_HOURLY_SUFFIX})",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:бюджет|оплата|цена)\s*[:—\-–]?\s*(договорн\w*|обсужда\w*)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(договорн(?:ой|ая|ое)|бюджет\s+обсужда\w*)\b",
        re.IGNORECASE,
    ),
)

# Conservative approximate FX / crypto rates for USD normalization
_UNIT_TO_USD: dict[str, float] = {
    "usd": 1.0,
    "usdt": 1.0,
    "usdc": 1.0,
    "busd": 1.0,
    "$": 1.0,
    "eur": 1.08,
    "€": 1.08,
    "gbp": 1.27,
    "£": 1.27,
    "rub": 1.0 / 90.0,
    "руб": 1.0 / 90.0,
    "₽": 1.0 / 90.0,
    "р": 1.0 / 90.0,
    "kzt": 1.0 / 500.0,
    "тенге": 1.0 / 500.0,
    "тг": 1.0 / 500.0,
    "₸": 1.0 / 500.0,
    "btc": 80000.0,
    "eth": 2500.0,
    "sol": 150.0,
    "ltc": 85.0,
    "xmr": 200.0,
    "ton": 5.0,
    "trx": 0.2,
}

_HOURLY_CHECK_RE = re.compile(
    r"(?:/\s*(?:hr|hrs|hour|hours|h)\b|\bper\s+(?:hr|hour)\b|\bhourly\b|/\s*час\b|\bв\s+час\b)",
    re.IGNORECASE,
)

_USD_UNIT_TOKEN = (
    r"(?:usdt|usdc|busd|usd|eur|gbp|btc|eth|sol|ltc|xmr|ton|trx|"
    r"руб(?:лей|ля|ль|л)?\.?|₽|тенге|₸|kzt|тг)"
)
_USD_NUM = rf"(?:{_NUM_CORE})(?:[кk](?![a-zа-яё]))?"

_USD_RANGE_SYMBOL_RE = re.compile(
    rf"(?P<sym>[\$€£₸])\s*(?P<a1>{_USD_NUM})\s*(?:[-–—]|to)\s*(?:[\$€£₸]\s*)?(?P<a2>{_USD_NUM})(?P<hr>{_HOURLY_SUFFIX})",
    re.IGNORECASE,
)
_USD_RANGE_UNIT_RE = re.compile(
    rf"(?P<a1>{_USD_NUM})\s*(?:[-–—]|to|до)\s*(?P<a2>{_USD_NUM})\s*(?P<unit>{_USD_UNIT_TOKEN})(?P<hr>{_HOURLY_SUFFIX})",
    re.IGNORECASE,
)
_USD_RANGE_LEADING_CODE_RE = re.compile(
    rf"(?<![a-zA-Z0-9_])(?P<unit>usdt|usdc|busd|usd|eur|gbp|kzt)\s*(?P<a1>{_USD_NUM})\s*(?:[-–—]|to)\s*(?:(?:usdt|usdc|busd|usd|eur|gbp|kzt)\s*)?(?P<a2>{_USD_NUM})(?P<hr>{_HOURLY_SUFFIX})",
    re.IGNORECASE,
)
_USD_RANGE_TYSH_RE = re.compile(
    rf"(?P<a1>{_USD_NUM})\s*(?:[-–—]|to|до)\s*(?P<a2>{_USD_NUM})\s*тыс(?:яч[аи]?)?\.?(?:\s*(?P<unit>руб(?:лей|ля|ль|л)?\.?|₽|р\.?|тенге|₸|kzt|тг))?",
    re.IGNORECASE,
)
_USD_SINGLE_TYSH_RE = re.compile(
    rf"(?P<amt>{_USD_NUM})\s*тыс(?:яч[аи]?)?\.?(?:\s*(?P<unit>руб(?:лей|ля|ль|л)?\.?|₽|р\.?|тенге|₸|kzt|тг))?",
    re.IGNORECASE,
)
_USD_SINGLE_SYMBOL_RE = re.compile(
    rf"(?<![a-zA-Z0-9_])(?P<sym>[\$€£₸])\s*(?P<amt>{_USD_NUM})(?P<hr>{_HOURLY_SUFFIX})",
    re.IGNORECASE,
)
_USD_SINGLE_LEADING_CODE_RE = re.compile(
    rf"(?<![a-zA-Z0-9_])(?P<unit>usdt|usdc|busd|usd|eur|gbp|kzt)\s*(?P<amt>{_USD_NUM})(?P<hr>{_HOURLY_SUFFIX})",
    re.IGNORECASE,
)
_USD_SINGLE_UNIT_RE = re.compile(
    rf"(?P<amt>{_USD_NUM})\s*(?P<unit>{_USD_UNIT_TOKEN})(?P<hr>{_HOURLY_SUFFIX})",
    re.IGNORECASE,
)
_USD_TRAILING_SYMBOL_RE = re.compile(
    rf"(?P<amt>{_USD_NUM})\s*(?P<sym>[\$€£₸])(?P<hr>{_HOURLY_SUFFIX})",
    re.IGNORECASE,
)
_USD_SATS_RANGE_RE = re.compile(
    rf"(?P<a1>{_USD_NUM})\s*(?:[-–—]|to)\s*(?P<a2>{_USD_NUM})\s*(?:sats|satoshi\w*)\b",
    re.IGNORECASE,
)
_USD_SATS_SINGLE_RE = re.compile(
    rf"(?P<amt>{_USD_NUM})\s*(?:sats|satoshi\w*)\b",
    re.IGNORECASE,
)


def _parse_amount_value(raw: str) -> float | None:
    s = (raw or "").replace("\u00a0", " ").strip().lower()
    if not s:
        return None
    multiplier = 1.0
    if s.endswith(("k", "к")):
        multiplier = 1000.0
        s = s[:-1].strip()
    s = s.replace(" ", "")
    if not s:
        return None
    if "," in s and "." in s:
        # Decide decimal separator by whichever appears last
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "." in s:
        parts = s.split(".")
        # Treat "50.000" (3 trailing digits and >=2 parts) as thousands separator
        if len(parts) >= 2 and all(len(p) == 3 for p in parts[1:]) and int(parts[0] or "0") >= 1:
            # Exception: crypto amounts like 0.005 BTC already have parts[0] == "0"
            s = "".join(parts)
    try:
        val = float(s) * multiplier
        if val <= 0 or val != val:
            return None
        return val
    except ValueError:
        return None


def _unit_rate(unit_raw: str) -> float | None:
    u = (unit_raw or "").strip().lower().rstrip(".")
    if u in _UNIT_TO_USD:
        return _UNIT_TO_USD[u]
    if u.startswith("руб"):
        return _UNIT_TO_USD["руб"]
    if u.startswith("тенге"):
        return _UNIT_TO_USD["тенге"]
    return None


def _match_is_hourly(text: str, match_end: int, hr_group: str) -> bool:
    if hr_group and _HOURLY_CHECK_RE.search(hr_group):
        return True
    tail = text[match_end : match_end + 16]
    return bool(_HOURLY_CHECK_RE.match(tail.lstrip()))


def _extract_leading_code_range_usd(text: str) -> tuple[float | None, bool]:
    m = _USD_RANGE_LEADING_CODE_RE.search(text)
    if not m:
        return (None, False)
    rate = _unit_rate(m.group("unit"))
    v1 = _parse_amount_value(m.group("a1"))
    v2 = _parse_amount_value(m.group("a2"))
    if rate and v1 is not None and v2 is not None:
        return (round(max(v1, v2) * rate, 2), _match_is_hourly(text, m.end(), m.group("hr") or ""))
    return (None, False)


def _extract_tysh_usd(text: str) -> tuple[float | None, bool]:
    m = _USD_RANGE_TYSH_RE.search(text)
    if m:
        rate = _unit_rate(m.group("unit") or "руб")
        v1 = _parse_amount_value(m.group("a1"))
        v2 = _parse_amount_value(m.group("a2"))
        if rate and v1 is not None and v2 is not None:
            return (round(max(v1, v2) * 1000.0 * rate, 2), _match_is_hourly(text, m.end(), ""))
    m = _USD_SINGLE_TYSH_RE.search(text)
    if m:
        rate = _unit_rate(m.group("unit") or "руб")
        val = _parse_amount_value(m.group("amt"))
        if rate and val is not None:
            return (round(val * 1000.0 * rate, 2), _match_is_hourly(text, m.end(), ""))
    return (None, False)


def _extract_sats_usd(text: str) -> tuple[float | None, bool]:
    sats_rate = _UNIT_TO_USD["btc"] / 100_000_000.0
    m = _USD_SATS_RANGE_RE.search(text)
    if m:
        v1 = _parse_amount_value(m.group("a1"))
        v2 = _parse_amount_value(m.group("a2"))
        if v1 is not None and v2 is not None:
            return (round(max(v1, v2) * sats_rate, 2), _match_is_hourly(text, m.end(), ""))
    m = _USD_SATS_SINGLE_RE.search(text)
    if m:
        val = _parse_amount_value(m.group("amt"))
        if val is not None:
            return (round(val * sats_rate, 2), _match_is_hourly(text, m.end(), ""))
    return (None, False)


def extract_budget_usd(text: str) -> tuple[float | None, bool]:
    """Extract a numeric budget estimate in USD and whether it is an hourly rate.

    For ranges such as '$10-$20', returns the upper bound (20.0, False).
    Returns (None, False) if no budget is recognized.
    """
    if not text:
        return (None, False)
    normalized = text.replace("\u00a0", " ")

    # 1. Ranges with leading currency symbol ($10-$20, €100-€200, £50-£120)
    m = _USD_RANGE_SYMBOL_RE.search(normalized)
    if m:
        rate = _unit_rate(m.group("sym"))
        v1 = _parse_amount_value(m.group("a1"))
        v2 = _parse_amount_value(m.group("a2"))
        if rate and v1 is not None and v2 is not None:
            usd = round(max(v1, v2) * rate, 2)
            is_hourly = _match_is_hourly(normalized, m.end(), m.group("hr") or "")
            return (usd, is_hourly)

    # 2. Ranges with trailing currency unit (50-150 USD, 30k-50k руб)
    m = _USD_RANGE_UNIT_RE.search(normalized)
    if m:
        rate = _unit_rate(m.group("unit"))
        v1 = _parse_amount_value(m.group("a1"))
        v2 = _parse_amount_value(m.group("a2"))
        if rate and v1 is not None and v2 is not None:
            usd = round(max(v1, v2) * rate, 2)
            is_hourly = _match_is_hourly(normalized, m.end(), m.group("hr") or "")
            return (usd, is_hourly)

    # 3. Ranges with leading currency code (USDT 100-200, USD 50 to 150)
    usd_val, is_hourly = _extract_leading_code_range_usd(normalized)
    if usd_val is not None:
        return (usd_val, is_hourly)

    # 4. Russian "тыс." / "тысяч" shorthand (30-50 тыс руб, 20 тыс)
    usd_val, is_hourly = _extract_tysh_usd(normalized)
    if usd_val is not None:
        return (usd_val, is_hourly)

    # 5. Satoshis (100000 sats, 50k-100k sats)
    usd_val, is_hourly = _extract_sats_usd(normalized)
    if usd_val is not None:
        return (usd_val, is_hourly)

    # 6. Single amount with leading symbol ($150, $1.5k, €100, £100)
    m = _USD_SINGLE_SYMBOL_RE.search(normalized)
    if m:
        rate = _unit_rate(m.group("sym"))
        val = _parse_amount_value(m.group("amt"))
        if rate and val is not None:
            usd = round(val * rate, 2)
            is_hourly = _match_is_hourly(normalized, m.end(), m.group("hr") or "")
            return (usd, is_hourly)

    # 7. Single amount with trailing unit (200 USD, 150 USDT, 50k руб, 0.005 BTC)
    m = _USD_SINGLE_UNIT_RE.search(normalized)
    if m:
        rate = _unit_rate(m.group("unit"))
        val = _parse_amount_value(m.group("amt"))
        if rate and val is not None:
            usd = round(val * rate, 2)
            is_hourly = _match_is_hourly(normalized, m.end(), m.group("hr") or "")
            return (usd, is_hourly)

    # 8. Single amount with leading currency code (USD 200, USDT 150, EUR 100)
    m = _USD_SINGLE_LEADING_CODE_RE.search(normalized)
    if m:
        rate = _unit_rate(m.group("unit"))
        val = _parse_amount_value(m.group("amt"))
        if rate and val is not None:
            usd = round(val * rate, 2)
            is_hourly = _match_is_hourly(normalized, m.end(), m.group("hr") or "")
            return (usd, is_hourly)

    # 9. Single amount with trailing symbol (150$, 100€, 100£)
    m = _USD_TRAILING_SYMBOL_RE.search(normalized)
    if m:
        rate = _unit_rate(m.group("sym"))
        val = _parse_amount_value(m.group("amt"))
        if rate and val is not None:
            usd = round(val * rate, 2)
            is_hourly = _match_is_hourly(normalized, m.end(), m.group("hr") or "")
            return (usd, is_hourly)

    return (None, False)


def extract_budget_from_text(text: str) -> str:
    """Extract a normalized budget string from order text, or 'не указан'."""
    if not text:
        return NOT_SPECIFIED
    normalized = text.replace("\u00a0", " ")
    for pattern in _BUDGET_PATTERNS:
        match = pattern.search(normalized)
        if match:
            raw = match.group(1) if match.groups() and match.group(1) else match.group(0)
            cleaned = re.sub(r"\s+", " ", raw).strip(" ,.;:!?	\n\r")
            if cleaned:
                return cleaned
    return NOT_SPECIFIED


# ---------------------------------------------------------------------------
# Stack extraction & relevance scoring
# ---------------------------------------------------------------------------

_STACK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("python", re.compile(r"(?<![a-zа-яё0-9])(python|питон\w*|py3)(?![a-zа-яё0-9])", re.IGNORECASE)),
    (
        "go",
        re.compile(
            r"(?<![a-zа-яё0-9])("
            r"golang|goroutines?|\bgin\b|\bfiber\b|"
            r"go\s+(?:developer|dev|engineer|backend|programmer|microservice\w*|service\w*|"
            r"api|cli|script\w*|bot|app|server|code|library|module|package|sdk|tool|project)|"
            r"(?:in|using|with|written\s+in|built\s+in|на)\s+go(?![a-zа-яё0-9])|"
            r"go\s*/\s*(?:python|rust|node|ts|typescript|js|c\+\+|java)|"
            r"(?:python|rust|node|ts|typescript|js|c\+\+|java)\s*/\s*go"
            r")(?![a-zа-яё0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "android",
        re.compile(
            r"(?<![a-zа-яё0-9])("
            r"android|jetpack\s+compose|\bapk\b|\badb\b|android\s+studio|"
            r"gradle|smali|frida|андроид\w*"
            r")(?![a-zа-яё0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "kotlin",
        re.compile(r"(?<![a-zа-яё0-9])(kotlin|котлин\w*)(?![a-zа-яё0-9])", re.IGNORECASE),
    ),
    ("aiogram", re.compile(r"(?<![a-zа-яё0-9])aiogram\d*(?![a-zа-яё0-9])", re.IGNORECASE)),
    (
        "telegram-bot",
        re.compile(
            r"(телеграм[\s\-]?бот\w*|тг[\s\-]?бот\w*|telegram[\s\-]?bot\w*|"
            r"tg[\s\-]?bot\w*|чат[\s\-]?бот\w*|chat[\s\-]?bot\w*|mini[\s\-]?app\w*|"
            r"мини[\s\-]?приложени\w*|pyrogram|telethon|kurigram|"
            r"python-telegram-bot|discord[\s\-]?bot\w*|"
            r"(?<![a-zа-яё0-9])бот(?:а|ы|у|ом|е|ов)?(?![a-zа-яё0-9]))",
            re.IGNORECASE,
        ),
    ),
    (
        "parser",
        re.compile(
            r"(парсер\w*|парсинг\w*|спарсить|скрейпинг\w*|скрапинг\w*|"
            r"web\s*scrap\w*|scrap\w*|crawler|crawling|selenium|playwright|"
            r"beautifulsoup|\bbs4\b|puppeteer|scrapy|cheerio)",
            re.IGNORECASE,
        ),
    ),
    (
        "automation",
        re.compile(
            r"(автоматизац\w*|автоматизировать|интеграц\w*|интегрировать|"
            r"скрипт\w*|automati\w*|workflow\w*|zenno\w*|zennoposter|"
            r"\bmake\b|integromat|zapier|cron\s*job|data\s*pipeline)",
            re.IGNORECASE,
        ),
    ),
    ("n8n", re.compile(r"(?<![a-zа-яё0-9])n8n(?![a-zа-яё0-9])", re.IGNORECASE)),
    ("fastapi", re.compile(r"(?<![a-zа-яё0-9])fast\s*api(?![a-zа-яё0-9])", re.IGNORECASE)),
    ("django", re.compile(r"(?<![a-zа-яё0-9])django\w*(?![a-zа-яё0-9])", re.IGNORECASE)),
    (
        "cli",
        re.compile(
            r"(?<![a-zа-яё0-9])(cli\s+tool|cli\s+app|command[\s\-]line|\bcli\b|консольн\w+)(?![a-zа-яё0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "ai",
        re.compile(
            r"(?<![a-zа-яё0-9])(ии|ai|gpt|chatgpt|openai|llm|нейросет\w*|"
            r"claude|gemini|ии[\s\-]?агент\w*|ai[\s\-]?агент\w*|ai[\s\-]?agent\w*|rag)(?![a-zа-яё0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "api",
        re.compile(
            r"(?<![a-zа-яё0-9])(rest\s*api|graphql|grpc|api|вебхук\w*|webhook\w*|endpoint\w*)(?![a-zа-яё0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "sql",
        re.compile(
            r"(?<![a-zа-яё0-9])(sql|postgres\w*|postgresql|sqlite|mysql|clickhouse)(?![a-zа-яё0-9])",
            re.IGNORECASE,
        ),
    ),
    ("docker", re.compile(r"(?<![a-zа-яё0-9])(docker|докер\w*)(?![a-zа-яё0-9])", re.IGNORECASE)),
    (
        "javascript",
        re.compile(
            r"(?<![a-zа-яё0-9])(javascript|typescript|\bjs\b|\bts\b)(?![a-zа-яё0-9])",
            re.IGNORECASE,
        ),
    ),
    ("nodejs", re.compile(r"(?<![a-zа-яё0-9])(node\.?[j|J]s|nodejs)(?![a-zа-яё0-9])", re.IGNORECASE)),
    ("react", re.compile(r"(?<![a-zа-яё0-9])(react\.?[j|J]s|react|next\.?[j|J]s)(?![a-zа-яё0-9])", re.IGNORECASE)),
    ("php", re.compile(r"(?<![a-zа-яё0-9])(php|laravel|symfony)(?![a-zа-яё0-9])", re.IGNORECASE)),
    ("wordpress", re.compile(r"(?<![a-zа-яё0-9])(wordpress|вордпресс\w*|\bwp\b)(?![a-zа-яё0-9])", re.IGNORECASE)),
    ("tilda", re.compile(r"(?<![a-zа-яё0-9])(tilda|тильд\w*)(?![a-zа-яё0-9])", re.IGNORECASE)),
    ("1c", re.compile(r"(?<![a-zа-яё0-9])(1c|1с)(?![a-zа-яё0-9])", re.IGNORECASE)),
)

_AT_CONTACT_RE = re.compile(r"(?<![\w.])@([A-Za-z][A-Za-z0-9_]{3,31})")
_TME_CONTACT_RE = re.compile(
    r"(?:https?://)?(?:www\.)?t\.me/([A-Za-z][A-Za-z0-9_]{3,31})(?:/|\?|\b)",
    re.IGNORECASE,
)
_TME_RESERVED: frozenset[str] = frozenset(
    {
        "c",
        "s",
        "joinchat",
        "share",
        "addstickers",
        "addtheme",
        "proxy",
        "socks",
        "iv",
        "boost",
        "invoice",
        "setlanguage",
        "confirmphone",
        "login",
    }
)

_TARGET_TAGS: frozenset[str] = frozenset(
    {
        "python",
        "go",
        "android",
        "kotlin",
        "aiogram",
        "telegram-bot",
        "parser",
        "automation",
        "n8n",
        "fastapi",
        "django",
        "cli",
        "ai",
        "api",
    }
)
_NON_TARGET_TAGS: frozenset[str] = frozenset({"1c", "wordpress", "tilda", "php"})

_TASK_BONUS_RE = re.compile(
    r"\b(тз|техзадан\w*|техническ\w+\s+задан\w*|бюджет|оплата|срочно|срочн\w+|"
    r"spec|specs|requirements|budget|bounty|reward|urgent|asap)",
    re.IGNORECASE,
)


def extract_stack_from_text(text: str) -> list[str]:
    """Extract deduplicated canonical lowercase stack tags in order of appearance."""
    if not text:
        return []
    hits: list[tuple[int, int, str]] = []
    for idx, (tag, pattern) in enumerate(_STACK_PATTERNS):
        match = pattern.search(text)
        if match:
            hits.append((match.start(), idx, tag))
    hits.sort(key=lambda item: (item[0], item[1]))
    return [tag for _, _, tag in hits]


def _is_valid_contact_username(username: str, ignored_lower: str) -> bool:
    clean = username.strip().lstrip("@")
    if not clean:
        return False
    low = clean.lower()
    if low == ignored_lower:
        return False
    if low.endswith("bot"):
        return False
    if low in _TME_RESERVED:
        return False
    return True


def extract_contact_from_text(
    text: str,
    sender_username: str | None = None,
    sender_id: int | None = None,
    chat_username: str = "",
) -> str:
    """Extract the best direct contact handle from order text or sender metadata."""
    ignored = chat_username.strip().lstrip("@").lower()
    if text:
        candidates: list[tuple[int, str]] = []
        for m in _AT_CONTACT_RE.finditer(text):
            uname = m.group(1)
            if _is_valid_contact_username(uname, ignored):
                candidates.append((m.start(), f"@{uname}"))
        for m in _TME_CONTACT_RE.finditer(text):
            uname = m.group(1)
            if _is_valid_contact_username(uname, ignored):
                candidates.append((m.start(), f"@{uname}"))
        if candidates:
            candidates.sort(key=lambda item: item[0])
            return candidates[0][1]

    if sender_username:
        clean_sender = sender_username.strip().lstrip("@")
        if clean_sender and clean_sender.lower() != ignored and not clean_sender.lower().endswith("bot"):
            return f"@{clean_sender}"

    if sender_id is not None:
        return f"id:{sender_id}"

    return CONTACT_FALLBACK


def compute_relevance_score(text: str, stack: Sequence[str] | None = None) -> int:
    """Compute relevance score (0..100) for a Python / Go / Android / bots / automation developer."""
    if not text and not stack:
        return 0

    tags = [t.lower() for t in (stack if stack is not None else extract_stack_from_text(text))]
    tag_set = set(tags)

    score = 0
    if "python" in tag_set:
        score += 30
    if "go" in tag_set:
        score += 30
    if "android" in tag_set:
        score += 30
    if "kotlin" in tag_set:
        score += 22 if "android" not in tag_set else 10
    if "aiogram" in tag_set:
        score += 30
    elif "telegram-bot" in tag_set:
        score += 30
    if "aiogram" in tag_set and "telegram-bot" in tag_set:
        score += 10
    if "parser" in tag_set:
        score += 28
    if "automation" in tag_set:
        score += 22
    if "n8n" in tag_set:
        score += 22
    if "fastapi" in tag_set:
        score += 18
    if "django" in tag_set:
        score += 18
    if "cli" in tag_set:
        score += 16
    if "api" in tag_set:
        score += 18
    if "ai" in tag_set:
        score += 18
    if "sql" in tag_set:
        score += 6
    if "docker" in tag_set:
        score += 6

    has_target = bool(tag_set & _TARGET_TAGS)
    has_non_target = bool(tag_set & _NON_TARGET_TAGS)

    if "python" in tag_set and len(tag_set & (_TARGET_TAGS - {"python"})) >= 1:
        score += 15
    if "go" in tag_set and len(tag_set & (_TARGET_TAGS - {"go"})) >= 1:
        score += 12
    if "android" in tag_set and len(tag_set & (_TARGET_TAGS - {"android", "kotlin"})) >= 1:
        score += 12

    if text and _TASK_BONUS_RE.search(text):
        score += 10

    if not has_target and has_non_target:
        score = min(score, 30)

    return max(0, min(100, int(score)))


# ---------------------------------------------------------------------------
# Language detection
# ---------------------------------------------------------------------------

_CYRILLIC_RE = re.compile(r"[а-яА-ЯёЁ]")
_LATIN_RE = re.compile(r"[a-zA-Z]")


def detect_lead_language(
    text: str,
    source_type: SourceType | str = SOURCE_TELEGRAM,
) -> Literal["ru", "en"]:
    """Detect draft reply language strictly by source type, with script ratio fallback for RSS."""
    stype = str(source_type or SOURCE_TELEGRAM).strip().lower()
    if stype in (SOURCE_REDDIT, SOURCE_GITHUB):
        return "en"
    if stype == SOURCE_TELEGRAM:
        return "ru"

    # RSS or any other source: check Cyrillic share among alphabetic chars
    cyr = len(_CYRILLIC_RE.findall(text or ""))
    lat = len(_LATIN_RE.findall(text or ""))
    total = cyr + lat
    if total > 0 and (cyr / total) >= 0.25:
        return "ru"
    return "en"


# ---------------------------------------------------------------------------
# Combined analysis & lead enrichment
# ---------------------------------------------------------------------------

def analyze_lead_text(
    text: str,
    sender_username: str | None = None,
    sender_id: int | None = None,
    chat_username: str = "",
    *,
    source_type: SourceType | str = SOURCE_TELEGRAM,
    source_key: str = "",
) -> LeadAnalysis:
    """Extract structured metadata and relevance score from raw lead text."""
    budget = extract_budget_from_text(text)
    budget_usd, is_hourly = extract_budget_usd(text)
    stack = extract_stack_from_text(text)
    contact = extract_contact_from_text(
        text,
        sender_username=sender_username,
        sender_id=sender_id,
        chat_username=chat_username,
    )
    relevance_score = compute_relevance_score(text, stack=stack)
    is_crypto, payment_methods = detect_crypto_payment(text, source_key=source_key or chat_username)
    return LeadAnalysis(
        budget=budget,
        stack=stack,
        contact=contact,
        relevance_score=relevance_score,
        is_crypto_payment=is_crypto,
        payment_methods=payment_methods,
        budget_usd=budget_usd,
        is_hourly_budget=is_hourly,
    )


def enrich_lead(lead: Lead) -> Lead:
    """Populate extracted stack, relevance score, budget, crypto, language, and contact on a Lead."""
    analysis = analyze_lead_text(
        lead.text,
        sender_username=lead.sender_username,
        sender_id=lead.sender_id,
        chat_username=lead.chat_id,
        source_type=lead.source_type,
        source_key=lead.source_key or lead.chat_id,
    )
    lead.stack = list(analysis.stack)
    lead.relevance_score = analysis.relevance_score
    if analysis.budget != NOT_SPECIFIED or not (lead.budget or "").strip() or lead.budget == NOT_SPECIFIED:
        lead.budget = analysis.budget
    if analysis.contact != CONTACT_FALLBACK or not (lead.contact or "").strip() or lead.contact == NOT_SPECIFIED:
        lead.contact = analysis.contact
    lead.is_kzt_payment = bool(lead.is_kzt_payment or detect_kzt_payment(lead.text))
    lead.is_crypto_payment = bool(lead.is_crypto_payment or analysis.is_crypto_payment)

    merged_methods: list[str] = []
    seen_m: set[str] = set()
    for m in list(lead.payment_methods or []) + list(analysis.payment_methods or []):
        low = str(m).strip().lower()
        if low and low not in seen_m:
            seen_m.add(low)
            merged_methods.append(low)
    lead.payment_methods = merged_methods

    if lead.budget_usd is None and analysis.budget_usd is not None:
        lead.budget_usd = analysis.budget_usd

    if not lead.language:
        lead.language = detect_lead_language(lead.text, source_type=lead.source_type)

    return lead


# ---------------------------------------------------------------------------
# Draft reply generation (<= 240 chars for CopyTextButton)
# ---------------------------------------------------------------------------

def _clamp_reply(text: str, max_len: int = MAX_DRAFT_REPLY_CHARS) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "")).strip().strip('"«»“”')
    if len(cleaned) <= max_len:
        return cleaned
    truncated = cleaned[: max_len - 1]
    # Try to cut cleanly at sentence end or word boundary
    for sep in (". ", "! ", "? "):
        idx = truncated.rfind(sep)
        if idx >= max_len // 2:
            return truncated[: idx + 1].strip()
    sp = truncated.rfind(" ")
    if sp >= max_len // 2:
        truncated = truncated[:sp]
    return truncated.rstrip(" ,;:-–—") + "…"


def build_fallback_draft_reply(lead: Lead) -> str:
    """Build a short, natural bilingual draft reply (<= 240 chars) without calling an LLM."""
    lang = lead.language if lead.language in ("ru", "en") else detect_lead_language(
        lead.text, source_type=lead.source_type
    )
    tags = [t for t in (lead.stack or []) if t]
    stype = str(lead.source_type or SOURCE_TELEGRAM).strip().lower()

    if lang == "en":
        stack_phrase = ", ".join(tags[:3]) if tags else "Python, Go, Android"
        if stype == SOURCE_GITHUB:
            reply = (
                f"Hi! I can pick this up and open a clean PR — experienced with {stack_phrase}. "
                f"Okay if I take it? Happy to share a quick plan first."
            )
        elif stype == SOURCE_REDDIT:
            pay_note = " Crypto payment (no KYC) works great." if lead.is_crypto_payment else ""
            reply = (
                f"Hi! I have solid experience with {stack_phrase} and can start right away. "
                f"Send over the details or repo and I'll give a quick timeline.{pay_note}"
            )
        else:
            pay_note = " Crypto payment works for me." if lead.is_crypto_payment else ""
            reply = (
                f"Hi! I work with {stack_phrase} and can start immediately. "
                f"Share the specs or requirements and I'll send a clear timeline.{pay_note}"
            )
        return _clamp_reply(reply, MAX_DRAFT_REPLY_CHARS)

    stack_phrase = ", ".join(tags[:3]) if tags else "Python, Go и автоматизация"
    reply = (
        f"Добрый день! Готов взять задачу — есть опыт с {stack_phrase}. "
        f"Подскажите, есть ли ТЗ и желаемые сроки? Сразу оценю бюджет и этапы."
    )
    return _clamp_reply(reply, MAX_DRAFT_REPLY_CHARS)


def _connect_ipv4(host: str, port: int, deadline: float) -> socket.socket:
    last_err: OSError | None = None
    infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    for family, socktype, proto, _, sockaddr in infos:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Timed out before establishing IPv4 connection")
        sock = socket.socket(family, socktype, proto)
        sock.settimeout(remaining)
        try:
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            last_err = exc
            sock.close()
    if last_err is not None:
        raise last_err
    raise OSError(f"Could not resolve IPv4 address for {host}:{port}")


class _IPv4HTTPConnection(http.client.HTTPConnection):
    """HTTPConnection restricted strictly to IPv4 (AF_INET) with a hard deadline."""

    def __init__(self, host: str, port: int, timeout: float, deadline: float) -> None:
        super().__init__(host=host, port=port, timeout=timeout)
        self._deadline = deadline

    def connect(self) -> None:
        self.sock = _connect_ipv4(self.host, self.port, self._deadline)


class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection restricted strictly to IPv4 (AF_INET) with a hard deadline."""

    def __init__(
        self,
        host: str,
        port: int,
        timeout: float,
        deadline: float,
        context: ssl.SSLContext | None = None,
    ) -> None:
        super().__init__(host=host, port=port, timeout=timeout, context=context)
        self._deadline = deadline

    def connect(self) -> None:
        raw_sock = _connect_ipv4(self.host, self.port, self._deadline)
        try:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Timed out before TLS handshake")
            raw_sock.settimeout(remaining)
            self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)
        except Exception:
            raw_sock.close()
            raise


def _build_prompt(lead: Lead) -> str:
    lang = lead.language if lead.language in ("ru", "en") else detect_lead_language(
        lead.text, source_type=lead.source_type
    )
    stype = str(lead.source_type or SOURCE_TELEGRAM).strip().lower()
    stack_hint = (
        ", ".join(lead.stack)
        if lead.stack
        else "Python, Go, Android, Telegram-боты, парсеры, автоматизация"
    )
    budget_hint = lead.budget or NOT_SPECIFIED

    if lang == "en":
        if stype == SOURCE_GITHUB:
            platform = "GitHub Issue comment"
            goal = "offer to claim the issue, briefly note relevant approach/stack, and open a clean PR"
        elif stype == SOURCE_REDDIT:
            platform = "Reddit DM"
            goal = "show relevant stack experience, readiness to start immediately, and concise next step"
        else:
            platform = "short client message"
            goal = "show relevant stack experience, readiness to start immediately, and ask for specs/timeline"
        crypto_note = "Mention crypto payment without KYC is fine." if lead.is_crypto_payment else ""
        return (
            "You are an experienced Python / Go / Android developer "
            "(Telegram bots, scrapers, automation, APIs, CLI tools).\n"
            f"Write a concise, natural {platform} (2-3 sentences, MAX 230 characters total).\n"
            f"Goal: {goal}. {crypto_note}\n"
            "No fluff, no filler phrases like 'I hope this finds you well', no quotes or labels.\n"
            "Return ONLY the message text.\n\n"
            f"Stack: {stack_hint}\n"
            f"Budget: {budget_hint}\n"
            f"Post:\n{lead.text.strip()[:2000]}"
        )

    return (
        "Ты — опытный Python / Go / Android-разработчик "
        "(Telegram-боты, парсеры, автоматизация, API).\n"
        "Напиши короткий (2–3 предложения, НЕ БОЛЕЕ 230 символов, без воды, канцелярита и шаблонов) "
        "персонализированный отклик на заказ в Telegram.\n"
        "Упомяни релевантный опыт по задаче и предложи обсудить ТЗ, сроки и стоимость.\n"
        "Ответь только текстом самого отклика, без кавычек и пояснений.\n\n"
        f"Стек/теги: {stack_hint}\n"
        f"Бюджет в объявлении: {budget_hint}\n"
        f"Текст заказа:\n{lead.text.strip()[:2000]}"
    )


def _extract_gemini_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return ""
    first = candidates[0]
    if not isinstance(first, dict):
        return ""
    content = first.get("content")
    if not isinstance(content, dict):
        return ""
    parts = content.get("parts")
    if not isinstance(parts, list):
        return ""
    chunks: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("thought") is True:
            continue
        txt = part.get("text")
        if isinstance(txt, str) and txt.strip():
            chunks.append(txt.strip())
    return "\n".join(chunks).strip()


def generate_draft_reply(
    lead: Lead,
    router_url: str = DEFAULT_ROUTER_URL,
    model: str = DEFAULT_ROUTER_MODEL,
    timeout_sec: float = 15.0,
) -> str:
    """Generate a personalized draft reply via the local Gemini-compatible router.

    Falls back cleanly to build_fallback_draft_reply(lead) on any network, HTTP,
    timeout, or response parsing error. Always clamped to <= 240 chars.
    """
    conn: http.client.HTTPConnection | None = None
    try:
        timeout = max(0.5, float(timeout_sec))
        deadline = time.monotonic() + timeout

        base_url = router_url.rstrip("/")
        encoded_model = urllib.parse.quote(model, safe=":-._")
        full_url = f"{base_url}/v1beta/models/{encoded_model}:generateContent"
        parsed = urllib.parse.urlsplit(full_url)

        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https") or not parsed.hostname:
            return build_fallback_draft_reply(lead)

        host = parsed.hostname
        port = parsed.port or (443 if scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        body_dict = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": _build_prompt(lead)}],
                }
            ],
            "generationConfig": {
                "maxOutputTokens": 1024,
                "temperature": 0.4,
            },
        }
        body_bytes = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")

        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "Content-Length": str(len(body_bytes)),
        }

        if scheme == "https":
            conn = _IPv4HTTPSConnection(
                host=host,
                port=port,
                timeout=timeout,
                deadline=deadline,
                context=ssl.create_default_context(),
            )
        else:
            conn = _IPv4HTTPConnection(
                host=host,
                port=port,
                timeout=timeout,
                deadline=deadline,
            )

        conn.request("POST", path, body=body_bytes, headers=headers)

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Timed out waiting for router response")
        if conn.sock is not None:
            conn.sock.settimeout(remaining)

        resp = conn.getresponse()
        if resp.status != 200:
            return build_fallback_draft_reply(lead)

        raw_bytes = resp.read()
        payload = json.loads(raw_bytes.decode("utf-8"))
        reply_text = _extract_gemini_text(payload)
        if not reply_text:
            return build_fallback_draft_reply(lead)
        return _clamp_reply(reply_text, MAX_DRAFT_REPLY_CHARS)
    except (OSError, TimeoutError, http.client.HTTPException, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return build_fallback_draft_reply(lead)
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


async def generate_draft_reply_async(
    lead: Lead,
    router_url: str = DEFAULT_ROUTER_URL,
    model: str = DEFAULT_ROUTER_MODEL,
    timeout_sec: float = 15.0,
) -> str:
    """Async wrapper executing generate_draft_reply in a worker thread."""
    return await asyncio.to_thread(generate_draft_reply, lead, router_url, model, timeout_sec)


def score_post_with_llm(
    text: str,
    *,
    sender_username: str | None = None,
    sender_id: int | None = None,
    chat_username: str = "",
    router_url: str = DEFAULT_ROUTER_URL,
    model: str = DEFAULT_LLM_FILTER_MODEL,
    tpm_limit: int = DEFAULT_FILTER_TPM_LIMIT,
    timeout_sec: float = 60.0,
    enabled: bool = True,
) -> PostFilterResult:
    """Classify and filter post using the LLM post filtering pipeline."""
    import llm_filter

    return llm_filter.classify_post_with_llm(
        text,
        sender_username=sender_username,
        sender_id=sender_id,
        chat_username=chat_username,
        router_url=router_url,
        model=model,
        tpm_limit=tpm_limit,
        timeout_sec=timeout_sec,
        enabled=enabled,
    )


async def score_post_with_llm_async(
    text: str,
    *,
    sender_username: str | None = None,
    sender_id: int | None = None,
    chat_username: str = "",
    router_url: str = DEFAULT_ROUTER_URL,
    model: str = DEFAULT_LLM_FILTER_MODEL,
    tpm_limit: int = DEFAULT_FILTER_TPM_LIMIT,
    timeout_sec: float = 60.0,
    enabled: bool = True,
) -> PostFilterResult:
    """Asynchronously classify and filter post using the LLM post filtering pipeline."""
    import llm_filter

    return await llm_filter.classify_post_with_llm_async(
        text,
        sender_username=sender_username,
        sender_id=sender_id,
        chat_username=chat_username,
        router_url=router_url,
        model=model,
        tpm_limit=tpm_limit,
        timeout_sec=timeout_sec,
        enabled=enabled,
    )


score_post_with_gemma = score_post_with_llm
score_post_with_gemma_async = score_post_with_llm_async


def apply_filter_result_to_lead(lead: Lead, result: PostFilterResult) -> Lead:
    """Apply a PostFilterResult to a Lead, updating metadata, score, crypto, draft, and merged stack."""
    lead.relevance_score = result.relevance_score
    lead.is_kzt_payment = bool(lead.is_kzt_payment or result.is_kzt_payment or detect_kzt_payment(lead.text))

    det_crypto, det_methods = detect_crypto_payment(lead.text, source_key=lead.source_key or lead.chat_id)
    lead.is_crypto_payment = bool(lead.is_crypto_payment or result.is_crypto_payment or det_crypto)

    merged_methods: list[str] = []
    seen_m: set[str] = set()
    for item in list(lead.payment_methods or []) + list(result.payment_methods or []) + det_methods:
        low = str(item).strip().lower()
        if low and low not in seen_m:
            seen_m.add(low)
            merged_methods.append(low)
    lead.payment_methods = merged_methods

    if result.budget_usd is not None:
        lead.budget_usd = result.budget_usd
    elif lead.budget_usd is None:
        est_usd, _ = extract_budget_usd(lead.text)
        if est_usd is not None:
            lead.budget_usd = est_usd

    if result.title:
        lead.title = result.title
    if result.category:
        lead.category = result.category
    if result.reason:
        lead.reason = result.reason
    if result.budget and result.budget != NOT_SPECIFIED:
        lead.budget = result.budget
    if result.draft_reply:
        lead.draft_reply = _clamp_reply(result.draft_reply, MAX_DRAFT_REPLY_CHARS)
    if result.language in ("ru", "en"):
        lead.language = result.language
    elif not lead.language:
        lead.language = detect_lead_language(lead.text, source_type=lead.source_type)

    chat_low = (lead.chat_id or "").strip().lstrip("@").lower()
    res_contact = (result.contact or "").strip()
    if res_contact and res_contact not in (NOT_SPECIFIED, CONTACT_FALLBACK):
        if res_contact.lstrip("@").lower() != chat_low:
            lead.contact = res_contact
    elif not (lead.contact or "").strip() or lead.contact == NOT_SPECIFIED:
        lead.contact = CONTACT_FALLBACK
    elif lead.contact.lstrip("@").lower() == chat_low and chat_low:
        lead.contact = CONTACT_FALLBACK

    existing_stack = [s.strip().lower() for s in (lead.stack or []) if s.strip()]
    seen = set(existing_stack)
    merged = list(existing_stack)
    for item in (result.stack or []):
        low = str(item).strip().lower()
        if low and low not in seen:
            seen.add(low)
            merged.append(low)
    lead.stack = merged
    return lead


__all__ = [
    "NOT_SPECIFIED",
    "CONTACT_FALLBACK",
    "MAX_DRAFT_REPLY_CHARS",
    "detect_kzt_payment",
    "detect_crypto_payment",
    "detect_lead_language",
    "extract_budget_usd",
    "extract_budget_from_text",
    "extract_stack_from_text",
    "extract_contact_from_text",
    "compute_relevance_score",
    "analyze_lead_text",
    "enrich_lead",
    "build_fallback_draft_reply",
    "generate_draft_reply",
    "generate_draft_reply_async",
    "score_post_with_llm",
    "score_post_with_llm_async",
    "score_post_with_gemma",
    "score_post_with_gemma_async",
    "apply_filter_result_to_lead",
]
