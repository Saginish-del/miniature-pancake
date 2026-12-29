"""Curated one-click source and filter presets for tg-scout radar.

Used by CLI (`--preset`) and Telegram bot (`/preset`) to quickly switch
active external sources and filtering thresholds without manual .env edits.
Zero third-party dependencies (stdlib + contracts).
"""

from __future__ import annotations

from dataclasses import dataclass
import html

from contracts import (
    DEFAULT_GITHUB_QUERIES,
    DEFAULT_GITHUB_REPOS,
    DEFAULT_MIN_BUDGET_USD,
    DEFAULT_MIN_SCORE,
    DEFAULT_RSS_FEEDS,
    DEFAULT_SUPERTEAM_TARGETS,
    DEFAULT_TG_WEB_CHANNELS,
    SOURCE_GITHUB,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
    ExternalSource,
)

_HN_FREELANCE_FEED = (
    "https://hn.algolia.com/api/v1/search_by_date"
    "?query=%22SEEKING+FREELANCER%22&tags=comment&hitsPerPage=20"
)
_CRYPTOJOBSLIST_RSS = "https://cryptojobslist.com/rss"
_TON_GRANTS_REPO = "ton-society/grants-and-bounties"

_REMOTIVE_API = "https://remotive.com/api/remote-jobs"
_JOBICY_API = "https://jobicy.com/api/v2/remote-jobs"
_REMOTEOK_API = "https://remoteok.com/api"
_HIMALAYAS_API = "https://himalayas.app/jobs/api"
_WORKING_NOMADS_API = "https://www.workingnomads.com/api/exposed_jobs/"
_WWR_PROGRAMMING_RSS = "https://weworkremotely.com/categories/remote-programming-jobs.rss"
_WWR_FULLSTACK_RSS = "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss"
_WWR_DEVOPS_RSS = "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss"
_REALWORK_RSS = "https://realworkfromanywhere.com/feed"
_AUTHENTIC_JOBS_RSS = "https://authenticjobs.com/feed/"
_NODESK_RSS = "https://nodesk.co/feed.xml"
_JOBSPRESSO_RSS = "https://jobspresso.co/feed/"

_APPSEC_GITHUB_QUERIES: tuple[str, ...] = (
    'is:issue is:open ("security" OR "audit" OR "vulnerability" OR "pentest") ("bounty" OR "reward")',
    'is:issue is:open ("smart contract" OR "solidity" OR "ton" OR "func") ("audit" OR "bounty")',
    'is:issue is:open label:security,bounty,"\U0001f48e Bounty"',
)


@dataclass(slots=True, frozen=True)
class RadarPreset:
    """Immutable bundle of source targets and filtering thresholds."""

    name: str
    title: str
    description: str
    sources: tuple[str, ...]
    tg_web_channels: tuple[str, ...]
    github_queries: tuple[str, ...]
    github_repos: tuple[str, ...]
    rss_feeds: tuple[str, ...]
    superteam_targets: tuple[str, ...]
    min_score: int
    min_budget_usd: float
    crypto_kzt_only: bool
    no_legal_docs_only: bool


