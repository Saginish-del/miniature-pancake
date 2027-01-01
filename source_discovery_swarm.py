#!/usr/bin/env python3
"""20-Agent Parallel Source Discovery Swarm for tg-scout v6.

Dispatches 20 specialized AI discovery agents concurrently via the local
gemini-router (http://127.0.0.1:4000) to find direct-client freelance order
sources across Western USD ecosystems AND Kazakhstan KZT ecosystems.

Strict exclusions:
- ZERO Russian / RUB sources (no FL.ru, Kwork, YouDo, Habr Freelance, HH.ru, etc.)
- ZERO KYC freelance exchanges (no Upwork, Fiverr, Freelancer.com, Toptal, Guru)
- ZERO PayPal-only or crypto-only sources
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_ROUTER_URL = os.getenv("ROUTER_URL", "http://127.0.0.1:4000")
DEFAULT_MODEL = os.getenv("SWARM_DISCOVERY_MODEL", "gemini-3.5-flash-lite")
DEFAULT_OUTPUT_PATH = Path(__file__).resolve().parent / "_discovered_source_candidates.json"

BLOCKED_DOMAINS: frozenset[str] = frozenset(
    {
        # KYC freelance exchanges
        "upwork.com",
        "fiverr.com",
        "freelancer.com",
        "freelancer.co.uk",
        "peopleperhour.com",
        "guru.com",
        "toptal.com",
        "99designs.com",
        "truelancer.com",
        "workana.com",
        "malt.com",
        "contra.com",
        "arc.dev",
        "turing.com",
        "lemon.io",
        # Russian / RUB platforms & exchanges (strictly banned per user constraint)
        "fl.ru",
        "kwork.ru",
        "freelance.ru",
        "weblancer.net",
        "youdo.com",
        "profi.ru",
        "work-zilla.com",
        "workzilla.com",
        "freelance.habr.com",
        "career.habr.com",
        "hh.ru",
        "avito.ru",
        "vk.com",
        "ok.ru",
        "yandex.ru",
        "dzen.ru",
        "vc.ru",
        "tproger.ru",
        "superjob.ru",
        "rabota.ru",
        "freelancehunt.com",
        # PayPal-only / full-time-only job boards
        "linkedin.com",
        "indeed.com",
        "glassdoor.com",
        "monster.com",
        "ziprecruiter.com",
        "wellfound.com",
        "angel.co",
        "remoteok.com",
        "weworkremotely.com",
        "remotive.com",
        "himalayas.app",
        "jobicy.com",
        "workingnomads.com",
        "outlier.ai",
        "dataannotation.tech",
        "remotasks.com",
        "alignerr.com",
    }
)


@dataclass(slots=True, frozen=True)
class DiscoveryAgentSpec:
    agent_id: str
    region: str  # "US_USD" or "KZ_KZT"
    niche: str
    focus_prompt: str


SWARM_AGENTS_20: tuple[DiscoveryAgentSpec, ...] = (
    DiscoveryAgentSpec(
        "agent_01_automation",
        "US_USD",
        "ai_agents_automation",
        "Workflow automation & AI agent community forums with dedicated Hire/Jobs/Marketplace categories: n8n, Make.com, Zapier, Activepieces, Latenode, Pipedream, Windmill, Trigger.dev, Node-RED, Automatisch.",
    ),
    DiscoveryAgentSpec(
        "agent_02_nocode",
        "US_USD",
        "fullstack_saas_mvp",
        "No-code & visual app builder community forums with Freelance/Jobs/Hire categories: Bubble.io, WeWeb, Webflow, Framer, FlutterFlow, Softr, Glide, Adalo, Draftbit, Xano, Backendless.",
    ),
    DiscoveryAgentSpec(
        "agent_03_ecommerce",
        "US_USD",
        "plugins_integrations",
        "E-commerce & CMS community forums with Hire/Jobs/Paid-Requests boards: Shopify, WooCommerce, Ghost, BigCommerce, PrestaShop, Magento/Adobe Commerce, MedusaJS, Saleor, OpenCart.",
    ),
    DiscoveryAgentSpec(
        "agent_04_reddit_hiring",
        "US_USD",
        "fullstack_saas_mvp",
        "Active Reddit subreddits where real clients post direct [Hiring] one-off coding/bot/automation/web tasks in USD (provide https://www.reddit.com/r/<subname>/new/.rss or /search.rss?q=flair%3AHiring URLs): forhire, slavelabour, DoneDirtCheap, freelance_forhire, jobbit, WebDevJobs, PythonJobs, ProgrammingTasks, HireaDeveloper, etc.",
    ),
    DiscoveryAgentSpec(
        "agent_05_founders",
        "US_USD",
        "fullstack_saas_mvp",
        "Indie founder & startup communities with freelance/contractor/gig threads (NOT full-time job boards): IndieHackers, Hacker News Seeking Freelancer, Lobsters, Dev.to, Hashnode, MicroConf, WIP, StartupSchool public boards.",
    ),
    DiscoveryAgentSpec(
        "agent_06_python_web",
        "US_USD",
        "scrapers_etl_apis",
        "Python, Django, Flask, FastAPI, Anvil, Scrapy, Playwright, Streamlit, Gradio, Reflex, Frappe/ERPNext community forums with Jobs/Freelance/Marketplace categories.",
    ),
    DiscoveryAgentSpec(
        "agent_07_js_fullstack",
        "US_USD",
        "fullstack_saas_mvp",
        "JavaScript/TypeScript/modern backend community forums with Jobs/Freelance/Hire categories: Elixir Forum, Phoenix, Meteor, RedwoodJS, Supabase, Convex, Astro, Svelte, Vue, Nuxt, AdonisJS, NestJS, Remix.",
    ),
    DiscoveryAgentSpec(
        "agent_08_lowcode_data",
        "US_USD",
        "plugins_integrations",
        "Internal-tool & database community forums with Hire/Consultants/Jobs boards: Airtable, Notion, Coda, Retool, Appsmith, Budibase, Baserow, NocoDB, Grist, Directus, Strapi, Payload CMS, PocketBase.",
    ),
    DiscoveryAgentSpec(
        "agent_09_forum_ecosystems",
        "US_USD",
        "plugins_integrations",
        "Forum/community-software marketplaces where site owners pay for plugins, themes & fixes: Discourse Meta Marketplace, Flarum Services/Marketplace, NodeBB Marketplace, XenForo Custom Service Requests, MyBB, phpBB, WordPress/Roots.",
    ),
    DiscoveryAgentSpec(
        "agent_10_webgl_3d",
        "US_USD",
        "webgl_3d_apps",
        "Interactive 3D, WebGL, and indie game-dev forums with Paid Work / Jobs / Services categories: Three.js, Babylon.js, PlayCanvas, Godot Forum, Phaser, Blender Artists (Paid Work), Construct, Defold, PixiJS.",
    ),
    DiscoveryAgentSpec(
        "agent_11_plugins_extensions",
        "US_USD",
        "devtools_cli_mcp",
        "Developer tools, browser extensions & productivity plugin communities with paid-gig / hire sections: Obsidian, Home Assistant, Grafana, Logseq, Raycast, Figma Forum, Blender, QGIS, WordPress Plugins.",
    ),
    DiscoveryAgentSpec(
        "agent_12_crm_ops",
        "US_USD",
        "plugins_integrations",
        "SMB CRM, marketing automation & billing community forums with Freelance/Hire/Partner requests: HubSpot Community, Pipedrive, Klaviyo, Monday.com, ClickUp, Asana, HighLevel, Brevo, Customer.io, Stripe.",
    ),
    DiscoveryAgentSpec(
        "agent_13_ai_voice_chatbots",
        "US_USD",
        "ai_agents_automation",
        "AI agents, RAG, chatbot & Voice AI community forums with Hire/Jobs/Marketplace categories: OpenAI Developer Forum, Flowise, Dify, Botpress, Voiceflow, Rasa, LiveKit, LangChain, Hugging Face, LlamaIndex, Vapi, Retell.",
    ),
    DiscoveryAgentSpec(
        "agent_14_mobile_desktop",
        "US_USD",
        "fullstack_saas_mvp",
        "Cross-platform mobile & desktop app community forums with Jobs/Freelance/Hire boards: Flutter, Expo, React Native, Ionic, Capacitor, Tauri, Electron, NativeScript, Kotlin/Swift forums.",
    ),
    DiscoveryAgentSpec(
        "agent_15_cms_static",
        "US_USD",
        "fullstack_saas_mvp",
        "CMS & static site generator forums with Services/Jobs/Hire boards: Hugo, Craft CMS, Statamic, Kirby CMS, ProcessWire, SilverStripe, Wagtail, Sanity, Storyblok, Webstudio, Eleventy, Jekyll, Drupal.",
    ),
    DiscoveryAgentSpec(
        "agent_16_paid_oss_usd",
        "US_USD",
        "codebase_refactor_qa",
        "Open-source paid issue & fiat USD bounty boards (NOT crypto-only, NOT PayPal-only, real maintainer-funded issues): Algora.io, Polar.sh, Boss.dev, Opire, Open Collective engineering bounties, GitHub orgs with active fiat bounties.",
    ),
    DiscoveryAgentSpec(
        "agent_17_data_bi",
        "US_USD",
        "scrapers_etl_apis",
        "Data engineering, analytics & BI community forums with Jobs/Freelance/Consulting boards: Metabase, Apache Superset, dbt, Dagster, Prefect, Airbyte, PostHog, Matomo, Plausible, Plotly/Dash.",
    ),
    DiscoveryAgentSpec(
        "agent_18_audio_creative",
        "US_USD",
        "devtools_cli_mcp",
        "Audio/creative-coding/DSP & specialized software forums with paid gig / job boards: JUCE, TouchDesigner, Cycling '74 Max, OpenFrameworks, Processing, Cinder, Ardour, Reaper/Cockos, KiCad.",
    ),
    DiscoveryAgentSpec(
        "agent_19_kz_telegram",
        "KZ_KZT",
        "kz_direct_orders",
        "Public Kazakhstan Telegram channels (accessible via https://t.me/s/<channel_username>) where Kazakhstan clients post direct IT/bot/website/automation freelance orders in KZT (tenge, Kaspi/Halyk/Freedom) or USD. STRICTLY Kazakhstan ONLY — ZERO Russian RUB channels (no Moscow/SPb/RUB/Sberbank channels!). Include well-known KZ IT/freelance TG channels like kzfreelance, itmankz, etc.",
    ),
    DiscoveryAgentSpec(
        "agent_20_kz_web_boards",
        "KZ_KZT",
        "kz_direct_orders",
        "Public Kazakhstan IT communities, startup hubs, forums, and direct freelance order boards paying in KZT (tenge) or USD directly to KZ bank cards (Kaspi, Halyk, Freedom). STRICTLY Kazakhstan ONLY — ZERO Russian sites (.ru), ZERO RUB, ZERO corporate full-time HR boards like hh.kz.",
    ),
)

_SYSTEM_PROMPT = """You are an expert internet scout finding LIVE, PUBLIC, DIRECT-CLIENT freelance order boards.
Your job: return 6 to 12 REAL, EXISTING, PUBLICLY ACCESSIBLE URLs (no login required to read posts!) where clients post one-off freelance / contract / gig / paid-project tasks.

