"""Strict, ReDoS-safe Kazakhstan USD-to-Card Payout & Anti-Exchange Guard (tg-scout v5).

Enforces hard financial and channel constraints for Kazakhstan-based contractors
receiving direct fiat USD payouts onto a KZ bank card (Freedom / Halyk / Kaspi / Forte):
  1. Blocks freelance exchanges & bidding mills (Upwork, Fiverr, Freelancer.com, Toptal,
     FL.ru, Kwork, Freelancehunt, Guru, PeoplePerHour, 99designs, Lemon.io, Workana,
     Truelancer, Contra, plus source_key ``us_freelance_projects``).
  2. Blocks PayPal-only, US-domestic-only (Venmo/Zelle/CashApp/US ACH only), and
     Stripe-Connect-only payout locks when NO KZ-card-compatible rail (Wise, Paysend,
     Remitly, Visa Direct, Payoneer, SWIFT/bank wire, Revolut, direct card) is offered.
  3. Allows multi-rail offers ("PayPal or Wise", "PayPal / Payoneer / wire") and
     explicitly negated PayPal mentions ("no PayPal, Wise only").
  4. Blocks crypto-only and W-2 / US-resident-only orders via ``us_usd_policy``.
  5. Classifies direct-client negotiable orders and picks the optimal KZ card rail by
     ticket size (<= $400 -> paysend; $401-$3000 -> wise; > $3000 -> swift_wire / wise).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any

import us_usd_policy

__all__ = [
    "EXCHANGE_DOMAINS",
    "KZCardPayoutVerdict",
    "inspect_kz_card_payout",
    "verdict_to_dict",
]

_MAX_CHARS = 3500

EXCHANGE_DOMAINS: tuple[str, ...] = (
    "upwork.com",
    "fiverr.com",
    "freelancer.com",
    "toptal.com",
    "fl.ru",
    "kwork.ru",
    "freelancehunt.com",
    "guru.com",
    "peopleperhour.com",
    "99designs.com",
    "lemon.io",
    "workana.com",
    "truelancer.com",
    "contra.com",
)

_EXCHANGE_SOURCE_KEYS: frozenset[str] = frozenset(
    {
        "us_freelance_projects",
        "freelancer",
        "upwork",
        "fiverr",
        "toptal",
        "fl_ru",
        "kwork",
        "freelancehunt",
        "guru",
        "peopleperhour",
        "99designs",
        "lemon_io",
        "workana",
        "truelancer",
        "contra",
    }
)

_EXCHANGE_TEXT_RE = re.compile(
    r"\b(?:"
    r"(?:apply|hire|hiring|bid|contract|pay|paid|escrow|work|message|order|project)\s+"
    r"(?:on|via|through|at|using)\s+"
    r"(?:upwork|fiverr|freelancer(?:\.com)?|toptal|fl\.ru|kwork|freelancehunt|guru\.com|peopleperhour|99designs|lemon\.io|workana|truelancer|contra)"
    r"|(?:upwork|fiverr|freelancer\.com|toptal|fl\.ru|kwork\.ru|freelancehunt\.com|peopleperhour\.com|99designs\.com|lemon\.io|workana\.com|truelancer\.com|contra\.com)\s+"
    r"(?:only|escrow|contract|milestone|profile|account|required)"
    r"|must\s+have\s+(?:an?\s+)?(?:upwork|fiverr|toptal|freelancer\.com)\s+(?:account|profile)"
    r")\b",
    re.IGNORECASE,
)

_EXCHANGE_NEGATION_RE = re.compile(
    r"\b(?:no|not|without|off|outside|avoid|instead\s+of|tired\s+of)\s+"
    r"(?:upwork|fiverr|freelancer(?:\.com)?|toptal|exchanges?)\b",
    re.IGNORECASE,
)

_KZ_RAIL_NEGATION_RE = re.compile(
    r"\b(?:no|not|without|don'?t\s+(?:use|support|accept|do)|cannot\s+(?:use|do)|can'?t\s+(?:use|do)|never)\s+"
    r"(?:wise|transferwise|paysend|remitly|payoneer|swift(?:\s+wire|\s+transfer)?|wire(?:\s+transfers?)?|bank\s+wires?|revolut|visa\s+direct|direct\s+card)\b",
    re.IGNORECASE,
)

_KZ_COMPATIBLE_RAILS_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("wise", re.compile(r"\b(?:wise|transferwise)\b", re.IGNORECASE)),
    ("paysend", re.compile(r"\bpaysend\b", re.IGNORECASE)),
    ("remitly", re.compile(r"\bremitly\b", re.IGNORECASE)),
    ("visa_direct", re.compile(r"\b(?:visa\s+direct|mastercard\s+send)\b", re.IGNORECASE)),
    ("payoneer", re.compile(r"\bpayoneer\b", re.IGNORECASE)),
    ("swift_wire", re.compile(r"\b(?:swift(?:\s+wire|\s+transfer)?|wire\s+transfer|bank\s+wire|international\s+wire|direct\s+wire|wire)\b", re.IGNORECASE)),
    ("revolut", re.compile(r"\brevolut\b", re.IGNORECASE)),
    ("direct_card", re.compile(r"\b(?:direct\s+(?:to\s+)?(?:bank\s+)?card|debit\s+card\s+payout|card\s+transfer)\b", re.IGNORECASE)),
)

_PAYPAL_NEGATION_RE = re.compile(
    r"\b(?:no|not|without|except|never|don'?t\s+use|can'?t\s+use|avoid)\s+paypal\b",
    re.IGNORECASE,
)

_PAYPAL_ONLY_RE = re.compile(
    r"\b(?:"
    r"paypal\s+(?:only|f&f|friends\s+and\s+family|direct\s+only|required)"
    r"|only\s+(?:via\s+|through\s+|by\s+|accept\s+)?paypal"
    r"|(?:paid|pay|paying|payment|payout|invoice|invoiced|settle|settled)\s+(?:exclusively\s+|strictly\s+|solely\s+)?(?:via|through|by|in|with|on|over)\s+paypal"
    r"|via\s+paypal\s+only"
    r"|must\s+(?:have|accept|use)\s+(?:a\s+)?paypal"
    r"|dataannotation(?:\.tech)?|outlier\.ai|remotasks|alignerr"
    r")\b",
    re.IGNORECASE,
)

_US_DOMESTIC_RAIL_RE = re.compile(
    r"\b(?:"
    r"venmo(?:\s+only)?"
    r"|zelle(?:\s+only)?"
    r"|cash\s*app(?:\s+only)?"
    r"|us\s+ach(?:\s+only)?"
    r"|domestic\s+ach(?:\s+only)?"
    r"|ach\s+only"
    r"|us\s+bank\s+account\s+(?:only|required)"
    r"|must\s+have\s+(?:a\s+)?us\s+bank\s+account"
    r"|paper\s+check\s+only"
    r")\b",
    re.IGNORECASE,
)

_STRIPE_CONNECT_ONLY_RE = re.compile(
    r"\b(?:"
    r"stripe\s+connect(?:\s+only|\s+required)?"
    r"|stripe\s+express(?:\s+only|\s+required)?"
    r"|(?:paid|payout|payouts)\s+(?:exclusively|only|solely)\s+(?:via|through)\s+stripe(?:\s+connect|\s+express)?"
    r")\b",
    re.IGNORECASE,
)


@dataclass(slots=True, frozen=True)
class KZCardPayoutVerdict:
    """Immutable verdict for KZ USD-to-Card compatibility and anti-exchange guard."""

    allowed: bool
    block_category: str
    block_reason: str
    matched_blocks: tuple[str, ...]
    kz_compatible_rails: tuple[str, ...]
    direct_client_negotiable: bool
    recommended_pitch_rail: str
    badge: str


def _normalize(*parts: str) -> str:
    combined = " ".join(p for p in parts if p)[: _MAX_CHARS * 2]
    return " ".join(combined.split())[:_MAX_CHARS]


def _pick_recommended_rail(
    kz_rails: tuple[str, ...],
    budget_usd: float | None,
) -> str:
    if kz_rails:
        for pref in ("wise", "paysend", "visa_direct", "remitly", "payoneer", "swift_wire", "revolut", "direct_card"):
            if pref in kz_rails:
                return pref
        return kz_rails[0]
    if budget_usd is not None and budget_usd > 0:
        if budget_usd <= 400.0:
            return "paysend"
        if budget_usd > 3000.0:
            return "swift_wire"
    return "wise"


def _detect_exchange_blocks(
    bounded: str,
    *,
    url: str,
    contact: str,
    source_key: str,
) -> list[str]:
    blocks: list[str] = []
    src_low = (source_key or "").strip().lower()
    url_low = (url or "").strip().lower()
    contact_low = (contact or "").strip().lower()
    text_low = bounded.lower()

    if src_low in _EXCHANGE_SOURCE_KEYS or any(dom in src_low for dom in EXCHANGE_DOMAINS):
        blocks.append(f"exchange_source:{src_low}")

    for domain in EXCHANGE_DOMAINS:
        if domain in url_low or domain in contact_low:
            blocks.append(f"exchange_url:{domain}")

    if not blocks:
        # Check text mentions unless explicitly negated ("no Upwork", "outside Fiverr").
        cleaned = _EXCHANGE_NEGATION_RE.sub(" ", bounded)
        for domain in EXCHANGE_DOMAINS:
            if domain in cleaned.lower():
                blocks.append(f"exchange_text:{domain}")
        if not blocks:
            m = _EXCHANGE_TEXT_RE.search(cleaned)
            if m:
                blocks.append(f"exchange_phrase:{m.group(0).lower()[:48]}")
    elif "freelancer.com" not in text_low and not blocks:
        pass

    return list(dict.fromkeys(blocks))


def inspect_kz_card_payout(
    text: str,
    *,
    title: str = "",
    url: str = "",
    contact: str = "",
    source_key: str = "",
    budget_usd: float | None = None,
    block_exchanges: bool = True,
    block_paypal_only: bool = True,
    block_stripe_connect_only: bool = True,
) -> KZCardPayoutVerdict:
    """Inspect whether an order can be paid directly in USD to a Kazakhstan bank card."""
    bounded = _normalize(title, text)
    bounded_all = _normalize(title, text, url, contact, source_key)

    # 1. Extract KZ-card-compatible rails first (strip negated rails like 'no Wise, no wire').
    cleaned_for_kz = _KZ_RAIL_NEGATION_RE.sub(" ", bounded)
    kz_rails_list: list[str] = []
    for label, pattern in _KZ_COMPATIBLE_RAILS_RULES:
        if pattern.search(cleaned_for_kz):
            kz_rails_list.append(label)
    kz_rails = tuple(kz_rails_list)

    # 2. Hard-block freelance exchanges / bidding mills.
    if block_exchanges:
        exch_blocks = _detect_exchange_blocks(
            bounded, url=url, contact=contact, source_key=source_key
        )
        if exch_blocks:
            return KZCardPayoutVerdict(
                allowed=False,
                block_category="exchange_blocked",
                block_reason=f"Freelance exchange blocked ({exch_blocks[0]})",
                matched_blocks=tuple(exch_blocks),
                kz_compatible_rails=kz_rails,
                direct_client_negotiable=False,
                recommended_pitch_rail="",
                badge="⛔ EXCHANGE_WALL",
            )

    # 3. Delegate crypto-only & W-2 / US-resident-only checks to us_usd_policy.
    policy = us_usd_policy.inspect_us_usd_order(
        bounded,
        title=title,
        url=url,
        source_key=source_key,
        require_us_signal=False,
        require_explicit_usd=False,
    )
    if policy.crypto_rejected:
        return KZCardPayoutVerdict(
            allowed=False,
            block_category="crypto_blocked",
            block_reason=policy.reject_reason or "Crypto-only payout blocked",
            matched_blocks=(policy.reject_reason or "crypto_only",),
            kz_compatible_rails=kz_rails,
            direct_client_negotiable=False,
            recommended_pitch_rail="",
            badge="⛔ CRYPTO_ONLY",
        )
    if policy.us_residency_w2_rejected:
        return KZCardPayoutVerdict(
            allowed=False,
            block_category="w2_us_only_blocked",
            block_reason=policy.reject_reason or "W-2 / US-resident-only wall blocked",
            matched_blocks=(policy.reject_reason or "w2_us_only",),
            kz_compatible_rails=kz_rails,
            direct_client_negotiable=False,
            recommended_pitch_rail="",
            badge="⛔ W2_US_ONLY",
        )
    if block_exchanges and not policy.allowed and policy.reject_reason.startswith("us_platform_wall:"):
        return KZCardPayoutVerdict(
            allowed=False,
            block_category="exchange_blocked",
            block_reason=policy.reject_reason,
            matched_blocks=(policy.reject_reason,),
            kz_compatible_rails=kz_rails,
            direct_client_negotiable=False,
            recommended_pitch_rail="",
            badge="⛔ EXCHANGE_WALL",
        )

    # 4. PayPal-only trap (block only when NO KZ-compatible rail is offered AND PayPal isn't negated).
    if block_paypal_only and not kz_rails:
        cleaned_pp = _PAYPAL_NEGATION_RE.sub(" ", bounded)
        m_pp = _PAYPAL_ONLY_RE.search(cleaned_pp)
        if m_pp:
            return KZCardPayoutVerdict(
                allowed=False,
                block_category="paypal_only_blocked",
                block_reason=f"PayPal-only payout unsupported for direct KZ card ({m_pp.group(0)})",
                matched_blocks=(f"paypal_only:{m_pp.group(0).lower()}",),
                kz_compatible_rails=(),
                direct_client_negotiable=False,
                recommended_pitch_rail="",
                badge="⛔ PAYPAL_ONLY",
            )

    # 5. US-domestic-only rails (Venmo / Zelle / CashApp / US ACH only) without KZ fallback.
    if not kz_rails:
        m_us = _US_DOMESTIC_RAIL_RE.search(bounded)
        if m_us:
            return KZCardPayoutVerdict(
                allowed=False,
                block_category="us_domestic_rail_blocked",
                block_reason=f"US-domestic-only rail unsupported for KZ card ({m_us.group(0)})",
                matched_blocks=(f"us_domestic:{m_us.group(0).lower()}",),
                kz_compatible_rails=(),
                direct_client_negotiable=False,
                recommended_pitch_rail="",
                badge="⛔ US_DOMESTIC_RAIL",
            )

    # 6. Stripe Connect / Express-only trap (does not natively settle to KZ cards).
    if block_stripe_connect_only and not kz_rails:
        m_sc = _STRIPE_CONNECT_ONLY_RE.search(bounded_all)
        if m_sc:
            return KZCardPayoutVerdict(
                allowed=False,
                block_category="stripe_connect_kz_blocked",
                block_reason=f"Stripe Connect-only payout unsupported for KZ card ({m_sc.group(0)})",
                matched_blocks=(f"stripe_connect:{m_sc.group(0).lower()}",),
                kz_compatible_rails=(),
                direct_client_negotiable=False,
                recommended_pitch_rail="",
                badge="⛔ STRIPE_CONNECT_ONLY",
            )

    # 7. Allowed: either explicit KZ-compatible rails or direct client where contractor proposes Wise/Paysend/SWIFT.
    rec_rail = _pick_recommended_rail(kz_rails, budget_usd)
    direct_negotiable = not kz_rails
    effective_rails = kz_rails if kz_rails else ("direct_negotiable",)

    rail_display_map = {
        "wise": "Wise",
        "paysend": "Paysend",
        "visa_direct": "Visa Direct",
        "remitly": "Remitly",
        "payoneer": "Payoneer",
        "swift_wire": "SWIFT Wire",
        "revolut": "Revolut",
        "direct_card": "Direct Card",
    }
    rail_label = rail_display_map.get(rec_rail, "Wise/Paysend")
    badge = (
        f"💳 KZ CARD READY [{rail_label}]"
        if kz_rails
        else f"💳 DIRECT→KZ CARD [{rail_label}]"
    )

    return KZCardPayoutVerdict(
        allowed=True,
        block_category="",
        block_reason="",
        matched_blocks=(),
        kz_compatible_rails=effective_rails,
        direct_client_negotiable=direct_negotiable,
        recommended_pitch_rail=rec_rail,
        badge=badge,
    )


def verdict_to_dict(v: KZCardPayoutVerdict) -> dict[str, Any]:
    """Serialize ``KZCardPayoutVerdict`` to a JSON-safe dictionary."""
    data = asdict(v)
    data["matched_blocks"] = list(v.matched_blocks)
    data["kz_compatible_rails"] = list(v.kz_compatible_rails)
    return data