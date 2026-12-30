"""Async fetcher for US startup remote contract/freelance orders via HN Algolia API.

Targets **fiat USD** remote contract, contractor, and freelance opportunities
posted directly by founders and hiring managers on Hacker News:
  1. ``SEEKING FREELANCER`` comments (excluding ``SEEKING WORK`` self-promos
     and crypto-only posts).
  2. ``REMOTE contract USD`` / ``REMOTE contractor`` / ``REMOTE freelance``
     comments from monthly ``Ask HN: Who is hiring?`` threads.

Uses pure Python standard library (``urllib.request`` + ``asyncio.to_thread``)
plus ``contracts.py`` and never raises unhandled exceptions from ``fetch()``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import html
import json
import logging
import re
from typing import Any, Sequence
import urllib.error
import urllib.parse
import urllib.request

from contracts import (
    ExternalFetchResult,
    ExternalItem,
    SOURCE_RSS,
)

logger = logging.getLogger(__name__)

HN_ALGOLIA_SEARCH_URL: str = "https://hn.algolia.com/api/v1/search_by_date"
SOURCE_KEY: str = "us_hn_contract"
DEFAULT_LIMIT: int = 40
DEFAULT_MAX_AGE_HOURS: int = 720
DEFAULT_TIMEOUT_SEC: float = 15.0
DEFAULT_USER_AGENT: str = "tg-scout-radar/2.0 (+https://news.ycombinator.com)"
BASE_TAGS: tuple[str, ...] = ("us_usd_source", "hn_contract", "direct_founder")

DEFAULT_QUERY_SPECS: tuple[dict[str, str], ...] = (
    {"query": '"SEEKING FREELANCER"', "tags": "comment", "hitsPerPage": "40"},
    {"query": '"REMOTE" "contract" USD', "tags": "comment", "hitsPerPage": "30"},
    {"query": '"REMOTE" "contractor"', "tags": "comment", "hitsPerPage": "30"},
    {"query": '"REMOTE" "freelance"', "tags": "comment", "hitsPerPage": "25"},
)

# HTML cleanup helpers for Algolia comment_text.
_HTML_BREAK_RE = re.compile(r"<(?:br\s*/?|/p\s*|p\s*)>", re.IGNORECASE)
_HTML_LINK_RE = re.compile(
    r'<a\s+[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_SPACE_RE = re.compile(r"[ \t\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")

# Client-seeking / contract-hiring intent filters.
_SEEKING_CLIENT_RE = re.compile(
    r"\b(?:seeking|hiring|looking\s+for)\s+(?:a\s+)?(?:freelancers?|contractors?)\b",
    re.IGNORECASE,
)
_WHO_IS_HIRING_STORY_RE = re.compile(
    r"ask\s+hn\s*:\s*(?:who\s+is\s+hiring|freelancer\?\s*seeking\s+freelancer)",
    re.IGNORECASE,
)
_REMOTE_RE = re.compile(r"\bremote\b", re.IGNORECASE)
_CONTRACT_TERM_RE = re.compile(
    r"\b(?:contract(?:or|ing|-to-hire)?|freelanc(?:e|er|ing)|fractional|part[-\s]?time|1099|hourly)\b",
    re.IGNORECASE,
)
_REJECT_SELF_PROMO_RE = re.compile(
    r"\b(?:seeking\s+work|for\s+hire|available\s+for\s+(?:hire|work|contract|freelance)|"
    r"i\s+am\s+a\s+(?:freelance|senior|full[-\s]?stack)\b|open\s+to\s+(?:work|new\s+roles))\b",
    re.IGNORECASE,
)

# Crypto-only exclusion (keeps fiat USD startup contracts clean).
_CRYPTO_PAYMENT_ONLY_RE = re.compile(
    r"\b(?:pay(?:ing|ment)?\s+(?:in|with|via)\s+(?:crypto|btc|bitcoin|eth|ethereum|usdt|usdc|sol|solana|tokens?)|"
    r"paid\s+in\s+(?:crypto|btc|bitcoin|eth|ethereum|usdt|usdc|sol|solana|tokens?)|"
    r"crypto[-\s]?only|token[-\s]?(?:only|compensation|grant)|"
    r"web3\s+bounty|defi\s+bounty|smart\s+contracts?\s+audit(?:or|ing)?|"
    r"paid\s+strictly\s+in\s+stablecoins?|usdt/usdc\s+only|usdc/usdt\s+only)\b",
    re.IGNORECASE,
)
_CRYPTO_TOPIC_RE = re.compile(
    r"\b(?:crypto(?:currency)?|web3|defi|nft|blockchain|solana|ethereum|solidity|bitcoin|btc|usdt|usdc|dao|on-?chain)\b",
    re.IGNORECASE,
)
_FIAT_USD_SIGNAL_RE = re.compile(
    r"(?:\$\s*\d|\busd\b|\bfiat\b|\bwire\b|\bach\b|\bstripe\b|\bwise\b|\bpaypal\b|\bdeel\b|\binvoice\b)",
    re.IGNORECASE,
)

# US-resident-only / onsite-only exclusion.
_US_ONLY_RE = re.compile(
    r"\b(?:us[-\s]?only|u\.s\.\s*only|usa[-\s]?only|"
    r"us\s+citizens?\s+only|u\.s\.\s*citizens?\s+only|"
    r"us\s+residents?\s+only|u\.s\.\s*residents?\s+only|"
    r"must\s+(?:be\s+)?(?:located|based|reside|residing|live)\s+in\s+(?:the\s+)?(?:us|u\.s\.|usa|united\s+states)|"
    r"only\s+(?:us|u\.s\.|usa)[\s\-](?:based|residents?|citizens?)|"
    r"no\s+international(?:\s+candidates?|\s+contractors?|\s+applicants?)?|"
    r"no\s+offshore|no\s+overseas|"
    r"w[-\s]?2\s+only|security\s+clearance|active\s+(?:ts/sci|secret)\s+clearance|"
    r"must\s+be\s+authorized\s+to\s+work\s+in\s+the\s+(?:us|u\.s\.|usa|united\s+states)|"
    r"green\s+card\s+(?:or\s+citizen\s+)?required|"
    r"on[-\s]?site\s+only|in[-\s]?person\s+only|relocation\s+required)\b",
    re.IGNORECASE,
)
_GLOBAL_REMOTE_OVERRIDE_RE = re.compile(
    r"\b(?:worldwide|global\s+remote|anywhere\s+in\s+the\s+world|international\s+contractors?\s+welcome|"
    r"open\s+to\s+international|accepting\s+international|b2b\s+invoice)\b",
    re.IGNORECASE,
)

# Email de-obfuscation and contact extraction.
_OBFUSCATED_EMAIL_RE = re.compile(
    r"\b([A-Za-z0-9._%+-]+)\s*(?:\[at\]|\(at\)|\{at\}|<at>|\sat\s)\s*"
    r"([A-Za-z0-9-]+(?:\s*(?:\[dot\]|\(dot\)|\{dot\}|<dot>|\sdot\s|\.)\s*[A-Za-z0-9-]+)+)\b",
    re.IGNORECASE,
)
_DOT_TOKEN_RE = re.compile(r"\s*(?:\[dot\]|\(dot\)|\{dot\}|<dot>|\sdot\s)\s*", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
_IGNORED_EMAIL_DOMAINS: frozenset[str] = frozenset({"example.com", "test.com", "domain.com", "email.com"})

# USD rate / budget extraction.
_USD_BUDGET_RE = re.compile(
    r"(?:\$\s*\d[\d,]*(?:\.\d{1,2})?(?:\s*[kK])?"
    r"(?:\s*[-–—to]+\s*\$?\s*\d[\d,]*(?:\.\d{1,2})?(?:\s*[kK])?)?"
    r"(?:\s*(?:/\s*(?:hr|hour|h|day|wk|week|mo|month|yr|year)|"
    r"per\s+(?:hour|day|week|month|year)|usd|hr|hour|fixed|project|retainer))?"
    r"|\b\d[\d,]*(?:\.\d{1,2})?\s*[kK]?\s*(?:[-–—]\s*\d[\d,]*(?:\.\d{1,2})?\s*[kK]?\s*)?usd\b"
    r"(?:\s*(?:/\s*(?:hr|hour|day|mo|month|yr|year)|per\s+(?:hour|day|month)))?)",
    re.IGNORECASE,
)

# US startup city & timezone detection.
_US_CITY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("San Francisco", re.compile(r"\b(?:san\s+francisco|sf\s+bay\s+area|bay\s+area|\bsf\b)\b", re.IGNORECASE)),
    ("New York", re.compile(r"\b(?:new\s+york(?:\s+city)?|\bnyc\b|brooklyn|manhattan)\b", re.IGNORECASE)),
    ("Seattle", re.compile(r"\bseattle\b", re.IGNORECASE)),
    ("Austin", re.compile(r"\baustin\b", re.IGNORECASE)),
    ("Boston", re.compile(r"\bboston\b", re.IGNORECASE)),
    ("Los Angeles", re.compile(r"\b(?:los\s+angeles|\bla\b)\b", re.IGNORECASE)),
    ("Chicago", re.compile(r"\bchicago\b", re.IGNORECASE)),
    ("Denver", re.compile(r"\bdenver\b", re.IGNORECASE)),
    ("Miami", re.compile(r"\bmiami\b", re.IGNORECASE)),
    ("Atlanta", re.compile(r"\batlanta\b", re.IGNORECASE)),
    ("San Diego", re.compile(r"\bsan\s+diego\b", re.IGNORECASE)),
    ("Portland", re.compile(r"\bportland\b", re.IGNORECASE)),
    ("Washington DC", re.compile(r"\bwashington,?\s*d\.?c\.?\b", re.IGNORECASE)),
    ("Palo Alto", re.compile(r"\bpalo\s+alto\b", re.IGNORECASE)),
    ("Mountain View", re.compile(r"\bmountain\s+view\b", re.IGNORECASE)),
    ("Silicon Valley", re.compile(r"\bsilicon\s+valley\b", re.IGNORECASE)),
)

_US_TZ_RE = re.compile(
    r"\b(?:PST|PDT|PT|MST|MDT|MT|CST|CDT|CT|EST|EDT|ET|"
    r"US/Pacific|US/Mountain|US/Central|US/Eastern|"
    r"Pacific\s+Time|Eastern\s+Time|Central\s+Time|Mountain\s+Time|"
    r"UTC\s*-\s*[45678])\b",
    re.IGNORECASE,
)

# Clean stack tag extraction.
_STACK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("python", re.compile(r"\bpython\b", re.IGNORECASE)),
    ("typescript", re.compile(r"\btypescript|\bts\b", re.IGNORECASE)),
    ("javascript", re.compile(r"\bjavascript|\bjs\b", re.IGNORECASE)),
    ("react", re.compile(r"\breact(?:\.js|js|\s+native)?\b", re.IGNORECASE)),
    ("nextjs", re.compile(r"\bnext(?:\.js|js)\b", re.IGNORECASE)),
    ("nodejs", re.compile(r"\bnode(?:\.js|js)?\b", re.IGNORECASE)),
    ("go", re.compile(r"\bgolang\b|\bgo\s+(?:backend|engineer|dev|api|service)\b", re.IGNORECASE)),
    ("rust", re.compile(r"\brust\b", re.IGNORECASE)),
    ("postgres", re.compile(r"\bpostgres(?:ql)?\b", re.IGNORECASE)),
    ("aws", re.compile(r"\baws\b", re.IGNORECASE)),
    ("gcp", re.compile(r"\bgcp\b", re.IGNORECASE)),
    ("kubernetes", re.compile(r"\bkubernetes|\bk8s\b", re.IGNORECASE)),
    ("docker", re.compile(r"\bdocker\b", re.IGNORECASE)),
    ("django", re.compile(r"\bdjango\b", re.IGNORECASE)),
    ("fastapi", re.compile(r"\bfastapi\b", re.IGNORECASE)),
    ("rails", re.compile(r"\b(?:ruby\s+on\s+rails|rails)\b", re.IGNORECASE)),
    ("ruby", re.compile(r"\bruby\b", re.IGNORECASE)),
    ("java", re.compile(r"\bjava\b", re.IGNORECASE)),
    ("kotlin", re.compile(r"\bkotlin\b", re.IGNORECASE)),
    ("swift", re.compile(r"\bswift\b", re.IGNORECASE)),
    ("ios", re.compile(r"\bios\b", re.IGNORECASE)),
    ("android", re.compile(r"\bandroid\b", re.IGNORECASE)),
    ("flutter", re.compile(r"\bflutter\b", re.IGNORECASE)),
    ("ai", re.compile(r"\b(?:ai|llm|openai|anthropic|rag|agents?)\b", re.IGNORECASE)),
    ("ml", re.compile(r"\b(?:machine\s+learning|pytorch|tensorflow|\bml\b)\b", re.IGNORECASE)),
    ("devops", re.compile(r"\bdevops|\bsre\b", re.IGNORECASE)),
    ("terraform", re.compile(r"\bterraform\b", re.IGNORECASE)),
    ("graphql", re.compile(r"\bgraphql\b", re.IGNORECASE)),
    ("redis", re.compile(r"\bredis\b", re.IGNORECASE)),
    ("vue", re.compile(r"\bvue(?:\.js|js)?\b", re.IGNORECASE)),
    ("svelte", re.compile(r"\bsvelte(?:kit)?\b", re.IGNORECASE)),
    ("php", re.compile(r"\bphp|laravel\b", re.IGNORECASE)),
    ("dotnet", re.compile(r"\bc#|\.net|dotnet\b", re.IGNORECASE)),
)


def build_algolia_query_urls(
    *,
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
    query_specs: Sequence[dict[str, str]] | None = None,
) -> list[str]:
    """Build Algolia HN search_by_date URLs with optional age cutoff filter."""
    specs = query_specs if query_specs is not None else DEFAULT_QUERY_SPECS
    cutoff_ts: int | None = None
    if max_age_hours > 0:
        cutoff_ts = int(datetime.now(tz=timezone.utc).timestamp()) - int(max_age_hours) * 3600

    urls: list[str] = []
    for spec in specs:
        params = dict(spec)
        if cutoff_ts is not None:
            params["numericFilters"] = f"created_at_i>{cutoff_ts}"
        urls.append(f"{HN_ALGOLIA_SEARCH_URL}?{urllib.parse.urlencode(params)}")
    return urls


def _clean_hn_html(raw_html: str) -> str:
    """Unescape Algolia HN comment HTML into clean readable plain text."""
    if not raw_html:
        return ""
    text = _HTML_BREAK_RE.sub("\n", raw_html)
    # Preserve full href targets since HN truncates visible anchor text.
    text = _HTML_LINK_RE.sub(lambda m: html.unescape(m.group(1)), text)
    text = _HTML_TAG_RE.sub("", text)
    text = html.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned).strip()
    return cleaned


def extract_emails(text: str) -> list[str]:
    """Extract and de-obfuscate hiring/founder emails (supports ``[at]`` / ``(at)``)."""
    if not text:
        return []
    emails: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        cleaned = candidate.strip().rstrip(".,;:!?)").lower()
        if "@" not in cleaned:
            return
        _, domain = cleaned.rsplit("@", 1)
        if "." not in domain or domain in _IGNORED_EMAIL_DOMAINS:
            return
        if cleaned not in seen:
            seen.add(cleaned)
            emails.append(cleaned)

    for match in _EMAIL_RE.findall(text):
        _add(match)

    for local, domain_raw in _OBFUSCATED_EMAIL_RE.findall(text):
        domain = _DOT_TOKEN_RE.sub(".", domain_raw)
        domain = re.sub(r"\s+", "", domain).strip(".")
        if domain and "." in domain:
            _add(f"{local}@{domain}")

    return emails


def extract_direct_url(text: str) -> str:
    """Extract the first direct non-HN external URL from comment text."""
    if not text:
        return ""
    for match in _URL_RE.findall(text):
        cleaned = match.strip().rstrip(".,;:!?)")
        low = cleaned.lower()
        if "news.ycombinator.com/item?id=" in low:
            continue
        if "hn.algolia.com" in low:
            continue
        return cleaned
    return ""


def extract_usd_budget(text: str) -> str:
    """Extract the first concise USD rate or budget snippet from comment text."""
    if not text:
        return ""
    match = _USD_BUDGET_RE.search(text)
    if not match:
        return ""
    return _MULTI_SPACE_RE.sub(" ", match.group(0)).strip()[:64]


def extract_us_location(text: str) -> str:
    """Extract US startup city and/or US timezone snippet if mentioned."""
    if not text:
        return ""
    city = ""
    for label, pattern in _US_CITY_PATTERNS:
        if pattern.search(text):
            city = label
            break
    tz_match = _US_TZ_RE.search(text)
    tz = _MULTI_SPACE_RE.sub(" ", tz_match.group(0)).strip().upper() if tz_match else ""
    if city and tz:
        return f"{city} ({tz})"
    return city or tz


def extract_stack_tags(text: str) -> list[str]:
    """Extract normalized lowercase technology stack tags from comment text."""
    if not text:
        return []
    tags: list[str] = []
    for name, pattern in _STACK_PATTERNS:
        if pattern.search(text):
            tags.append(name)
            if len(tags) >= 8:
                break
    return tags


def _parse_hit_timestamp(hit: dict[str, Any]) -> float | None:
    """Return POSIX timestamp in seconds from Algolia hit metadata if available."""
    created_at_i = hit.get("created_at_i")
    if created_at_i is not None:
        try:
            return float(created_at_i)
        except (TypeError, ValueError):
            pass
    created_at = hit.get("created_at")
    if isinstance(created_at, str) and created_at.strip():
        raw = created_at.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            pass
    return None


def _format_published_at(hit: dict[str, Any], ts: float | None) -> str:
    """Normalize hit timestamp into ISO-8601 UTC string."""
    created_at = hit.get("created_at")
    if isinstance(created_at, str) and created_at.strip():
        return created_at.strip()
    if ts is not None:
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        except (OSError, OverflowError, ValueError):
            pass
    return ""


def _is_crypto_only_post(text: str) -> bool:
    """Return True if the post appears to be crypto-only or non-fiat web3 compensation."""
    if _CRYPTO_PAYMENT_ONLY_RE.search(text):
        return True
    crypto_hits = len(_CRYPTO_TOPIC_RE.findall(text))
    if crypto_hits >= 2 and not _FIAT_USD_SIGNAL_RE.search(text):
        return True
    if crypto_hits >= 3:
        return True
    return False


def _is_us_only_or_onsite_post(text: str) -> bool:
    """Return True if the post strictly requires US residency/citizenship or onsite work."""
    if not _US_ONLY_RE.search(text):
        return False
    # Allow posts that explicitly welcome worldwide/international contractors.
    if _GLOBAL_REMOTE_OVERRIDE_RE.search(text):
        low = text.lower()
        if "no international" not in low and "us citizens only" not in low and "security clearance" not in low:
            return False
    return True


_CANDIDATE_RESUME_RE = re.compile(
    r"(?:"
    r"^\s*location\s*:.*?(?:willing\s+to\s+relocate|technologies|r[eé]sum[eé]|cv\s*:)"
    r"|\bwilling\s+to\s+relocate\s*:"
    r"|\br[eé]sum[eé]\s*/\s*cv\s*:"
    r"|\bwho\s+wants\s+to\s+be\s+hired\b"
    r")",
    re.IGNORECASE | re.DOTALL,
)


def _is_valid_contract_client_post(text: str, story_title: str) -> bool:
    """Keep only genuine client-seeking freelance/contract posts (no self-promo or resumes)."""
    if story_title and "wants to be hired" in story_title.lower():
        return False
    if _REJECT_SELF_PROMO_RE.search(text):
        return False
    if _CANDIDATE_RESUME_RE.search(text[:800]):
        return False
    if _SEEKING_CLIENT_RE.search(text):
        return True
    # Allow Ask HN: Who is hiring? / freelancer threads when remote + contract terms appear.
    if _REMOTE_RE.search(text) and _CONTRACT_TERM_RE.search(text):
        if not story_title or _WHO_IS_HIRING_STORY_RE.search(story_title):
            return True
    return False


def _build_title(cleaned_text: str, story_title: str, us_location: str) -> str:
    """Build a compact, readable lead title from the comment's first line."""
    for line in cleaned_text.splitlines():
        stripped = line.strip()
        if stripped:
            title = stripped[:117].rstrip() + "..." if len(stripped) > 120 else stripped
            if us_location and us_location.split(" (")[0].lower() not in title.lower():
                candidate = f"{title} [{us_location}]"
                if len(candidate) <= 140:
                    return candidate
            return title
    fallback = (story_title or "US Startup Remote Contract").strip()
    return fallback[:120]


