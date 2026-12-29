"""Payment rail and friction classifier for freelance orders.

Classifies each order into a canonical payout rail using ``payment_policy``
helpers plus platform-wall domain and escrow keyword checks. Zero third-party
dependencies (stdlib + ``payment_policy`` only).
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Sequence
from urllib.parse import urlparse

from payment_policy import (
    detect_crypto_payment_extended,
    detect_kzt_payment_extended,
    detect_legal_docs_requirement,
)
from us_usd_policy import inspect_us_usd_order

try:
    from usd_card_payout_calculator import recommend_best_rail_for_amount
except ImportError:  # pragma: no cover - optional sibling module
    recommend_best_rail_for_amount = None  # type: ignore[assignment]

__all__ = [
    "PaymentRailProfile",
    "USCardRailProfile",
    "classify_payment_rail",
    "classify_us_card_rail",
]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_W_START = r"(?<![\wа-яё])"
_W_END = r"(?![\wа-яё])"

_BADGE_CRYPTO = "🪙 Crypto No-KYC"
_BADGE_KZT = "🔥 Kaspi/KZT (без доков)"
_BADGE_CIS_P2P = "⚡ Прямой перевод"
_BADGE_GLOBAL = "🌍 Direct Global"
_BADGE_PLATFORM_KYC = "🚫 Биржа/KYC"
_BADGE_LEGAL = "🚫 ИП/Документы"
_BADGE_UNKNOWN = "❓ Не указано"

_PLATFORM_DOMAINS: tuple[tuple[str, str], ...] = (
    ("fl.ru", "fl.ru"),
    ("kwork.ru", "kwork.ru"),
    ("freelancehunt.com", "freelancehunt.com"),
    ("upwork.com", "upwork.com"),
    ("fiverr.com", "fiverr.com"),
    ("deel.com", "deel.com"),
    ("solarstaff", "solarstaff"),
    ("easystaff", "easystaff"),
    ("konsol.pro", "konsol.pro"),
)

_PLATFORM_DOMAIN_RE = re.compile(
    r"(?<![\w.-])("
    r"fl\.ru|kwork\.ru|freelancehunt\.com|upwork\.com|fiverr\.com|deel\.com"
    r"|solar[\s-]*staff(?:\.com)?|easy[\s-]*staff(?:\.io)?|konsol\.pro"
    r")(?![\w-])",
    re.IGNORECASE,
)

_PLATFORM_ESCROW_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "safe_deal",
        re.compile(
            rf"{_W_START}безопасн(?:ая|ую|ой|ом)\s+сделк(?:а|у|и|е|ой){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "sbr",
        re.compile(rf"{_W_START}сбр{_W_END}", re.IGNORECASE),
    ),
    (
        "safe_escrow",
        re.compile(rf"{_W_START}сейф(?:е|а|у|ом)?{_W_END}", re.IGNORECASE),
    ),
)

_CIS_P2P_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "card_transfer",
        re.compile(
            rf"{_W_START}(?:на\s+карту|перевод(?:ом)?\s+на\s+карту|карт[ауые]\s+рф){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "sbp",
        re.compile(rf"{_W_START}сбп{_W_END}", re.IGNORECASE),
    ),
    (
        "sber",
        re.compile(rf"{_W_START}(?:сбер|сбербанк\w*){_W_END}", re.IGNORECASE),
    ),
    (
        "tbank",
        re.compile(rf"{_W_START}(?:тинькофф\w*|т-?банк\w*){_W_END}", re.IGNORECASE),
    ),
    (
        "alfa",
        re.compile(rf"{_W_START}альфа-?банк\w*{_W_END}", re.IGNORECASE),
    ),
    (
        "vtb",
        re.compile(rf"{_W_START}втб{_W_END}", re.IGNORECASE),
    ),
    (
        "yoomoney",
        re.compile(rf"{_W_START}(?:yoomoney|юmoney|юмани|яндекс\.?деньги){_W_END}", re.IGNORECASE),
    ),
    (
        "qiwi",
        re.compile(rf"{_W_START}(?:qiwi|киви){_W_END}", re.IGNORECASE),
    ),
    (
        "webmoney",
        re.compile(rf"{_W_START}webmoney{_W_END}", re.IGNORECASE),
    ),
    (
        "p2p",
        re.compile(rf"{_W_START}(?:p2p|п2п){_W_END}", re.IGNORECASE),
    ),
    (
        "direct_transfer",
        re.compile(
            rf"{_W_START}(?:прям(?:ой|ого|ым|ую)\s+(?:перевод|оплат[ауые])|оплата\s+переводом){_W_END}",
            re.IGNORECASE,
        ),
    ),
)

_GLOBAL_DIRECT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("paypal", re.compile(r"\bpaypal\b", re.IGNORECASE)),
    ("payoneer", re.compile(r"\bpayoneer\b", re.IGNORECASE)),
    ("wise", re.compile(r"\b(?:wise|transferwise)\b", re.IGNORECASE)),
    ("revolut", re.compile(r"\brevolut\b", re.IGNORECASE)),
    ("stripe", re.compile(r"\bstripe\b", re.IGNORECASE)),
    ("skrill", re.compile(r"\bskrill\b", re.IGNORECASE)),
    ("ko_fi", re.compile(r"\bko-?fi\b", re.IGNORECASE)),
    ("buymeacoffee", re.compile(r"\bbuy\s*me\s*a\s*coffee\b", re.IGNORECASE)),
    ("github_sponsors", re.compile(r"\bgithub\s+sponsors?\b", re.IGNORECASE)),
    ("patreon", re.compile(r"\bpatreon\b", re.IGNORECASE)),
    ("polar", re.compile(r"\bpolar\.sh\b", re.IGNORECASE)),
    ("gumroad", re.compile(r"\bgumroad\b", re.IGNORECASE)),
    ("lemonsqueezy", re.compile(r"\blemonsqueezy\b", re.IGNORECASE)),
    ("venmo", re.compile(r"\bvenmo\b", re.IGNORECASE)),
    ("zelle", re.compile(r"\bzelle\b", re.IGNORECASE)),
    ("cashapp", re.compile(r"\bcash\s*app\b", re.IGNORECASE)),
)

_US_CARD_DIRECT_RAILS: frozenset[str] = frozenset(
    {"paysend", "visa_direct", "mastercard_send"}
)
_US_REMITTANCE_RAILS: frozenset[str] = frozenset(
    {"wise", "payoneer", "remitly", "revolut"}
)
_US_BANK_WIRE_RAILS: frozenset[str] = frozenset({"swift_wire"})
_KZ_CARD_SUPPORTED_RAILS: frozenset[str] = (
    _US_CARD_DIRECT_RAILS | _US_REMITTANCE_RAILS | _US_BANK_WIRE_RAILS
)


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class PaymentRailProfile:
    """Classified payout rail profile and friction score for an order."""

    rail: str
    friction_score: int
    methods: list[str]
    badge: str
    is_no_docs_friendly: bool


@dataclass(slots=True, frozen=True)
class USCardRailProfile:
    """Classified US USD-to-card payout rail profile for an order."""

    rail_category: str
    detected_rails: tuple[str, ...]
    recommended_rail: str
    supports_kz_card: bool
    blocked: bool
    reason: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _append_unique(target: list[str], value: str) -> None:
    if value and value not in target:
        target.append(value)


def _extract_host(raw_url: str) -> str:
    candidate = (raw_url or "").strip()
    if not candidate:
        return ""
    if "://" not in candidate:
        candidate = f"https://{candidate}"
    try:
        return (urlparse(candidate).hostname or "").lower()
    except ValueError:
        return ""


def _detect_platform_wall(
    text: str,
    url: str,
    outbound_urls: Sequence[str],
) -> list[str]:
    methods: list[str] = []

    all_urls = [url, *outbound_urls]
    for raw_url in all_urls:
        host = _extract_host(raw_url)
        if not host:
            continue
        for token, canonical in _PLATFORM_DOMAINS:
            if (
                host == token
                or host.endswith(f".{token}")
                or (token in ("solarstaff", "easystaff") and token in host)
            ):
                _append_unique(methods, canonical)

    if text:
        for match in _PLATFORM_DOMAIN_RE.finditer(text):
            token = match.group(1).lower()
            compact = re.sub(r"[\s-]+", "", token)
            if compact.startswith("solarstaff"):
                canonical = "solarstaff"
            elif compact.startswith("easystaff"):
                canonical = "easystaff"
            else:
                canonical = token
            _append_unique(methods, canonical)

        for canonical, pattern in _PLATFORM_ESCROW_RULES:
            if pattern.search(text):
                _append_unique(methods, canonical)

    return methods


def _detect_methods(
    text: str,
    rules: tuple[tuple[str, re.Pattern[str]], ...],
) -> list[str]:
    methods: list[str] = []
    if not text:
        return methods
    for canonical, pattern in rules:
        if pattern.search(text):
            _append_unique(methods, canonical)
    return methods


def _extract_recommended_rail_name(
    detected_rails: tuple[str, ...],
    estimated_usd: float | None,
) -> str:
    """Return the best payout rail name using the calculator when available."""
    if (
        recommend_best_rail_for_amount is not None
        and estimated_usd is not None
        and estimated_usd > 0
    ):
        try:
            rec = recommend_best_rail_for_amount(float(estimated_usd))
            if isinstance(rec, str) and rec.strip():
                return rec.strip()
            if isinstance(rec, dict):
                for key in ("rail", "recommended_rail", "rail_name", "name"):
                    val = rec.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
            for attr in ("rail", "recommended_rail", "rail_name", "name"):
                val = getattr(rec, attr, None)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        except Exception:
            pass

    for rail in detected_rails:
        if rail in _US_CARD_DIRECT_RAILS:
            return rail
    for rail in detected_rails:
        if rail in _US_REMITTANCE_RAILS:
            return rail
    for rail in detected_rails:
        if rail in _US_BANK_WIRE_RAILS:
            return rail
    return detected_rails[0] if detected_rails else ""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def classify_payment_rail(
    text: str,
    *,
    url: str = "",
    outbound_urls: Sequence[str] = (),
    source_key: str = "",
) -> PaymentRailProfile:
    """Classify an order's payout rail, friction score, and UI badge.

    Priority order:
    1. Legal entity / contract / invoice / tax form -> ``legal_invoice_b2b`` (100)
    2. KYC requirement or platform escrow wall -> ``platform_escrow_kyc`` (85)
    3. Direct Crypto No-KYC -> ``direct_crypto_nokyc`` (0)
    4. Direct Kazakhstan KZT / Kaspi -> ``direct_kzt_kaspi`` (0)
    5. Direct CIS P2P transfer -> ``direct_cis_p2p`` (20)
    6. Direct Global freelance rail -> ``direct_global_freelance`` (30)
    7. Unknown / unstated -> ``unknown`` (50)
    """
    raw_body = (text or "")[:12000]
    body = re.sub(r"[ \t\r\f\v]{2,}", " ", raw_body)[:4000]

    # 1. Legal docs / KYC / Platform-wall detection via payment_policy.
    has_legal, legal_reason = detect_legal_docs_requirement(body)
    if has_legal:
        if legal_reason in ("kyc_required", "platform_kyc_wall"):
            platform_methods = _detect_platform_wall(body, url, outbound_urls)
            if not platform_methods:
                platform_methods = [legal_reason]
            return PaymentRailProfile(
                rail="platform_escrow_kyc",
                friction_score=85,
                methods=platform_methods,
                badge=_BADGE_PLATFORM_KYC,
                is_no_docs_friendly=False,
            )
        return PaymentRailProfile(
            rail="legal_invoice_b2b",
            friction_score=100,
            methods=[legal_reason] if legal_reason else ["legal_docs"],
            badge=_BADGE_LEGAL,
            is_no_docs_friendly=False,
        )

    # 2. Platform-wall domains and escrow keywords.
    platform_methods = _detect_platform_wall(body, url, outbound_urls)
    if platform_methods:
        return PaymentRailProfile(
            rail="platform_escrow_kyc",
            friction_score=85,
            methods=platform_methods,
            badge=_BADGE_PLATFORM_KYC,
            is_no_docs_friendly=False,
        )

    # 3 & 4. Direct Crypto No-KYC and Direct KZT / Kaspi (friction 0).
    is_crypto, crypto_methods = detect_crypto_payment_extended(
        body,
        source_key=source_key,
    )
    is_kzt, kzt_methods = detect_kzt_payment_extended(body)

    if is_crypto or is_kzt:
        is_crypto_text, _ = detect_crypto_payment_extended(body, source_key="")
        combined: list[str] = []
        for m in (*crypto_methods, *kzt_methods):
            _append_unique(combined, m)

        if is_kzt and not is_crypto_text:
            return PaymentRailProfile(
                rail="direct_kzt_kaspi",
                friction_score=0,
                methods=combined,
                badge=_BADGE_KZT,
                is_no_docs_friendly=True,
            )
        if is_crypto:
            return PaymentRailProfile(
                rail="direct_crypto_nokyc",
                friction_score=0,
                methods=combined,
                badge=_BADGE_CRYPTO,
                is_no_docs_friendly=True,
            )
        return PaymentRailProfile(
            rail="direct_kzt_kaspi",
            friction_score=0,
            methods=combined,
            badge=_BADGE_KZT,
            is_no_docs_friendly=True,
        )

    # 5. Direct CIS P2P transfer.
    cis_methods = _detect_methods(body, _CIS_P2P_RULES)
    if cis_methods:
        return PaymentRailProfile(
            rail="direct_cis_p2p",
            friction_score=20,
            methods=cis_methods,
            badge=_BADGE_CIS_P2P,
            is_no_docs_friendly=True,
        )

    # 6. Direct Global freelance rails.
    global_methods = _detect_methods(body, _GLOBAL_DIRECT_RULES)
    if global_methods:
        return PaymentRailProfile(
            rail="direct_global_freelance",
            friction_score=30,
            methods=global_methods,
            badge=_BADGE_GLOBAL,
            is_no_docs_friendly=True,
        )

    # 7. Unknown / unspecified.
    return PaymentRailProfile(
        rail="unknown",
        friction_score=50,
        methods=[],
        badge=_BADGE_UNKNOWN,
        is_no_docs_friendly=False,
    )


def classify_us_card_rail(
    text: str,
    *,
    title: str = "",
    url: str = "",
    source_key: str = "",
    location: str = "",
    budget_hint: str = "",
    estimated_usd: float | None = None,
) -> USCardRailProfile:
    """Classify a US USD-to-card payout rail using policy and fee calculator.

    Categories:
    - ``crypto_only_excluded`` (blocked): crypto/stablecoin/token/Web3 payouts.
    - ``us_w2_us_only_wall`` (blocked): W-2, US-resident/citizen-only, SSN/W-9.
    - ``platform_escrow_kyc`` (blocked): Upwork/Fiverr/FL/Kwork/KYC walls.
    - ``us_usd_card_direct``: Paysend, Visa Direct, Mastercard Send.
    - ``us_usd_remittance``: Wise, Payoneer, Remitly, Revolut.
    - ``us_usd_bank_wire``: SWIFT / international wire.
    - ``unknown``: unrecognized or non-USD orders.
    """
    verdict = inspect_us_usd_order(
        text,
        title=title,
        url=url,
        source_key=source_key,
        location=location,
        budget_hint=budget_hint,
        require_us_signal=False,
        require_explicit_usd=False,
    )
    detected = verdict.detected_card_rails

    if verdict.crypto_rejected:
        return USCardRailProfile(
            rail_category="crypto_only_excluded",
            detected_rails=detected,
            recommended_rail="",
            supports_kz_card=False,
            blocked=True,
            reason=verdict.reject_reason,
        )

    if verdict.us_residency_w2_rejected:
        return USCardRailProfile(
            rail_category="us_w2_us_only_wall",
            detected_rails=detected,
            recommended_rail="",
            supports_kz_card=False,
            blocked=True,
            reason=verdict.reject_reason,
        )

    if verdict.reject_reason.startswith("us_platform_wall:"):
        return USCardRailProfile(
            rail_category="platform_escrow_kyc",
            detected_rails=detected,
            recommended_rail="",
            supports_kz_card=False,
            blocked=True,
            reason=verdict.reject_reason,
        )

    if not verdict.allowed:
        return USCardRailProfile(
            rail_category="unknown",
            detected_rails=detected,
            recommended_rail="",
            supports_kz_card=False,
            blocked=True,
            reason=verdict.reject_reason,
        )

    if any(r in _US_CARD_DIRECT_RAILS for r in detected):
        rail_category = "us_usd_card_direct"
        reason = "direct_card_rail_detected"
    elif any(r in _US_REMITTANCE_RAILS for r in detected):
        rail_category = "us_usd_remittance"
        reason = "remittance_rail_detected"
    elif any(r in _US_BANK_WIRE_RAILS for r in detected):
        rail_category = "us_usd_bank_wire"
        reason = "bank_wire_rail_detected"
    else:
        rail_category = "unknown"
        reason = "no_us_card_rail_detected"

    supports_kz_card = any(r in _KZ_CARD_SUPPORTED_RAILS for r in detected)
    recommended_rail = _extract_recommended_rail_name(detected, estimated_usd)

    return USCardRailProfile(
        rail_category=rail_category,
        detected_rails=detected,
        recommended_rail=recommended_rail,
        supports_kz_card=supports_kz_card,
        blocked=False,
        reason=reason,
    )
