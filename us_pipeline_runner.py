"""End-to-end US USD-to-Card radar scan pipeline and CLI runner.

Combines ``USSourceAggregator``, ``us_scoring_engine``, ``us_outreach_composer``,
``us_digest_builder``, and ``us_source_audit`` into a single offline-testable and
async-runnable pipeline producing ``USScanReport``.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, dataclass, field, is_dataclass
from html import escape as html_escape
import inspect
import json
import logging
from pathlib import Path
import time
from typing import Any, Sequence

from contracts import (
    ExternalItem,
    Lead,
    SOURCE_RSS,
    STATUS_NEW,
    VALID_SOURCES,
    normalize_chat_id,
    stable_external_message_id,
)
from us_source_aggregator import (
    DEFAULT_US_SOURCES,
    USSourceAggregator,
    deduplicate_external_items,
)
from us_usd_policy import inspect_us_usd_order

logger = logging.getLogger(__name__)

# Optional sibling modules built in parallel; imported gracefully so this runner
# works cleanly both in full integration and in isolated offline tests.
try:
    import us_scoring_engine as _scoring_mod
    from us_scoring_engine import USLeadScore as _ExternalUSLeadScore
except ImportError:  # pragma: no cover
    _scoring_mod = None  # type: ignore[assignment]
    _ExternalUSLeadScore = None  # type: ignore[assignment,misc]

try:
    import us_outreach_composer as _outreach_mod
    from us_outreach_composer import USOutreachPack as _ExternalUSOutreachPack
except ImportError:  # pragma: no cover
    _outreach_mod = None  # type: ignore[assignment]
    _ExternalUSOutreachPack = None  # type: ignore[assignment,misc]

try:
    import us_digest_builder as _digest_mod
except ImportError:  # pragma: no cover
    _digest_mod = None  # type: ignore[assignment]

try:
    import us_source_audit as _audit_mod
    from us_source_audit import USSourceAuditRow as _ExternalUSSourceAuditRow
except ImportError:  # pragma: no cover
    _audit_mod = None  # type: ignore[assignment]
    _ExternalUSSourceAuditRow = None  # type: ignore[assignment,misc]


@dataclass(slots=True)
class _FallbackUSLeadScore:
    """Fallback score container when ``us_scoring_engine`` is unavailable."""

    allowed: bool
    total_score: int = 0
    budget_usd: float | None = None
    net_usd_on_card: float | None = None
    net_kzt_on_card: float | None = None
    recommended_rail: str = "Wise"
    kz_timezone_badge: str = "🌍 Async / Flexible"
    reject_reason: str = ""
    reject_category: str = ""
    crypto_rejected: bool = False
    w2_us_only_rejected: bool = False
    scam_rejected: bool = False
    platform_wall_rejected: bool = False
    stack: list[str] = field(default_factory=list)
    payment_methods: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _FallbackUSOutreachPack:
    """Fallback outreach container when ``us_outreach_composer`` is unavailable."""

    subject: str = ""
    body: str = ""
    short_reply: str = ""
    channel: str = "email"
    direct_contact: str = ""
    recommended_rail: str = "Wise"


@dataclass(slots=True)
class _FallbackUSSourceAuditRow:
    """Fallback source audit row when ``us_source_audit`` is unavailable."""

    source_key: str
    fetched: int = 0
    matched: int = 0
    crypto_rejected: int = 0
    w2_us_only_rejected: int = 0
    scam_rejected: int = 0
    platform_wall_rejected: int = 0
    low_score_rejected: int = 0
    error: str = ""


USLeadScore = _ExternalUSLeadScore if _ExternalUSLeadScore is not None else _FallbackUSLeadScore
USOutreachPack = (
    _ExternalUSOutreachPack if _ExternalUSOutreachPack is not None else _FallbackUSOutreachPack
)
USSourceAuditRow = (
    _ExternalUSSourceAuditRow
    if _ExternalUSSourceAuditRow is not None
    else _FallbackUSSourceAuditRow
)

__all__ = [
    "USLeadScore",
    "USMatchedOrder",
    "USOutreachPack",
    "USScanReport",
    "USSourceAuditRow",
    "filter_and_rank_us_items",
    "format_us_scan_cli_report",
    "main",
    "run_us_usd_card_scan",
]


@dataclass(slots=True)
class USMatchedOrder:
    """A qualified US USD-to-Card order with normalized Lead, score, outreach, raw item, swarm fit, and blueprint."""

    lead: Lead
    evaluation: Any
    outreach: Any
    item: ExternalItem
    swarm_fit: Any = None
    blueprint: Any = None


@dataclass(slots=True)
class USScanReport:
    """Full outcome of a US USD-to-Card radar scan or offline filtering pass."""

    sources_scanned: int = 0
    total_fetched: int = 0
    deduped_count: int = 0
    crypto_rejected: int = 0
    w2_us_only_rejected: int = 0
    scam_rejected: int = 0
    platform_wall_rejected: int = 0
    low_score_rejected: int = 0
    matched: list[USMatchedOrder] = field(default_factory=list)
    rejected_samples: list[tuple[str, str, str]] = field(default_factory=list)
    source_audit: list[Any] = field(default_factory=list)
    errors_by_source: dict[str, str] = field(default_factory=dict)
    elapsed_sec: float = 0.0


_MAX_REJECTED_SAMPLES = 50


def _call_with_supported_kwargs(fn: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    """Invoke ``fn(*args, ...)`` passing only keyword arguments accepted by ``fn``."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*args)

    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(*args, **kwargs)

    filtered = {k: v for k, v in kwargs.items() if k in params}
    return fn(*args, **filtered)