def parse_hn_us_hits(
    hits: list[dict[str, Any]],
    *,
    limit: int = DEFAULT_LIMIT,
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
    exclude_crypto: bool = True,
    exclude_us_only: bool = True,
) -> list[ExternalItem]:
    """Parse Algolia HN comment hits into fiat-USD US remote contract ``ExternalItem``s.

    Args:
        hits: List of raw Algolia hit dictionaries.
        limit: Maximum number of items to return.
        max_age_hours: Maximum comment age in hours (<= 0 disables age filtering).
        exclude_crypto: When True, drops crypto-only / token-compensation posts.
        exclude_us_only: When True, drops US-resident-only / onsite-only posts.
    """
    if limit <= 0 or not isinstance(hits, list):
        return []

    cutoff_ts: float | None = None
    if max_age_hours > 0:
        cutoff_ts = datetime.now(tz=timezone.utc).timestamp() - float(max_age_hours) * 3600.0

    items: list[ExternalItem] = []
    seen_ids: set[str] = set()

    for hit in hits:
        if len(items) >= limit:
            break
        if not isinstance(hit, dict):
            continue

        object_id = str(hit.get("objectID") or "").strip()
        if not object_id or object_id in seen_ids:
            continue

        ts = _parse_hit_timestamp(hit)
        if cutoff_ts is not None and ts is not None and ts < cutoff_ts:
            continue

        raw_comment = hit.get("comment_text")
        if not isinstance(raw_comment, str) or not raw_comment.strip():
            continue

        cleaned_text = _clean_hn_html(raw_comment)
        if not cleaned_text or len(cleaned_text) < 25:
            continue

        story_title = str(hit.get("story_title") or "").strip()

        if not _is_valid_contract_client_post(cleaned_text, story_title):
            continue
        if exclude_crypto and _is_crypto_only_post(cleaned_text):
            continue
        if exclude_us_only and _is_us_only_or_onsite_post(cleaned_text):
            continue

        seen_ids.add(object_id)

        emails = extract_emails(cleaned_text)
        direct_url = extract_direct_url(cleaned_text)
        budget_hint = extract_usd_budget(cleaned_text)
        us_location = extract_us_location(cleaned_text)
        stack_tags = extract_stack_tags(cleaned_text)

        contact_parts: list[str] = []
        if emails:
            contact_parts.append(emails[0])
        if direct_url:
            contact_parts.append(direct_url)
        contact = ", ".join(contact_parts)

        tags: list[str] = list(BASE_TAGS)
        for st in stack_tags:
            if st not in tags:
                tags.append(st)

        meta_lines: list[str] = []
        if us_location:
            meta_lines.append(f"Location/TZ: {us_location}")
        if budget_hint:
            meta_lines.append(f"Rate/Budget: {budget_hint}")
        if direct_url:
            meta_lines.append(f"Direct URL: {direct_url}")
        if emails:
            meta_lines.append(f"Email: {emails[0]}")

        enriched_text = cleaned_text
        if meta_lines:
            enriched_text = f"{cleaned_text}\n\n" + " | ".join(meta_lines)

        author = str(hit.get("author") or "").strip()
        hn_url = f"https://news.ycombinator.com/item?id={object_id}"
        flair = "SEEKING FREELANCER" if _SEEKING_CLIENT_RE.search(cleaned_text) else "REMOTE CONTRACT"

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key=SOURCE_KEY,
                external_id=f"{SOURCE_KEY}:{object_id}",
                title=_build_title(cleaned_text, story_title, us_location),
                text=enriched_text,
                body=cleaned_text,
                url=hn_url,
                published_at=_format_published_at(hit, ts),
                author=author,
                contact=contact,
                chat_title=story_title or "HN US Remote Contract",
                flair=flair,
                tags=tags,
                budget_hint=budget_hint,
                is_crypto_hint=False,
            )
        )

    return items


