"""Unified v6 AI-Reader Freelance Radar Pipeline (US USD + Kazakhstan KZT, <=72h, ZERO RUB/RF).

Replaces the legacy spam-prone GitHub/regex polling loop with a single clean
AI-reading pipeline:
1. Fetches all Chrome-verified v6 sources concurrently (max_age_hours=72 = 3 days):
   - Verified Discourse hire/marketplace/paid-work boards (full topic bodies)
   - Verified Kazakhstan KZT/USD Telegram channels (t.me/s/..., zero RUB/RF)
   - Verified RSS service-request feeds + Chrome-rendered JS boards (Playwright)
   - Hacker News SEEKING FREELANCER + maintainer-only GitHub USD bounties
2. Fast deterministic pre-filter:
   - Strict <= 72h freshness window
   - Hard zero-RUB / zero-RF bank/legal killer
   - Hard [Bounty Proposal] beggar / [For Hire] self-promo / obvious vacancy killer
   - Hard KYC exchange killer (Upwork/Fiverr/Freelancer/FL/Kwork)
3. Full-text AI Order Reader (`ai_order_reader.evaluate_orders_batch`):
   - Reads the ENTIRE post via local gemini-router (http://127.0.0.1:4000)
   - Skips ANY employment/full-time/part-time/long-term role or `too_complex` project
   - Never hallucinates budgets (if absent -> "Не указан", zero fake $1,500!)
4. Saves accepted orders into `LeadStorage` (`leads.db`) with deduplication and
   renders crisp Russian Telegram cards with age, complexity, honest budget, AI
   summary, direct contact, and `/blueprint <id>` support.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import html
import logging
import os
from pathlib import Path
import subprocess
import time
from typing import Any

from ai_order_reader import (
    AIOrderVerdict,
    DEFAULT_MAX_AGE_HOURS,
    DEFAULT_READER_MODEL,
    DEFAULT_ROUTER_URL,
    check_fast_reject,
    evaluate_orders_batch,
    format_post_age_ru,
)
from ai_swarm_execution_blueprint import AISwarmBlueprint, build_ai_swarm_blueprint
from browser_board_fetcher import CATALOG_PATH, fetch_v6_extra_sources
from contracts import (
    ExternalFetchResult,
    ExternalItem,
    Lead,
    LeadStorageProtocol,
    SOURCE_RSS,
    STATUS_NEW,
)
from us_discourse_orders_fetcher import USDiscourseOrdersFetcher
from us_github_fiat_fetcher import USGitHubFiatFetcher
from us_hn_contract_fetcher import USHNContractFetcher
from us_kz_card_payout_guard import inspect_kz_card_payout
from us_source_aggregator import deduplicate_external_items

logger = logging.getLogger(__name__)

DEFAULT_USD_KZT_RATE = 505.0
MAX_AI_CANDIDATES_PER_SCAN = 45
_AI_SEEN_TTL_SEC = 86400.0
_AI_SEEN_CACHE: dict[str, float] = {}


@dataclass(slots=True)
class V6AcceptedOrder:
    item: ExternalItem
    verdict: AIOrderVerdict
    lead: Lead
    blueprint: AISwarmBlueprint | None = None
    is_new_in_db: bool = True


@dataclass(slots=True)
class V6SkippedOrder:
    source_key: str
    title: str
    url: str
    reason: str
    why: str


@dataclass(slots=True)
class V6ScanReport:
    sources_scanned: int = 0
    total_fetched: int = 0
    after_dedup: int = 0
    fast_rejected: int = 0
    ai_checked: int = 0
    ai_rejected: int = 0
    accepted: list[V6AcceptedOrder] = field(default_factory=list)
    new_leads: list[Lead] = field(default_factory=list)
    skipped_samples: list[V6SkippedOrder] = field(default_factory=list)
    errors_by_source: dict[str, str] = field(default_factory=dict)
    elapsed_sec: float = 0.0


def _resolve_github_token(explicit_token: str = "") -> str:
    tok = (explicit_token or os.getenv("GITHUB_TOKEN", "")).strip()
    if tok:
        return tok
    try:
        out = subprocess.check_output(
            ["gh", "auth", "token"],
            stderr=subprocess.DEVNULL,
            timeout=3,
            text=True,
        ).strip()
        return out
    except Exception:
        return ""


def _build_lead_from_v6(
    item: ExternalItem,
    verdict: AIOrderVerdict,
    *,
    usd_kzt_rate: float = DEFAULT_USD_KZT_RATE,
) -> Lead:
    budget_usd: float | None = None
    is_kzt = verdict.region == "KZ_KZT" or verdict.budget_currency == "KZT"
    if verdict.budget_amount is not None:
        if verdict.budget_currency == "KZT":
            budget_usd = round(verdict.budget_amount / max(1.0, usd_kzt_rate), 2)
        elif verdict.budget_currency == "EUR":
            budget_usd = round(verdict.budget_amount * 1.08, 2)
        else:
            budget_usd = round(verdict.budget_amount, 2)

    contact = verdict.direct_contact or item.contact or item.url
    payment_methods = ["Kaspi/Halyk/Freedom (KZT)"] if is_kzt else ["Wise / Paysend / SWIFT → карта KZ"]
    region_tag = "KZ_KZT" if is_kzt else "US_USD"
    stack = [region_tag, verdict.complexity]
    for tag in item.tags[:4]:
        if tag and tag not in stack:
            stack.append(tag)

    return Lead(
        chat_id=item.source_key,
        message_id=0,
        chat_title=item.chat_title or item.source_key,
        text=(item.body or item.text or item.title)[:4000],
        msg_link=item.url,
        published_at=item.published_at,
        sender_username=item.author,
        contact=contact,
        budget=verdict.budget_label,
        stack=stack,
        relevance_score=verdict.score,
        status=STATUS_NEW,
        title=item.title[:180],
        category=f"{region_tag}:{verdict.complexity}",
        reason=verdict.summary_ru or verdict.why_verdict,
        is_kzt_payment=is_kzt,
        source_type=item.source_type,
        source_key=item.source_key,
        external_id=item.external_id or item.url,
        author=item.author,
        is_crypto_payment=False,
        payment_methods=payment_methods,
        budget_usd=budget_usd,
        language="ru" if is_kzt else "en",
    )


async def run_v6_ai_radar_scan(
    *,
    storage: LeadStorageProtocol | None = None,
    catalog_path: Path = CATALOG_PATH,
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
    limit: int = 12,
    router_url: str = DEFAULT_ROUTER_URL,
    model: str = DEFAULT_READER_MODEL,
    usd_kzt_rate: float = DEFAULT_USD_KZT_RATE,
    include_browser_boards: bool = True,
    skip_already_in_db: bool = False,
    github_token: str = "",
) -> V6ScanReport:
    """Execute the complete unified v6 AI-Reader scan across all verified US + KZ sources."""
    started = time.monotonic()
    report = V6ScanReport()
    gh_tok = _resolve_github_token(github_token)

    async def _fetch_discourse() -> list[ExternalFetchResult]:
        try:
            from us_discourse_orders_fetcher import load_discourse_boards

            boards = load_discourse_boards(catalog_path)
            fetcher = USDiscourseOrdersFetcher(boards=boards, max_concurrency=6)
            return await fetcher.fetch_all(
                limit_per_board=12,
                max_age_hours=max_age_hours,
            )
        except Exception as exc:
            return [ExternalFetchResult(source_type=SOURCE_RSS, target="discourse_direct", error=str(exc))]

    async def _fetch_hn() -> list[ExternalFetchResult]:
        try:
            fetcher = USHNContractFetcher()
            res = await fetcher.fetch(limit=20, max_age_hours=max_age_hours)
            return [res]
        except Exception as exc:
            return [ExternalFetchResult(source_type=SOURCE_RSS, target="hn_contract", error=str(exc))]

    async def _fetch_github() -> list[ExternalFetchResult]:
        try:
            fetcher = USGitHubFiatFetcher(token=gh_tok)
            res = await fetcher.fetch(limit=15, max_age_hours=max_age_hours, exclude_crypto=True)
            return [res]
        except Exception as exc:
            return [ExternalFetchResult(source_type=SOURCE_RSS, target="github_fiat", error=str(exc))]

    async def _fetch_kz_freelance() -> list[ExternalFetchResult]:
        try:
            from kz_freelance_fetcher import fetch_kz_freelance_orders

            return await fetch_kz_freelance_orders(limit_per_category=12)
        except Exception as exc:
            return [ExternalFetchResult(source_type=SOURCE_RSS, target="kz_freelance", error=str(exc))]

    async def _fetch_us_craigslist() -> list[ExternalFetchResult]:
        try:
            from us_craigslist_gigs_fetcher import fetch_us_craigslist_gigs

            return await fetch_us_craigslist_gigs(max_age_hours=max_age_hours, limit_per_city=4)
        except Exception as exc:
            return [ExternalFetchResult(source_type=SOURCE_RSS, target="us_craigslist", error=str(exc))]

    disc_res, extra_res, hn_res, gh_res, kz_fl_res, cl_res = await asyncio.gather(
        _fetch_discourse(),
        fetch_v6_extra_sources(
            catalog_path=catalog_path,
            max_age_hours=max_age_hours,
            limit_per_source=15,
            include_browser_boards=include_browser_boards,
        ),
        _fetch_hn(),
        _fetch_github(),
        _fetch_kz_freelance(),
        _fetch_us_craigslist(),
    )

    all_results: list[ExternalFetchResult] = [
        *kz_fl_res,
        *cl_res,
        *disc_res,
        *extra_res,
        *hn_res,
        *gh_res,
    ]
    report.sources_scanned = len(all_results)

    raw_items: list[ExternalItem] = []
    for res in all_results:
        if res.error:
            report.errors_by_source[res.target] = res.error
        if res.items:
            raw_items.extend(res.items)

    report.total_fetched = len(raw_items)
    deduped, _ = deduplicate_external_items(raw_items)
    report.after_dedup = len(deduped)

    # Stage 2: Fast deterministic pre-filter (age <=72h, zero RUB/RF, zero exchanges, zero obvious vacancies/beggars)
    now_mono = time.monotonic()
    ai_candidates: list[ExternalItem] = []
    for item in deduped:
        ext_id = item.external_id or item.url
        cache_key = f"{item.source_type}:{ext_id}"
        if skip_already_in_db:
            seen_until = _AI_SEEN_CACHE.get(cache_key, 0.0)
            if seen_until > now_mono:
                continue
            if storage is not None and ext_id:
                existing = storage.get_lead_by_external_id(item.source_type, ext_id)
                if existing is not None:
                    _AI_SEEN_CACHE[cache_key] = now_mono + _AI_SEEN_TTL_SEC
                    continue

        rejected, reason = check_fast_reject(
            item.title,
            item.body or item.text,
            published_at=item.published_at,
            max_age_hours=max_age_hours,
        )
        if rejected:
            report.fast_rejected += 1
            if skip_already_in_db and ext_id:
                _AI_SEEN_CACHE[cache_key] = now_mono + _AI_SEEN_TTL_SEC
            if len(report.skipped_samples) < 40:
                report.skipped_samples.append(
                    V6SkippedOrder(item.source_key, item.title[:90], item.url, reason, "Быстрый фильтр")
                )
            continue

        # Block KYC freelance exchanges & PayPal-only explicitly
        kz_check = inspect_kz_card_payout(
            item.body or item.text,
            title=item.title,
            url=item.url,
            source_key=item.source_key,
        )
        if not kz_check.allowed:
            report.fast_rejected += 1
            if skip_already_in_db and ext_id:
                _AI_SEEN_CACHE[cache_key] = now_mono + _AI_SEEN_TTL_SEC
            if len(report.skipped_samples) < 40:
                report.skipped_samples.append(
                    V6SkippedOrder(
                        item.source_key,
                        item.title[:90],
                        item.url,
                        f"payout_guard:{kz_check.block_category or kz_check.block_reason}",
                        kz_check.block_reason,
                    )
                )
            continue

        ai_candidates.append(item)

    # Prioritize newest posts first and cap LLM fanout cleanly
    ai_candidates.sort(key=lambda it: it.published_at or "", reverse=True)
    ai_candidates = ai_candidates[:MAX_AI_CANDIDATES_PER_SCAN]
    report.ai_checked = len(ai_candidates)

    # Stage 3: Full-text AI Order Reader via local gemini-router
    verdicts = await evaluate_orders_batch(
        ai_candidates,
        router_url=router_url,
        model=model,
        max_age_hours=max_age_hours,
        max_concurrency=8,
    )

    accepted_pairs: list[tuple[ExternalItem, AIOrderVerdict]] = []
    for item, verdict in zip(ai_candidates, verdicts):
        ext_id = item.external_id or item.url
        cache_key = f"{item.source_type}:{ext_id}"
        if verdict.verdict != "ACCEPT":
            report.ai_rejected += 1
            if verdict.checked_by_llm and ext_id:
                _AI_SEEN_CACHE[cache_key] = now_mono + _AI_SEEN_TTL_SEC
            if len(report.skipped_samples) < 40:
                report.skipped_samples.append(
                    V6SkippedOrder(
                        item.source_key,
                        item.title[:90],
                        item.url,
                        verdict.skip_reason or "ai_skip",
                        verdict.why_verdict,
                    )
                )
            continue
        accepted_pairs.append((item, verdict))

    # Rank: explicit budget + higher score + easy before medium + freshest first
    accepted_pairs.sort(
        key=lambda pair: (
            1 if pair[1].budget_amount is not None else 0,
            pair[1].score,
            1 if pair[1].complexity == "easy" else 0,
            pair[0].published_at or "",
        ),
        reverse=True,
    )

    for item, verdict in accepted_pairs[:limit]:
        lead = _build_lead_from_v6(item, verdict, usd_kzt_rate=usd_kzt_rate)
        is_new = True
        if storage is not None:
            saved_lead, is_new = storage.save_lead(lead)
            lead = saved_lead
            if is_new:
                report.new_leads.append(lead)
            ext_id = item.external_id or item.url
            if ext_id:
                _AI_SEEN_CACHE[f"{item.source_type}:{ext_id}"] = now_mono + _AI_SEEN_TTL_SEC

        bp: AISwarmBlueprint | None = None
        try:
            bp = build_ai_swarm_blueprint(
                item.title,
                item.body or item.text,
                budget_usd=lead.budget_usd,
                source_url=item.url,
                client_name=item.author,
                usd_kzt_rate=usd_kzt_rate,
            )
        except Exception:
            bp = None

        report.accepted.append(
            V6AcceptedOrder(
                item=item,
                verdict=verdict,
                lead=lead,
                blueprint=bp,
                is_new_in_db=is_new,
            )
        )

    report.elapsed_sec = round(time.monotonic() - started, 2)
    return report


def format_v6_order_card_html(order: V6AcceptedOrder, *, index: int | None = None) -> str:
    """Render a clean, honest Russian Telegram HTML card for a v6 AI-verified order."""
    v = order.verdict
    it = order.item
    lead = order.lead

    region_badge = "🇰🇿 KZ / KZT" if v.region == "KZ_KZT" else "🇺🇸 USD → карта KZ"
    diff_badge = "🟢 Easy" if v.complexity == "easy" else "🟡 Medium"
    days_part = f" (~{v.estimated_days:g} дн)" if v.estimated_days else ""
    age_badge = format_post_age_ru(it.published_at)

    # Honest budget line — NEVER fabricate $1,500 when budget is missing!
    if v.budget_amount is not None:
        if v.budget_currency == "KZT":
            budget_line = f"💰 <b>{html.escape(v.budget_label)}</b> (Kaspi/Halyk/Freedom)"
        elif order.blueprint is not None and not order.blueprint.budget_is_estimated:
            budget_line = (
                f"💰 <b>{html.escape(v.budget_label)}</b> "
                f"(via {html.escape(order.blueprint.recommended_rail)} → на карту ~${order.blueprint.net_usd_on_card:,.0f} / "
                f"{order.blueprint.net_kzt_on_card:,.0f} ₸)"
            )
        else:
            budget_line = f"💰 <b>{html.escape(v.budget_label)}</b>"
    else:
        budget_line = "💰 Бюджет: <b>не указан в посте</b>"

    prefix = f"<b>{index}. " if index is not None else "<b>"
    id_part = f" [#{lead.id}]" if lead.id else ""
    title = html.escape((it.title or "Без названия")[:100])
    src = html.escape(it.source_key or "")
    summary = html.escape(v.summary_ru or v.why_verdict or "")
    contact = html.escape(v.direct_contact or it.url or "")
    url = html.escape(it.url or "")

    lines = [
        f"{prefix}[{v.score}]{id_part} {title}</b>",
        f"{region_badge} | {diff_badge}{days_part} | {html.escape(age_badge)} | <code>{src}</code>",
        budget_line,
    ]
    if summary:
        lines.append(f"📝 {summary}")
    if contact and contact != url:
        lines.append(f"📬 Контакт: <code>{contact}</code>")
    if url:
        lines.append(f"🔗 {url}")
    if lead.id:
        lines.append(f"🤖 План роя: <code>/blueprint {lead.id}</code>")
    return "\n".join(lines)


def format_v6_scan_summary_html(report: V6ScanReport, *, max_cards: int = 8) -> str:
    """Render full Telegram HTML summary for /scan and /swarmscan."""
    header = (
        "🤖 <b>AI-Reader Radar v6 (US USD + KZ KZT • ≤3 дня • 0 RUB/РФ • 0 вакансий)</b>\n"
        f"Источников: {report.sources_scanned} | Собрано: {report.total_fetched} | "
        f"Отсечено до ИИ: {report.fast_rejected} | ИИ прочитал: {report.ai_checked} "
        f"(скип: {report.ai_rejected}) | <b>Принято: {len(report.accepted)}</b> ({report.elapsed_sec:.1f}с)"
    )
    if not report.accepted:
        lines = [
            header,
            "",
            "За последние <b>3 дня</b> подходящих разовых заказов не нашлось — весь шлак (вакансии, full-time, сложные проекты, рубли) ИИ отсек.",
        ]
        if report.skipped_samples:
            lines.append("\n<i>Примеры отсеянного ИИ:</i>")
            for sk in report.skipped_samples[:5]:
                lines.append(f"• <s>{html.escape(sk.title[:65])}</s> — <code>{html.escape(sk.reason)}</code>")
        return "\n".join(lines)

    parts = [header]
    for idx, order in enumerate(report.accepted[:max_cards], start=1):
        parts.append("")
        parts.append(format_v6_order_card_html(order, index=idx))
    return "\n".join(parts)