RADAR_PRESETS: dict[str, RadarPreset] = {
    "kz_kzt_focus": RadarPreset(
        name="kz_kzt_focus",
        title="KZ / CIS (KZT & Kaspi — Direct Only)",
        description=(
            "Kazakhstan & CIS direct-contact freelance orders with KZT/Kaspi/Halyk "
            "or crypto payouts and ZERO FL.ru/Kwork/KYC/ИП/ТОО walls."
        ),
        sources=(SOURCE_TG_WEB,),
        tg_web_channels=(
            "kzfreelance",
            "program_job",
            "freelancetaverna",
            "freeworkfeed",
            "vakansii_tehspecialists",
            "job_python",
        ),
        github_queries=(),
        github_repos=(),
        rss_feeds=(),
        superteam_targets=(),
        min_score=70,
        min_budget_usd=25.0,
        crypto_kzt_only=False,
        no_legal_docs_only=True,
    ),
    "crypto_bounty_hunter": RadarPreset(
        name="crypto_bounty_hunter",
        title="Crypto Bounty Hunter (No-KYC)",
        description=(
            "Pure crypto-paid bounties and Web3 gigs across Superteam Earn, "
            "GitHub bounty issues, TON grants, and direct crypto Telegram/RSS feeds."
        ),
        sources=(SOURCE_SUPERTEAM, SOURCE_GITHUB, SOURCE_TG_WEB, SOURCE_RSS),
        tg_web_channels=(
            "cryptojobslist",
            "web3hiring",
        ),
        github_queries=DEFAULT_GITHUB_QUERIES,
        github_repos=(_TON_GRANTS_REPO,),
        rss_feeds=(
            _CRYPTOJOBSLIST_RSS,
        ),
        superteam_targets=("bounty",),
        min_score=72,
        min_budget_usd=50.0,
        crypto_kzt_only=True,
        no_legal_docs_only=True,
    ),
    "appsec_auditor": RadarPreset(
        name="appsec_auditor",
        title="AppSec & Smart-Contract Auditor",
        description=(
            "Application security, pentesting, vulnerability research, and "
            "smart-contract audit bounties on GitHub, Superteam, and Web3 feeds."
        ),
        sources=(SOURCE_SUPERTEAM, SOURCE_GITHUB, SOURCE_RSS),
        tg_web_channels=(),
        github_queries=_APPSEC_GITHUB_QUERIES,
        github_repos=(_TON_GRANTS_REPO,),
        rss_feeds=(),
        superteam_targets=("bounty",),
        min_score=75,
        min_budget_usd=100.0,
        crypto_kzt_only=False,
        no_legal_docs_only=True,
    ),
    "python_bot_sniper": RadarPreset(
        name="python_bot_sniper",
        title="Python / Bot / Scraper Sniper (No-Docs)",
        description=(
            "High-velocity Python, aiogram/Telegram bot, parser/scraper, and "
            "automation orders across direct-contact TG Web, HN Freelance, and GitHub."
        ),
        sources=(SOURCE_TG_WEB, SOURCE_RSS, SOURCE_GITHUB),
        tg_web_channels=(
            "kzfreelance",
            "job_python",
            "program_job",
            "freelancetaverna",
            "freeworkfeed",
            "vakansii_tehspecialists",
            "normrabota",
        ),
        github_queries=(DEFAULT_GITHUB_QUERIES[1],),
        github_repos=(_TON_GRANTS_REPO,),
        rss_feeds=(
            _HN_FREELANCE_FEED,
        ),
        superteam_targets=(),
        min_score=70,
        min_budget_usd=30.0,
        crypto_kzt_only=False,
        no_legal_docs_only=True,
    ),
    "full_radar": RadarPreset(
        name="full_radar",
        title="Full Radar (All Default Sources)",
        description=(
            "All verified default sources from contracts.py with balanced "
            "quality score and budget thresholds."
        ),
        sources=(SOURCE_TG_WEB, SOURCE_GITHUB, SOURCE_RSS, SOURCE_SUPERTEAM),
        tg_web_channels=DEFAULT_TG_WEB_CHANNELS,
        github_queries=DEFAULT_GITHUB_QUERIES,
        github_repos=DEFAULT_GITHUB_REPOS,
        rss_feeds=DEFAULT_RSS_FEEDS,
        superteam_targets=DEFAULT_SUPERTEAM_TARGETS,
        min_score=DEFAULT_MIN_SCORE,
        min_budget_usd=DEFAULT_MIN_BUDGET_USD,
        crypto_kzt_only=False,
        no_legal_docs_only=True,
    ),
    "us_usd_card_hunter": RadarPreset(
        name="us_usd_card_hunter",
        title="US USD-to-Card Hunter (Wise / Payoneer / Direct USD)",
        description=(
            "US/Global remote USD-paid contracts with direct card/bank payouts "
            "(Wise, Payoneer, SWIFT, Visa Direct) and zero crypto or W-2/US-only restrictions."
        ),
        sources=(SOURCE_RSS, SOURCE_GITHUB),
        tg_web_channels=(),
        github_queries=(
            'is:issue is:open ("$500" OR "$1000") freelance OR contract -crypto -USDC -USDT -solana -ton',
        ),
        github_repos=(),
        rss_feeds=(
            _HN_FREELANCE_FEED,
            _REMOTIVE_API,
            _JOBICY_API,
            _REMOTEOK_API,
            _HIMALAYAS_API,
            _WORKING_NOMADS_API,
            _WWR_PROGRAMMING_RSS,
            _WWR_FULLSTACK_RSS,
            _WWR_DEVOPS_RSS,
            _REALWORK_RSS,
            _AUTHENTIC_JOBS_RSS,
            _NODESK_RSS,
            _JOBSPRESSO_RSS,
        ),
        superteam_targets=(),
        min_score=70,
        min_budget_usd=100.0,
        crypto_kzt_only=False,
        no_legal_docs_only=True,
    ),
    "us_startup_contracts": RadarPreset(
        name="us_startup_contracts",
        title="US Startup Founder Direct Contracts (USD Fiat)",
        description=(
            "Direct US startup founder and tech contracts paid in USD fiat via bank wire, "
            "Wise, or card (HN, Himalayas, Remotive, GitHub USD issues)."
        ),
        sources=(SOURCE_RSS, SOURCE_GITHUB),
        tg_web_channels=(),
        github_queries=(
            'is:issue is:open "contract" ("$500" OR "$1000" OR "$2000") -crypto -USDC -USDT',
        ),
        github_repos=(),
        rss_feeds=(
            _HN_FREELANCE_FEED,
            _HIMALAYAS_API,
            _REMOTIVE_API,
            _REALWORK_RSS,
        ),
        superteam_targets=(),
        min_score=72,
        min_budget_usd=200.0,
        crypto_kzt_only=False,
        no_legal_docs_only=True,
    ),
    "us_high_ticket_dev": RadarPreset(
        name="us_high_ticket_dev",
        title="US High-Ticket Dev Contracts ($50+/hr, $1K+ USD)",
        description=(
            "High-ticket US & global remote development contracts ($50+/hr or $1,000+ USD fixed) "
            "across HN, Himalayas, RemoteOK, WWR, and GitHub USD fiat issues."
        ),
        sources=(SOURCE_RSS, SOURCE_GITHUB),
        tg_web_channels=(),
        github_queries=(
            'is:issue is:open ("$1000" OR "$2000" OR "$5000") contract -crypto -USDC -USDT',
        ),
        github_repos=(),
        rss_feeds=(
            _HN_FREELANCE_FEED,
            _HIMALAYAS_API,
            _REMOTEOK_API,
            _WWR_PROGRAMMING_RSS,
            _WWR_FULLSTACK_RSS,
        ),
        superteam_targets=(),
        min_score=55,
        min_budget_usd=500.0,
        crypto_kzt_only=False,
        no_legal_docs_only=True,
    ),
    "us_ai_swarm_direct": RadarPreset(
        name="us_ai_swarm_direct",
        title="US AI-Swarm Direct Clients (Zero Exchanges, Wise/Paysend to KZ Card)",
        description=(
            "Direct-client software/AI/n8n/SaaS/WebGL/plugin orders across 15 public "
            "Discourse communities, HN SEEKING FREELANCER, and GitHub USD issues — "
            "zero freelance exchanges, zero PayPal-only traps, zero full-time jobs, zero crypto."
        ),
        sources=(SOURCE_RSS, SOURCE_GITHUB),
        tg_web_channels=(),
        github_queries=(
            'is:issue is:open ("$300" OR "$500" OR "$1000" OR "$2000") (ai OR agent OR n8n OR fastapi OR nextjs OR plugin) -crypto -USDC -USDT -solana',
        ),
        github_repos=(),
        rss_feeds=(
            _HN_FREELANCE_FEED,
            "https://community.n8n.io/c/jobs/13.json",
            "https://community.make.com/c/hire-a-pro/50.json",
            "https://meta.discourse.org/c/marketplace/14.json",
            "https://discourse.threejs.org/c/jobs/9.json",
            "https://forum.babylonjs.com/c/service-offers-and-requests/10.json",
            "https://discuss.frappe.io/c/job/63.json",
            "https://community.weweb.io/c/jobs/22.json",
            "https://community.shopify.com/c/job-listings/334.json",
            "https://community.activepieces.com/c/marketplace/8.json",
            "https://community.latenode.com/c/find-the-perfect-partner-to-support-your-business-needs/9.json",
            "https://forum.playcanvas.com/c/jobs/12.json",
            "https://discourse.roots.io/c/jobs/20.json",
            "https://forum.juce.com/c/juce-jobs/14.json",
            "https://forum.anvil.works/c/job-adverts/9.json",
            "https://discourse.gohugo.io/c/services/39.json",
        ),
        superteam_targets=(),
        min_score=50,
        min_budget_usd=150.0,
        crypto_kzt_only=False,
        no_legal_docs_only=True,
    ),
}