def _get_attr(obj: Any, names: Sequence[str], default: Any = None) -> Any:
    """Fetch the first present non-None attribute from ``obj``."""
    for name in names:
        if hasattr(obj, name):
            val = getattr(obj, name)
            if val is not None:
                return val
    return default


def _extract_score(evaluation: Any) -> int:
    raw = _get_attr(evaluation, ("total_score", "score", "relevance_score", "final_score"), 0)
    try:
        return max(0, min(100, int(raw)))
    except (TypeError, ValueError):
        return 0


def _extract_budget_usd(evaluation: Any, item: ExternalItem) -> float | None:
    raw = _get_attr(evaluation, ("budget_usd", "gross_budget_usd", "gross_usd"), None)
    if raw is None:
        rate_obj = getattr(evaluation, "rate", None)
        if rate_obj is not None:
            raw = _get_attr(rate_obj, ("estimated_project_usd", "monthly_equivalent_usd", "min_usd", "max_usd"), None)
    if raw is None:
        return None
    try:
        val = float(raw)
        return val if val >= 0 else None
    except (TypeError, ValueError):
        return None


def _extract_net_usd(evaluation: Any) -> float | None:
    raw = _get_attr(
        evaluation,
        ("net_usd_on_card", "net_usd", "estimated_net_usd", "card_net_usd"),
        None,
    )
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _extract_rail(evaluation: Any, outreach: Any = None) -> str:
    rail = _get_attr(
        evaluation,
        ("recommended_rail", "best_rail", "payout_rail", "card_rail"),
        "",
    )
    if not rail and outreach is not None:
        rail = _get_attr(outreach, ("recommended_rail", "payout_rail", "rail"), "")
    if isinstance(rail, (list, tuple)):
        return str(rail[0]) if rail else "Wise"
    return str(rail or "Wise")


def _extract_kz_badge(evaluation: Any) -> str:
    return str(
        _get_attr(
            evaluation,
            ("kz_timezone_badge", "timezone_badge", "tz_badge"),
            "",
        )
        or ""
    )


def _extract_reject_reason(evaluation: Any) -> str:
    return str(
        _get_attr(evaluation, ("reject_reason", "reason", "block_reason"), "") or ""
    ).strip()


def _classify_rejection(evaluation: Any) -> str:
    """Classify a rejected evaluation into one of the five report bucket keys."""
    if bool(_get_attr(evaluation, ("crypto_rejected", "is_crypto_rejected"), False)):
        return "crypto_rejected"
    if bool(
        _get_attr(
            evaluation,
            ("w2_us_only_rejected", "us_residency_w2_rejected", "is_w2_rejected"),
            False,
        )
    ):
        return "w2_us_only_rejected"
    if bool(_get_attr(evaluation, ("scam_rejected", "is_scam"), False)):
        return "scam_rejected"
    if bool(_get_attr(evaluation, ("platform_wall_rejected", "is_platform_wall"), False)):
        return "platform_wall_rejected"

    reason_low = (
        f"{_get_attr(evaluation, ('reject_category', 'category'), '')} "
        f"{_extract_reject_reason(evaluation)}"
    ).lower()

    if any(tok in reason_low for tok in ("crypto", "usdt", "usdc", "token", "superteam", "web3")):
        return "crypto_rejected"
    if any(
        tok in reason_low
        for tok in ("w2", "w-2", "residency", "citizen", "ssn", "w-9", "clearance", "us_only", "onsite")
    ):
        return "w2_us_only_rejected"
    if any(tok in reason_low for tok in ("scam", "fraud", "phishing", "unpaid", "free_work", "equity_only")):
        return "scam_rejected"
    if any(tok in reason_low for tok in ("platform_wall", "upwork", "fiverr", "toptal", "kyc", "deel")):
        return "platform_wall_rejected"
    return "low_score_rejected"


