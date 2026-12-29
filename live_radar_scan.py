"""Standalone CLI tool for live multi-source freelance/bounty radar scans.

Runs without Telegram bot tokens or MTProto credentials. Fetches items from
Superteam Earn, TG Web previews, GitHub Issues, RSS/JSON boards, and Reddit,
applies payment/legal-docs policy, prefiltering, dedup, contact & budget
intelligence, scoring, optional LLM classification, and Markdown/CSV exports.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
from typing import Any

from budget_intelligence import format_budget_badge, parse_budget_insight
from contact_extractor import extract_all_contacts
from contracts import (
    BotConfig,
    DEFAULT_LLM_FILTER_MODEL,
    DEFAULT_MIN_BUDGET_USD,
    DEFAULT_ROUTER_URL,
    ExternalItem,
    ExternalSource,
    Lead,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
    compute_canonical_text_hash,
    load_dotenv_file,
    stable_external_message_id,
)
from dedup_engine import deduplicate_leads
from docs_and_kyc_shield import format_docs_shield_badge, inspect_docs_and_kyc
from external_sources import ExternalRadarFetcher
from lead_exporter import write_leads_export
from llm_filter import LLMPostFilter, prefilter_post
from payment_policy import detect_legal_docs_requirement
from scoring import apply_filter_result_to_lead, enrich_lead

SUPPORTED_SOURCES: tuple[str, ...] = (
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
    SOURCE_GITHUB,
    SOURCE_RSS,
    SOURCE_REDDIT,
)
DEFAULT_CLI_SOURCES = "superteam,tg_web,github,rss"
_FALLBACK_CONTACTS: frozenset[str] = frozenset(
    {"", "не указан", "не указано", "в посте (см. ссылку)", "none", "unknown", "n/a", "-"}
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a live multi-source freelance & crypto-bounty radar scan."
    )
    parser.add_argument(
        "--sources",
        default=DEFAULT_CLI_SOURCES,
        help=f"Comma-separated subset of {','.join(SUPPORTED_SOURCES)} (default: {DEFAULT_CLI_SOURCES})",
    )
    parser.add_argument(
        "--use-llm",
        action="store_true",
        help="Classify surviving candidates using LLMPostFilter.",
    )
    parser.add_argument(
        "--llm-max",
        type=int,
        default=24,
        help="Max top candidates to send to LLM when --use-llm is set (default: 24).",
    )
    parser.add_argument("--router-url", default=DEFAULT_ROUTER_URL, help="LLM router base URL.")
    parser.add_argument("--model", default=DEFAULT_LLM_FILTER_MODEL, help="LLM filter model name.")
    parser.add_argument("--min-score", type=int, default=45, help="Minimum relevance score (default: 45).")
    parser.add_argument(
        "--min-budget",
        type=float,
        default=DEFAULT_MIN_BUDGET_USD,
        help=f"Minimum budget USD threshold (default: {DEFAULT_MIN_BUDGET_USD}).",
    )
    parser.add_argument(
        "--crypto-kzt-only",
        action="store_true",
        help="Keep only orders with explicit Crypto or KZT/Kaspi/Halyk payment.",
    )
    parser.add_argument(
        "--allow-kyc-platforms",
        action="store_true",
        help="Allow KYC-walled platforms (FL.ru, Kwork, Freelancehunt, Upwork, etc.) instead of blocking them.",
    )
    parser.add_argument(
        "--preset",
        default="",
        help="Optional curated source preset (kz_kzt_focus, crypto_bounty_hunter, appsec_auditor, python_bot_sniper, full_radar).",
    )
    parser.add_argument(
        "--us-usd-card",
        action="store_true",
        help="US USD-to-Card mode: scan direct-client AI-swarm US/global freelance orders paid in USD fiat to KZ card; excludes exchanges, PayPal-only, full-time jobs, crypto & W-2.",
    )
    parser.add_argument(
        "--us-swarm-direct",
        action="store_true",
        help="Direct-client 20-agent AI-Swarm US USD-to-KZ-Card scan (15 Discourse boards + HN + GitHub; zero exchanges, zero PayPal-only, zero full-time jobs).",
    )
    parser.add_argument(
        "--export-us-html",
        type=str,
        default="",
        help="Export US USD-to-Card HTML report when --us-usd-card or --us-swarm-direct is active.",
    )
    parser.add_argument("--limit", type=int, default=25, help="Max orders to display (default: 25).")
    parser.add_argument("--json-out", default="", help="Optional path to write full JSON report.")
    parser.add_argument("--export-md", default="", help="Optional path to export leads as Markdown.")
    parser.add_argument("--export-csv", default="", help="Optional path to export leads as CSV.")
    parser.add_argument("--export-html", default="", help="Optional path to export standalone HTML report.")
    parser.add_argument("--digest-md", default="", help="Optional path to write grouped Markdown digest.")
    parser.add_argument("--save-db", default="", help="Optional SQLite leads.db path to persist matched leads.")
    return parser.parse_args(argv)


def build_sources(config: BotConfig, requested: list[str]) -> list[ExternalSource]:
    sources: list[ExternalSource] = []
    for name in requested:
        if name == SOURCE_SUPERTEAM:
            sources.extend(ExternalSource(SOURCE_SUPERTEAM, t) for t in config.superteam_targets)
        elif name == SOURCE_TG_WEB:
            sources.extend(ExternalSource(SOURCE_TG_WEB, t) for t in config.tg_web_channels)
        elif name == SOURCE_GITHUB:
            targets = (*config.github_queries, *config.github_repos)
            sources.extend(ExternalSource(SOURCE_GITHUB, t) for t in targets)
        elif name == SOURCE_RSS:
            sources.extend(ExternalSource(SOURCE_RSS, t) for t in config.rss_feeds)
        elif name == SOURCE_REDDIT:
            sources.extend(ExternalSource(SOURCE_REDDIT, t) for t in config.reddit_subreddits)
    return sources


def _item_to_lead(item: ExternalItem) -> Lead:
    return Lead(
        chat_id=item.source_key or f"{item.source_type}:unknown",
        message_id=stable_external_message_id(item.external_id or item.url or item.title),
        text=item.text,
        chat_title=item.chat_title,
        msg_link=item.url,
        published_at=item.published_at,
        contact=item.contact or "не указан",
        budget=item.budget_hint or "не указан",
        title=item.title,
        source_type=item.source_type,
        source_key=item.source_key,
        external_id=item.external_id,
        author=item.author,
        is_crypto_payment=item.is_crypto_hint,
    )


def _is_fallback_contact(contact: str | None) -> bool:
    return (contact or "").strip().lower() in _FALLBACK_CONTACTS


def _enrich_lead_contact(lead: Lead, fallback_author: str = "") -> Lead:
    if not _is_fallback_contact(lead.contact):
        return lead
    ignore = (lead.source_key,) if lead.source_type == SOURCE_TG_WEB and lead.source_key else ()
    extracted = extract_all_contacts(
        f"{lead.title}\n{lead.text}",
        ignore_handles=ignore,
        fallback_author=fallback_author or lead.author,
        fallback_url=lead.msg_link,
    )
    if extracted.best:
        lead.contact = extracted.best
    return lead


def _get_budget_insight(lead: Lead, min_budget_usd: float) -> Any:
    raw_budget = (lead.budget or "").strip()
    if raw_budget and raw_budget.lower() not in {"не указан", "не указано", "unknown", "n/a"}:
        insight = parse_budget_insight(raw_budget, min_budget_usd=min_budget_usd)
        if insight.usd_estimate is not None:
            return insight
    return parse_budget_insight(f"{lead.title}\n{lead.text}", min_budget_usd=min_budget_usd)


def _enrich_lead_budget(lead: Lead, min_budget_usd: float) -> Lead:
    insight = _get_budget_insight(lead, min_budget_usd)
    if insight.usd_estimate is not None:
        if lead.budget_usd is None:
            lead.budget_usd = insight.usd_estimate
        if _is_fallback_contact(lead.budget) and insight.raw_display:
            lead.budget = insight.raw_display
    return lead


def _dev_signal_rank(lead: Lead) -> int:
    try:
        from non_dev_filter import has_strong_dev_signal
        from order_heuristics import classify_order_niche

        combined = f"{lead.title or ''} {lead.text or ''}"
        has_dev = has_strong_dev_signal(combined) or bool(lead.stack)
        niche = classify_order_niche(combined, stack=lead.stack or ())
        if niche != "general_dev" and has_dev:
            return 2
        if has_dev or niche != "general_dev":
            return 1
    except Exception:
        pass
    return 0


def _lead_sort_key(lead: Lead) -> tuple[int, int, int, int]:
    return (
        int(bool(lead.is_kzt_payment)),
        int(bool(lead.is_crypto_payment)),
        _dev_signal_rank(lead),
        int(lead.relevance_score),
    )


def _select_stratified_candidates(
    candidates: list[tuple[ExternalItem, Lead]],
    llm_cap: int,
) -> list[tuple[ExternalItem, Lead]]:
    """Select up to llm_cap candidates via round-robin across source types to prevent source starvation.

    Within each source_type bucket, candidates are prioritized by (KZT, Crypto, dev_signal, score).
    Explicit KZT/Kaspi dev candidates are guaranteed front-of-line slots first.
    """
    if len(candidates) <= llm_cap:
        return sorted(candidates, key=lambda pair: _lead_sort_key(pair[1]), reverse=True)

    selected: list[tuple[ExternalItem, Lead]] = []
    seen_ids: set[int] = set()

    # 1. Always guarantee Kazakhstan KZT/Kaspi candidates first (up to a third of the cap)
    kzt_pairs = [p for p in candidates if p[1].is_kzt_payment]
    kzt_pairs.sort(key=lambda pair: (_dev_signal_rank(pair[1]), int(pair[1].relevance_score)), reverse=True)
    for pair in kzt_pairs[: max(1, llm_cap // 3)]:
        selected.append(pair)
        seen_ids.add(id(pair))

    # 2. Group remaining candidates by source_type and round-robin across them
    buckets: dict[str, list[tuple[ExternalItem, Lead]]] = {}
    for pair in candidates:
        if id(pair) in seen_ids:
            continue
        stype = pair[0].source_type or "unknown"
        buckets.setdefault(stype, []).append(pair)

    for stype in buckets:
        buckets[stype].sort(key=lambda pair: _lead_sort_key(pair[1]), reverse=True)

    # Preferred rotation order balances direct RU/KZ orders with crypto bounties
    bucket_order = [
        st for st in (SOURCE_SUPERTEAM, SOURCE_TG_WEB, SOURCE_RSS, SOURCE_GITHUB, SOURCE_REDDIT)
        if st in buckets
    ]
    for st in buckets:
        if st not in bucket_order:
            bucket_order.append(st)

    while len(selected) < llm_cap and bucket_order:
        next_order: list[str] = []
        for st in bucket_order:
            if len(selected) >= llm_cap:
                break
            q = buckets[st]
            if q:
                selected.append(q.pop(0))
                if q:
                    next_order.append(st)
        bucket_order = next_order

    return selected


async def run_scan(args: argparse.Namespace) -> dict[str, Any]:
    load_dotenv_file()
    preset_name = str(getattr(args, "preset", "") or "").strip()
    effective_min_score = int(args.min_score)
    effective_min_budget = float(args.min_budget)
    effective_crypto_kzt_only = bool(args.crypto_kzt_only)

    if preset_name:
        from source_presets import build_preset_sources, get_preset

        preset = get_preset(preset_name)
        requested = list(preset.sources)
        effective_min_budget = max(effective_min_budget, preset.min_budget_usd) if preset.min_budget_usd else effective_min_budget
        effective_crypto_kzt_only = effective_crypto_kzt_only or preset.crypto_kzt_only
        config = BotConfig(
            tg_api_id=0,
            tg_api_hash="",
            router_url=args.router_url,
            filter_model=args.model,
            min_budget_usd=effective_min_budget,
            github_token=os.getenv("GITHUB_TOKEN", "").strip(),
        )
        sources = build_preset_sources(preset)
    else:
        requested = [s.strip().lower() for s in args.sources.split(",") if s.strip()]
        invalid = [s for s in requested if s not in SUPPORTED_SOURCES]
        if invalid:
            raise ValueError(f"Unsupported sources: {', '.join(invalid)}. Allowed: {', '.join(SUPPORTED_SOURCES)}")

        config = BotConfig(
            tg_api_id=0,
            tg_api_hash="",
            router_url=args.router_url,
            filter_model=args.model,
            min_budget_usd=effective_min_budget,
            github_token=os.getenv("GITHUB_TOKEN", "").strip(),
        )
        sources = build_sources(config, requested)

    fetcher = ExternalRadarFetcher(config, max_concurrency=6)
    results = await fetcher.fetch_sources(sources)

    fetched_by_source: dict[str, int] = {s: 0 for s in requested}
    errors: list[str] = []
    all_items: list[ExternalItem] = []

    for res in results:
        fetched_by_source[res.source_type] = fetched_by_source.get(res.source_type, 0) + len(res.items)
        if res.error:
            errors.append(f"{res.source_type}:{res.target} -> {res.error}")
        all_items.extend(res.items)

    strict_platform_wall = not bool(getattr(args, "allow_kyc_platforms", False))
    legal_docs_rejected = 0
    platform_kyc_wall_rejected = 0
    legal_docs_samples: list[tuple[str, str, str]] = []
    prefiltered_out = 0
    deduped = 0
    llm_rejected = 0
    seen_hashes: set[str] = set()
    candidates: list[tuple[ExternalItem, Lead]] = []

    for item in all_items:
        outbound_urls = [t[4:] for t in (item.tags or ()) if isinstance(t, str) and t.startswith("url:")]
        shield = inspect_docs_and_kyc(
            item.text,
            title=item.title,
            url=item.url,
            contact=item.contact,
            outbound_urls=outbound_urls,
            source_key=item.source_key,
            strict_platform_wall=strict_platform_wall,
        )
        if shield.blocked:
            if shield.category == "platform_kyc_wall":
                platform_kyc_wall_rejected += 1
            else:
                legal_docs_rejected += 1
            if len(legal_docs_samples) < 10:
                sig = shield.matched_signals[0] if shield.matched_signals else shield.category
                legal_docs_samples.append((item.source_key, f"{shield.category}:{sig}", (item.title or item.text)[:70]))
            continue

        req_legal, reason = detect_legal_docs_requirement(item.text)
        if req_legal:
            legal_docs_rejected += 1
            if len(legal_docs_samples) < 10:
                legal_docs_samples.append((item.source_key, reason, (item.title or item.text)[:70]))
            continue

        pf_res = prefilter_post(
            item.text,
            source_type=item.source_type,
            title=item.title,
            flair=item.flair,
            min_budget_usd=args.min_budget,
            url=item.url,
            contact=item.contact,
            outbound_urls=outbound_urls,
            source_key=item.source_key,
            strict_platform_wall=strict_platform_wall,
        )
        passed = pf_res[0] if isinstance(pf_res, tuple) else bool(pf_res)
        if not passed:
            prefiltered_out += 1
            continue

        canon_hash = compute_canonical_text_hash(item.text)
        if canon_hash and canon_hash in seen_hashes:
            deduped += 1
            continue
        if canon_hash:
            seen_hashes.add(canon_hash)

        lead = _item_to_lead(item)
        lead = enrich_lead(lead) or lead
        lead = _enrich_lead_contact(lead, fallback_author=item.author)
        lead = _enrich_lead_budget(lead, args.min_budget)
        candidates.append((item, lead))

    llm_checked = 0
    if args.use_llm and candidates:
        llm_cap = max(1, int(args.llm_max))
        llm_candidates = _select_stratified_candidates(candidates, llm_cap)
        llm_checked = len(llm_candidates)
        llm = LLMPostFilter(
            router_url=args.router_url,
            model=args.model,
            timeout_sec=35.0,
        )
        posts = [
            {
                "text": item.text,
                "sender_username": item.author or None,
                "chat_username": item.source_key,
                "source_type": item.source_type,
                "title": item.title,
                "flair": item.flair,
                "min_budget_usd": args.min_budget,
            }
            for item, _ in llm_candidates
        ]
        llm_results = await llm.analyze_posts_batch_async(posts, concurrency=6, batch_size=6)
        surviving: list[Lead] = []
        for (item, lead), f_res in zip(llm_candidates, llm_results):
            if not f_res.is_order:
                llm_rejected += 1
                continue
            updated = apply_filter_result_to_lead(lead, f_res) or lead
            updated = _enrich_lead_contact(updated, fallback_author=item.author)
            updated = _enrich_lead_budget(updated, args.min_budget)
            surviving.append(updated)
        leads = surviving
    else:
        leads = [lead for _, lead in candidates]

    leads = [
        lead for lead in leads
        if lead.relevance_score >= effective_min_score
        and (not effective_crypto_kzt_only or lead.is_kzt_payment or lead.is_crypto_payment)
    ]
    leads, fuzzy_deduped = deduplicate_leads(leads, threshold=0.72)
    deduped += fuzzy_deduped
    leads.sort(key=_lead_sort_key, reverse=True)

    if args.export_md:
        md_path = Path(args.export_md)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        write_leads_export(leads, md_path, fmt="md")
    if args.export_csv:
        csv_path = Path(args.export_csv)
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        write_leads_export(leads, csv_path, fmt="csv")
    if getattr(args, "digest_md", ""):
        from digest_builder import build_digest_markdown

        digest_path = Path(args.digest_md)
        digest_path.parent.mkdir(parents=True, exist_ok=True)
        digest_path.write_text(build_digest_markdown(leads), encoding="utf-8")
    saved_to_db = 0
    if getattr(args, "save_db", ""):
        from storage import LeadStorage

        db_storage = LeadStorage(args.save_db)
        try:
            saved_leads = db_storage.save_leads(leads)
            saved_to_db = len(saved_leads)
        finally:
            db_storage.close()

    lead_dicts: list[dict[str, Any]] = []
    for lead in leads[: max(0, args.limit)]:
        d = asdict(lead)
        badge = format_budget_badge(_get_budget_insight(lead, effective_min_budget))
        if badge:
            d["budget_badge"] = badge
        shield_verdict = inspect_docs_and_kyc(
            lead.text,
            title=lead.title,
            url=lead.msg_link,
            contact=lead.contact,
            source_key=lead.source_key,
            strict_platform_wall=strict_platform_wall,
        )
        d["docs_badge"] = format_docs_shield_badge(shield_verdict)
        lead_dicts.append(d)

    report_dict: dict[str, Any] = {
        "preset": preset_name,
        "saved_to_db": saved_to_db,
        "strict_platform_wall": strict_platform_wall,
        "sources_requested": requested,
        "sources_total": len(sources),
        "fetched_total": len(all_items),
        "fetched_by_source": fetched_by_source,
        "errors": errors,
        "platform_kyc_wall_rejected": platform_kyc_wall_rejected,
        "legal_docs_rejected": legal_docs_rejected,
        "legal_docs_samples": [
            {"source_key": s, "reason": r, "title": t} for s, r, t in legal_docs_samples
        ],
        "prefiltered_out": prefiltered_out,
        "deduped": deduped,
        "llm_used": bool(args.use_llm),
        "llm_checked": llm_checked,
        "llm_rejected": llm_rejected,
        "leads_matched": len(leads),
        "leads": lead_dicts,
    }

    if getattr(args, "export_html", ""):
        from batch_report_exporter import write_html_report

        write_html_report(report_dict, leads[: max(0, args.limit)], args.export_html)

    return report_dict


def print_report(report: dict[str, Any], limit: int, min_budget_usd: float = DEFAULT_MIN_BUDGET_USD) -> None:
    print("=== LIVE RADAR SCAN SUMMARY ===")
    print(f"Sources scanned : {report['sources_total']} ({', '.join(report['sources_requested'])})")
    print(f"Items fetched   : {report['fetched_total']} | By source: {report['fetched_by_source']}")
    print(
        f"Rejected        : platform_kyc_wall={report.get('platform_kyc_wall_rejected', 0)} | "
        f"legal_docs={report['legal_docs_rejected']} | "
        f"prefilter={report['prefiltered_out']} | deduped={report['deduped']} | "
        f"llm_rejected={report['llm_rejected']}/{report.get('llm_checked', 0)}"
    )
    print(f"Leads matched   : {report['leads_matched']}")
    if report["errors"]:
        print("\n--- Errors ---")
        for err in report["errors"]:
            print(f"  ! {err}")
    if report["legal_docs_samples"]:
        print("\n--- Docs / KYC-Platform Rejected Samples ---")
        for sample in report["legal_docs_samples"]:
            print(f"  x [{sample['source_key']}] ({sample['reason']}) {sample['title']}")

    top_leads = report["leads"][: max(0, limit)]
    print(f"\n--- Top {len(top_leads)} Live Orders ---")
    for lead in top_leads:
        badges = []
        if lead.get("is_kzt_payment"):
            badges.append("🔥KZT")
        if lead.get("is_crypto_payment"):
            badges.append("🪙CRYPTO")
        badge_str = " / ".join(badges) if badges else "STD"
        title = (lead.get("title") or lead.get("text") or "").replace("\n", " ")[:90]
        budget = lead.get("budget") or "не указан"
        budget_badge = lead.get("budget_badge") or format_budget_badge(
            parse_budget_insight(f"{budget} {lead.get('text', '')}", min_budget_usd=min_budget_usd)
        )
        budget_display = f"{budget} [{budget_badge}]" if budget_badge else budget
        stack = ", ".join(lead.get("stack") or []) or "-"
        contact = lead.get("contact") or "не указан"
        url = lead.get("msg_link") or "-"
        src = lead.get("source_key") or lead.get("source_type")
        print(f"[{lead['relevance_score']:>3}] [{badge_str}] [{src}] {title} | {budget_display} | {stack} | {contact} | {url}")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(argv)
    from source_presets import is_us_usd_card_preset

    if args.us_swarm_direct or args.us_usd_card or is_us_usd_card_preset(args.preset or ""):
        from us_pipeline_runner import format_us_scan_cli_report, run_us_usd_card_scan

        export_html_path = args.export_us_html or args.export_html or None
        export_json_path = args.json_out or None
        min_budget_usd = max(args.min_budget, 150.0) if args.min_budget else 150.0
        report = asyncio.run(
            run_us_usd_card_scan(
                limit=args.limit,
                min_score=args.min_score,
                min_budget_usd=min_budget_usd,
                export_html_path=export_html_path,
                export_json_path=export_json_path,
                direct_swarm_mode=True,
                gigs_only=True,
                no_exchanges=True,
                no_paypal_only=True,
                swarm_niche_only=True,
            )
        )
        print(format_us_scan_cli_report(report))
        return 0

    report = asyncio.run(run_scan(args))
    print_report(report, args.limit, min_budget_usd=args.min_budget)
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nJSON report saved to: {out_path}")
    if args.export_md:
        print(f"Markdown export saved to: {args.export_md}")
    if args.export_csv:
        print(f"CSV export saved to: {args.export_csv}")
    if getattr(args, "export_html", ""):
        print(f"HTML report saved to: {args.export_html}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
