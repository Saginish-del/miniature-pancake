"""Market intelligence and lead funnel analytics over leads.db."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import html
import statistics
from typing import Any, Sequence

from budget_intelligence import parse_budget_insight
from contracts import Lead, STATUS_APPLIED, STATUS_NEW, STATUS_SKIPPED
from order_heuristics import classify_order_niche

__all__ = [
    "NicheStats",
    "SourceStats",
    "MarketSnapshot",
    "compute_market_snapshot",
    "compute_snapshot_from_storage",
    "format_analytics_html",
    "format_analytics_ascii",
]


@dataclass(slots=True)
class NicheStats:
    """Aggregated statistics for a single freelance niche."""

    niche: str
    count: int
    median_usd: float | None
    crypto_count: int
    kzt_count: int


@dataclass(slots=True)
class SourceStats:
    """Aggregated funnel statistics for a single lead source."""

    source_key: str
    total: int
    applied: int
    skipped: int
    avg_score: float
    crypto_or_kzt: int


@dataclass(slots=True)
class MarketSnapshot:
    """Full market intelligence and lead funnel snapshot."""

    total_leads: int
    new_count: int
    applied_count: int
    skipped_count: int
    crypto_share_pct: float
    kzt_share_pct: float
    median_budget_usd: float | None
    top_niches: list[NicheStats]
    top_sources: list[SourceStats]


def _extract_budget_usd(lead: Lead) -> float | None:
    if lead.budget_usd is not None and lead.budget_usd > 0:
        return float(lead.budget_usd)

    budget_hint = lead.budget if lead.budget and lead.budget != "не указан" else ""
    combined = f"{budget_hint} {lead.title} {lead.text}".strip()
    if not combined:
        return None

    insight = parse_budget_insight(combined)
    if insight.usd_estimate is not None and insight.usd_estimate > 0:
        return float(insight.usd_estimate)
    return None


def _safe_median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return round(float(statistics.median(values)), 2)


def _pct(part: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round((part / total) * 100.0, 1)


def _fmt_usd(value: float | None) -> str:
    if value is None:
        return "n/a"
    if value >= 10.0:
        return f"${value:,.0f}"
    return f"${value:.2f}".rstrip("0").rstrip(".")


def _ascii_bar(value: int, max_value: int, width: int = 16) -> str:
    if max_value <= 0 or value <= 0:
        return "." * width
    filled = max(1, int(round((value / max_value) * width)))
    filled = min(width, filled)
    return "#" * filled + "." * (width - filled)


def compute_market_snapshot(leads: Sequence[Lead]) -> MarketSnapshot:
    """Compute a deterministic MarketSnapshot from an in-memory sequence of Leads."""
    total_leads = len(leads)
    new_count = 0
    applied_count = 0
    skipped_count = 0
    crypto_total = 0
    kzt_total = 0
    all_budgets: list[float] = []

    niche_counts: dict[str, int] = defaultdict(int)
    niche_budgets: dict[str, list[float]] = defaultdict(list)
    niche_crypto: dict[str, int] = defaultdict(int)
    niche_kzt: dict[str, int] = defaultdict(int)

    source_total: dict[str, int] = defaultdict(int)
    source_applied: dict[str, int] = defaultdict(int)
    source_skipped: dict[str, int] = defaultdict(int)
    source_score_sum: dict[str, int] = defaultdict(int)
    source_crypto_or_kzt: dict[str, int] = defaultdict(int)

    for lead in leads:
        if lead.status == STATUS_NEW:
            new_count += 1
        elif lead.status == STATUS_APPLIED:
            applied_count += 1
        elif lead.status == STATUS_SKIPPED:
            skipped_count += 1

        is_crypto = bool(lead.is_crypto_payment)
        is_kzt = bool(lead.is_kzt_payment)
        if is_crypto:
            crypto_total += 1
        if is_kzt:
            kzt_total += 1

        budget_usd = _extract_budget_usd(lead)
        if budget_usd is not None:
            all_budgets.append(budget_usd)

        niche = classify_order_niche(
            f"{lead.title}\n{lead.text}",
            stack=lead.stack,
        )
        niche_counts[niche] += 1
        if budget_usd is not None:
            niche_budgets[niche].append(budget_usd)
        if is_crypto:
            niche_crypto[niche] += 1
        if is_kzt:
            niche_kzt[niche] += 1

        source_key = (lead.source_key or lead.chat_id or lead.source_type or "unknown").strip()
        source_total[source_key] += 1
        if lead.status == STATUS_APPLIED:
            source_applied[source_key] += 1
        elif lead.status == STATUS_SKIPPED:
            source_skipped[source_key] += 1
        source_score_sum[source_key] += int(lead.relevance_score)
        if is_crypto or is_kzt:
            source_crypto_or_kzt[source_key] += 1

    top_niches = [
        NicheStats(
            niche=niche,
            count=count,
            median_usd=_safe_median(niche_budgets[niche]),
            crypto_count=niche_crypto[niche],
            kzt_count=niche_kzt[niche],
        )
        for niche, count in niche_counts.items()
    ]
    top_niches.sort(key=lambda item: (-item.count, item.niche))

    top_sources = [
        SourceStats(
            source_key=source_key,
            total=total,
            applied=source_applied[source_key],
            skipped=source_skipped[source_key],
            avg_score=round(source_score_sum[source_key] / total, 1) if total > 0 else 0.0,
            crypto_or_kzt=source_crypto_or_kzt[source_key],
        )
        for source_key, total in source_total.items()
    ]
    top_sources.sort(key=lambda item: (-item.total, -item.avg_score, item.source_key))

    return MarketSnapshot(
        total_leads=total_leads,
        new_count=new_count,
        applied_count=applied_count,
        skipped_count=skipped_count,
        crypto_share_pct=_pct(crypto_total, total_leads),
        kzt_share_pct=_pct(kzt_total, total_leads),
        median_budget_usd=_safe_median(all_budgets),
        top_niches=top_niches,
        top_sources=top_sources,
    )


def compute_snapshot_from_storage(storage: Any, *, limit: int = 1000) -> MarketSnapshot:
    """Load recent leads from LeadStorage (or compatible repository) and compute snapshot."""
    lim = max(0, int(limit))
    leads = storage.list_leads(limit=lim)
    return compute_market_snapshot(leads)


def format_analytics_html(snapshot: MarketSnapshot) -> str:
    """Render a MarketSnapshot as an HTML-escaped Telegram message."""
    if snapshot.total_leads == 0:
        return (
            "<b>📊 Market Analytics</b>\n"
            "No leads collected yet."
        )

    esc = html.escape
    conversion_pct = _pct(snapshot.applied_count, snapshot.total_leads)
    lines: list[str] = [
        "<b>📊 Market Analytics</b>",
        (
            f"Leads: <b>{snapshot.total_leads}</b> "
            f"(new: {snapshot.new_count} | applied: {snapshot.applied_count} | "
            f"skipped: {snapshot.skipped_count})"
        ),
        f"Apply rate: <b>{conversion_pct:.1f}%</b>",
        (
            f"Payments: Crypto <b>{snapshot.crypto_share_pct:.1f}%</b> | "
            f"KZT <b>{snapshot.kzt_share_pct:.1f}%</b>"
        ),
        f"Median budget: <b>{esc(_fmt_usd(snapshot.median_budget_usd))}</b>",
    ]

    if snapshot.top_niches:
        lines.append("")
        lines.append("<b>Top Niches</b>")
        for item in snapshot.top_niches[:10]:
            tags: list[str] = []
            if item.crypto_count:
                tags.append(f"crypto:{item.crypto_count}")
            if item.kzt_count:
                tags.append(f"kzt:{item.kzt_count}")
            suffix = f" ({', '.join(tags)})" if tags else ""
            lines.append(
                f"• <code>{esc(item.niche)}</code>: <b>{item.count}</b> "
                f"— med {esc(_fmt_usd(item.median_usd))}{esc(suffix)}"
            )

    if snapshot.top_sources:
        lines.append("")
        lines.append("<b>Top Sources</b>")
        for src in snapshot.top_sources[:10]:
            lines.append(
                f"• <code>{esc(src.source_key)}</code>: <b>{src.total}</b> "
                f"(ok:{src.applied} skip:{src.skipped} | avg:{src.avg_score:.1f} | "
                f"$/₸:{src.crypto_or_kzt})"
            )

    return "\n".join(lines)


def format_analytics_ascii(snapshot: MarketSnapshot) -> str:
    """Render a MarketSnapshot as a clean terminal table with ASCII bar charts."""
    lines: list[str] = [
        "=== Market Analytics ===",
        (
            f"Total: {snapshot.total_leads} | New: {snapshot.new_count} | "
            f"Applied: {snapshot.applied_count} | Skipped: {snapshot.skipped_count}"
        ),
        (
            f"Crypto: {snapshot.crypto_share_pct:.1f}% | "
            f"KZT: {snapshot.kzt_share_pct:.1f}% | "
            f"Median Budget: {_fmt_usd(snapshot.median_budget_usd)}"
        ),
    ]

    if snapshot.total_leads == 0:
        lines.append("(no leads)")
        return "\n".join(lines)

    if snapshot.top_niches:
        lines.append("")
        lines.append("Top Niches:")
        niches = snapshot.top_niches[:10]
        max_niche_count = max(item.count for item in niches)
        name_w = max(len("Niche"), max(len(item.niche) for item in niches))
        header = f"  {'Niche':<{name_w}}  {'Bar':<16}  {'Cnt':>4}  {'Median':>8}  {'Cryp':>4}  {'KZT':>4}"
        lines.append(header)
        lines.append("  " + "-" * (len(header) - 2))
        for item in niches:
            bar = _ascii_bar(item.count, max_niche_count, width=16)
            lines.append(
                f"  {item.niche:<{name_w}}  {bar}  {item.count:>4}  "
                f"{_fmt_usd(item.median_usd):>8}  {item.crypto_count:>4}  {item.kzt_count:>4}"
            )

    if snapshot.top_sources:
        lines.append("")
        lines.append("Top Sources:")
        sources = snapshot.top_sources[:10]
        max_src_total = max(item.total for item in sources)
        src_w = min(28, max(len("Source"), max(len(item.source_key) for item in sources)))
        header = (
            f"  {'Source':<{src_w}}  {'Bar':<14}  {'Tot':>4}  "
            f"{'App':>4}  {'Skp':>4}  {'Avg':>5}  {'C/K':>4}"
        )
        lines.append(header)
        lines.append("  " + "-" * (len(header) - 2))
        for src in sources:
            label = src.source_key[:src_w]
            bar = _ascii_bar(src.total, max_src_total, width=14)
            lines.append(
                f"  {label:<{src_w}}  {bar}  {src.total:>4}  "
                f"{src.applied:>4}  {src.skipped:>4}  {src.avg_score:>5.1f}  {src.crypto_or_kzt:>4}"
            )

    return "\n".join(lines)