def _is_evaluation_allowed(evaluation: Any) -> bool:
    for attr in ("allowed", "accepted", "passed", "is_allowed"):
        if hasattr(evaluation, attr):
            return bool(getattr(evaluation, attr))
    reason = _extract_reject_reason(evaluation)
    if reason and reason.lower() not in ("none", "ok", "allowed"):
        return False
    return True

def _fallback_evaluate_item(
    item: ExternalItem,
    *,
    min_score: int,
    min_budget_usd: float,
    require_explicit_usd: bool,
    usd_kzt_rate: float,
) -> _FallbackUSLeadScore:
    """Lightweight policy-backed fallback scorer when ``us_scoring_engine`` is missing."""
    verdict = inspect_us_usd_order(
        item.text,
        title=item.title,
        url=item.url,
        source_key=item.source_key,
        budget_hint=item.budget_hint,
        tags=item.tags,
        require_explicit_usd=require_explicit_usd,
    )
    if not verdict.allowed:
        reason = verdict.reject_reason
        return _FallbackUSLeadScore(
            allowed=False,
            total_score=0,
            reject_reason=reason,
            crypto_rejected=verdict.crypto_rejected,
            w2_us_only_rejected=verdict.us_residency_w2_rejected,
            platform_wall_rejected=reason.startswith("us_platform_wall:"),
        )

    score = 50
    if verdict.is_us_client:
        score += 15
    if verdict.is_usd_fiat:
        score += 15
    if verdict.is_worldwide_eligible:
        score += 10
    if verdict.detected_card_rails:
        score += 10
    score = min(100, score)

    rail = verdict.detected_card_rails[0] if verdict.detected_card_rails else "Wise"
    if score < min_score:
        return _FallbackUSLeadScore(
            allowed=False,
            total_score=score,
            reject_reason=f"low_score: {score} < {min_score}",
            recommended_rail=rail,
        )

    return _FallbackUSLeadScore(
        allowed=True,
        total_score=score,
        budget_usd=None,
        net_usd_on_card=None,
        net_kzt_on_card=None,
        recommended_rail=rail,
        payment_methods=list(verdict.detected_card_rails) or ["USD"],
        reasons=["usd_fiat_compatible"],
    )


def _evaluate_item(
    item: ExternalItem,
    *,
    min_score: int,
    min_budget_usd: float,
    require_explicit_usd: bool,
    usd_kzt_rate: float,
    gigs_only: bool = False,
    no_exchanges: bool = False,
    no_paypal_only: bool = False,
    swarm_niche_only: bool = False,
) -> Any:
    if _scoring_mod is not None and hasattr(_scoring_mod, "evaluate_us_usd_card_order"):
        fn = getattr(_scoring_mod, "evaluate_us_usd_card_order")
        return _call_with_supported_kwargs(
            fn,
            (item.text or item.body or item.title,),
            {
                "title": item.title,
                "url": item.url,
                "source_key": item.source_key,
                "location": item.chat_title,
                "author": item.author,
                "company": item.author,
                "budget_hint": item.budget_hint,
                "tags": item.tags,
                "min_fixed_usd": min_budget_usd,
                "require_explicit_usd": require_explicit_usd,
                "usd_kzt_rate": usd_kzt_rate,
                "gigs_only": gigs_only,
                "no_exchanges": no_exchanges,
                "no_paypal_only": no_paypal_only,
                "swarm_niche_only": swarm_niche_only,
            },
        )
    return _fallback_evaluate_item(
        item,
        min_score=min_score,
        min_budget_usd=min_budget_usd,
        require_explicit_usd=require_explicit_usd,
        usd_kzt_rate=usd_kzt_rate,
    )


def _compose_outreach(
    item: ExternalItem,
    evaluation: Any,
    *,
    developer_name: str,
) -> Any:
    if _outreach_mod is not None and hasattr(_outreach_mod, "compose_us_outreach"):
        fn = getattr(_outreach_mod, "compose_us_outreach")
        rate_obj = getattr(evaluation, "rate", None)
        est_usd = getattr(rate_obj, "estimated_project_usd", None) if rate_obj is not None else None
        if est_usd is None and rate_obj is not None:
            est_usd = getattr(rate_obj, "min_usd", None)
        policy_obj = getattr(evaluation, "policy", None)
        rails = getattr(policy_obj, "detected_card_rails", ()) if policy_obj is not None else ()
        return _call_with_supported_kwargs(
            fn,
            (item.title or "Engineering project", item.text or item.body or ""),
            {
                "company": item.author,
                "contact": item.contact,
                "budget_usd": est_usd,
                "stack": item.tags,
                "detected_rails": rails,
                "developer_name": developer_name,
            },
        )
    contact = (item.contact or item.url or item.author or "not specified").strip()
    rail = _extract_rail(evaluation)
    subject = f"Proposal: {item.title[:80]}" if item.title else "Freelance Development Proposal"
    short_reply = (
        f"Hi, I am {developer_name}, a remote software engineer experienced with your stack. "
        f"I can invoice directly in USD via {rail}."
    )
    return _FallbackUSOutreachPack(
        subject=subject,
        body=short_reply,
        short_reply=short_reply,
        direct_contact=contact,
        recommended_rail=rail,
    )


