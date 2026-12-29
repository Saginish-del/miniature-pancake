"""Async fetcher for Hacker News direct freelance client posts via Algolia HN API.

Targets ``Ask HN: Freelancer? Seeking freelancer?`` comments using the public
zero-auth Algolia search-by-date endpoint and strictly keeps only client-seeking
posts (``SEEKING FREELANCER`` / ``HIRING FREELANCER``) while rejecting self-promo
(``SEEKING WORK`` / ``FOR HIRE``).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import html
import logging
import re
from typing import Any
import urllib.parse

import aiohttp

from contracts import (
    ExternalFetchResult,
    ExternalItem,
    SOURCE_RSS,
)
from payment_policy import detect_crypto_payment_extended

logger = logging.getLogger(__name__)

HN_ALGOLIA_BASE_URL: str = "https://hn.algolia.com/api/v1/search_by_date"
DEFAULT_HN_FREELANCE_LIMIT: int = 20
DEFAULT_HN_FREELANCE_URL: str = (
    f"{HN_ALGOLIA_BASE_URL}?query=%22SEEKING+FREELANCER%22&tags=comment&hitsPerPage={DEFAULT_HN_FREELANCE_LIMIT}"
)
HN_SOURCE_KEY: str = "rss:hn_freelance"
DEFAULT_USER_AGENT: str = "tg-scout-radar/2.0 (+https://news.ycombinator.com)"

# Strictly match client-seeking headers/phrases and reject freelancer self-promo.
_SEEKING_CLIENT_RE = re.compile(
    r"\b(?:seeking|hiring)\s+freelancers?\b",
    re.IGNORECASE,
)
_REJECT_SELF_PROMO_RE = re.compile(
    r"\b(?:seeking\s+work|for\s+hire)\b",
    re.IGNORECASE,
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

# Direct contact extraction helpers.
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_TG_LINK_RE = re.compile(
    r"https?://(?:www\.)?(?:t|telegram)\.me/[A-Za-z0-9_]{4,}",
    re.IGNORECASE,
)
_TG_HANDLE_RE = re.compile(
    r"\b(?:telegram|tg)\s*[:\-]\s*@?([A-Za-z][A-Za-z0-9_]{4,31})\b",
    re.IGNORECASE,
)
_GITHUB_URL_RE = re.compile(
    r"https?://(?:www\.)?github\.com/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)

# Lightweight budget hint extraction.
_BUDGET_RE = re.compile(
    r"(?:\$\s*\d[\d,]*(?:\.\d{1,2})?(?:\s*[-–—]\s*\$?\s*\d[\d,]*(?:\.\d{1,2})?)?"
    r"(?:\s*(?:k|usd|hr|hour|/hr|/hour|/h|day|/day|mo|month|/month|fixed))?"
    r"|\b\d[\d,]*(?:\.\d{1,2})?\s*(?:usd|eur|gbp|usdt|usdc)\b"
    r"(?:\s*(?:/hr|/hour|per\s+hour|/day|/month))?)",
    re.IGNORECASE,
)


def build_hn_freelance_url(limit: int = DEFAULT_HN_FREELANCE_LIMIT) -> str:
    """Build the Algolia HN search_by_date URL for SEEKING FREELANCER comments."""
    clamped = max(1, min(100, int(limit)))
    return (
        f"{HN_ALGOLIA_BASE_URL}?query=%22SEEKING+FREELANCER%22"
        f"&tags=comment&hitsPerPage={clamped}"
    )


def is_hn_freelance_url(url: str) -> bool:
    """Return True when ``url`` points to the ``hn.algolia.com`` host."""
    if not url or not isinstance(url, str):
        return False
    raw = url.strip()
    if not raw:
        return False
    parsed = urllib.parse.urlsplit(raw)
    hostname = (parsed.hostname or "").lower()
    return hostname == "hn.algolia.com" or hostname.endswith(".hn.algolia.com")


def _clean_hn_html(raw_html: str) -> str:
    """Unescape Algolia HN comment HTML into clean readable plain text."""
    if not raw_html:
        return ""
    text = _HTML_BREAK_RE.sub("\n", raw_html)
    # Preserve full href targets since HN often truncates visible anchor text with '...'
    text = _HTML_LINK_RE.sub(lambda m: html.unescape(m.group(1)), text)
    text = _HTML_TAG_RE.sub("", text)
    text = html.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned).strip()
    return cleaned


def _extract_contact(text: str) -> str:
    """Extract the best direct contact (email, Telegram, GitHub, or URL) from text."""
    if not text:
        return ""
    contacts: list[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        cleaned = val.strip().rstrip(".,;:!?")
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            contacts.append(cleaned)

    for match in _EMAIL_RE.findall(text):
        _add(match)

    for match in _TG_LINK_RE.findall(text):
        _add(match)

    for handle in _TG_HANDLE_RE.findall(text):
        _add(f"@{handle}")

    for match in _GITHUB_URL_RE.findall(text):
        _add(match)

    if not contacts:
        for match in _URL_RE.findall(text):
            low = match.lower()
            if "news.ycombinator.com/item?id=" in low:
                continue
            _add(match)
            if len(contacts) >= 2:
                break

    return ", ".join(contacts[:2])


def _extract_budget_hint(text: str) -> str:
    """Extract the first concise budget or rate snippet from comment text."""
    if not text:
        return ""
    match = _BUDGET_RE.search(text)
    if not match:
        return ""
    return _MULTI_SPACE_RE.sub(" ", match.group(0)).strip()[:64]


def _format_published_at(hit: dict[str, Any]) -> str:
    """Normalize Algolia ``created_at`` or ``created_at_i`` into ISO-8601 UTC."""
    created_at = hit.get("created_at")
    if isinstance(created_at, str) and created_at.strip():
        return created_at.strip()
    created_at_i = hit.get("created_at_i")
    if created_at_i is not None:
        try:
            ts = int(created_at_i)
            return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        except (TypeError, ValueError, OSError):
            pass
    return ""


def _build_title(cleaned_text: str, story_title: str) -> str:
    """Build a compact, informative lead title from the comment's first line."""
    for line in cleaned_text.splitlines():
        stripped = line.strip()
        if stripped:
            if len(stripped) > 120:
                return stripped[:117].rstrip() + "..."
            return stripped
    fallback = (story_title or "HN Seeking Freelancer").strip()
    return fallback[:120]