class USHNContractFetcher:
    """Async zero-dependency fetcher for US startup remote fiat-USD HN contracts."""

    def __init__(
        self,
        *,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
        user_agent: str = DEFAULT_USER_AGENT,
        query_specs: Sequence[dict[str, str]] | None = None,
    ) -> None:
        self.timeout_sec = max(1.0, float(timeout_sec))
        self.user_agent = (user_agent or DEFAULT_USER_AGENT).strip()
        self.query_specs = tuple(query_specs) if query_specs is not None else DEFAULT_QUERY_SPECS

    def _fetch_json_sync(self, url: str) -> dict[str, Any]:
        """Fetch and decode JSON from an Algolia HN URL using stdlib urllib."""
        parsed = urllib.parse.urlsplit((url or "").strip())
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")
        max_bytes = 4 * 1024 * 1024
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/json",
            },
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            status = getattr(resp, "status", 200)
            if status >= 400:
                raise urllib.error.HTTPError(url, status, f"HTTP {status}", resp.headers, None)
            raw_bytes = resp.read(max_bytes + 1)
            if len(raw_bytes) > max_bytes:
                raise ValueError(f"HN Algolia response exceeded {max_bytes} bytes")
        decoded = raw_bytes.decode("utf-8", errors="replace")
        payload = json.loads(decoded)
        return payload if isinstance(payload, dict) else {}

    async def fetch(
        self,
        *,
        limit: int = DEFAULT_LIMIT,
        max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
        exclude_crypto: bool = True,
        exclude_us_only: bool = True,
    ) -> ExternalFetchResult:
        """Fetch and merge US startup remote contract leads from HN Algolia.

        Never raises unhandled exceptions; HTTP/network/parse errors are captured
        in ``ExternalFetchResult.error``.
        """
        urls = build_algolia_query_urls(
            max_age_hours=max_age_hours,
            query_specs=self.query_specs,
        )
        if not urls:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=SOURCE_KEY,
                items=[],
                error="no query URLs configured",
            )

        merged_hits: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        errors: list[str] = []

        for url in urls:
            try:
                payload = await asyncio.to_thread(self._fetch_json_sync, url)
                hits = payload.get("hits")
                if isinstance(hits, list):
                    for hit in hits:
                        if not isinstance(hit, dict):
                            continue
                        oid = str(hit.get("objectID") or "").strip()
                        if oid and oid not in seen_ids:
                            seen_ids.add(oid)
                            merged_hits.append(hit)
            except urllib.error.HTTPError as exc:
                logger.warning("USHNContractFetcher HTTP error for %s: %s", url, exc.code)
                errors.append(f"HTTP {exc.code}")
            except urllib.error.URLError as exc:
                logger.warning("USHNContractFetcher URL error for %s: %s", url, exc.reason)
                errors.append(str(exc.reason))
            except TimeoutError:
                logger.warning("USHNContractFetcher timeout for %s", url)
                errors.append(f"timeout after {self.timeout_sec:.0f}s")
            except (ValueError, json.JSONDecodeError) as exc:
                logger.warning("USHNContractFetcher JSON parse error for %s: %s", url, exc)
                errors.append(f"json error: {exc}")
            except Exception as exc:  # pragma: no cover - defensive boundary
                logger.exception("USHNContractFetcher unexpected error for %s", url)
                errors.append(f"unexpected error: {exc}")

        merged_hits.sort(key=lambda h: _parse_hit_timestamp(h) or 0.0, reverse=True)

        try:
            items = parse_hn_us_hits(
                merged_hits,
                limit=limit,
                max_age_hours=max_age_hours,
                exclude_crypto=exclude_crypto,
                exclude_us_only=exclude_us_only,
            )
        except Exception as exc:  # pragma: no cover - defensive boundary
            logger.exception("USHNContractFetcher parse_hn_us_hits error")
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=SOURCE_KEY,
                items=[],
                error=f"parse error: {exc}",
            )

        error_msg = "; ".join(dict.fromkeys(errors)) if (errors and not items) else ""
        return ExternalFetchResult(
            source_type=SOURCE_RSS,
            target=SOURCE_KEY,
            items=items,
            error=error_msg,
        )


__all__ = [
    "BASE_TAGS",
    "DEFAULT_LIMIT",
    "DEFAULT_MAX_AGE_HOURS",
    "DEFAULT_QUERY_SPECS",
    "HN_ALGOLIA_SEARCH_URL",
    "SOURCE_KEY",
    "USHNContractFetcher",
    "build_algolia_query_urls",
    "extract_direct_url",
    "extract_emails",
    "extract_stack_tags",
    "extract_us_location",
    "extract_usd_budget",
    "parse_hn_us_hits",
]