def _build_lead(item: ExternalItem, evaluation: Any, outreach: Any) -> Lead:
    source_type = item.source_type if item.source_type in VALID_SOURCES else SOURCE_RSS
    source_key = (item.source_key or source_type).strip()
    chat_id = normalize_chat_id(source_key) or source_type
    ext_id = (item.external_id or item.url or f"{source_key}:{item.title[:60]}").strip()
    msg_id = stable_external_message_id(ext_id)

    score = _extract_score(evaluation)
    budget_usd = _extract_budget_usd(evaluation, item)
    budget_str = (
        item.budget_hint
        or (f"${budget_usd:,.0f} USD" if budget_usd is not None else "USD (unspecified)")
    )
    stack_raw = _get_attr(evaluation, ("stack", "matched_stack", "skills"), None)
    stack = [str(s) for s in stack_raw] if stack_raw else list(item.tags[:8])
    pm_raw = _get_attr(evaluation, ("payment_methods", "card_rails", "detected_card_rails"), None)
    payment_methods = [str(p) for p in pm_raw] if pm_raw else [_extract_rail(evaluation, outreach)]
    reasons_raw = _get_attr(evaluation, ("reasons", "score_reasons"), None)
    if isinstance(reasons_raw, (list, tuple)):
        reason = "; ".join(str(r) for r in reasons_raw[:4])
    else:
        reason = str(reasons_raw or "")

    contact = (
        str(_get_attr(outreach, ("direct_contact", "contact"), "") or "")
        or item.contact
        or item.url
        or "not specified"
    )
    draft_reply = str(_get_attr(outreach, ("cold_email", "body", "message", "short_dm", "short_reply"), "") or "")

    return Lead(
        chat_id=chat_id,
        message_id=msg_id,
        text=item.text,
        chat_title=item.chat_title or source_key,
        msg_link=item.url,
        published_at=item.published_at,
        contact=contact,
        budget=budget_str,
        stack=stack,
        relevance_score=score,
        status=STATUS_NEW,
        draft_reply=draft_reply,
        title=item.title,
        category="us_usd_card",
        reason=reason,
        is_kzt_payment=False,
        source_type=source_type,
        source_key=source_key,
        external_id=ext_id,
        author=item.author,
        is_crypto_payment=False,
        payment_methods=payment_methods,
        budget_usd=budget_usd,
        language="en",
    )


def _make_audit_row(
    source_key: str,
    stats: dict[str, int],
    error: str = "",
) -> Any:
    fetched = int(stats.get("fetched", 0))
    matched = int(stats.get("matched", 0))
    crypto_rej = int(stats.get("crypto_rejected", 0))
    w2_rej = int(stats.get("w2_us_only_rejected", 0))
    scam_rej = int(stats.get("scam_rejected", 0))
    purity = round((matched / fetched) * 100.0, 2) if fetched > 0 else 0.0
    if fetched == 0:
        verdict = "EMPTY_OR_ERROR"
    elif crypto_rej / fetched >= 0.40:
        verdict = "PURGE_CRYPTO"
    elif w2_rej / fetched >= 0.70 and matched == 0:
        verdict = "PURGE_US_ONLY_W2"
    elif purity >= 50.0 and matched >= 1:
        verdict = "KEEP_US_GOLD"
    else:
        verdict = "KEEP_US_MIXED"

    if _ExternalUSSourceAuditRow is not None:
        return _call_with_supported_kwargs(
            _ExternalUSSourceAuditRow,
            (),
            {
                "source_key": source_key,
                "fetched_count": fetched,
                "allowed_count": matched,
                "crypto_rejected": crypto_rej,
                "w2_us_only_rejected": w2_rej,
                "scam_rejected": scam_rej,
                "with_usd_rate": int(stats.get("with_usd_rate", matched)),
                "with_direct_contact": int(stats.get("with_direct_contact", matched)),
                "avg_usd": float(stats.get("avg_usd", 0.0)),
                "purity_pct": purity,
                "verdict": verdict,
                "error": error,
            },
        )
    return _FallbackUSSourceAuditRow(
        source_key=source_key,
        fetched=fetched,
        matched=matched,
        crypto_rejected=crypto_rej,
        w2_us_only_rejected=w2_rej,
        scam_rejected=scam_rej,
        platform_wall_rejected=int(stats.get("platform_wall_rejected", 0)),
        low_score_rejected=int(stats.get("low_score_rejected", 0)),
        error=error,
    )