def _extract_limit_from_url(url: str, default: int = DEFAULT_HN_FREELANCE_LIMIT) -> int:
    """Extract ``hitsPerPage`` from an Algolia URL query string if present."""
    try:
        parsed = urllib.parse.urlsplit(url)
        params = urllib.parse.parse_qs(parsed.query)
        raw = params.get("hitsPerPage", [""])[0]
        if raw:
            return max(1, min(100, int(raw)))
    except (TypeError, ValueError):
        pass
    return default


def parse_hn_algolia_hits(payload: Any, *, limit: int = DEFAULT_HN_FREELANCE_LIMIT) -> list[ExternalItem]:
    """Parse Algolia HN API JSON payload into normalized ``ExternalItem`` objects.

    Strictly keeps ONLY client-seeking posts containing ``SEEKING FREELANCER`` or
    ``HIRING FREELANCER`` in the comment body and rejects ``SEEKING WORK`` / ``FOR HIRE``
    self-promotion.
    """
    if limit <= 0 or not isinstance(payload, dict):
        return []

    hits = payload.get("hits")
    if not isinstance(hits, list):
        return []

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

        raw_comment = hit.get("comment_text")
        if not isinstance(raw_comment, str) or not raw_comment.strip():
            continue

        cleaned_text = _clean_hn_html(raw_comment)
        if not cleaned_text:
            continue

        # Enforce client-only filtering strictly on comment body (not story_title).
        if _REJECT_SELF_PROMO_RE.search(cleaned_text):
            continue
        if not _SEEKING_CLIENT_RE.search(cleaned_text):
            continue

        seen_ids.add(object_id)

        story_title = str(hit.get("story_title") or "").strip()
        author = str(hit.get("author") or "").strip()
        url = f"https://news.ycombinator.com/item?id={object_id}"
        contact = _extract_contact(cleaned_text)
        budget_hint = _extract_budget_hint(cleaned_text)
        is_crypto, _ = detect_crypto_payment_extended(cleaned_text, source_key=HN_SOURCE_KEY)

        tags = ["hn", "freelance"]
        if is_crypto:
            tags.append("crypto")

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key=HN_SOURCE_KEY,
                external_id=f"hn:{object_id}",
                title=_build_title(cleaned_text, story_title),
                text=cleaned_text,
                body=cleaned_text,
                url=url,
                published_at=_format_published_at(hit),
                author=author,
                contact=contact,
                chat_title=story_title or "HN Seeking Freelancer",
                flair="SEEKING FREELANCER",
                tags=tags,
                budget_hint=budget_hint,
                is_crypto_hint=is_crypto,
            )
        )

    return items