STRICT RULES:
1. Prefer Discourse forums (provide BOTH the public category URL and its .json endpoint like https://community.example.com/c/jobs/13.json if known), public RSS/Atom feeds, Reddit subreddit .rss feeds, public Telegram web preview URLs (https://t.me/s/<username>), or public HTML/JS community job/marketplace pages.
2. NEVER include KYC freelance exchanges (Upwork, Fiverr, Freelancer, Toptal, Guru, Malt, Contra, Lemon.io).
3. NEVER include ANY Russian (.ru) sites, Russian Telegram channels, or RUB-paying platforms (FL.ru, Kwork, YouDo, Habr, HH.ru, VK, Avito, etc.).
4. NEVER include corporate full-time-only job boards (LinkedIn, Indeed, RemoteOK, WeWorkRemotely, Remotive, Himalayas, Jobicy, Wellfound).
5. ONLY return real URLs you are confident actually exist. Do NOT invent fake domains.

Return ONLY valid JSON matching this schema (no markdown fences, no commentary):
{
  "candidates": [
    {
      "id": "short_snake_id",
      "name": "Human readable board name",
      "url": "https://...",
      "feed_or_json_url": "https://... (optional Discourse .json or RSS URL, or empty string)",
      "source_kind": "discourse | rss | reddit_rss | tg_web | html_js | paid_oss",
      "region": "US_USD | KZ_KZT",
      "niche": "short niche slug",
      "why": "1 short sentence explaining why direct freelance gigs appear here"
    }
  ]
}"""


def _extract_domain(url: str) -> str:
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def is_blocked_candidate_url(url: str) -> tuple[bool, str]:
    """Return (True, reason) if URL belongs to a banned exchange, RF/.ru domain, or invalid scheme."""
    raw = (url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return True, "invalid_scheme"
    host = _extract_domain(raw)
    if not host:
        return True, "missing_host"
    if host.endswith(".ru") or host.endswith(".su") or host.endswith(".рф"):
        return True, f"russian_tld:{host}"
    for blocked in BLOCKED_DOMAINS:
        if host == blocked or host.endswith("." + blocked):
            return True, f"blocked_domain:{blocked}"
    return False, ""


def _parse_json_response(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    return {"candidates": []}


def _call_router_sync(
    router_url: str,
    model: str,
    spec: DiscoveryAgentSpec,
    timeout: float = 90.0,
) -> tuple[str, list[dict[str, Any]], str]:
    endpoint = router_url.rstrip("/") + "/v1/chat/completions"
    user_prompt = (
        f"Agent Role: {spec.agent_id}\n"
        f"Target Region/Currency: {spec.region}\n"
        f"Niche: {spec.niche}\n"
        f"Mission: {spec.focus_prompt}\n\n"
        "Return 6 to 12 real, live, publicly readable direct-order board URLs in JSON."
    )
    payload = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }
    data = json.dumps(payload).encode("utf-8")
    last_err = ""
    for attempt in range(3):
        req = urllib.request.Request(
            endpoint,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            choices = body.get("choices") or []
            if not choices:
                last_err = "empty_choices"
                continue
            content = choices[0].get("message", {}).get("content", "")
            parsed = _parse_json_response(content)
            cands = parsed.get("candidates")
            if isinstance(cands, list):
                return spec.agent_id, [c for c in cands if isinstance(c, dict)], ""
            last_err = "no_candidates_list"
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            time.sleep(1.5 * (attempt + 1))
    return spec.agent_id, [], last_err


async def run_20_agent_discovery(
    *,
    router_url: str = DEFAULT_ROUTER_URL,
    model: str = DEFAULT_MODEL,
    agents: tuple[DiscoveryAgentSpec, ...] = SWARM_AGENTS_20,
    max_concurrency: int = 12,
    timeout: float = 90.0,
) -> dict[str, Any]:
    """Launch all 20 discovery agents concurrently and merge/deduplicate results."""
    started = time.monotonic()
    sem = asyncio.Semaphore(max(1, max_concurrency))

    async def _run_one(spec: DiscoveryAgentSpec) -> tuple[DiscoveryAgentSpec, list[dict[str, Any]], str]:
        async with sem:
            _, items, err = await asyncio.to_thread(_call_router_sync, router_url, model, spec, timeout)
            return spec, items, err

    results = await asyncio.gather(*(_run_one(s) for s in agents))

    seen_urls: set[str] = set()
    accepted: list[dict[str, Any]] = []
    blocked_list: list[dict[str, str]] = []
    agent_stats: list[dict[str, Any]] = []

    for spec, items, err in results:
        kept_here = 0
        for item in items:
            url = str(item.get("url") or "").strip()
            feed_url = str(item.get("feed_or_json_url") or "").strip()
            primary_url = url or feed_url
            if not primary_url:
                continue
            blocked, reason = is_blocked_candidate_url(primary_url)
            if blocked:
                blocked_list.append({"agent": spec.agent_id, "url": primary_url, "reason": reason})
                continue
            if feed_url:
                f_blocked, f_reason = is_blocked_candidate_url(feed_url)
                if f_blocked:
                    feed_url = ""
            norm_key = primary_url.rstrip("/").lower()
            if norm_key in seen_urls:
                continue
            seen_urls.add(norm_key)

            raw_id = str(item.get("id") or "").strip().lower()
            clean_id = re.sub(r"[^a-z0-9_]+", "_", raw_id).strip("_")
            if not clean_id:
                host = _extract_domain(primary_url)
                clean_id = re.sub(r"[^a-z0-9_]+", "_", host).strip("_") or f"src_{len(accepted) + 1}"

            region = str(item.get("region") or spec.region).strip().upper()
            if region not in ("US_USD", "KZ_KZT"):
                region = spec.region

            source_kind = str(item.get("source_kind") or "html_js").strip().lower()
            if source_kind not in ("discourse", "rss", "reddit_rss", "tg_web", "html_js", "paid_oss"):
                source_kind = "html_js"
            if primary_url.startswith("https://t.me/s/"):
                source_kind = "tg_web"
            elif "reddit.com/r/" in primary_url:
                source_kind = "reddit_rss"
            elif feed_url.endswith(".json") and "/c/" in feed_url:
                source_kind = "discourse"

            accepted.append(
                {
                    "id": clean_id,
                    "name": str(item.get("name") or clean_id).strip()[:100],
                    "url": primary_url,
                    "feed_or_json_url": feed_url,
                    "source_kind": source_kind,
                    "region": region,
                    "niche": str(item.get("niche") or spec.niche).strip()[:60],
                    "why": str(item.get("why") or "").strip()[:240],
                    "discovered_by": spec.agent_id,
                }
            )
            kept_here += 1

        agent_stats.append(
            {
                "agent_id": spec.agent_id,
                "region": spec.region,
                "raw_returned": len(items),
                "unique_kept": kept_here,
                "error": err,
            }
        )

    elapsed = round(time.monotonic() - started, 2)
    return {
        "agents_total": len(agents),
        "agents_succeeded": sum(1 for a in agent_stats if not a["error"]),
        "candidates_total": len(accepted),
        "blocked_total": len(blocked_list),
        "elapsed_sec": elapsed,
        "agent_stats": agent_stats,
        "blocked": blocked_list,
        "candidates": accepted,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run 20-agent source discovery swarm via local gemini-router.")
    parser.add_argument("--router-url", default=DEFAULT_ROUTER_URL)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--concurrency", type=int, default=12)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    args = parser.parse_args(argv)

    report = asyncio.run(
        run_20_agent_discovery(
            router_url=args.router_url,
            model=args.model,
            max_concurrency=args.concurrency,
        )
    )
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"20-Agent Discovery DONE in {report['elapsed_sec']}s | "
        f"agents_ok={report['agents_succeeded']}/{report['agents_total']} | "
        f"candidates={report['candidates_total']} | blocked={report['blocked_total']} | "
        f"saved={args.output}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