def _new_bucket_stats() -> dict[str, int]:
    return {
        "fetched": 0,
        "matched": 0,
        "crypto_rejected": 0,
        "w2_us_only_rejected": 0,
        "scam_rejected": 0,
        "platform_wall_rejected": 0,
        "low_score_rejected": 0,
    }


def _build_blueprint_safe(
    item: ExternalItem,
    evaluation: Any,
    *,
    usd_kzt_rate: float,
) -> tuple[Any, Any]:
    swarm_fit = getattr(evaluation, "swarm_fit", None)
    if swarm_fit is None:
        try:
            from ai_swarm_niche_scorer import evaluate_ai_swarm_fit

            swarm_fit = evaluate_ai_swarm_fit(
                item.text or item.body or "",
                title=item.title,
                tags=item.tags,
                budget_usd=_extract_budget_usd(evaluation, item),
                source_key=item.source_key,
                check_gig_filter=False,
            )
        except Exception:
            swarm_fit = None
    blueprint = None
    try:
        from ai_swarm_execution_blueprint import build_ai_swarm_blueprint

        niche = getattr(swarm_fit, "primary_niche", "") if swarm_fit is not None else ""
        if niche == "non_swarm":
            niche = ""
        agents = getattr(swarm_fit, "recommended_agents", None) if swarm_fit is not None else None
        if not agents:
            agents = None
        blueprint = build_ai_swarm_blueprint(
            item.title or "Direct software project",
            item.text or item.body or "",
            niche=niche,
            budget_usd=_extract_budget_usd(evaluation, item),
            recommended_agents=agents,
            client_name=item.author or "",
            source_url=item.url or "",
            usd_kzt_rate=usd_kzt_rate,
        )
    except Exception:
        blueprint = None
    return swarm_fit, blueprint


def filter_and_rank_us_items(
    items: Sequence[ExternalItem],
    *,
    min_score: int = 45,
    min_budget_usd: float = 150.0,
    require_explicit_usd: bool = False,
    limit: int = 25,
    usd_kzt_rate: float = 505.0,
    developer_name: str = "Alex",
    gigs_only: bool = False,
    no_exchanges: bool = False,
    no_paypal_only: bool = False,
    swarm_niche_only: bool = False,
) -> USScanReport:
    """Pure offline pipeline: dedupe, policy/score evaluate, compose outreach, and rank US orders."""
    started = time.monotonic()
    total_fetched = len(items)
    deduped_items, deduped_count = deduplicate_external_items(items)

    crypto_rejected = 0
    w2_us_only_rejected = 0
    scam_rejected = 0
    platform_wall_rejected = 0
    low_score_rejected = 0

    matched: list[USMatchedOrder] = []
    rejected_samples: list[tuple[str, str, str]] = []
    per_source_stats: dict[str, dict[str, int]] = {}

    for item in deduped_items:
        src_key = (item.source_key or item.source_type or "unknown").strip()
        src_stats = per_source_stats.setdefault(src_key, _new_bucket_stats())
        src_stats["fetched"] += 1

        evaluation = _evaluate_item(
            item,
            min_score=min_score,
            min_budget_usd=min_budget_usd,
            require_explicit_usd=require_explicit_usd,
            usd_kzt_rate=usd_kzt_rate,
            gigs_only=gigs_only,
            no_exchanges=no_exchanges,
            no_paypal_only=no_paypal_only,
            swarm_niche_only=swarm_niche_only,
        )

        if not _is_evaluation_allowed(evaluation):
            bucket = _classify_rejection(evaluation)
            src_stats[bucket] += 1
            if bucket == "crypto_rejected":
                crypto_rejected += 1
            elif bucket == "w2_us_only_rejected":
                w2_us_only_rejected += 1
            elif bucket == "scam_rejected":
                scam_rejected += 1
            elif bucket == "platform_wall_rejected":
                platform_wall_rejected += 1
            else:
                low_score_rejected += 1
            if len(rejected_samples) < _MAX_REJECTED_SAMPLES:
                rejected_samples.append(
                    (src_key, (item.title or "")[:80], _extract_reject_reason(evaluation) or bucket)
                )
            continue

        score = _extract_score(evaluation)
        if score < min_score:
            low_score_rejected += 1
            src_stats["low_score_rejected"] += 1
            if len(rejected_samples) < _MAX_REJECTED_SAMPLES:
                rejected_samples.append(
                    (src_key, (item.title or "")[:80], f"low_score: {score} < {min_score}")
                )
            continue

        budget_usd = _extract_budget_usd(evaluation, item)
        if budget_usd is not None and min_budget_usd > 0 and budget_usd < min_budget_usd:
            low_score_rejected += 1
            src_stats["low_score_rejected"] += 1
            if len(rejected_samples) < _MAX_REJECTED_SAMPLES:
                rejected_samples.append(
                    (
                        src_key,
                        (item.title or "")[:80],
                        f"budget_below_min: ${budget_usd:.0f} < ${min_budget_usd:.0f}",
                    )
                )
            continue

        outreach = _compose_outreach(item, evaluation, developer_name=developer_name)
        lead = _build_lead(item, evaluation, outreach)
        swarm_fit, blueprint = _build_blueprint_safe(item, evaluation, usd_kzt_rate=usd_kzt_rate)
        src_stats["matched"] += 1
        matched.append(
            USMatchedOrder(
                lead=lead,
                evaluation=evaluation,
                outreach=outreach,
                item=item,
                swarm_fit=swarm_fit,
                blueprint=blueprint,
            )
        )

    matched.sort(
        key=lambda m: (
            _extract_score(m.evaluation),
            getattr(m.swarm_fit, "swarm_score", 0) if m.swarm_fit is not None else 0,
            m.lead.budget_usd if m.lead.budget_usd is not None else -1.0,
        ),
        reverse=True,
    )
    if limit > 0:
        matched = matched[:limit]

    source_audit = [
        _make_audit_row(src_key, stats)
        for src_key, stats in sorted(per_source_stats.items())
    ]
    elapsed_sec = round(time.monotonic() - started, 4)

    return USScanReport(
        sources_scanned=len(per_source_stats),
        total_fetched=total_fetched,
        deduped_count=deduped_count,
        crypto_rejected=crypto_rejected,
        w2_us_only_rejected=w2_us_only_rejected,
        scam_rejected=scam_rejected,
        platform_wall_rejected=platform_wall_rejected,
        low_score_rejected=low_score_rejected,
        matched=matched,
        rejected_samples=rejected_samples,
        source_audit=source_audit,
        errors_by_source={},
        elapsed_sec=elapsed_sec,
    )