def get_preset(name: str) -> RadarPreset:
    """Look up a preset by name (case-insensitive, '-' treated as '_')."""
    key = (name or "").strip().lower().replace("-", "_")
    if key in RADAR_PRESETS:
        return RADAR_PRESETS[key]
    available = ", ".join(RADAR_PRESETS.keys())
    raise KeyError(f"Unknown preset {name!r}. Available presets: {available}")


def list_presets() -> list[RadarPreset]:
    """Return all curated presets in canonical display order."""
    return list(RADAR_PRESETS.values())


def is_us_usd_card_preset(name: str) -> bool:
    """Return True if the preset name refers to one of the US USD card presets."""
    key = (name or "").strip().lower().replace("-", "_")
    return key in {
        "us_usd_card_hunter",
        "us_startup_contracts",
        "us_high_ticket_dev",
        "us_ai_swarm_direct",
    }


def build_preset_sources(preset: RadarPreset) -> list[ExternalSource]:
    """Materialize deduplicated ExternalSource records for a RadarPreset."""
    note = f"preset:{preset.name}"
    candidates: list[ExternalSource] = []

    for channel in preset.tg_web_channels:
        candidates.append(ExternalSource(source_type=SOURCE_TG_WEB, target=channel, notes=note))
    for query in preset.github_queries:
        candidates.append(ExternalSource(source_type=SOURCE_GITHUB, target=query, notes=note))
    for repo in preset.github_repos:
        candidates.append(ExternalSource(source_type=SOURCE_GITHUB, target=repo, notes=note))
    for feed_url in preset.rss_feeds:
        candidates.append(ExternalSource(source_type=SOURCE_RSS, target=feed_url, notes=note))
    for target in preset.superteam_targets:
        candidates.append(ExternalSource(source_type=SOURCE_SUPERTEAM, target=target, notes=note))

    result: list[ExternalSource] = []
    seen: set[tuple[str, str]] = set()
    for src in candidates:
        if not src.target:
            continue
        key = (src.source_type, src.target)
        if key in seen:
            continue
        seen.add(key)
        result.append(src)
    return result


