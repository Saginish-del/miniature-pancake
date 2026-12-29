"""Transparent lead quality, no-docs, reachability, and market-fit scoring engine."""

from __future__ import annotations

from dataclasses import dataclass, field
import inspect
import re
from typing import Any, Sequence

from budget_intelligence import parse_budget_insight
from contracts import Lead, SOURCE_TG_WEB
from kzt_kz_sources import detect_kz_market_signal
from order_heuristics import analyze_order_heuristics
from scam_guard import assess_order_risk

__all__ = [
    "QualityBreakdown",
    "score_lead_quality",
    "format_quality_summary",
]

_CRYPTO_CURRENCIES: frozenset[str] = frozenset({"USDT", "USDC", "USDG", "BTC", "ETH", "TON", "SOL"})
_TG_HANDLE_RE = re.compile(r"(?<![\w.])@[A-Za-z][A-Za-z0-9_]{3,31}|(?:https?://)?t\.me/[A-Za-z0-9_]{4,32}", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?:\+\d{1,3}|8)[\s\-()]*\d{3}[\s\-()]*\d{3}[\s\-()]*\d{2}[\s\-()]*\d{2}")


@dataclass(slots=True)
class QualityBreakdown:
    """Transparent breakdown of a lead's quality score and block status."""

    final_score: int
    blocked: bool
    block_reason: str
    docs_free_score: int
    reachability_score: int
    payment_bonus: int
    niche_bonus: int
    risk_penalty: int
    niche: str
    reasons: list[str] = field(default_factory=list)


