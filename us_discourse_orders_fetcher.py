"""Pure-stdlib async fetcher for direct-client paid orders across Discourse communities.

Monitors curated Discourse marketplace/jobs boards via their public JSON endpoints
(`/c/<slug>/<id>.json` and optional `/t/<topic_id>.json`), strictly filtering out
developer self-promos, agency advertisements, closed/pinned threads, and crypto noise.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import html as html_lib
from html.parser import HTMLParser
import json
import logging
from pathlib import Path
import re
from typing import Any, Sequence
import urllib.error
import urllib.parse
import urllib.request

from contracts import ExternalFetchResult, ExternalItem, SOURCE_RSS

logger = logging.getLogger(__name__)

MAX_RESPONSE_BYTES: int = 3 * 1024 * 1024
DEFAULT_CATALOG_FILENAME: str = "us_direct_sources_catalog.json"
DEFAULT_TIMEOUT_SEC: float = 12.0
DEFAULT_MAX_CONCURRENCY: int = 5
DEFAULT_FETCH_TOP_N_DETAILS: int = 6
DEFAULT_USER_AGENT: str = "tg-scout-direct-swarm/5.0"
REJECTED_SELF_PROMO_TAG: str = "rejected_self_promo"

_BASE_DIR: Path = Path(__file__).resolve().parent

# ReDoS-safe precompiled patterns
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,128}\.[A-Za-z]{2,12}\b")
_CALENDLY_RE = re.compile(
    r"https?://(?:www\.)?(?:calendly\.com|cal\.com)/[A-Za-z0-9_./-]{1,100}",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s<>\"')\]]{4,180}", re.IGNORECASE)
_BUDGET_USD_RE = re.compile(
    r"(?:\$\s?\d[\d,]*(?:\.\d{1,2})?(?:\s?[-–—to]{1,4}\s?\$?\d[\d,]*(?:\.\d{1,2})?)?(?:\s*(?:/|\bper\b)\s*(?:hr|hour|h|month|mo))?)"
    r"|(?:\b\d[\d,]*(?:\.\d{1,2})?\s?(?:k\s*)?usd\b)",
    re.IGNORECASE,
)
_CRYPTO_RE = re.compile(
    r"\b(?:usdt|usdc|btc|bitcoin|eth|ethereum|solana|sol|crypto|cryptocurrency|web3|blockchain|nft|defi|smart\s+contract|tokenomics|memecoin|airdrop|on-?chain)\b",
    re.IGNORECASE,
)

# Closed / meta / non-order title markers
_CLOSED_OR_META_TITLE_RE = re.compile(
    r"(?:\[\s*(?:filled|closed|solved|hired|completed|resolved|paused|cancelled|canceled)\s*\]"
    r"|\(\s*(?:filled|closed|solved|hired|completed)\s*\)"
    r"|\bguidelines\b"
    r"|\babout\s+the\s+[^\n]{1,60}\s+category\b"
    r"|\bread\s+(?:this\s+)?first\b"
    r"|\bhow\s+to\s+post\b"
    r"|\bposition\s+(?:has\s+been\s+)?filled\b)",
    re.IGNORECASE,
)

# Developer self-promo / agency ads / unpaid work
_SELF_PROMO_TITLE_RE = re.compile(
    r"(?:\[\s*(?:for\s*hire|available|offering|offer|freelancer|agency|partner|services?|self[-\s]?promo|showcase|paid\s+product|resource)\s*\]"
    r"|\(\s*(?:for\s*hire|available|offering)\s*\)"
    r"|\bavailable\s+for\s+(?:part[-\s]?time\s+|full[-\s]?time\s+|remote\s+)?(?:freelance|hire|projects?|work|contract|commissions?)\b"
    r"|\bfor\s+hire\b"
    r"|\blooking\s+for\s+(?:a\s+|an\s+)?(?:contract\s+|freelance\s+|remote\s+|job\s+)?(?:work|projects?|gigs?|opportunit(?:y|ies)|clients?|short[-\s]?term\s+projects?|role|position)\b"
    r"|\bseeking\s+(?:a\s+|an\s+)?(?:contract\s+|freelance\s+|remote\s+|job\s+)?(?:work|projects?|gigs?|opportunit(?:y|ies)|clients?)\b"
    r"|\b(?:platinum|gold|silver|official|certified)\s+partner\b"
    r"|\bagency\s+offering\b"
    r"|\boffering\s+(?:my|our)\s+(?:services?|development|help|expertise)\b"
    r"|\bopen\s+for\s+(?:freelance|work|projects?|commissions?|clients?)\b"
    r"|\bexperienced\s+[^\n]{1,50}\s+looking\s+for\b"
    r"|\bi\s+am\s+(?:a|an)\s+[^\n]{1,60}\s+(?:looking\s+for\s+work|available\s+for\s+hire|for\s+hire)\b"
    r"|\bhire\s+(?:a|an|me\s+as\s+a)\s+[^\n]{1,40}\s+(?:expert|specialist|developer|consultant|partner)\b"
    r"|\bautomate\s+your\s+(?:workflow|business|ops|processes?)\s+with\b"
    r"|\bfree\s+(?:diagnosis|audit|consultation|discovery\s+call)\b"
    r"|\b(?:expert|specialist|builder)\s*(?:—|--|-|\|)\s*(?:scenario|workflow|automation|ai|custom)\b"
    r"|\bfor\s+a\s+fixed\s+price\s+of\s+\$"
    r"|\(\s*commission(?:\s*,\s*remote)?\s*\)"
    r"|\b(?:portuguese|german|french|spanish|dutch|polish|italian)\s+required\b"
    r"|\bin\s+deutsch\b"
    r"|\bi\s+build\s+the\s+parts\b"
    r"|\bsend\s+me\s+a\s+message\s+(?:here\s+)?with\s+what\s+fails\b"
    r"|\bif\s+your\s+(?:scenario|workflow|automation)\s+hits\s+a\s+wall\b"
    r"|\bi['’]?ll\s+tell\s+you\s+if\s+i\s+can\s+help\b"
    r"|\bavailable\s+(?:make(?:\.com)?|n8n|freelance|remote|senior|fullstack|full[-\s]?stack|ai|automation|python|react)?\s*(?:developer|dev|expert|specialist|builder|engineer|freelancer|consultant)\b"
    r"|\bwhite[-\s]?label\s+friendly\b"
    r"|\|\s*ai\s+business\s+automation\b"
    r"|\bfixed[-\s]?price\s+(?:make\.com|n8n)\b[^\n]{0,60}\b(?:fixes|operations|onboarding|scenarios)\b"
    r"|\b(?:pro\s*bono|unpaid|volunteer|equity[-\s]only|revenue[-\s]share\s+only|commission[-\s]only)\b)",
    re.IGNORECASE,
)

# Product / theme / template advertisements
_PRODUCT_AD_RE = re.compile(
    r"(?:\btheme\s+for\s+(?:sale|blogs?|ghost|wordpress|shopify)\b"
    r"|\btemplate\s+for\s+sale\b"
    r"|\beditorial\s+ghost\s+theme\b"
    r"|\bintroducing\s+our\s+new\b"
    r"|\blaunching\s+our\s+new\b"
    r"|\bcheck\s+out\s+my\s+(?:new\s+)?(?:theme|template|plugin|saas|app|course|boilerplate)\b"
    r"|\bmy\s+new\s+(?:theme|template|plugin|course|boilerplate)\s+is\s+live\b"
    r"|\bbuy\s+my\s+(?:theme|template|course|plugin)\b)",
    re.IGNORECASE,
)

# Stronger self-promo signals that are also checked in body text
_SELF_PROMO_BODY_RE = re.compile(
    r"(?:\[\s*(?:for\s*hire|available|offering)\s*\]"
    r"|\bavailable\s+for\s+(?:freelance|hire|projects?|contract\s+work)\b"
    r"|\blooking\s+for\s+(?:contract\s+work|freelance\s+work|new\s+clients?|new\s+projects?|short[-\s]?term\s+projects?)\b"
    r"|\bseeking\s+(?:new\s+clients?|contract\s+work|freelance\s+work)\b"
    r"|\bi\s+am\s+(?:a|an)\s+(?:senior|experienced|full[-\s]?stack|freelance)?[^\n]{0,45}\s+(?:developer|engineer|designer|consultant|expert)\s+looking\s+for\s+(?:work|projects?|clients?)\b"
    r"|\bwe\s+are\s+(?:a|an)\s+[^\n]{0,40}\s+(?:platinum|gold|official)\s+partner\b"
    r"|\boffering\s+(?:my|our)\s+(?:development\s+|automation\s+|freelance\s+)?services\b"
    r"|\b(?:i|we)\s+(?:help\s+businesses|build\s+custom\s+(?:scenarios|workflows|automations)\s+for\s+clients)\b"
    r"|\bi\s+build\s+the\s+parts\b"
    r"|\bsend\s+me\s+a\s+message\s+(?:here\s+)?with\s+what\s+fails\b"
    r"|\bif\s+your\s+(?:scenario|workflow|automation)\s+hits\s+a\s+wall\b"
    r"|\bi['’]?ll\s+tell\s+you\s+if\s+i\s+can\s+help\b"
    r"|\bbook\s+a\s+free\s+(?:call|consultation|audit|diagnosis)\b"
    r"|\bfree\s+diagnosis\s+first\b"
    r"|\b(?:dm|message)\s+me\s+(?:if\s+you\s+need|to\s+hire|for\s+a\s+free\s+(?:quote|audit|diagnosis))\b"
    r"|\b(?:pro\s*bono|unpaid\s+(?:role|internship|project|position)|volunteer\s+(?:developer|position|opportunity))\b)",
    re.IGNORECASE,
)

# Positive client hiring / paid request markers
_CLIENT_HIRING_RE = re.compile(
    r"(?:\[\s*(?:hiring|paid|request|urgent|bounty|gig|job|project)\s*\]"
    r"|\basap\s*:"
    r"|\blooking\s+for\s+(?:a|an|someone)\s+[^\n]{0,50}(?:developer|dev|expert|specialist|builder|engineer|freelancer|consultant|designer|coder|integrator|automator|agency|contractor)"
    r"|\bneed\s+(?:help|someone|a\s+dev|a\s+developer|an\s+expert|a\s+specialist|a\s+builder)\s+(?:to\s+|with\s+|building|fixing|creating|setting\s+up|integrating|automating)"
    r"|\bneed\s+help\s+(?:building|fixing|creating|migrating|integrating|automating|debugging|configuring|optimizing)\b"
    r"|\bseeking\s+(?:a|an)\s+[^\n]{0,50}(?:developer|dev|expert|specialist|builder|engineer|freelancer|consultant|designer|contractor)"
    r"|\bhiring\b"
    r"|\bfixed\s*[-\s]?price\b"
    r"|\bbudget\b"
    r"|\bmilestones?\b"
    r"|\$\s?\d"
    r"|\bpaid\s+(?:project|task|gig|opportunity|work|collaboration|help)\b"
    r"|\b(?:build|automate|integrate)\b)",
    re.IGNORECASE,
)

_IGNORED_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "example.com",
        "example.org",
        "domain.com",
        "email.com",
        "sentry.io",
        "noreply.github.com",
    }
)


class _HTMLToTextParser(HTMLParser):
    """Minimal stdlib HTML -> clean text converter preserving basic link hrefs."""

    _BLOCK_TAGS: frozenset[str] = frozenset(
        {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre"}
    )
    _SKIP_TAGS: frozenset[str] = frozenset({"script", "style", "noscript"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._links: list[str] = []
        self._skip_depth: int = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        if low in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if low in self._BLOCK_TAGS:
            self._parts.append("\n")
        elif low == "a":
            for key, val in attrs:
                if key.lower() == "href" and val:
                    cleaned = val.strip()
                    if cleaned.startswith(("http://", "https://", "mailto:")):
                        self._links.append(cleaned)

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if low in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        lines = [_WS_RE.sub(" ", line).strip() for line in raw.splitlines()]
        joined = "\n".join(line for line in lines if line)
        return _MULTI_NL_RE.sub("\n\n", joined).strip()

    def get_links(self) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for link in self._links:
            if link not in seen:
                seen.add(link)
                out.append(link)
        return out


def _html_to_text_and_links(raw_html: str) -> tuple[str, list[str]]:
    if not raw_html:
        return "", []
    parser = _HTMLToTextParser()
    try:
        parser.feed(raw_html)
        parser.close()
    except Exception:
        # Fallback strip if HTML is malformed
        stripped = html_lib.unescape(re.sub(r"<[^>]{1,200}>", " ", raw_html))
        return _WS_RE.sub(" ", stripped).strip(), []
    return parser.get_text(), parser.get_links()


_AUTO_CLOSED_BOARD_IDS: frozenset[str] = frozenset(
    {
        "n8n_jobs",
        "n8n",
        "discourse_marketplace",
        "meta_discourse",
        "shopify_jobs",
        "shopify",
        "roots_jobs",
        "roots",
        "juce_jobs",
        "juce",
        "hugo_services",
        "gohugo",
    }
)


@dataclass(slots=True, frozen=True)
class DiscourseBoardSpec:
    """Configuration for a single Discourse community jobs/marketplace category."""

    id: str
    name: str
    base_url: str
    category_json_url: str
    niche: str
    priority: int = 5
    enabled: bool = True
    fetch_topic_details: bool = True
    allow_auto_closed: bool = False


DEFAULT_DISCOURSE_BOARDS: tuple[DiscourseBoardSpec, ...] = (
    DiscourseBoardSpec(
        id="n8n_jobs",
        name="n8n Community Jobs",
        base_url="https://community.n8n.io",
        category_json_url="https://community.n8n.io/c/jobs/13.json",
        niche="ai_agents_automation",
        priority=10,
        allow_auto_closed=True,
    ),
    DiscourseBoardSpec(
        id="make_hire",
        name="Make.com Hire a Pro",
        base_url="https://community.make.com",
        category_json_url="https://community.make.com/c/hire-a-pro/50.json",
        niche="ai_agents_automation",
        priority=10,
    ),
    DiscourseBoardSpec(
        id="discourse_marketplace",
        name="Discourse Meta Marketplace",
        base_url="https://meta.discourse.org",
        category_json_url="https://meta.discourse.org/c/marketplace/14.json",
        niche="plugins_integrations",
        priority=9,
        allow_auto_closed=True,
    ),
    DiscourseBoardSpec(
        id="threejs_jobs",
        name="Three.js Jobs",
        base_url="https://discourse.threejs.org",
        category_json_url="https://discourse.threejs.org/c/jobs/9.json",
        niche="webgl_3d_apps",
        priority=9,
    ),
    DiscourseBoardSpec(
        id="weweb_jobs",
        name="WeWeb Jobs",
        base_url="https://community.weweb.io",
        category_json_url="https://community.weweb.io/c/jobs/22.json",
        niche="fullstack_saas_mvp",
        priority=9,
    ),
    DiscourseBoardSpec(
        id="babylon_services",
        name="Babylon.js Service Requests",
        base_url="https://forum.babylonjs.com",
        category_json_url="https://forum.babylonjs.com/c/service-offers-and-requests/10.json",
        niche="webgl_3d_apps",
        priority=8,
    ),
    DiscourseBoardSpec(
        id="frappe_jobs",
        name="Frappe / ERPNext Jobs",
        base_url="https://discuss.frappe.io",
        category_json_url="https://discuss.frappe.io/c/job/63.json",
        niche="fullstack_saas_mvp",
        priority=8,
    ),
    DiscourseBoardSpec(
        id="shopify_jobs",
        name="Shopify Community Job Listings",
        base_url="https://community.shopify.com",
        category_json_url="https://community.shopify.com/c/job-listings/334.json",
        niche="plugins_integrations",
        priority=8,
        allow_auto_closed=True,
    ),
    DiscourseBoardSpec(
        id="activepieces_mkt",
        name="Activepieces Marketplace",
        base_url="https://community.activepieces.com",
        category_json_url="https://community.activepieces.com/c/marketplace/8.json",
        niche="ai_agents_automation",
        priority=8,
    ),
    DiscourseBoardSpec(
        id="latenode_hire",
        name="Latenode Partner Requests",
        base_url="https://community.latenode.com",
        category_json_url="https://community.latenode.com/c/find-the-perfect-partner-to-support-your-business-needs/9.json",
        niche="ai_agents_automation",
        priority=8,
    ),
    DiscourseBoardSpec(
        id="playcanvas_jobs",
        name="PlayCanvas Jobs",
        base_url="https://forum.playcanvas.com",
        category_json_url="https://forum.playcanvas.com/c/jobs/12.json",
        niche="webgl_3d_apps",
        priority=7,
    ),
    DiscourseBoardSpec(
        id="roots_jobs",
        name="Roots.io Jobs",
        base_url="https://discourse.roots.io",
        category_json_url="https://discourse.roots.io/c/jobs/20.json",
        niche="fullstack_saas_mvp",
        priority=7,
        allow_auto_closed=True,
    ),
    DiscourseBoardSpec(
        id="juce_jobs",
        name="JUCE Audio Jobs",
        base_url="https://forum.juce.com",
        category_json_url="https://forum.juce.com/c/juce-jobs/14.json",
        niche="devtools_cli_mcp",
        priority=7,
        allow_auto_closed=True,
    ),
    DiscourseBoardSpec(
        id="anvil_jobs",
        name="Anvil Works Job Adverts",
        base_url="https://forum.anvil.works",
        category_json_url="https://forum.anvil.works/c/job-adverts/9.json",
        niche="fullstack_saas_mvp",
        priority=7,
    ),
    DiscourseBoardSpec(
        id="hugo_services",
        name="Hugo Discourse Services",
        base_url="https://discourse.gohugo.io",
        category_json_url="https://discourse.gohugo.io/c/services/39.json",
        niche="fullstack_saas_mvp",
        priority=6,
        allow_auto_closed=True,
    ),
)


def _parse_board_dict(entry: dict[str, Any], index: int) -> DiscourseBoardSpec | None:
    board_id = str(entry.get("id") or entry.get("slug") or "").strip()
    category_url = str(
        entry.get("category_json_url") or entry.get("json_url") or entry.get("url") or ""
    ).strip()
    if not board_id or not category_url:
        return None

    base_url = str(entry.get("base_url") or entry.get("site_url") or "").strip().rstrip("/")
    if not base_url:
        parsed = urllib.parse.urlsplit(category_url)
        if parsed.scheme and parsed.netloc:
            base_url = f"{parsed.scheme}://{parsed.netloc}"
    if not base_url:
        return None

    name = str(entry.get("name") or board_id).strip()
    niche = str(entry.get("niche") or entry.get("category") or "general").strip()
    try:
        priority = int(entry.get("priority", 5))
    except (TypeError, ValueError):
        priority = 5
    enabled = bool(entry.get("enabled", True))
    fetch_details = bool(entry.get("fetch_topic_details", entry.get("fetch_details", True)))
    allow_auto_closed = bool(
        entry.get("allow_auto_closed", board_id.lower() in _AUTO_CLOSED_BOARD_IDS)
    )
    return DiscourseBoardSpec(
        id=board_id,
        name=name,
        base_url=base_url,
        category_json_url=category_url,
        niche=niche,
        priority=priority,
        enabled=enabled,
        fetch_topic_details=fetch_details,
        allow_auto_closed=allow_auto_closed,
    )


def load_discourse_boards(catalog_path: str | Path | None = None) -> list[DiscourseBoardSpec]:
    """Load Discourse boards from JSON catalog, falling back to built-in 15 boards."""
    candidates: list[Path] = []
    if catalog_path is not None:
        candidates.append(Path(catalog_path))
    else:
        candidates.append(_BASE_DIR / DEFAULT_CATALOG_FILENAME)

    for path in candidates:
        if not path.exists():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed to read Discourse catalog %s: %s", path, exc)
            continue

        raw_entries: list[Any] = []
        if isinstance(payload, list):
            raw_entries = payload
        elif isinstance(payload, dict):
            for key in ("discourse_boards", "discourse", "boards"):
                val = payload.get(key)
                if isinstance(val, list):
                    raw_entries = val
                    break
            if not raw_entries and isinstance(payload.get("sources"), list):
                raw_entries = [
                    item
                    for item in payload["sources"]
                    if isinstance(item, dict)
                    and str(item.get("type") or item.get("kind") or "").lower() == "discourse"
                ]

        parsed_boards: list[DiscourseBoardSpec] = []
        for idx, entry in enumerate(raw_entries):
            if not isinstance(entry, dict):
                continue
            spec = _parse_board_dict(entry, idx)
            if spec is not None:
                parsed_boards.append(spec)

        if parsed_boards:
            parsed_boards.sort(key=lambda b: (-b.priority, b.id))
            return parsed_boards

    return list(DEFAULT_DISCOURSE_BOARDS)


def is_client_hiring_topic(
    title: str,
    body: str = "",
    *,
    closed: bool = False,
    archived: bool = False,
    pinned: bool = False,
    allow_auto_closed: bool = False,
) -> tuple[bool, str]:
    """Return (is_valid_client_order, reason) strictly filtering self-promos and noise."""
    if pinned:
        return False, "pinned"
    if closed and not allow_auto_closed:
        return False, "closed"
    if archived:
        return False, "archived"

    norm_title = (title or "").strip()
    if not norm_title:
        return False, "empty_title"

    if _CLOSED_OR_META_TITLE_RE.search(norm_title):
        return False, "closed_or_meta"

    if _SELF_PROMO_TITLE_RE.search(norm_title):
        return False, "self_promo_title"

    if _PRODUCT_AD_RE.search(norm_title):
        return False, "product_ad_title"

    norm_body = (body or "").strip()
    if norm_body:
        if _SELF_PROMO_BODY_RE.search(norm_body):
            return False, "self_promo_body"
        if _PRODUCT_AD_RE.search(norm_body):
            return False, "product_ad_body"

    combined = f"{norm_title}\n{norm_body}" if norm_body else norm_title
    if _CLIENT_HIRING_RE.search(combined):
        return True, "client_hiring_signal"

    return False, "no_hiring_signal"


def _parse_iso_datetime(value: str) -> datetime | None:
    if not value:
        return None
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _extract_topic_tags(raw_tags: Any) -> list[str]:
    if not isinstance(raw_tags, list):
        return []
    out: list[str] = []
    for entry in raw_tags:
        if isinstance(entry, str):
            cleaned = entry.strip().lower()
        elif isinstance(entry, dict):
            cleaned = str(entry.get("name") or entry.get("slug") or "").strip().lower()
        else:
            cleaned = ""
        if cleaned:
            out.append(cleaned)
    return out


def _dedup_tags(*groups: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for group in groups:
        for tag in group:
            t = str(tag).strip()
            if t and t not in seen:
                seen.add(t)
                result.append(t)
    return result


def _extract_budget_hint(text: str) -> str:
    if not text:
        return ""
    match = _BUDGET_USD_RE.search(text)
    return match.group(0).strip() if match else ""


def _extract_contacts(text: str, links: Sequence[str] = ()) -> list[str]:
    contacts: list[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        low = val.lower()
        if val and low not in seen:
            seen.add(low)
            contacts.append(val)

    for link in links:
        if link.lower().startswith("mailto:"):
            email = link[7:].split("?", 1)[0].strip()
            domain = email.rsplit("@", 1)[-1].lower() if "@" in email else ""
            if email and domain not in _IGNORED_EMAIL_DOMAINS:
                _add(email)

    for email in _EMAIL_RE.findall(text):
        domain = email.rsplit("@", 1)[-1].lower()
        if domain not in _IGNORED_EMAIL_DOMAINS:
            _add(email)

    for cal in _CALENDLY_RE.findall(text):
        _add(cal)

    for link in links:
        if "calendly.com" in link.lower() or "cal.com/" in link.lower():
            _add(link)

    return contacts


def _is_crypto_topic(text: str) -> bool:
    return bool(_CRYPTO_RE.search(text or ""))


def parse_discourse_category_json(
    data: dict[str, Any],
    *,
    board: DiscourseBoardSpec,
    limit: int = 20,
    max_age_hours: int = 720,
    exclude_crypto: bool = True,
    max_replies: int = 60,
) -> list[ExternalItem]:
    """Parse a Discourse category `.json` payload into filtered ExternalItem objects."""
    if not isinstance(data, dict):
        return []
    topic_list = data.get("topic_list")
    if not isinstance(topic_list, dict):
        return []
    topics = topic_list.get("topics")
    if not isinstance(topics, list):
        return []

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=max(1, int(max_age_hours))) if max_age_hours > 0 else None
    max_items = max(0, int(limit))
    if max_items == 0:
        return []

    items: list[ExternalItem] = []
    base_url = board.base_url.rstrip("/")

    for topic in topics:
        if len(items) >= max_items:
            break
        if not isinstance(topic, dict):
            continue

        topic_id = topic.get("id")
        if topic_id is None:
            continue

        if max_replies > 0:
            raw_reply_count = topic.get("reply_count")
            raw_posts_count = topic.get("posts_count")
            reply_count = 0
            if isinstance(raw_reply_count, (int, float)) and not isinstance(raw_reply_count, bool):
                reply_count = max(reply_count, int(raw_reply_count))
            if isinstance(raw_posts_count, (int, float)) and not isinstance(raw_posts_count, bool):
                reply_count = max(reply_count, max(0, int(raw_posts_count) - 1))
            if reply_count > max_replies:
                continue

        title = html_lib.unescape(str(topic.get("title") or "")).strip()
        raw_excerpt = str(topic.get("excerpt") or "")
        excerpt_text, excerpt_links = _html_to_text_and_links(raw_excerpt)

        closed = bool(topic.get("closed", False))
        archived = bool(topic.get("archived", False))
        pinned = bool(topic.get("pinned", False))

        is_valid, _reason = is_client_hiring_topic(
            title,
            excerpt_text,
            closed=closed,
            archived=archived,
            pinned=pinned,
            allow_auto_closed=board.allow_auto_closed,
        )
        if not is_valid:
            continue

        created_at = str(topic.get("created_at") or topic.get("bumped_at") or "").strip()
        published_dt = _parse_iso_datetime(created_at)
        if cutoff is not None and published_dt is not None and published_dt < cutoff:
            continue

        combined = f"{title}\n{excerpt_text}".strip() if excerpt_text else title
        if exclude_crypto and _is_crypto_topic(combined):
            continue

        slug = str(topic.get("slug") or "").strip()
        if slug:
            topic_url = f"{base_url}/t/{slug}/{topic_id}"
        else:
            topic_url = f"{base_url}/t/{topic_id}"

        topic_tags = _extract_topic_tags(topic.get("tags"))
        tags = _dedup_tags(["us_direct_client", "zero_exchange", board.niche], topic_tags)
        budget_hint = _extract_budget_hint(combined)
        contacts = _extract_contacts(excerpt_text, excerpt_links)

        published_iso = (
            published_dt.isoformat().replace("+00:00", "Z") if published_dt is not None else created_at
        )

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key=f"us_direct:{board.id}",
                external_id=f"us_direct:{board.id}:{topic_id}",
                title=title,
                text=combined,
                body=excerpt_text,
                url=topic_url,
                published_at=published_iso,
                author="",
                contact=", ".join(contacts),
                chat_title=board.name,
                tags=tags,
                budget_hint=budget_hint,
                is_crypto_hint=False,
            )
        )

    return items


def enrich_item_from_topic_json(
    item: ExternalItem,
    topic_data: dict[str, Any],
    *,
    allow_auto_closed: bool = False,
) -> ExternalItem:
    """Enrich an ExternalItem using the OP post from `/t/<topic_id>.json`.

    Extracts clean OP text, author username, direct emails, Calendly/URLs, `$amount`
    budget hint, and re-runs the anti-self-promo check (tagging rejected items with
    `rejected_self_promo` so callers can drop them cleanly).
    """
    if not isinstance(topic_data, dict):
        return item
    post_stream = topic_data.get("post_stream")
    if not isinstance(post_stream, dict):
        return item
    posts = post_stream.get("posts")
    if not isinstance(posts, list) or not posts:
        return item
    op = posts[0]
    if not isinstance(op, dict):
        return item

    cooked = str(op.get("cooked") or "")
    body_text, links = _html_to_text_and_links(cooked)
    author = str(op.get("username") or item.author or "").strip()
    created_at = str(op.get("created_at") or item.published_at or "").strip()

    final_body = body_text or item.body
    combined = f"{item.title}\n{final_body}".strip() if final_body else item.title

    contacts = _extract_contacts(final_body, links)
    if not contacts:
        extra_urls = [u for u in _URL_RE.findall(final_body) if "calendly.com" in u.lower() or "cal.com/" in u.lower()]
        contacts = _extract_contacts("", extra_urls)
    contact_str = ", ".join(contacts) if contacts else item.contact

    budget_hint = _extract_budget_hint(combined) or item.budget_hint

    is_valid, _reason = is_client_hiring_topic(
        item.title,
        final_body,
        closed=bool(topic_data.get("closed", False)),
        archived=bool(topic_data.get("archived", False)),
        pinned=bool(topic_data.get("pinned", False)),
        allow_auto_closed=allow_auto_closed,
    )
    tags = list(item.tags)
    if not is_valid and REJECTED_SELF_PROMO_TAG not in tags:
        tags.append(REJECTED_SELF_PROMO_TAG)

    return replace(
        item,
        text=combined,
        body=final_body,
        author=author,
        contact=contact_str,
        published_at=created_at,
        budget_hint=budget_hint,
        tags=tags,
        is_crypto_hint=False,
    )


def _extract_topic_id(external_id: str) -> str:
    if not external_id:
        return ""
    return external_id.rsplit(":", 1)[-1].strip()


class USDiscourseOrdersFetcher:
    """Async, concurrency-bounded fetcher for Discourse community direct-client orders."""

    def __init__(
        self,
        *,
        boards: Sequence[DiscourseBoardSpec] | None = None,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        fetch_top_n_details: int = DEFAULT_FETCH_TOP_N_DETAILS,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self.boards: list[DiscourseBoardSpec] = (
            list(boards) if boards is not None else load_discourse_boards()
        )
        self.timeout_sec: float = max(1.0, float(timeout_sec))
        self.max_concurrency: int = max(1, int(max_concurrency))
        self.fetch_top_n_details: int = max(0, int(fetch_top_n_details))
        self.user_agent: str = (user_agent or DEFAULT_USER_AGENT).strip()
        self._semaphore = asyncio.Semaphore(self.max_concurrency)

    def _fetch_json_sync(self, url: str) -> dict[str, Any]:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Unsupported or invalid URL scheme: {url!r}")
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ValueError(f"Response exceeded {MAX_RESPONSE_BYTES} bytes")
            charset = resp.headers.get_content_charset() or "utf-8"
            text = raw.decode(charset, errors="replace")
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object from Discourse endpoint")
        return data

    async def _fetch_json(self, url: str) -> dict[str, Any]:
        async with self._semaphore:
            return await asyncio.to_thread(self._fetch_json_sync, url)

    async def _enrich_single_item(
        self,
        board: DiscourseBoardSpec,
        item: ExternalItem,
        *,
        exclude_crypto: bool,
    ) -> ExternalItem | None:
        topic_id = _extract_topic_id(item.external_id)
        if not topic_id.isdigit():
            return item
        detail_url = f"{board.base_url.rstrip('/')}/t/{topic_id}.json"
        try:
            topic_data = await self._fetch_json(detail_url)
        except Exception as exc:
            logger.debug("Discourse topic detail fetch failed (%s): %s", detail_url, exc)
            return item

        enriched = enrich_item_from_topic_json(
            item, topic_data, allow_auto_closed=board.allow_auto_closed
        )
        if REJECTED_SELF_PROMO_TAG in enriched.tags:
            return None
        if exclude_crypto and _is_crypto_topic(enriched.text):
            return None
        return enriched

    async def fetch_board(
        self,
        board: DiscourseBoardSpec,
        *,
        limit: int = 15,
        max_age_hours: int = 720,
        exclude_crypto: bool = True,
    ) -> ExternalFetchResult:
        """Fetch, filter, and optionally enrich topics from a single Discourse board."""
        source_target = f"us_direct:{board.id}"
        try:
            category_data = await self._fetch_json(board.category_json_url)
        except urllib.error.HTTPError as exc:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=source_target,
                error=f"HTTP {exc.code}: {exc.reason}",
            )
        except Exception as exc:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=source_target,
                error=str(exc),
            )

        items = parse_discourse_category_json(
            category_data,
            board=board,
            limit=limit,
            max_age_hours=max_age_hours,
            exclude_crypto=exclude_crypto,
        )
        if not items or not board.fetch_topic_details or self.fetch_top_n_details <= 0:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=source_target,
                items=items,
            )

        top_n = min(len(items), self.fetch_top_n_details)
        detail_tasks = [
            self._enrich_single_item(board, item, exclude_crypto=exclude_crypto)
            for item in items[:top_n]
        ]
        enriched_results = await asyncio.gather(*detail_tasks, return_exceptions=True)

        final_items: list[ExternalItem] = []
        for idx, result in enumerate(enriched_results):
            if isinstance(result, BaseException):
                logger.debug("Discourse enrich error on %s: %s", board.id, result)
                final_items.append(items[idx])
            elif result is not None:
                final_items.append(result)

        final_items.extend(items[top_n:])
        return ExternalFetchResult(
            source_type=SOURCE_RSS,
            target=source_target,
            items=final_items,
        )

    async def fetch_all(
        self,
        *,
        board_ids: Sequence[str] | None = None,
        limit_per_board: int = 15,
        max_age_hours: int = 720,
        exclude_crypto: bool = True,
    ) -> list[ExternalFetchResult]:
        """Fetch all enabled Discourse boards concurrently with per-board error isolation."""
        wanted = {bid.strip().lower() for bid in board_ids if bid.strip()} if board_ids else None
        selected = [
            board
            for board in self.boards
            if board.enabled and (wanted is None or board.id.lower() in wanted)
        ]
        if not selected:
            return []

        tasks = [
            self.fetch_board(
                board,
                limit=limit_per_board,
                max_age_hours=max_age_hours,
                exclude_crypto=exclude_crypto,
            )
            for board in selected
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        output: list[ExternalFetchResult] = []
        for board, res in zip(selected, results):
            if isinstance(res, BaseException):
                output.append(
                    ExternalFetchResult(
                        source_type=SOURCE_RSS,
                        target=f"us_direct:{board.id}",
                        error=str(res),
                    )
                )
            else:
                output.append(res)
        return output
