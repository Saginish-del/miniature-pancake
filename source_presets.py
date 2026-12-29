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

_FL_RU_PROGRAMMING_RSS = "https://www.fl.ru/rss/all.xml?category=5"
_FL_RU_SITES_RSS = "https://www.fl.ru/rss/all.xml?category=2"
_FREELANCEHUNT_RSS = "https://freelancehunt.com/projects.rss"
_CRYPTOJOBSLIST_RSS = "https://cryptojobslist.com/rss"
_TON_GRANTS_REPO = "ton-society/grants-and-bounties"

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
        title="KZ / CIS (KZT & Kaspi)",
        description=(
            "Kazakhstan & CIS freelance orders with direct KZT/Kaspi/card payments "
            "and no formal LLC/contract requirements."
        ),
        sources=(SOURCE_TG_WEB, SOURCE_RSS),
        tg_web_channels=(
            "kzfreelance",
            "it_zakazy",
            "workmasterit",
            "zablik_orders",
        ),
        github_queries=(),
        github_repos=(),
        rss_feeds=(
            _FREELANCEHUNT_RSS,
            _FL_RU_PROGRAMMING_RSS,
            _FL_RU_SITES_RSS,
        ),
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
            "GitHub bounty issues, TON grants, and crypto Telegram/RSS feeds."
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
        title="Python / Bot / Scraper Sniper",
        description=(
            "High-velocity Python, aiogram/Telegram bot, parser/scraper, and "
            "automation orders across TG Web, FL.ru, Freelancehunt, and GitHub."
        ),
        sources=(SOURCE_TG_WEB, SOURCE_RSS, SOURCE_GITHUB),
        tg_web_channels=(
            "it_zakazy",
            "workmasterit",
            "zablik_orders",
            "kzfreelance",
            "job_python",
        ),
        github_queries=(DEFAULT_GITHUB_QUERIES[1],),
        github_repos=(_TON_GRANTS_REPO,),
        rss_feeds=(
            _FL_RU_PROGRAMMING_RSS,
            _FREELANCEHUNT_RSS,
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
    lines: list[str] = ["<b>Radar Presets</b> — use <code>/preset &lt;name&gt;</code>:"]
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
            f"score≥{preset.min_score}",
            f"budget≥${preset.min_budget_usd:g}",
        ]
        if preset.crypto_kzt_only:
            flags.append("crypto/KZT-only")
        if preset.no_legal_docs_only:
            flags.append("no-legal-docs")

        lines.append(
            "\n"
            f"• <b>{html.escape(preset.title)}</b> (<code>{html.escape(preset.name)}</code>)\n"
            f"  {html.escape(preset.description)}\n"
            f"  Sources ({len(built)}): {html.escape(counts_str)}\n"
            f"  Filters: {html.escape(' | '.join(flags))}"
        )
    return "\n".join(lines)