def _call_with_supported_kwargs(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Invoke a lazily imported callable passing only kwargs it accepts."""
    try:
        sig = inspect.signature(fn)
        params = sig.parameters
        accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if accepts_var_kw:
            filtered = kwargs
        else:
            filtered = {k: v for k, v in kwargs.items() if k in params}
        return fn(*args, **filtered)
    except (TypeError, ValueError):
        return fn(*args)


def _run_docs_and_kyc_shield(
    lead: Lead,
    combined_text: str,
    urls: list[str],
    strict_platform_wall: bool,
) -> tuple[bool, str, bool, int]:
    """Lazy-import docs_and_kyc_shield and return (blocked, reason, verified_no_docs, score)."""
    try:
        import docs_and_kyc_shield
    except ImportError:
        return False, "", False, 0

    fn = getattr(docs_and_kyc_shield, "inspect_docs_and_kyc", None)
    if fn is None:
        return False, "", False, 0

    res = _call_with_supported_kwargs(
        fn,
        combined_text,
        title=lead.title,
        url=lead.msg_link,
        source_type=lead.source_type,
        source_key=lead.source_key,
        outbound_urls=urls,
        strict_platform_wall=strict_platform_wall,
    )
    if res is None:
        return False, "", False, 0

    blocked = bool(
        getattr(
            res,
            "blocked",
            getattr(res, "should_block", getattr(res, "requires_docs", False)),
        )
    )
    block_reason = str(
        getattr(res, "block_reason", getattr(res, "reason", "")) or ""
    ).strip()
    if not block_reason:
        flags = getattr(res, "flags", None) or getattr(res, "reasons", None)
        if flags:
            block_reason = ", ".join(str(f) for f in flags)

    verified_no_docs = bool(
        getattr(
            res,
            "verified_no_docs",
            getattr(res, "no_docs_verified", getattr(res, "is_no_docs", False)),
        )
    )
    raw_score = getattr(res, "docs_free_score", getattr(res, "score", 0))
    try:
        docs_score = int(raw_score or 0)
    except (TypeError, ValueError):
        docs_score = 0

    return blocked, block_reason, verified_no_docs, docs_score


def _has_fallback_direct_contact(lead: Lead, combined_text: str) -> bool:
    if lead.sender_username and str(lead.sender_username).strip():
        return True
    contact = (lead.contact or "").strip()
    if contact and contact.lower() not in {"не указан", "unknown", "none", "-", "n/a"}:
        return True
    if _TG_HANDLE_RE.search(combined_text) or _EMAIL_RE.search(combined_text) or _PHONE_RE.search(combined_text):
        return True
    return False


def _run_direct_contact_verifier(
    lead: Lead,
    combined_text: str,
    urls: list[str],
    strict_platform_wall: bool,
) -> bool:
    """Lazy-import direct_contact_verifier and return whether direct contact is available."""
    try:
        import direct_contact_verifier
    except ImportError:
        return _has_fallback_direct_contact(lead, combined_text)

    fn = (
        getattr(direct_contact_verifier, "verify_direct_contact", None)
        or getattr(direct_contact_verifier, "assess_direct_contact", None)
        or getattr(direct_contact_verifier, "inspect_direct_contact", None)
        or getattr(direct_contact_verifier, "check_direct_contact", None)
    )
    if fn is None:
        return _has_fallback_direct_contact(lead, combined_text)

    res = _call_with_supported_kwargs(
        fn,
        combined_text,
        contact=lead.contact,
        sender_username=lead.sender_username,
        sender_id=lead.sender_id,
        source_type=lead.source_type,
        url=lead.msg_link,
        outbound_urls=urls,
        strict_platform_wall=strict_platform_wall,
    )
    if res is None:
        return _has_fallback_direct_contact(lead, combined_text)
    if isinstance(res, bool):
        return res

    return bool(
        getattr(
            res,
            "has_direct_contact",
            getattr(
                res,
                "is_reachable",
                getattr(res, "reachable", getattr(res, "verified", False)),
            ),
        )
    )


def score_lead_quality(
    lead: Lead,
    *,
    outbound_urls: Sequence[str] = (),
    strict_platform_wall: bool = True,
) -> QualityBreakdown:
    """Compute a transparent quality & no-docs score (0..100) for a Lead."""
    combined_text = f"{lead.title}\n{lead.text}".strip() if lead.title else (lead.text or "").strip()
    urls = [str(u).strip() for u in outbound_urls if str(u).strip()]
    if not urls and lead.msg_link:
        urls = [lead.msg_link]

    budget_text = f"{lead.budget} {combined_text}".strip()
    budget_insight = parse_budget_insight(budget_text)
    effective_budget_usd = lead.budget_usd if lead.budget_usd is not None else budget_insight.usd_estimate

    heuristics = analyze_order_heuristics(
        combined_text,
        stack=lead.stack,
        budget_usd=effective_budget_usd,
    )
    niche = heuristics.niche

    docs_blocked, docs_block_reason, verified_no_docs, docs_raw_score = _run_docs_and_kyc_shield(
        lead,
        combined_text,
        urls,
        strict_platform_wall,
    )
    if docs_blocked:
        reason = docs_block_reason or "docs_or_kyc_required"
        return QualityBreakdown(
            final_score=0,
            blocked=True,
            block_reason=reason,
            docs_free_score=0,
            reachability_score=0,
            payment_bonus=0,
            niche_bonus=0,
            risk_penalty=0,
            niche=niche,
            reasons=[f"blocked: {reason}"],
        )

    risk = assess_order_risk(
        lead.text,
        title=lead.title,
        budget_usd=effective_budget_usd,
        url=lead.msg_link,
    )
    if risk.should_block:
        reason = ", ".join(risk.flags) if risk.flags else "scam_risk"
        return QualityBreakdown(
            final_score=0,
            blocked=True,
            block_reason=reason,
            docs_free_score=12 if verified_no_docs else docs_raw_score,
            reachability_score=0,
            payment_bonus=0,
            niche_bonus=0,
            risk_penalty=risk.risk_score,
            niche=niche,
            reasons=[f"blocked: {reason}"],
        )

    reasons: list[str] = []
    base_score = lead.relevance_score if lead.relevance_score > 0 else 50
    reasons.append(f"base ({base_score})")

    # 1. Docs-free verification bonus
    if verified_no_docs:
        docs_free_score = 12
        reasons.append("verified_no_docs (+12)")
    else:
        docs_free_score = max(0, min(12, docs_raw_score))
        if docs_free_score > 0:
            reasons.append(f"docs_free (+{docs_free_score})")

    # 2. Direct contact reachability
    has_direct = _run_direct_contact_verifier(lead, combined_text, urls, strict_platform_wall)
    if has_direct:
        reachability_score = 10
        reasons.append("direct_contact (+10)")
    elif lead.source_type == SOURCE_TG_WEB:
        reachability_score = -15
        reasons.append("no_direct_contact_tg_web (-15)")
    else:
        reachability_score = 0

    # 3. Payment & KZ local market bonuses
    kz_signal = detect_kz_market_signal(combined_text, source_key=lead.source_key)
    is_kzt = bool(lead.is_kzt_payment or kz_signal.is_kzt or kz_signal.banks)
    is_crypto = bool(lead.is_crypto_payment or budget_insight.currency in _CRYPTO_CURRENCIES)

    payment_bonus = 0
    if is_kzt:
        payment_bonus += 15
        reasons.append("kzt_kaspi (+15)")
    if is_crypto:
        payment_bonus += 12
        reasons.append("crypto (+12)")
    if kz_signal.is_kz_local and kz_signal.kz_priority_bonus > 0:
        kz_local_bonus = min(8, max(2, kz_signal.kz_priority_bonus // 2))
        payment_bonus += kz_local_bonus
        reasons.append(f"kz_local (+{kz_local_bonus})")

    # 4. Niche, heuristics & budget tier bonus
    niche_bonus = 0
    if niche != "general_dev":
        niche_bonus += 6
        reasons.append(f"niche:{niche} (+6)")

    if heuristics.quality_bonus != 0 and not heuristics.is_disguised_hr:
        clipped_h = max(-8, min(8, heuristics.quality_bonus // 2))
        if clipped_h != 0:
            niche_bonus += clipped_h
            sign = "+" if clipped_h > 0 else ""
            reasons.append(f"heuristics ({sign}{clipped_h})")

    if budget_insight.tier == "high_value":
        niche_bonus += 8
        reasons.append("budget_high_value (+8)")
    elif budget_insight.tier == "standard":
        niche_bonus += 3
        reasons.append("budget_standard (+3)")
    elif budget_insight.tier == "low":
        niche_bonus -= 5
        reasons.append("budget_low (-5)")
    elif budget_insight.tier == "micro":
        niche_bonus -= 10
        reasons.append("budget_micro (-10)")

    # 5. Risk & disguised-HR penalties
    risk_penalty = 0
    if risk.risk_score > 0:
        scam_pen = min(30, max(5, risk.risk_score // 2))
        risk_penalty += scam_pen
        reasons.append(f"risk:{risk.risk_level} (-{scam_pen})")

    if heuristics.is_disguised_hr:
        risk_penalty += 25
        reasons.append(f"disguised_hr:{heuristics.hr_reason} (-25)")

    raw_final = base_score + docs_free_score + reachability_score + payment_bonus + niche_bonus - risk_penalty
    final_score = max(0, min(100, raw_final))

    return QualityBreakdown(
        final_score=final_score,
        blocked=False,
        block_reason="",
        docs_free_score=docs_free_score,
        reachability_score=reachability_score,
        payment_bonus=payment_bonus,
        niche_bonus=niche_bonus,
        risk_penalty=risk_penalty,
        niche=niche,
        reasons=reasons,
    )


def format_quality_summary(qb: QualityBreakdown) -> str:
    """Format a concise human-readable quality breakdown string."""
    if qb.blocked:
        reason = qb.block_reason or "policy_block"
        return f"🚫 Заблокировано ({reason}) · Score: 0/100"

    parts: list[str] = [f"⭐ {qb.final_score}/100"]
    if qb.niche:
        parts.append(f"[{qb.niche}]")

    deltas: list[str] = []
    if qb.docs_free_score:
        deltas.append(f"no-docs +{qb.docs_free_score}")
    if qb.reachability_score > 0:
        deltas.append(f"contact +{qb.reachability_score}")
    elif qb.reachability_score < 0:
        deltas.append(f"contact {qb.reachability_score}")
    if qb.payment_bonus:
        deltas.append(f"pay +{qb.payment_bonus}")
    if qb.niche_bonus > 0:
        deltas.append(f"fit +{qb.niche_bonus}")
    elif qb.niche_bonus < 0:
        deltas.append(f"fit {qb.niche_bonus}")
    if qb.risk_penalty:
        deltas.append(f"risk -{qb.risk_penalty}")

    if deltas:
        parts.append(f"({', '.join(deltas)})")
    return " ".join(parts)