def format_presets_html() -> str:
    """Render all curated presets as safe Telegram HTML."""
    lines: list[str] = ["<b>Radar Presets</b> \u2014 use <code>/preset &lt;name&gt;</code>:"]
    for preset in list_presets():
        built = build_preset_sources(preset)
        counts: list[str] = []
        if preset.tg_web_channels:
            counts.append(f"tg_web:{len(preset.tg_web_channels)}")
        if preset.github_queries or preset.github_repos:
            counts.append(f"github:{len(preset.github_queries) + len(preset.github_repos)}")
        if preset.rss_feeds:
            counts.append(f"rss:{len(preset.rss_feeds)}")
        if preset.superteam_targets:
            counts.append(f"superteam:{len(preset.superteam_targets)}")
        counts_str = ", ".join(counts) if counts else "none"

        flags: list[str] = [
            f"score\u2265{preset.min_score}",
            f"budget\u2265${preset.min_budget_usd:g}",
        ]
        if preset.crypto_kzt_only:
            flags.append("crypto/KZT-only")
        if preset.no_legal_docs_only:
            flags.append("no-legal-docs")

        lines.append(
            "\n"
            f"\u2022 <b>{html.escape(preset.title)}</b> (<code>{html.escape(preset.name)}</code>)\n"
            f"  {html.escape(preset.description)}\n"
            f"  Sources ({len(built)}): {html.escape(counts_str)}\n"
            f"  Filters: {html.escape(' | '.join(flags))}"
        )
    return "\n".join(lines)
