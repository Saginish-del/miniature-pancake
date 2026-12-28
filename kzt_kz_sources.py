"""Kazakhstan IT and freelance market intelligence module.

Detects KZ-local signals (cities, local banks, KZT payment rails, KZ mobile
numbers, .kz domains, and verified KZ source channels) using only the Python
standard library and ``payment_policy``.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from payment_policy import detect_kzt_payment_extended

__all__ = [
    "KZMarketSignal",
    "VERIFIED_KZ_SOURCES",
    "detect_kz_market_signal",
    "format_kz_badge",
]

_W_START = r"(?<![\wа-яё])"
_W_END = r"(?![\wа-яё])"

_KZ_CITY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Алматы", re.compile(rf"{_W_START}(?:алмат(?:ы|инск\w*)|almaty){_W_END}", re.IGNORECASE)),
    (
        "Астана",
        re.compile(
            rf"{_W_START}(?:астан(?:а|ы|е|у|ой)|astana|нур-султан\w*|nur-sultan){_W_END}",
            re.IGNORECASE,
        ),
    ),
    ("Шымкент", re.compile(rf"{_W_START}(?:шымкент\w*|shymkent){_W_END}", re.IGNORECASE)),
    ("Караганда", re.compile(rf"{_W_START}(?:караганд\w*|karagand\w*){_W_END}", re.IGNORECASE)),
    ("Атырау", re.compile(rf"{_W_START}(?:атырау|atyrau){_W_END}", re.IGNORECASE)),
    ("Актобе", re.compile(rf"{_W_START}(?:актобе|ақтөбе|aktobe){_W_END}", re.IGNORECASE)),
    ("Павлодар", re.compile(rf"{_W_START}(?:павлодар\w*|pavlodar){_W_END}", re.IGNORECASE)),
    ("Костанай", re.compile(rf"{_W_START}(?:костана(?:й|я|е|ю|ем)|kostanay){_W_END}", re.IGNORECASE)),
    ("Тараз", re.compile(rf"{_W_START}(?:тараз\w*|taraz){_W_END}", re.IGNORECASE)),
    ("Семей", re.compile(rf"{_W_START}(?:семе(?:й|я|е|ю|ем)|semey){_W_END}", re.IGNORECASE)),
    ("Актау", re.compile(rf"{_W_START}(?:актау|aktau){_W_END}", re.IGNORECASE)),
    (
        "Усть-Каменогорск",
        re.compile(
            rf"{_W_START}(?:усть-каменогорск\w*|ust-kamenogorsk|oskemen|өскемен){_W_END}",
            re.IGNORECASE,
        ),
    ),
)

_EXTRA_KZ_BANK_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bereke", re.compile(rf"{_W_START}(?:bereke(?:\s*bank)?|береке(?:\s*банк)?){_W_END}", re.IGNORECASE)),
    ("altyn", re.compile(rf"{_W_START}(?:altyn(?:\s*bank)?|алтын(?:\s*банк)?){_W_END}", re.IGNORECASE)),
    ("rbk", re.compile(rf"{_W_START}(?:rbk(?:\s*bank)?|рбк(?:\s*банк)?){_W_END}", re.IGNORECASE)),
)

_BANK_DISPLAY_NAMES: dict[str, str] = {
    "kaspi": "Kaspi",
    "halyk": "Halyk",
    "freedom": "Freedom",
    "forte": "Forte",
    "jusan": "Jusan",
    "bcc": "BCC",
    "bereke": "Bereke",
    "altyn": "Altyn",
    "rbk": "RBK",
}

_KZ_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+7|8)[\s\-()]*7\d{2}[\s\-()]*\d{3}[\s\-()]*\d{2}[\s\-()]*\d{2}(?!\d)"
)
_KZ_DOMAIN_RE = re.compile(
    r"(?<![\w\-])(?:[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?\.)+kz(?![a-z0-9\-])",
    re.IGNORECASE,
)
_SOURCE_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_KZ_SOURCE_SUBSTRINGS: tuple[str, ...] = ("kzfreelance", "itmankz")

VERIFIED_KZ_SOURCES: tuple[dict[str, Any], ...] = (
    {
        "key": "kzfreelance",
        "label": "KZ Freelance (Telegram)",
        "url": "https://t.me/s/kzfreelance",
        "mode": "tg_web+mtproto",
        "region": "KZ",
        "tier": "primary",
        "verified": True,
    },
    {
        "key": "itmankz",
        "label": "IT Man KZ (Telegram)",
        "url": "https://t.me/itmankz",
        "mode": "mtproto_only",
        "region": "KZ",
        "tier": "primary",
        "verified": True,
    },
    {
        "key": "freelancehunt",
        "label": "Freelancehunt (CIS fallback)",
        "url": "https://freelancehunt.com/projects",
        "mode": "web_rss",
        "region": "CIS",
        "tier": "fallback",
        "verified": True,
    },
    {
        "key": "fl.ru",
        "label": "FL.ru (CIS fallback)",
        "url": "https://www.fl.ru/projects/",
        "mode": "web_rss",
        "region": "CIS",
        "tier": "fallback",
        "verified": True,
    },
)


@dataclass(slots=True)
class KZMarketSignal:
    """Detected Kazakhstan market signals for a freelance order or lead."""

    is_kz_local: bool
    cities: list[str]
    banks: list[str]
    has_kz_phone: bool
    has_kz_domain: bool
    is_kzt: bool
    kz_priority_bonus: int


def _is_kz_source(source_key: str) -> bool:
    low = (source_key or "").strip().lower()
    if not low:
        return False
    if any(sub in low for sub in _KZ_SOURCE_SUBSTRINGS):
        return True
    tokens = _SOURCE_TOKEN_SPLIT_RE.split(low)
    return "kz" in tokens


def detect_kz_market_signal(text: str, *, source_key: str = "") -> KZMarketSignal:
    """Analyze text and source metadata for Kazakhstan IT/freelance signals.

    KZT payment detection is delegated strictly to
    ``payment_policy.detect_kzt_payment_extended`` so phrases such as
    ``"бот в тг"`` are never misclassified as Tenge.
    """
    raw = text or ""
    source_is_kz = _is_kz_source(source_key)

    cities: list[str] = []
    for city_name, pattern in _KZ_CITY_RULES:
        if pattern.search(raw):
            cities.append(city_name)

    # Delegate KZT + core KZ bank detection to payment_policy.
    is_kzt, kzt_methods = detect_kzt_payment_extended(raw)
    banks: list[str] = [m for m in kzt_methods if m != "kzt"]

    for canonical, pattern in _EXTRA_KZ_BANK_RULES:
        if pattern.search(raw) and canonical not in banks:
            banks.append(canonical)

    has_kz_phone = bool(_KZ_PHONE_RE.search(raw))
    has_kz_domain = bool(_KZ_DOMAIN_RE.search(raw))

    is_kz_local = bool(
        source_is_kz or cities or banks or has_kz_phone or has_kz_domain or is_kzt
    )

    bonus = 0
    if is_kzt:
        bonus += 6
    if banks:
        bonus += 5
    if source_is_kz:
        bonus += 4
    if cities:
        bonus += 4
    if has_kz_phone:
        bonus += 3
    if has_kz_domain:
        bonus += 2
    kz_priority_bonus = min(18, bonus)

    return KZMarketSignal(
        is_kz_local=is_kz_local,
        cities=cities,
        banks=banks,
        has_kz_phone=has_kz_phone,
        has_kz_domain=has_kz_domain,
        is_kzt=is_kzt,
        kz_priority_bonus=kz_priority_bonus,
    )


def format_kz_badge(signal: KZMarketSignal) -> str:
    """Format a concise KZ market badge string, or ``''`` if not KZ-local."""
    if not signal.is_kz_local:
        return ""

    parts: list[str] = []
    if signal.cities:
        parts.append(signal.cities[0])
    if signal.banks:
        bank_key = signal.banks[0]
        parts.append(_BANK_DISPLAY_NAMES.get(bank_key, bank_key.title()))
    elif signal.is_kzt:
        parts.append("KZT")
    elif not parts and signal.has_kz_domain:
        parts.append(".kz")
    elif not parts and signal.has_kz_phone:
        parts.append("+7 7xx")

    if parts:
        return f"🇰🇿 KZ ({' · '.join(parts)})"
    return "🇰🇿 KZ"