def _to_jsonable(obj: Any) -> Any:
    if is_dataclass(obj) and not isinstance(obj, type):
        return {k: _to_jsonable(v) for k, v in asdict(obj).items()}
    if isinstance(obj, dict):
        return {str(k): _to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(v) for v in obj]
    if isinstance(obj, Path):
        return str(obj)
    return obj


def _export_html(report: USScanReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if _digest_mod is not None and hasattr(_digest_mod, "build_us_order_cards") and hasattr(_digest_mod, "export_us_digest_html"):
        cards = _digest_mod.build_us_order_cards([m.lead for m in report.matched], max_cards=max(25, len(report.matched)))
        stats = {
            "sources_scanned": report.sources_scanned,
            "total_fetched": report.total_fetched,
            "crypto_rejected": report.crypto_rejected,
            "w2_us_only_rejected": report.w2_us_only_rejected,
            "scam_rejected": report.scam_rejected,
            "matched": len(report.matched),
        }
        _digest_mod.export_us_digest_html(path, cards, stats=stats)
        return

    rows_html: list[str] = []
    for idx, m in enumerate(report.matched, start=1):
        net_usd = _extract_net_usd(m.evaluation)
        net_str = f"${net_usd:,.2f}" if net_usd is not None else "n/a"
        rail = _extract_rail(m.evaluation, m.outreach)
        tz_badge = _extract_kz_badge(m.evaluation)
        swarm_badge = getattr(m.swarm_fit, "badge", "") if m.swarm_fit is not None else ""
        safe_url = (m.item.url or "").strip()
        if safe_url.lower().startswith(("http://", "https://")):
            title_cell = f"<a href='{html_escape(safe_url)}' rel='noopener noreferrer'>{html_escape(m.item.title)}</a>"
        else:
            title_cell = html_escape(m.item.title)
        rows_html.append(
            "<tr>"
            f"<td>{idx}</td>"
            f"<td>{_extract_score(m.evaluation)}</td>"
            f"<td>{title_cell}"
            f"{(' <small>' + html_escape(swarm_badge) + '</small>') if swarm_badge else ''}</td>"
            f"<td>{html_escape(m.lead.source_key)}</td>"
            f"<td>{html_escape(m.lead.budget)} (net {html_escape(net_str)})</td>"
            f"<td>{html_escape(rail)}</td>"
            f"<td>{html_escape(tz_badge)}</td>"
            f"<td>{html_escape(m.lead.contact)}</td>"
            "</tr>"
        )
    html = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<title>US USD-to-Card Radar Digest</title></head><body>"
        "<h1>US USD-to-Card Radar Digest</h1>"
        f"<p>Sources: {report.sources_scanned} | Fetched: {report.total_fetched} | "
        f"Matched: {len(report.matched)}</p>"
        "<table border='1' cellspacing='0' cellpadding='6'>"
        "<tr><th>#</th><th>Score</th><th>Title</th><th>Source</th>"
        "<th>Budget / Net Card</th><th>Rail</th><th>TZ</th><th>Contact</th></tr>"
        f"{''.join(rows_html)}"
        "</table></body></html>"
    )
    path.write_text(html, encoding="utf-8")