class HNFreelanceFetcher:
    """Async fetcher for Hacker News freelance client posts via Algolia API."""

    def __init__(
        self,
        *,
        timeout_sec: float = 15.0,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self.timeout_sec = max(1.0, float(timeout_sec))
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self._etag_cache: dict[str, str] = {}

    async def fetch(
        self,
        session: aiohttp.ClientSession,
        target: str = "",
    ) -> ExternalFetchResult:
        """Fetch and parse HN Algolia freelance comments with ETag/304 caching."""
        url = (target or "").strip() or DEFAULT_HN_FREELANCE_URL
        limit = _extract_limit_from_url(url, DEFAULT_HN_FREELANCE_LIMIT)

        headers: dict[str, str] = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }
        cached_etag = self._etag_cache.get(url)
        if cached_etag:
            headers["If-None-Match"] = cached_etag

        timeout = aiohttp.ClientTimeout(total=self.timeout_sec)
        try:
            async with session.get(url, headers=headers, timeout=timeout) as resp:
                if resp.status == 304:
                    return ExternalFetchResult(
                        source_type=SOURCE_RSS,
                        target=url,
                        items=[],
                        error="",
                    )
                if resp.status >= 400:
                    return ExternalFetchResult(
                        source_type=SOURCE_RSS,
                        target=url,
                        items=[],
                        error=f"HTTP {resp.status}",
                    )

                etag = resp.headers.get("ETag") or resp.headers.get("Etag")
                if etag:
                    self._etag_cache[url] = etag.strip()

                payload = await resp.json(content_type=None)
        except asyncio.TimeoutError:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=url,
                items=[],
                error=f"timeout after {self.timeout_sec:.0f}s",
            )
        except (aiohttp.ClientError, ValueError) as exc:
            logger.warning("HN Algolia fetch error for %s: %s", url, exc)
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=url,
                items=[],
                error=str(exc),
            )
        except Exception as exc:  # pragma: no cover - defensive boundary
            logger.exception("Unexpected HN Algolia fetch error for %s", url)
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=url,
                items=[],
                error=f"unexpected error: {exc}",
            )

        items = parse_hn_algolia_hits(payload, limit=limit)
        return ExternalFetchResult(
            source_type=SOURCE_RSS,
            target=url,
            items=items,
            error="",
        )

    async def fetch_freelance(
        self,
        session: aiohttp.ClientSession,
        limit: int = DEFAULT_HN_FREELANCE_LIMIT,
    ) -> ExternalFetchResult:
        """Fetch the latest ``limit`` SEEKING FREELANCER comments from HN Algolia."""
        url = build_hn_freelance_url(limit)
        return await self.fetch(session, url)


__all__ = [
    "DEFAULT_HN_FREELANCE_LIMIT",
    "DEFAULT_HN_FREELANCE_URL",
    "HN_ALGOLIA_BASE_URL",
    "HN_SOURCE_KEY",
    "HNFreelanceFetcher",
    "build_hn_freelance_url",
    "is_hn_freelance_url",
    "parse_hn_algolia_hits",
]
