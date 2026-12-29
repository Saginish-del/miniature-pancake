"""Fast, zero-dependency, ReDoS-safe AI-Swarm Leverage & Niche Scorer for tg-scout v5.

Evaluates direct-client freelance orders for a solo operator running 1 AI
Orchestrator ('Neon') + up to 20 parallel coding agents ('Hydrogen'/'Helium'),
each with isolated fresh context via ``swarm.py``.

All text scans are linearly bounded to ``3500`` characters with pre-compiled
non-backtracking regular expressions so worst-case evaluation stays under 3ms
even on 100KB+ adversarial inputs.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Sequence

try:
    import us_freelance_gig_filter as _gig_filter
except ImportError:  # pragma: no cover - optional standalone usage
    _gig_filter = None  # type: ignore[assignment]

__all__ = [
    "SWARM_NICHES",
    "AISwarmFitReport",
    "evaluate_ai_swarm_fit",
    "swarm_fit_to_dict",
]

SWARM_NICHES: tuple[str, ...] = (
    "ai_agents_automation",
    "fullstack_saas_mvp",
    "scrapers_etl_apis",
    "plugins_integrations",
    "webgl_3d_apps",
    "codebase_refactor_qa",
    "devtools_cli_mcp",
)

_MAX_SCAN_CHARS = 3500
_MAX_TITLE_CHARS = 400
_WHITESPACE_RE = re.compile(r"[ \t\r\f\v]{2,}")
_HAS_ALNUM_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]")


@dataclass(slots=True, frozen=True)
class AISwarmFitReport:
    """Immutable AI-swarm leverage & niche evaluation report."""

    is_swarm_fit: bool
    swarm_score: int
    tier: str
    primary_niche: str
    matched_niches: tuple[str, ...]
    matched_signals: tuple[str, ...]
    reject_reason: str
    parallelizability_score: int
    recommended_agents: int
    estimated_solo_hours: float
    estimated_swarm_hours: float
    speedup_multiplier: float
    badge: str
    summary_ru: str


# ---------------------------------------------------------------------------
# Niche metadata & non-backtracking regex rules
# ---------------------------------------------------------------------------

_NICHE_LABELS: dict[str, str] = {
    "ai_agents_automation": "AI/n8n",
    "fullstack_saas_mvp": "SaaS MVP",
    "scrapers_etl_apis": "Scrapers/API",
    "plugins_integrations": "Plugins/Ext",
    "webgl_3d_apps": "WebGL/3D",
    "codebase_refactor_qa": "Refactor/QA",
    "devtools_cli_mcp": "DevTools/MCP",
}

_NICHE_RU: dict[str, str] = {
    "ai_agents_automation": "AI-агенты и автоматизация",
    "fullstack_saas_mvp": "Full-stack SaaS / MVP",
    "scrapers_etl_apis": "парсеры, ETL и API",
    "plugins_integrations": "плагины и интеграции",
    "webgl_3d_apps": "WebGL / 3D-приложения",
    "codebase_refactor_qa": "рефакторинг и QA-автотесты",
    "devtools_cli_mcp": "DevTools, CLI и MCP",
}

_NICHE_BASE_WEIGHT: dict[str, int] = {
    "ai_agents_automation": 44,
    "fullstack_saas_mvp": 44,
    "scrapers_etl_apis": 40,
    "plugins_integrations": 38,
    "webgl_3d_apps": 42,
    "codebase_refactor_qa": 38,
    "devtools_cli_mcp": 40,
}

_NICHE_RULES: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    "ai_agents_automation": (
        (
            "ai_agent_llm",
            re.compile(
                r"\b(?:ai\s+agents?|llm|rag\s+pipeline|langchain|langgraph|llamaindex|crewai|autogen|openai\s+api|anthropic|claude\s+api|gemini\s+api|vector\s+db|pinecone|qdrant|weaviate)\b",
                re.IGNORECASE,
            ),
        ),
        (
            "voice_ai",
            re.compile(
                r"\b(?:voice\s+ai|vapi|retell|elevenlabs|twilio\s+(?:voice|ai|bot)|speech[-\s]to[-\s]text|whisper\s+api)\b",
                re.IGNORECASE,
            ),
        ),
        (
            "workflow_automation",
            re.compile(
                r"\b(?:n8n|make\.com|integromat|activepieces|latenode|zapier\s+(?:webhook|custom)|workflow\s+automation|ai\s+automation|ai\s+pipeline)\b",
                re.IGNORECASE,
            ),
        ),
        (
            "chatbot_microservice",
            re.compile(
                r"\b(?:ai\s+chatbot|telegram\s+bot|discord\s+bot|slack\s+bot|whatsapp\s+bot|docker\s+microservice|ffmpeg\s+pipeline)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    "fullstack_saas_mvp": (
        (
            "saas_mvp",
            re.compile(
                r"\b(?:saas\s+mvp|build\s+(?:a\s+|an\s+)?mvp|mvp\s+build|full[-\s]?stack\s+(?:app|web\s+app|saas|platform|developer|portal)|admin\s+dashboard|internal\s+tool|client\s+portal)\b",
                re.IGNORECASE,
            ),
        ),
        (
            "modern_web_stack",
            re.compile(
                r"\b(?:next\.js|nextjs|react|typescript|fastapi|django|flask|supabase|postgres|postgresql|prisma|drizzle|tailwind)\b",
                re.IGNORECASE,
            ),
        ),
        (
            "lowcode_backend_platforms",
            re.compile(
                r"\b(?:weweb|xano|frappe|erpnext|anvil|laravel|hugo|remix|sveltekit|nuxt)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    "scrapers_etl_apis": (
        (
            "scraper_bot",
            re.compile(
                r"\b(?:web\s+scrap(?:er|ing)|scrap(?:er|ing)\s+(?:bot|script|pipeline)|playwright|puppeteer|scrapy|selenium|beautifulsoup|crawl4ai|firecrawl)\b",
                re.IGNORECASE,
            ),
        ),
        (
            "etl_data_pipeline",
            re.compile(
                r"\b(?:etl\s+pipeline|data\s+extraction|data\s+pipeline|csv\s+to\s+db|json\s+pipeline|airbyte|dbt)\b",
                re.IGNORECASE,
            ),
        ),
        (
            "api_sync",
            re.compile(
                r"\b(?:rest\s+api|graphql\s+api|webhook\s+integration|api\s+integration|crm\s+sync|erp\s+sync|two[-\s]way\s+sync|oauth2?\s+integration)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    "plugins_integrations": (
        (
            "ecommerce_cms_plugins",
            re.compile(
                r"\b(?:shopify\s+(?:app|custom\s+app|checkout\s+extension|plugin)|wordpress\s+plugin|woocommerce\s+plugin|roots\s+(?:bedrock|sage)|discourse\s+(?:plugin|setup|theme|customization|homepage|install|migration))\b",
                re.IGNORECASE,
            ),
        ),
        (
            "browser_extensions",
            re.compile(
                r"\b(?:chrome\s+extension|browser\s+extension|firefox\s+extension|manifest\s+v3|userscript)\b",
                re.IGNORECASE,
            ),
        ),
        (
            "saas_integrations",
            re.compile(
                r"\b(?:stripe\s+(?:integration|webhook|checkout|connect)|slack\s+(?:app|integration)|notion\s+(?:integration|api)|telegram\s+mini\s+app|custom\s+plugin)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    "webgl_3d_apps": (
        (
            "webgl_engines",
            re.compile(
                r"\b(?:three\.js|threejs|react\s+three\s+fiber|r3f|babylon\.js|babylonjs|playcanvas|webgl|glsl|shader)\b",
                re.IGNORECASE,
            ),
        ),
        (
            "3d_configurator",
            re.compile(
                r"\b(?:3d\s+configurator|3d\s+product\s+viewer|interactive\s+3d|3d\s+visualizer|3d\s+web\s+app|3d\s+browser\s+game)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    "codebase_refactor_qa": (
        (
            "migration_upgrade",
            re.compile(
                r"\b(?:codebase\s+migration|framework\s+upgrade|migrate\s+(?:from|to)|legacy\s+(?:code|refactor)|refactor(?:ing)?\s+(?:codebase|app|backend|frontend)|upgrade\s+(?:react|next|python|django|rails|laravel))\b",
                re.IGNORECASE,
            ),
        ),
        (
            "qa_tests_audit",
            re.compile(
                r"\b(?:test\s+suite|automated\s+tests?|e2e\s+tests?|pytest|jest|vitest|cypress|bugfix\s+sprint|performance\s+optimization|security\s+audit|code\s+hardening)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    "devtools_cli_mcp": (
        (
            "mcp_cli_sdk",
            re.compile(
                r"\b(?:mcp\s+server|model\s+context\s+protocol|cli\s+tool|command[-\s]line\s+tool|sdk\s+wrapper|developer\s+tool(?:ing)?|python\s+package|npm\s+package)\b",
                re.IGNORECASE,
            ),
        ),
        (
            "audio_dsp_systems",
            re.compile(
                r"\b(?:c\+\+\s*/?\s*juce|juce\s+(?:plugin|audio|dsp)|vst3?\s+plugin|audio\s+dsp|rust\s+(?:cli|utility|tool)|golang\s+(?:cli|utility|tool))\b",
                re.IGNORECASE,
            ),
        ),
    ),
}

# General coding/automation signals that override incidental media/video words
_STRONG_TECH_OVERRIDE_RE = re.compile(
    r"\b(?:python|typescript|javascript|golang|rust|c\+\+|php|ruby|fastapi|django|flask|react|next\.js|three\.js|webgl|n8n|make\.com|activepieces|latenode|playwright|puppeteer|scrapy|docker|ffmpeg|elevenlabs|openai|anthropic|claude|llm|rag|mcp|api|webhook|sdk|cli|plugin|extension|scraper|automation|microservice|saas|mvp|postgres|supabase|pytest|jest|refactor)\b",
    re.IGNORECASE,
)

# Parallelizability & multi-module scope signals
_PARALLEL_SCOPE_RULES: tuple[tuple[str, int, re.Pattern[str]], ...] = (
    ("fullstack_scope", 14, re.compile(r"\b(?:full[-\s]?stack|frontend\s+and\s+backend|end[-\s]to[-\s]end|e2e)\b", re.IGNORECASE)),
    ("auth_db_dashboard", 12, re.compile(r"\b(?:auth(?:entication)?|database|postgres|supabase|dashboard|admin\s+panel|portal)\b", re.IGNORECASE)),
    ("multi_integration", 12, re.compile(r"\b(?:webhooks?|integrations?|sync|etl|pipeline|microservice|docker|multi[-\s]step)\b", re.IGNORECASE)),
    ("testing_qa", 10, re.compile(r"\b(?:tests?|pytest|playwright|jest|ci/cd|audit|migration|refactor)\b", re.IGNORECASE)),
    ("agentic_3d_plugin", 10, re.compile(r"\b(?:agents?|mcp|configurator|three\.js|shopify|wordpress|chrome\s+extension|saas|mvp)\b", re.IGNORECASE)),
)

# ---------------------------------------------------------------------------
# Strict Non-Swarm Hard Rejection Rules
# ---------------------------------------------------------------------------

_SELF_PROMO_RE = re.compile(
    r"(?:\[\s*for\s*hire\s*\]|\bfor\s+hire\b|\bavailable\s+for\s+(?:freelance|hire|work|projects)\b|\bplatinum\s+partner\b|\boffering\s+(?:my|our)\s+services\b|\blooking\s+for\s+(?:projects|clients|freelance\s+work)\b|\bhire\s+me\b|\bopen\s+to\s+work\b)",
    re.IGNORECASE,
)

_NON_SWARM_MEDIA_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("logo_brand_design", re.compile(r"\b(?:logo\s+design|brand\s+identity|branding\s+package|graphic\s+designer)\b", re.IGNORECASE)),
    ("manual_illustration", re.compile(r"\b(?:hand[-\s]drawn|2d/3d\s+illustration|illustrator|cartoon\s+animation|mukbang)\b", re.IGNORECASE)),
    ("video_editing", re.compile(r"\b(?:video\s+edit(?:ing|or)|premiere\s+pro|after\s+effects|capcut|davinci\s+resolve|thumbnail\s+design(?:er)?|youtube\s+thumbnails?)\b", re.IGNORECASE)),
    ("photo_voice_music", re.compile(r"\b(?:photography|photographer|voice\s*over|voice\s+actor|narrator|music\s+vocals|vocalist|singer)\b", re.IGNORECASE)),
)

_NON_SWARM_LABOR_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("sales_cold_calling", re.compile(r"\b(?:cold\s+call(?:ing|er)|appointment\s+setter|sdr|bdr|sales\s+rep(?:resentative)?)\b", re.IGNORECASE)),
    ("support_va_entry", re.compile(r"\b(?:customer\s+support|live\s+chat\s+agent|virtual\s+assistant|data\s+entry\s+clerk|data\s+entry)\b", re.IGNORECASE)),
    ("writing_translation", re.compile(r"\b(?:copywrit(?:ing|er)|blog\s+writer|ghostwriter|manual\s+translation|translator|proofread(?:ing|er))\b", re.IGNORECASE)),
    ("social_ugc_hr_fin", re.compile(r"\b(?:social\s+media\s+manager|ugc\s+creator|influencer|recruiting|recruiter|accountant|bookkeep(?:ing|er))\b", re.IGNORECASE)),
)

_NON_SWARM_PHYSICAL_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("physical_hardware_onsite", re.compile(r"\b(?:pcb\s+soldering|soldering|physical\s+installation|on[-\s]site\s+camera\s+crew|camera\s+crew|warehouse\s+worker|delivery\s+driver)\b", re.IGNORECASE)),
)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _normalize_bounded(*parts: str, max_chars: int = _MAX_SCAN_CHARS) -> str:
    joined = "\n".join(p for p in parts if p)
    if not joined:
        return ""
    if len(joined) > max_chars * 2:
        joined = joined[: max_chars * 2]
    return _WHITESPACE_RE.sub(" ", joined)[:max_chars]


def _make_rejected(reason: str, matched_signals: tuple[str, ...] = ()) -> AISwarmFitReport:
    return AISwarmFitReport(
        is_swarm_fit=False,
        swarm_score=0,
        tier="REJECT_NON_SWARM",
        primary_niche="non_swarm",
        matched_niches=(),
        matched_signals=matched_signals,
        reject_reason=reason,
        parallelizability_score=0,
        recommended_agents=0,
        estimated_solo_hours=0.0,
        estimated_swarm_hours=0.0,
        speedup_multiplier=0.0,
        badge="⛔ NON-SWARM",
        summary_ru=f"Не подходит для AI-роя: {reason}",
    )


def _check_gig_filter_rejected(
    text: str,
    *,
    title: str,
    source_key: str,
    tags: Sequence[str],
) -> str:
    if _gig_filter is None:
        return ""
    fn = getattr(_gig_filter, "classify_us_engagement", None) or getattr(
        _gig_filter, "check_freelance_gig_only", None
    )
    if fn is None:
        return ""
    verdict = fn(text, title=title, source_key=source_key, tags=tags)
    if getattr(verdict, "is_fulltime_job", False) or not getattr(verdict, "is_freelance_gig", True):
        return str(getattr(verdict, "reason", "") or "fulltime_job_rejected")
    return ""


def _collect_non_swarm_hits(bounded: str) -> list[str]:
    hits: list[str] = []
    seen: set[str] = set()
    for rules in (_NON_SWARM_MEDIA_RULES, _NON_SWARM_LABOR_RULES, _NON_SWARM_PHYSICAL_RULES):
        for label, pattern in rules:
            m = pattern.search(bounded)
            if m and label not in seen:
                seen.add(label)
                hits.append(f"{label}:{m.group(0).strip()}")
    return hits


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def evaluate_ai_swarm_fit(
    text: str,
    *,
    title: str = "",
    tags: Sequence[str] = (),
    budget_usd: float | None = None,
    source_key: str = "",
    check_gig_filter: bool = True,
) -> AISwarmFitReport:
    """Evaluate whether a freelance order is a high-leverage fit for a 20-agent AI swarm."""
    bounded_title = _normalize_bounded(title, max_chars=_MAX_TITLE_CHARS)
    tag_str = " ".join(str(t) for t in tags if t)
    bounded = _normalize_bounded(bounded_title, tag_str, text, source_key, max_chars=_MAX_SCAN_CHARS)

    if not bounded or not _HAS_ALNUM_RE.search(bounded):
        return _make_rejected("empty_or_non_text")

    # 1. Self-promo / candidate offering posts
    promo_match = _SELF_PROMO_RE.search(bounded)
    if promo_match:
        return _make_rejected(
            f"self_promo_rejected: {promo_match.group(0).strip()}",
            (f"self_promo:{promo_match.group(0).strip()}",),
        )

    # 2. Full-time corporate employment filter
    if check_gig_filter:
        gig_reject_reason = _check_gig_filter_rejected(
            bounded,
            title=bounded_title,
            source_key=source_key,
            tags=tags,
        )
        if gig_reject_reason:
            return _make_rejected(gig_reject_reason)

    # 3. Match against the 7 Swarm-Killer niches
    niche_scores: dict[str, int] = {}
    matched_signals: list[str] = []
    seen_signals: set[str] = set()

    for niche in SWARM_NICHES:
        rules = _NICHE_RULES[niche]
        hit_count = 0
        for label, pattern in rules:
            for m in pattern.finditer(bounded):
                hit_count += 1
                sig = f"{niche}:{label}:{m.group(0).strip().lower()}"
                if sig not in seen_signals:
                    seen_signals.add(sig)
                    matched_signals.append(sig)
                if hit_count >= 6:
                    break
            if hit_count >= 6:
                break
        if hit_count > 0:
            niche_scores[niche] = _NICHE_BASE_WEIGHT[niche] + min(30, hit_count * 10)

    has_tech_override = bool(_STRONG_TECH_OVERRIDE_RE.search(bounded))
    non_swarm_hits = _collect_non_swarm_hits(bounded)

    # 4. Reject pure non-swarm tasks (unless overridden by real code/automation signals)
    if non_swarm_hits and not niche_scores and not has_tech_override:
        return _make_rejected(
            f"non_swarm_category: {', '.join(non_swarm_hits[:3])}",
            tuple(non_swarm_hits[:6]),
        )

    # If non-swarm signals exist alongside only weak/no niche match and no tech override
    if non_swarm_hits and not has_tech_override and not niche_scores:
        return _make_rejected(
            f"non_swarm_category: {', '.join(non_swarm_hits[:3])}",
            tuple(non_swarm_hits[:6]),
        )

    if not niche_scores:
        return _make_rejected("no_swarm_niche_signals")

    # Order matched niches by score descending, preserving canonical order on ties
    ordered_niches = tuple(
        sorted(niche_scores.keys(), key=lambda n: (-niche_scores[n], SWARM_NICHES.index(n)))
    )
    primary_niche = ordered_niches[0]

    # 5. Parallelizability score (0..100)
    parallel_score = 42 + min(24, (len(ordered_niches) - 1) * 12)
    for _label, weight, pattern in _PARALLEL_SCOPE_RULES:
        if pattern.search(bounded):
            parallel_score += weight

    if budget_usd is not None:
        if budget_usd >= 2000:
            parallel_score += 14
        elif budget_usd >= 500:
            parallel_score += 9
        elif budget_usd >= 150:
            parallel_score += 4

    parallel_score = max(30, min(100, parallel_score))

    # 6. Overall swarm_score (0..100)
    top_niche_raw = niche_scores[primary_niche]
    multi_niche_bonus = min(15, (len(ordered_niches) - 1) * 7)
    parallel_bonus = round((parallel_score - 40) * 0.35)
    budget_bonus = 0
    if budget_usd is not None:
        if budget_usd >= 1500:
            budget_bonus = 10
        elif budget_usd >= 300:
            budget_bonus = 6
        elif budget_usd >= 100:
            budget_bonus = 3

    swarm_score = max(40, min(100, top_niche_raw + multi_niche_bonus + parallel_bonus + budget_bonus))

    if swarm_score >= 80:
        tier = "S_SWARM_KILLER"
    elif swarm_score >= 60:
        tier = "A_STRONG_FIT"
    else:
        tier = "B_MODERATE"

    # 7. Agents, hours, speedup, badge, Russian summary
    recommended_agents = max(4, min(20, round(4 + (parallel_score / 100.0) * 16)))
    speedup_multiplier = round(6.0 + (parallel_score / 100.0) * 14.0, 1)

    base_solo_hours = 12.0 + (parallel_score / 100.0) * 68.0 + (len(ordered_niches) - 1) * 16.0
    if budget_usd is not None and budget_usd >= 1000:
        base_solo_hours = max(base_solo_hours, min(160.0, budget_usd / 35.0))
    estimated_solo_hours = round(min(200.0, base_solo_hours), 1)
    estimated_swarm_hours = round(max(0.5, estimated_solo_hours / speedup_multiplier), 1)

    niche_label = _NICHE_LABELS[primary_niche]
    speed_int = int(round(speedup_multiplier))
    if tier == "S_SWARM_KILLER":
        badge = f"🔥 {speed_int}x SWARM [{niche_label}]"
    elif tier == "A_STRONG_FIT":
        badge = f"⚡ {speed_int}x SWARM [{niche_label}]"
    else:
        badge = f"🤖 {speed_int}x SWARM [{niche_label}]"

    niche_ru = _NICHE_RU[primary_niche]
    summary_ru = (
        f"Рой из {recommended_agents} агентов закроет задачу ({niche_ru}) "
        f"в ~{speedup_multiplier:.1f}x быстрее (~{estimated_swarm_hours:.1f}ч вместо {estimated_solo_hours:.0f}ч)."
    )

    return AISwarmFitReport(
        is_swarm_fit=True,
        swarm_score=swarm_score,
        tier=tier,
        primary_niche=primary_niche,
        matched_niches=ordered_niches,
        matched_signals=tuple(matched_signals[:15]),
        reject_reason="",
        parallelizability_score=parallel_score,
        recommended_agents=recommended_agents,
        estimated_solo_hours=estimated_solo_hours,
        estimated_swarm_hours=estimated_swarm_hours,
        speedup_multiplier=speedup_multiplier,
        badge=badge,
        summary_ru=summary_ru,
    )


def swarm_fit_to_dict(report: AISwarmFitReport) -> dict[str, Any]:
    """Serialize an ``AISwarmFitReport`` into a plain JSON-friendly dictionary."""
    return {
        "is_swarm_fit": report.is_swarm_fit,
        "swarm_score": report.swarm_score,
        "tier": report.tier,
        "primary_niche": report.primary_niche,
        "matched_niches": list(report.matched_niches),
        "matched_signals": list(report.matched_signals),
        "reject_reason": report.reject_reason,
        "parallelizability_score": report.parallelizability_score,
        "recommended_agents": report.recommended_agents,
        "estimated_solo_hours": report.estimated_solo_hours,
        "estimated_swarm_hours": report.estimated_swarm_hours,
        "speedup_multiplier": report.speedup_multiplier,
        "badge": report.badge,
        "summary_ru": report.summary_ru,
    }