def _export_json(report: USScanReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if _digest_mod is not None:
        for fn_name in ("export_us_digest_json", "write_us_digest_json", "build_us_digest_json"):
            if hasattr(_digest_mod, fn_name):
                fn = getattr(_digest_mod, fn_name)
                result = _call_with_supported_kwargs(
                    fn,
                    (report,),
                    {"path": path, "output_path": path},
                )
                if isinstance(result, str) and not path.exists():
                    path.write_text(result, encoding="utf-8")
                elif isinstance(result, (dict, list)) and not path.exists():
                    path.write_text(
                        json.dumps(_to_jsonable(result), ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                return

    path.write_text(
        json.dumps(_to_jsonable(report), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


async def run_us_usd_card_scan(
    *,
    sources: Sequence[str] | None = None,
    limit_per_source: int = 30,
    max_age_hours: int = 720,
    min_score: int = 45,
    min_budget_usd: float = 150.0,
    require_explicit_usd: bool = False,
    limit: int = 25,
    usd_kzt_rate: float = 505.0,
    github_token: str = "",
    export_html_path: str | Path | None = None,
    export_json_path: str | Path | None = None,
    developer_name: str = "Alex",
    gigs_only: bool = True,
    direct_swarm_mode: bool = True,
    no_exchanges: bool | None = None,
    no_paypal_only: bool | None = None,
    swarm_niche_only: bool | None = None,
) -> USScanReport:
    """Run full async fetch + policy/score filtering + outreach + 20-agent blueprint + optional digest export."""
    started = time.monotonic()
    effective_no_exchanges = direct_swarm_mode if no_exchanges is None else no_exchanges
    effective_no_paypal_only = direct_swarm_mode if no_paypal_only is None else no_paypal_only
    effective_swarm_only = direct_swarm_mode if swarm_niche_only is None else swarm_niche_only

    effective_sources = sources
    if effective_sources is None:
        if direct_swarm_mode:
            try:
                from us_source_aggregator import DEFAULT_US_DIRECT_SWARM_SOURCES

                effective_sources = DEFAULT_US_DIRECT_SWARM_SOURCES
            except Exception:
                effective_sources = None
        elif gigs_only:
            try:
                from us_source_aggregator import DEFAULT_US_GIG_SOURCES

                effective_sources = DEFAULT_US_GIG_SOURCES
            except Exception:
                effective_sources = None

    aggregator = USSourceAggregator(github_token=github_token)
    agg_report = await aggregator.fetch_all(
        sources=effective_sources,
        limit_per_source=limit_per_source,
        max_age_hours=max_age_hours,
        worldwide_only=True,
        exclude_crypto=True,
    )

    report = filter_and_rank_us_items(
        agg_report.items,
        min_score=min_score,
        min_budget_usd=min_budget_usd,
        require_explicit_usd=require_explicit_usd,
        limit=limit,
        usd_kzt_rate=usd_kzt_rate,
        developer_name=developer_name,
        gigs_only=gigs_only,
        no_exchanges=effective_no_exchanges,
        no_paypal_only=effective_no_paypal_only,
        swarm_niche_only=effective_swarm_only,
    )

    report.sources_scanned = len(agg_report.results_by_source)
    report.total_fetched = agg_report.total_fetched
    report.deduped_count += agg_report.deduped_count
    report.errors_by_source = dict(agg_report.errors_by_source)
    report.elapsed_sec = round(time.monotonic() - started, 4)

    # Ensure sources that returned 0 items or errored also appear in source_audit.
    existing_audit_keys = {
        str(_get_attr(row, ("source_key", "source"), "")) for row in report.source_audit
    }
    for src_key, err in sorted(agg_report.errors_by_source.items()):
        if src_key not in existing_audit_keys:
            report.source_audit.append(_make_audit_row(src_key, _new_bucket_stats(), error=err))
            existing_audit_keys.add(src_key)

    if export_html_path:
        _export_html(report, Path(export_html_path))
    if export_json_path:
        _export_json(report, Path(export_json_path))

    return report


def format_us_scan_cli_report(report: USScanReport) -> str:
    """Render a concise, readable CLI summary of a ``USScanReport``."""
    lines: list[str] = [
        "=== US USD-to-Card Radar Scan ===",
        (
            f"Sources: {report.sources_scanned} | Fetched: {report.total_fetched} | "
            f"Deduped: {report.deduped_count} | Matched: {len(report.matched)} | "
            f"Time: {report.elapsed_sec:.2f}s"
        ),
        (
            f"Rejected -> crypto: {report.crypto_rejected}, "
            f"w2/us-only: {report.w2_us_only_rejected}, "
            f"scam: {report.scam_rejected}, "
            f"platform-wall: {report.platform_wall_rejected}, "
            f"low-score/budget: {report.low_score_rejected}"
        ),
    ]

    if not report.matched:
        lines.append("No matching US USD-to-Card orders found.")
    else:
        lines.append("")
        for idx, m in enumerate(report.matched, start=1):
            score = _extract_score(m.evaluation)
            net_usd = _extract_net_usd(m.evaluation)
            net_part = f" | Net card: ${net_usd:,.2f}" if net_usd is not None else ""
            rail = _extract_rail(m.evaluation, m.outreach)
            tz_badge = _extract_kz_badge(m.evaluation)
            tz_part = f" | {tz_badge}" if tz_badge else ""
            swarm_badge = getattr(m.swarm_fit, "badge", "") if m.swarm_fit is not None else ""
            swarm_part = f" | {swarm_badge}" if swarm_badge else ""
            lines.append(f"{idx}. [{score}] {m.item.title} ({m.lead.source_key}){swarm_part}")
            lines.append(
                f"   Budget: {m.lead.budget}{net_part} | Rail: {rail}{tz_part}"
            )
            if m.blueprint is not None:
                lines.append(
                    f"   Swarm: {m.blueprint.total_agents} agents (~{m.blueprint.estimated_delivery_hours}h) | "
                    f"Quote: ${m.blueprint.recommended_quote_usd:,.0f} via {m.blueprint.recommended_rail} "
                    f"(net ${m.blueprint.net_usd_on_card:,.0f} / {m.blueprint.net_kzt_on_card:,.0f} KZT)"
                )
            lines.append(f"   Contact: {m.lead.contact}")
            if m.item.url:
                lines.append(f"   Link: {m.item.url}")

    if report.errors_by_source:
        lines.append("")
        lines.append("Source errors:")
        for src_key, err in sorted(report.errors_by_source.items()):
            lines.append(f"  - {src_key}: {err}")

    return "\n".join(lines)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the US USD-to-Card Direct AI-Swarm freelance radar scan pipeline."
    )
    parser.add_argument(
        "--sources",
        default="",
        help="Comma-separated US sources to scan (default: direct-client AI-swarm sources).",
    )
    parser.add_argument("--limit-per-source", type=int, default=30)
    parser.add_argument("--max-age-hours", type=int, default=720)
    parser.add_argument("--min-score", type=int, default=45)
    parser.add_argument("--min-budget-usd", type=float, default=150.0)
    parser.add_argument("--require-explicit-usd", action="store_true")
    parser.add_argument("--allow-exchanges", action="store_true", help="Opt-in to allow freelance exchanges.")
    parser.add_argument("--include-jobs", action="store_true", help="Opt-in to include full-time employment jobs.")
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--usd-kzt-rate", type=float, default=505.0)
    parser.add_argument("--github-token", default="")
    parser.add_argument("--developer-name", default="Alex")
    parser.add_argument("--export-html", default=None)
    parser.add_argument("--export-json", default=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Standalone CLI entrypoint for running the US USD-to-Card scan pipeline."""
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    sources = [s.strip() for s in args.sources.split(",") if s.strip()] or None

    report = asyncio.run(
        run_us_usd_card_scan(
            sources=sources,
            limit_per_source=args.limit_per_source,
            max_age_hours=args.max_age_hours,
            min_score=args.min_score,
            min_budget_usd=args.min_budget_usd,
            require_explicit_usd=args.require_explicit_usd,
            limit=args.limit,
            usd_kzt_rate=args.usd_kzt_rate,
            github_token=args.github_token,
            export_html_path=args.export_html,
            export_json_path=args.export_json,
            developer_name=args.developer_name,
            gigs_only=not args.include_jobs,
            direct_swarm_mode=not args.allow_exchanges and not args.include_jobs,
            no_exchanges=not args.allow_exchanges,
        )
    )
    print(format_us_scan_cli_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
