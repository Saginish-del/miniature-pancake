"""Asynchronous fetchers for Reddit, GitHub Issues bounties, and RSS/Atom feeds.

Provides:
- ``parse_feed_xml``: XXE-safe parser for RSS 2.0, Atom 1.0, and RDF/RSS 1.0.
- ``RedditFetcher``: Fetches subreddit ``new.json`` with polite throttling and ``.rss`` fallback.
- ``GitHubBountyFetcher``: Fetches GitHub Search Issues queries and ``owner/repo`` issues.
- ``RSSFetcher``: Fetches and parses arbitrary HTTP(S) RSS/Atom feeds.
- ``ExternalRadarFetcher``: Coordinates concurrent, rate-limit-aware fetching with run-level dedup.
- ``fetch_single_source``: Convenience helper for fetching a single ``ExternalSource``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
import email.utils
import html
import json
import logging
import re
import time
from typing import Any
import urllib.parse
import xml.etree.ElementTree as ET

import aiohttp

from contracts import (
    BotConfig,
    ExternalFetchResult,
    ExternalFetcherProtocol,
    ExternalItem,
    ExternalSource,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
    SourceType,
    normalize_author,
    normalize_source_target,
)
from pathlib import Path
from bounty_boards_fetcher import JsonBoardFetcher, is_json_board_url
from hn_freelance_fetcher import HNFreelanceFetcher, is_hn_freelance_url
from http_cache import PersistentHttpCache
from payment_policy import detect_bounty_trap
from superteam_fetcher import SuperteamEarnFetcher
from tg_web_fetcher import TelegramWebFetcher

logger = logging.getLogger(__name__)

MAX_FEED_BYTES: int = 2 * 1024 * 1024  # 2 MiB hard cap for HTTP responses / XML feeds
DEFAULT_HTTP_TIMEOUT_SEC: float = 20.0
DEFAULT_MAX_CONCURRENCY: int = 4
DEFAULT_REDDIT_MIN_INTERVAL_SEC: float = 1.2
DEFAULT_GITHUB_MIN_INTERVAL_SEC: float = 0.5
DEFAULT_RETRY_AFTER_CAP_SEC: float = 15.0

_REDDIT_BASE_URL = "https://www.reddit.com"
_GITHUB_API_BASE_URL = "https://api.github.com"
_GITHUB_API_VERSION = "2022-11-28"

_CLOSED_FLAIR_TOKENS: tuple[str, ...] = (
    "closed",
    "filled",
    "completed",
    "fulfilled",
    "expired",
    "for hire",
    "offer",
    "offering",
)

_DELETED_MARKERS: frozenset[str] = frozenset({"[deleted]", "[removed]"})

_CRYPTO_HINT_RE = re.compile(
    r"\b(?:usdt|usdc|btc|bitcoin|eth|ethereum|sol|solana|crypto|cryptocurrency|web3|algora|opire|polar\.sh|polar)\b",
    re.IGNORECASE,
)

_BOUNTY_AMOUNT_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"💎\s*(?:\$\s*\d[\d,]*(?:\.\d{1,2})?|\d[\d,]*(?:\.\d{1,2})?\s*(?:usd|usdt|usdc|btc|eth|sol))", re.IGNORECASE),
    re.compile(r"\b(?:bounty|reward|prize)\s*[:=-]?\s*\$?\s*\d[\d,]*(?:\.\d{1,2})?\s*(?:usd|usdt|usdc|btc|eth|sol|€|eur|£|gbp)?", re.IGNORECASE),
    re.compile(r"\$\s*\d[\d,]*(?:\.\d{1,2})?\s*(?:usd|usdt|usdc|bounty)?", re.IGNORECASE),
    re.compile(r"\b\d[\d,]*(?:\.\d{1,2})?\s*(?:usdt|usdc|btc|eth|sol)\b", re.IGNORECASE),
)

_BOUNTY_LABEL_TOKENS: tuple[str, ...] = ("bounty", "reward", "algora", "opire", "polar", "paid")

_GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_GITHUB_REPO_API_RE = re.compile(r"/repos/([^/]+/[^/]+?)(?:/|$)")
_GITHUB_HTML_REPO_RE = re.compile(r"github\.com/([^/]+/[^/]+?)(?:/issues|/pull|/|$)", re.IGNORECASE)

# Direct contact extraction for Reddit posts (prefer direct handles/emails over u/<author>)
_DIRECT_CONTACT_RE = re.compile(
    r"(?:https?://t\.me/[A-Za-z0-9_]{4,}|@[A-Za-z][A-Za-z0-9_]{4,}|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})",
    re.IGNORECASE,
)

# XML sanitization patterns (XXE / DTD bomb hardening)
_DOCTYPE_WITH_SUBSET_RE = re.compile(r"<!DOCTYPE\b[^>]*\[.*?\]\s*>", re.IGNORECASE | re.DOTALL)
_DOCTYPE_SIMPLE_RE = re.compile(r"<!DOCTYPE\b[^>]*>", re.IGNORECASE | re.DOTALL)
_ENTITY_DECL_RE = re.compile(r"<!ENTITY\b[^>]*>", re.IGNORECASE | re.DOTALL)
_XML_DECL_RE = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_WS_COLLAPSE_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_BR_P_TAG_RE = re.compile(r"<\s*(?:br\s*/?|/p|/div|/li|/tr|/h[1-6])\s*>", re.IGNORECASE)


def _strip_ns(tag: str) -> str:
    """Remove XML namespace prefix from an ElementTree tag."""
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _sanitize_xml(xml_text: str) -> str:
    """Strip DTD/ENTITY declarations and BOM to mitigate XXE and entity expansion attacks."""
    text = xml_text.lstrip("\ufeff")
    if len(text.encode("utf-8", errors="ignore")) > MAX_FEED_BYTES:
        raise ValueError(f"XML payload exceeds max size of {MAX_FEED_BYTES} bytes")
    text = _DOCTYPE_WITH_SUBSET_RE.sub("", text)
    text = _DOCTYPE_SIMPLE_RE.sub("", text)
    text = _ENTITY_DECL_RE.sub("", text)
    return text.strip()


def _clean_html(raw: str) -> str:
    """Convert HTML snippet into readable plain text using stdlib only."""
    if not raw:
        return ""
    text = html.unescape(raw)
    text = _SCRIPT_STYLE_RE.sub(" ", text)
    text = _BR_P_TAG_RE.sub("\n", text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [_WS_COLLAPSE_RE.sub(" ", line).strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def _to_utc_iso(raw: str | int | float | None) -> str:
    """Parse Unix timestamp, RFC 2822, or ISO 8601 date string into UTC ISO-8601 format."""
    if raw is None or raw == "":
        return ""
    if isinstance(raw, (int, float)):
        try:
            dt = datetime.fromtimestamp(float(raw), tz=timezone.utc)
            return dt.isoformat()
        except (OSError, OverflowError, ValueError):
            return ""

    text = str(raw).strip()
    if not text:
        return ""

    # Try numeric string timestamp
    try:
        num = float(text)
        if 1_000_000_000 <= num <= 10_000_000_000:
            return datetime.fromtimestamp(num, tz=timezone.utc).isoformat()
    except ValueError:
        pass

    # Try ISO 8601
    iso_candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt.isoformat()
    except ValueError:
        pass

    # Try RFC 2822
    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt.isoformat()
    except (TypeError, ValueError, IndexError, OverflowError):
        return ""


def _has_crypto_hint(text: str) -> bool:
    return bool(text and _CRYPTO_HINT_RE.search(text))


def _extract_bounty_hint(labels: Sequence[str], title: str, body: str) -> str:
    """Extract a concise bounty/reward amount string from GitHub labels, title, or body."""
    candidates = [" ".join(labels), title, body[:1200]]
    for chunk in candidates:
        if not chunk:
            continue
        for pattern in _BOUNTY_AMOUNT_RES:
            match = pattern.search(chunk)
            if match:
                return _WS_COLLAPSE_RE.sub(" ", match.group(0)).strip()
    return ""


def _is_closed_or_offer_flair(flair: str) -> bool:
    """Return True if a Reddit flair clearly indicates closed/fulfilled or for-hire/offer post."""
    if not flair:
        return False
    low = _WS_COLLAPSE_RE.sub(" ", flair.strip().lower())
    return any(token in low for token in _CLOSED_FLAIR_TOKENS)


def _is_reddit_offer_title(title: str) -> bool:
    """Detect explicit [For Hire] / [Offer] tags in Reddit titles (useful for RSS fallback)."""
    low = (title or "").strip().lower()
    return bool(
        re.match(r"^\s*[\[(]\s*(?:for\s*hire|offer|offering|meta|closed|filled|completed|expired)\b", low)
    )


def _extract_direct_contact(text: str) -> str:
    if not text:
        return ""
    match = _DIRECT_CONTACT_RE.search(text)
    if match:
        return match.group(0).strip()
    return ""


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    raw = header_value.strip()
    try:
        seconds = float(raw)
        if seconds >= 0:
            return min(seconds, DEFAULT_RETRY_AFTER_CAP_SEC)
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, min(delta, DEFAULT_RETRY_AFTER_CAP_SEC))
    except (TypeError, ValueError, OverflowError):
        return None


async def _read_limited_bytes(response: aiohttp.ClientResponse, *, max_bytes: int = MAX_FEED_BYTES) -> bytes:
    """Read an aiohttp response body up to ``max_bytes`` to avoid unbounded memory usage."""
    cl_header = response.headers.get("Content-Length") if response.headers else None
    if cl_header:
        try:
            if int(cl_header) > max_bytes:
                raise ValueError(f"Response Content-Length {cl_header} exceeds limit of {max_bytes} bytes")
        except ValueError as exc:
            if "exceeds limit" in str(exc):
                raise

    chunks: list[bytes] = []
    total = 0
    if hasattr(response, "content") and response.content is not None and hasattr(response.content, "iter_chunked"):
        async for chunk in response.content.iter_chunked(65536):
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Response body exceeds limit of {max_bytes} bytes")
            chunks.append(chunk)
        return b"".join(chunks)

    # Fallback for simplified mock responses implementing only .read() or .text()
    data = await response.read()
    if len(data) > max_bytes:
        raise ValueError(f"Response body exceeds limit of {max_bytes} bytes")
    return data


async def _read_limited_text(response: aiohttp.ClientResponse, *, max_bytes: int = MAX_FEED_BYTES) -> str:
    raw = await _read_limited_bytes(response, max_bytes=max_bytes)
    charset = response.charset or "utf-8"
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _child_text(elem: ET.Element, *names: str) -> str:
    name_set = {n.lower() for n in names}
    for child in elem:
        if _strip_ns(child.tag) in name_set:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _extract_atom_link(entry: ET.Element) -> str:
    fallback = ""
    for child in entry:
        if _strip_ns(child.tag) != "link":
            continue
        href = (child.attrib.get("href") or "").strip()
        rel = (child.attrib.get("rel") or "alternate").strip().lower()
        if href:
            if rel == "alternate":
                return href
            if not fallback:
                fallback = href
        else:
            text = (child.text or "").strip()
            if text and not fallback:
                fallback = text
    return fallback


def _extract_atom_author(entry: ET.Element) -> str:
    for child in entry:
        tag = _strip_ns(child.tag)
        if tag == "author":
            name = _child_text(child, "name", "uri", "email")
            if name:
                return name
            text = "".join(child.itertext()).strip()
            if text:
                return text
        elif tag == "creator":
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _extract_categories(elem: ET.Element) -> list[str]:
    categories: list[str] = []
    seen: set[str] = set()
    for child in elem:
        if _strip_ns(child.tag) != "category":
            continue
        val = (child.attrib.get("term") or child.attrib.get("label") or child.text or "").strip()
        if val and val.lower() not in seen:
            seen.add(val.lower())
            categories.append(val)
    return categories


def parse_feed_xml(
    xml_text: str,
    *,
    feed_url: str,
    source_type: SourceType = SOURCE_RSS,
    source_key: str = "",
    chat_title: str = "",
    limit: int = 30,
) -> list[ExternalItem]:
    """Parse RSS 2.0, Atom 1.0, or RDF/RSS 1.0 XML into ``ExternalItem`` objects safely.

    Protects against XXE/DTD bombs by rejecting payloads above ``MAX_FEED_BYTES`` and
    stripping ``<!DOCTYPE ...>`` / ``<!ENTITY ...>`` declarations prior to XML parsing.
    """
    if not xml_text or not xml_text.strip():
        return []

    sanitized = _sanitize_xml(xml_text)
    if not sanitized:
        return []

    try:
        root = ET.fromstring(sanitized)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid XML feed from {feed_url}: {exc}") from exc

    root_name = _strip_ns(root.tag)
    parsed_url = urllib.parse.urlsplit(feed_url)
    host = parsed_url.hostname or feed_url[:48]
    resolved_source_key = source_key or f"{source_type}:{feed_url}"
    max_items = max(1, int(limit))

    items: list[ExternalItem] = []

    if root_name == "feed":
        # Atom 1.0
        feed_title = chat_title or _clean_html(_child_text(root, "title")) or host
        entries = [el for el in root if _strip_ns(el.tag) == "entry"]
        for entry in entries:
            if len(items) >= max_items:
                break
            raw_title = _child_text(entry, "title")
            title = _clean_html(raw_title)
            raw_body = _child_text(entry, "content", "summary")
            body = _clean_html(raw_body)
            link = _extract_atom_link(entry)
            external_id = _child_text(entry, "id") or link or f"{resolved_source_key}:{title[:64]}"
            published_raw = _child_text(entry, "published", "updated", "date")
            published_at = _to_utc_iso(published_raw)
            author = _extract_atom_author(entry)
            categories = _extract_categories(entry)

            if not title and not body:
                continue
            combined = f"{title}\n\n{body}".strip() if (title and body) else (title or body)
            items.append(
                ExternalItem(
                    source_type=source_type,
                    source_key=resolved_source_key,
                    external_id=external_id,
                    title=title,
                    text=combined,
                    body=body,
                    url=link,
                    published_at=published_at,
                    author=author,
                    contact=_extract_direct_contact(combined) or author,
                    chat_title=feed_title,
                    tags=categories,
                    budget_hint=_extract_bounty_hint(categories, title, body),
                    is_crypto_hint=_has_crypto_hint(combined),
                )
            )
        return items

    # RSS 2.0 or RDF/RSS 1.0
    channel_title = chat_title
    entry_elements: list[ET.Element] = []

    if root_name == "rss":
        channel_el = next((el for el in root if _strip_ns(el.tag) == "channel"), None)
        if channel_el is not None:
            if not channel_title:
                channel_title = _clean_html(_child_text(channel_el, "title"))
            entry_elements = [el for el in channel_el if _strip_ns(el.tag) == "item"]
    elif root_name == "rdf":
        channel_el = next((el for el in root if _strip_ns(el.tag) == "channel"), None)
        if channel_el is not None and not channel_title:
            channel_title = _clean_html(_child_text(channel_el, "title"))
        entry_elements = [el for el in root if _strip_ns(el.tag) == "item"]
    else:
        # Best-effort fallback for non-standard wrappers containing <item> or <entry>
        entry_elements = [el for el in root.iter() if _strip_ns(el.tag) in ("item", "entry")]

    resolved_chat_title = channel_title or host

    for entry in entry_elements:
        if len(items) >= max_items:
            break
        raw_title = _child_text(entry, "title")
        title = _clean_html(raw_title)
        # Prefer content:encoded (local name 'encoded') over description
        raw_body = _child_text(entry, "encoded", "content", "description", "summary")
        body = _clean_html(raw_body)
        link = _child_text(entry, "link") or _extract_atom_link(entry)
        guid = _child_text(entry, "guid", "id")
        external_id = guid or link or f"{resolved_source_key}:{title[:64]}"
        published_raw = _child_text(entry, "pubdate", "published", "updated", "date")
        published_at = _to_utc_iso(published_raw)
        author = _child_text(entry, "creator", "author")
        categories = _extract_categories(entry)

        if not title and not body:
            continue
        combined = f"{title}\n\n{body}".strip() if (title and body) else (title or body)
        items.append(
            ExternalItem(
                source_type=source_type,
                source_key=resolved_source_key,
                external_id=external_id,
                title=title,
                text=combined,
                body=body,
                url=link,
                published_at=published_at,
                author=author,
                contact=_extract_direct_contact(combined) or author,
                chat_title=resolved_chat_title,
                tags=categories,
                budget_hint=_extract_bounty_hint(categories, title, body),
                is_crypto_hint=_has_crypto_hint(combined),
            )
        )

    return items


class _AsyncRateLimiter:
    """Simple async per-provider spacing limiter to avoid tripping HTTP 429 limits."""

    def __init__(self, min_interval_sec: float) -> None:
        self._min_interval = max(0.0, float(min_interval_sec))
        self._lock = asyncio.Lock()
        self._next_allowed = 0.0

    async def wait(self) -> None:
        if self._min_interval <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            if now < self._next_allowed:
                await asyncio.sleep(self._next_allowed - now)
            self._next_allowed = time.monotonic() + self._min_interval

    def defer(self, seconds: float) -> None:
        if seconds <= 0:
            return
        target = time.monotonic() + min(seconds, DEFAULT_RETRY_AFTER_CAP_SEC)
        if target > self._next_allowed:
            self._next_allowed = target


class RedditFetcher:
    """Fetches fresh freelance posts from Reddit JSON API with automatic RSS fallback."""

    def __init__(
        self,
        config: BotConfig,
        *,
        rate_limiter: _AsyncRateLimiter | None = None,
    ) -> None:
        self.config = config
        self._rate_limiter = rate_limiter or _AsyncRateLimiter(DEFAULT_REDDIT_MIN_INTERVAL_SEC)

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": self.config.reddit_user_agent,
            "Accept": "application/json, application/atom+xml, application/rss+xml;q=0.9, */*;q=0.8",
        }

    async def fetch(
        self,
        session: aiohttp.ClientSession,
        target: str,
    ) -> ExternalFetchResult:
        sub = normalize_source_target(SOURCE_REDDIT, target)
        if not sub:
            return ExternalFetchResult(
                source_type=SOURCE_REDDIT,
                target=target,
                error=f"Invalid Reddit subreddit target: {target!r}",
            )

        limit = max(1, min(100, int(self.config.reddit_limit)))
        json_url = f"{_REDDIT_BASE_URL}/r/{urllib.parse.quote(sub)}/new.json?limit={limit}&raw_json=1"

        await self._rate_limiter.wait()
        try:
            async with session.get(json_url, headers=self._headers()) as resp:
                if resp.status == 200:
                    raw_text = await _read_limited_text(resp)
                    try:
                        payload = json.loads(raw_text)
                    except json.JSONDecodeError as exc:
                        return ExternalFetchResult(
                            source_type=SOURCE_REDDIT,
                            target=sub,
                            error=f"Reddit r/{sub} invalid JSON: {exc}",
                        )
                    items = self._parse_listing(payload, sub=sub, limit=limit)
                    return ExternalFetchResult(
                        source_type=SOURCE_REDDIT,
                        target=sub,
                        items=items,
                    )

                if resp.status in (403, 429):
                    retry_after = _parse_retry_after(resp.headers.get("Retry-After") if resp.headers else None)
                    if retry_after is not None and retry_after > 0:
                        self._rate_limiter.defer(retry_after)
                    logger.warning(
                        "Reddit r/%s JSON returned HTTP %s; falling back to RSS feed",
                        sub,
                        resp.status,
                    )
                    return await self._fetch_rss_fallback(session, sub=sub, limit=limit, cause_status=resp.status)

                return ExternalFetchResult(
                    source_type=SOURCE_REDDIT,
                    target=sub,
                    error=f"Reddit r/{sub} HTTP {resp.status}",
                )
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            return ExternalFetchResult(
                source_type=SOURCE_REDDIT,
                target=sub,
                error=f"Reddit r/{sub} error: {exc}",
            )

    async def _fetch_rss_fallback(
        self,
        session: aiohttp.ClientSession,
        *,
        sub: str,
        limit: int,
        cause_status: int,
    ) -> ExternalFetchResult:
        rss_url = f"{_REDDIT_BASE_URL}/r/{urllib.parse.quote(sub)}/new/.rss"
        await self._rate_limiter.wait()
        try:
            async with session.get(rss_url, headers=self._headers()) as resp:
                if resp.status != 200:
                    return ExternalFetchResult(
                        source_type=SOURCE_REDDIT,
                        target=sub,
                        error=f"Reddit r/{sub} JSON HTTP {cause_status}; RSS fallback HTTP {resp.status}",
                    )
                xml_text = await _read_limited_text(resp)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            return ExternalFetchResult(
                source_type=SOURCE_REDDIT,
                target=sub,
                error=f"Reddit r/{sub} JSON HTTP {cause_status}; RSS fallback error: {exc}",
            )

        try:
            raw_items = parse_feed_xml(
                xml_text,
                feed_url=rss_url,
                source_type=SOURCE_REDDIT,
                source_key=f"reddit:{sub}",
                chat_title=f"r/{sub}",
                limit=limit,
            )
        except ValueError as exc:
            return ExternalFetchResult(
                source_type=SOURCE_REDDIT,
                target=sub,
                error=f"Reddit r/{sub} JSON HTTP {cause_status}; RSS parse error: {exc}",
            )

        filtered: list[ExternalItem] = []
        for item in raw_items:
            body_low = item.body.strip().lower()
            if body_low in _DELETED_MARKERS:
                continue
            if _is_reddit_offer_title(item.title):
                continue
            author_clean = item.author.strip()
            if author_clean and not author_clean.lower().startswith(("u/", "/u/")):
                normalized_u = normalize_author(author_clean, SOURCE_REDDIT)
                if normalized_u and ":" in normalized_u:
                    author_clean = f"u/{normalized_u.split(':', 1)[1]}"
                else:
                    author_clean = ""
            elif author_clean.lower().startswith("/u/"):
                author_clean = f"u/{author_clean[3:]}"
            if author_clean.lower() in {"u/[deleted]", "u/[removed]"}:
                author_clean = ""

            item.author = author_clean
            direct = _extract_direct_contact(item.text)
            item.contact = direct or author_clean
            item.chat_title = f"r/{sub}"
            item.source_key = f"reddit:{sub}"
            item.is_crypto_hint = (sub == "jobs4bitcoins") or _has_crypto_hint(item.text)
            filtered.append(item)

        return ExternalFetchResult(
            source_type=SOURCE_REDDIT,
            target=sub,
            items=filtered,
        )

    def _parse_listing(self, payload: Any, *, sub: str, limit: int) -> list[ExternalItem]:
        if not isinstance(payload, dict):
            return []
        data_root = payload.get("data")
        if not isinstance(data_root, dict):
            return []
        children = data_root.get("children")
        if not isinstance(children, list):
            return []

        items: list[ExternalItem] = []
        for child in children:
            if len(items) >= limit:
                break
            if not isinstance(child, dict):
                continue
            post = child.get("data")
            if not isinstance(post, dict):
                continue

            # Skip NSFW and removed/deleted posts
            if post.get("over_18"):
                continue
            if post.get("removed_by_category"):
                continue

            author_raw = str(post.get("author") or "").strip()
            if author_raw.lower() in _DELETED_MARKERS:
                continue

            title = html.unescape(str(post.get("title") or "")).strip()
            body = html.unescape(str(post.get("selftext") or "")).strip()
            if title.lower() in _DELETED_MARKERS or body.lower() in _DELETED_MARKERS:
                continue
            if not title and not body:
                continue

            flair = html.unescape(str(post.get("link_flair_text") or "")).strip()
            if _is_closed_or_offer_flair(flair):
                continue

            fullname = str(post.get("name") or "").strip()
            post_id = str(post.get("id") or "").strip()
            external_id = fullname or (f"t3_{post_id}" if post_id else "")
            if not external_id:
                continue

            permalink = str(post.get("permalink") or "").strip()
            if permalink.startswith("/"):
                url = f"{_REDDIT_BASE_URL}{permalink}"
            elif permalink.startswith(("http://", "https://")):
                url = permalink
            else:
                url = str(post.get("url") or "").strip()

            author = f"u/{author_raw}" if author_raw else ""
            combined = f"{title}\n\n{body}".strip() if (title and body) else (title or body)
            contact = _extract_direct_contact(combined) or author
            published_at = _to_utc_iso(post.get("created_utc"))
            tags: list[str] = []
            if flair:
                tags.append(flair)
            tags.append(f"r/{sub}")

            items.append(
                ExternalItem(
                    source_type=SOURCE_REDDIT,
                    source_key=f"reddit:{sub}",
                    external_id=external_id,
                    title=title,
                    text=combined,
                    body=body,
                    url=url,
                    published_at=published_at,
                    author=author,
                    contact=contact,
                    chat_title=f"r/{sub}",
                    flair=flair,
                    tags=tags,
                    budget_hint=_extract_bounty_hint(tags, title, body),
                    is_crypto_hint=(sub == "jobs4bitcoins") or _has_crypto_hint(combined),
                )
            )
        return items


class GitHubBountyFetcher:
    """Fetches open bounty issues from GitHub Search API and individual repositories."""

    def __init__(
        self,
        config: BotConfig,
        *,
        rate_limiter: _AsyncRateLimiter | None = None,
        http_cache: PersistentHttpCache | None = None,
    ) -> None:
        self.config = config
        self._rate_limiter = rate_limiter or _AsyncRateLimiter(DEFAULT_GITHUB_MIN_INTERVAL_SEC)
        self._etag_cache: dict[str, tuple[str, str]] = {}
        self._http_cache = http_cache

    def _headers(self, url: str = "") -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": _GITHUB_API_VERSION,
            "User-Agent": "tg-scout-radar/2.0",
        }
        token = (self.config.github_token or "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if self._http_cache is not None and url:
            headers.update(self._http_cache.get_conditional_headers(url))
        cached = self._etag_cache.get(url)
        if cached:
            etag, last_mod = cached
            if etag and "If-None-Match" not in headers:
                headers["If-None-Match"] = etag
            if last_mod and "If-Modified-Since" not in headers:
                headers["If-Modified-Since"] = last_mod
        return headers

    def _is_repo_target(self, target: str) -> bool:
        return bool(_GITHUB_REPO_RE.match(target.strip()))

    def _build_url(self, target: str, *, limit: int) -> tuple[str, bool]:
        cleaned = target.strip()
        if self._is_repo_target(cleaned):
            owner, repo = cleaned.split("/", 1)
            url = (
                f"{_GITHUB_API_BASE_URL}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}"
                f"/issues?state=open&sort=created&direction=desc&per_page={limit}"
            )
            return url, True
        encoded_q = urllib.parse.quote_plus(cleaned)
        url = (
            f"{_GITHUB_API_BASE_URL}/search/issues?q={encoded_q}"
            f"&sort=created&order=desc&per_page={limit}"
        )
        return url, False

    def _extract_repo_slug(self, issue: dict[str, Any], *, fallback_repo: str = "") -> str:
        repo_url = str(issue.get("repository_url") or "").strip()
        if repo_url:
            m = _GITHUB_REPO_API_RE.search(repo_url)
            if m:
                return m.group(1)
        html_url = str(issue.get("html_url") or "").strip()
        if html_url:
            m = _GITHUB_HTML_REPO_RE.search(html_url)
            if m:
                return m.group(1)
        return fallback_repo

    async def fetch(
        self,
        session: aiohttp.ClientSession,
        target: str,
    ) -> ExternalFetchResult:
        normalized = normalize_source_target(SOURCE_GITHUB, target)
        if not normalized:
            return ExternalFetchResult(
                source_type=SOURCE_GITHUB,
                target=target,
                error=f"Invalid GitHub target: {target!r}",
            )

        limit = max(1, min(100, int(self.config.github_limit)))
        url, is_repo = self._build_url(normalized, limit=limit)

        if self._http_cache is not None:
            cooldown = self._http_cache.remaining_cooldown(url)
            if cooldown > 0:
                return ExternalFetchResult(
                    source_type=SOURCE_GITHUB,
                    target=normalized,
                    error=f"GitHub cooldown active ({cooldown:.0f}s remaining)",
                )

        await self._rate_limiter.wait()
        try:
            async with session.get(url, headers=self._headers(url)) as resp:
                if resp.status == 304:
                    return ExternalFetchResult(
                        source_type=SOURCE_GITHUB,
                        target=normalized,
                        items=[],
                    )

                if resp.status == 200:
                    headers = resp.headers or {}
                    etag = str(headers.get("ETag") or "").strip()
                    last_mod = str(headers.get("Last-Modified") or "").strip()
                    if etag or last_mod:
                        self._etag_cache[url] = (etag, last_mod)
                        if self._http_cache is not None:
                            self._http_cache.save_validators(url, etag=etag, last_modified=last_mod)
                    raw_text = await _read_limited_text(resp)
                    try:
                        payload = json.loads(raw_text)
                    except json.JSONDecodeError as exc:
                        return ExternalFetchResult(
                            source_type=SOURCE_GITHUB,
                            target=normalized,
                            error=f"GitHub invalid JSON for {normalized!r}: {exc}",
                        )
                    raw_issues = payload if is_repo else (payload.get("items") if isinstance(payload, dict) else None)
                    if not isinstance(raw_issues, list):
                        return ExternalFetchResult(
                            source_type=SOURCE_GITHUB,
                            target=normalized,
                            error=f"GitHub unexpected payload shape for {normalized!r}",
                        )
                    items = self._parse_issues(
                        raw_issues,
                        fallback_repo=normalized if is_repo else "",
                        limit=limit,
                    )
                    return ExternalFetchResult(
                        source_type=SOURCE_GITHUB,
                        target=normalized,
                        items=items,
                    )

                if resp.status in (403, 429):
                    headers = resp.headers or {}
                    remaining = headers.get("X-RateLimit-Remaining")
                    reset_at = headers.get("X-RateLimit-Reset")
                    retry_after = _parse_retry_after(headers.get("Retry-After"))
                    if retry_after is not None and retry_after > 0:
                        self._rate_limiter.defer(retry_after)
                    if resp.status == 429 and self._http_cache is not None:
                        self._http_cache.record_rate_limit(url, retry_after_sec=retry_after)
                    detail_parts = [f"GitHub HTTP {resp.status}"]
                    if remaining == "0":
                        detail_parts.append("rate limit exhausted")
                    elif resp.status == 429:
                        detail_parts.append("rate limited")
                    else:
                        detail_parts.append("forbidden / rate limit")
                    if reset_at:
                        reset_iso = _to_utc_iso(reset_at)
                        if reset_iso:
                            detail_parts.append(f"reset={reset_iso}")
                    if retry_after is not None:
                        detail_parts.append(f"retry_after={retry_after:.0f}s")
                    return ExternalFetchResult(
                        source_type=SOURCE_GITHUB,
                        target=normalized,
                        error=", ".join(detail_parts),
                    )

                return ExternalFetchResult(
                    source_type=SOURCE_GITHUB,
                    target=normalized,
                    error=f"GitHub HTTP {resp.status} for {normalized!r}",
                )
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            return ExternalFetchResult(
                source_type=SOURCE_GITHUB,
                target=normalized,
                error=f"GitHub error for {normalized!r}: {exc}",
            )

    def _parse_issues(
        self,
        raw_issues: Sequence[Any],
        *,
        fallback_repo: str = "",
        limit: int,
    ) -> list[ExternalItem]:
        items: list[ExternalItem] = []
        include_assigned = bool(self.config.github_include_assigned)

        for issue in raw_issues:
            if len(items) >= limit:
                break
            if not isinstance(issue, dict):
                continue
            # Skip pull requests and closed issues
            if "pull_request" in issue and issue["pull_request"]:
                continue
            state = str(issue.get("state") or "open").strip().lower()
            if state != "open":
                continue
            # Optionally skip already assigned issues
            assignees = issue.get("assignees")
            if not include_assigned and isinstance(assignees, list) and len(assignees) > 0:
                continue

            title = str(issue.get("title") or "").strip()
            body = str(issue.get("body") or "").strip()
            if not title and not body:
                continue

            labels: list[str] = []
            raw_labels = issue.get("labels")
            if isinstance(raw_labels, list):
                for lbl in raw_labels:
                    if isinstance(lbl, dict):
                        name = str(lbl.get("name") or "").strip()
                        if name:
                            labels.append(name)
                    elif isinstance(lbl, str) and lbl.strip():
                        labels.append(lbl.strip())

            repo_slug = self._extract_repo_slug(issue, fallback_repo=fallback_repo)

            # Drop prompt-injection traps, mirror aggregator repos, $1-$5 micro-bounty spam, overcrowded issues (>25 comments), drainer scams
            raw_comments = issue.get("comments")
            try:
                comments_count = int(raw_comments) if raw_comments is not None else 0
            except (TypeError, ValueError):
                comments_count = 0
            is_trap, trap_reason = detect_bounty_trap(
                title,
                body,
                comments_count=comments_count,
                labels=labels,
                repo_slug=repo_slug,
            )
            if is_trap:
                logger.debug("Skipping GitHub bounty trap (%s): %s", trap_reason, title[:80])
                continue

            number = issue.get("number")
            if repo_slug and number is not None:
                external_id = f"{repo_slug}#{number}"
            else:
                external_id = str(issue.get("id") or "").strip()
            if not external_id:
                continue

            source_key = f"github:{repo_slug}" if repo_slug else "github:search"
            chat_title = repo_slug or "github"
            html_url = str(issue.get("html_url") or "").strip()
            user_obj = issue.get("user")
            author = str(user_obj.get("login") or "").strip() if isinstance(user_obj, dict) else ""
            published_at = _to_utc_iso(issue.get("created_at") or issue.get("updated_at"))
            combined = f"{title}\n\n{body}".strip() if (title and body) else (title or body)

            tags: list[str] = list(labels)
            if repo_slug and repo_slug.lower() not in {t.lower() for t in tags}:
                tags.append(repo_slug)

            bounty_hint = _extract_bounty_hint(labels, title, body)
            labels_joined = " ".join(labels).lower()
            is_crypto_hint = bool(
                _has_crypto_hint(labels_joined)
                or _has_crypto_hint(title)
                or _has_crypto_hint(body[:1500])
                or any(tok in labels_joined for tok in _BOUNTY_LABEL_TOKENS)
            )

            items.append(
                ExternalItem(
                    source_type=SOURCE_GITHUB,
                    source_key=source_key,
                    external_id=external_id,
                    title=title,
                    text=combined,
                    body=body,
                    url=html_url,
                    published_at=published_at,
                    author=author,
                    contact=html_url or author,
                    chat_title=chat_title,
                    flair=labels[0] if labels else "",
                    tags=tags,
                    budget_hint=bounty_hint,
                    is_crypto_hint=is_crypto_hint,
                )
            )
        return items


class RSSFetcher:
    """Fetches and parses arbitrary HTTP(S) RSS 2.0, Atom 1.0, RDF/RSS 1.0, and JSON board feeds."""

    def __init__(
        self,
        config: BotConfig,
        *,
        http_cache: PersistentHttpCache | None = None,
    ) -> None:
        self.config = config
        self._etag_cache: dict[str, tuple[str, str]] = {}
        self._http_cache = http_cache
        self._json_board_fetcher = JsonBoardFetcher(config)
        self._hn_fetcher = HNFreelanceFetcher(
            user_agent=self.config.reddit_user_agent or "tg-scout-radar/2.0",
        )

    def _headers(self, feed_url: str = "") -> dict[str, str]:
        headers = {
            "User-Agent": self.config.reddit_user_agent or "tg-scout-radar/2.0",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.5",
        }
        if self._http_cache is not None and feed_url:
            headers.update(self._http_cache.get_conditional_headers(feed_url))
        cached = self._etag_cache.get(feed_url)
        if cached:
            etag, last_mod = cached
            if etag and "If-None-Match" not in headers:
                headers["If-None-Match"] = etag
            if last_mod and "If-Modified-Since" not in headers:
                headers["If-Modified-Since"] = last_mod
        return headers

    async def fetch(
        self,
        session: aiohttp.ClientSession,
        target: str,
    ) -> ExternalFetchResult:
        feed_url = normalize_source_target(SOURCE_RSS, target)
        if not feed_url:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=target,
                error=f"Invalid RSS feed URL: {target!r}",
            )

        if is_hn_freelance_url(feed_url):
            return await self._hn_fetcher.fetch(session, feed_url)

        if is_json_board_url(feed_url):
            return await self._json_board_fetcher.fetch(session, feed_url)

        if self._http_cache is not None:
            cooldown = self._http_cache.remaining_cooldown(feed_url)
            if cooldown > 0:
                return ExternalFetchResult(
                    source_type=SOURCE_RSS,
                    target=feed_url,
                    error=f"RSS cooldown active ({cooldown:.0f}s remaining)",
                )

        limit = max(1, min(100, int(self.config.rss_limit)))
        try:
            async with session.get(feed_url, headers=self._headers(feed_url)) as resp:
                if resp.status == 304:
                    return ExternalFetchResult(
                        source_type=SOURCE_RSS,
                        target=feed_url,
                        items=[],
                    )
                if resp.status == 429:
                    retry_after = _parse_retry_after((resp.headers or {}).get("Retry-After"))
                    if self._http_cache is not None:
                        self._http_cache.record_rate_limit(feed_url, retry_after_sec=retry_after)
                    return ExternalFetchResult(
                        source_type=SOURCE_RSS,
                        target=feed_url,
                        error=f"RSS HTTP 429 for {feed_url}",
                    )
                if resp.status != 200:
                    return ExternalFetchResult(
                        source_type=SOURCE_RSS,
                        target=feed_url,
                        error=f"RSS HTTP {resp.status} for {feed_url}",
                    )
                headers = resp.headers or {}
                etag = str(headers.get("ETag") or "").strip()
                last_mod = str(headers.get("Last-Modified") or "").strip()
                if etag or last_mod:
                    self._etag_cache[feed_url] = (etag, last_mod)
                    if self._http_cache is not None:
                        self._http_cache.save_validators(feed_url, etag=etag, last_modified=last_mod)
                xml_text = await _read_limited_text(resp)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=feed_url,
                error=f"RSS fetch error for {feed_url}: {exc}",
            )

        try:
            items = parse_feed_xml(
                xml_text,
                feed_url=feed_url,
                source_type=SOURCE_RSS,
                source_key=f"rss:{feed_url}",
                limit=limit,
            )
        except ValueError as exc:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=feed_url,
                error=str(exc),
            )

        return ExternalFetchResult(
            source_type=SOURCE_RSS,
            target=feed_url,
            items=items,
        )


class ExternalRadarFetcher(ExternalFetcherProtocol):
    """Coordinates concurrent fetching across Reddit, GitHub, RSS, Superteam Earn, and TG Web sources."""

    def __init__(
        self,
        config: BotConfig,
        *,
        session: aiohttp.ClientSession | None = None,
        session_factory: Callable[[], aiohttp.ClientSession] | None = None,
        timeout_sec: float = DEFAULT_HTTP_TIMEOUT_SEC,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        reddit_min_interval_sec: float = DEFAULT_REDDIT_MIN_INTERVAL_SEC,
        github_min_interval_sec: float = DEFAULT_GITHUB_MIN_INTERVAL_SEC,
        http_cache: PersistentHttpCache | None = None,
        cache_db_path: Path | str | None = None,
    ) -> None:
        self.config = config
        self._session = session
        self._session_factory = session_factory
        self._timeout_sec = max(1.0, float(timeout_sec))
        self._max_concurrency = max(1, int(max_concurrency))
        self._owns_http_cache = False
        if http_cache is not None:
            self.http_cache: PersistentHttpCache | None = http_cache
        elif cache_db_path is not None:
            self.http_cache = PersistentHttpCache(cache_db_path)
            self._owns_http_cache = True
        else:
            self.http_cache = None
        self._reddit_limiter = _AsyncRateLimiter(reddit_min_interval_sec)
        self._github_limiter = _AsyncRateLimiter(github_min_interval_sec)
        self.reddit_fetcher = RedditFetcher(config, rate_limiter=self._reddit_limiter)
        self.github_fetcher = GitHubBountyFetcher(
            config,
            rate_limiter=self._github_limiter,
            http_cache=self.http_cache,
        )
        self.rss_fetcher = RSSFetcher(config, http_cache=self.http_cache)
        self.superteam_fetcher = SuperteamEarnFetcher(config)
        self.tg_web_fetcher = TelegramWebFetcher(config)

    def close(self) -> None:
        """Close owned PersistentHttpCache connection if created from cache_db_path."""
        if self._owns_http_cache and self.http_cache is not None:
            self.http_cache.close()
            self._owns_http_cache = False

    def _create_session(self) -> aiohttp.ClientSession:
        if self._session_factory is not None:
            return self._session_factory()
        timeout = aiohttp.ClientTimeout(total=self._timeout_sec)
        return aiohttp.ClientSession(timeout=timeout)

    async def _dispatch_one(
        self,
        session: aiohttp.ClientSession,
        source: ExternalSource,
    ) -> ExternalFetchResult:
        if source.source_type == SOURCE_REDDIT:
            return await self.reddit_fetcher.fetch(session, source.target)
        if source.source_type == SOURCE_GITHUB:
            return await self.github_fetcher.fetch(session, source.target)
        if source.source_type == SOURCE_RSS:
            return await self.rss_fetcher.fetch(session, source.target)
        if source.source_type == SOURCE_SUPERTEAM:
            return await self.superteam_fetcher.fetch(session, source.target)
        if source.source_type == SOURCE_TG_WEB:
            return await self.tg_web_fetcher.fetch(session, source.target)
        return ExternalFetchResult(
            source_type=source.source_type,
            target=source.target,
            error=f"Unsupported external source_type: {source.source_type!r}",
        )

    async def fetch_sources(
        self,
        sources: Sequence[ExternalSource],
    ) -> list[ExternalFetchResult]:
        """Fetch all active sources concurrently with rate limiting and run-level dedup."""
        active_sources = [src for src in sources if src.is_active]
        if not active_sources:
            return []

        semaphore = asyncio.Semaphore(self._max_concurrency)

        async def _run_with_session(session: aiohttp.ClientSession) -> list[ExternalFetchResult]:
            async def _worker(src: ExternalSource) -> ExternalFetchResult:
                async with semaphore:
                    try:
                        return await self._dispatch_one(session, src)
                    except Exception as exc:  # pragma: no cover - defensive boundary
                        logger.exception("Unexpected error fetching %s:%s", src.source_type, src.target)
                        return ExternalFetchResult(
                            source_type=src.source_type,
                            target=src.target,
                            error=f"Unexpected error: {exc}",
                        )

            return list(await asyncio.gather(*(_worker(src) for src in active_sources)))

        if self._session is not None:
            results = await _run_with_session(self._session)
        else:
            async with self._create_session() as owned_session:
                results = await _run_with_session(owned_session)

        # Deduplicate identical external_id values within this scan run while preserving order
        seen_ids: set[tuple[SourceType, str]] = set()
        for result in results:
            if not result.items:
                continue
            unique_items: list[ExternalItem] = []
            for item in result.items:
                key = (item.source_type, item.external_id)
                if item.external_id and key in seen_ids:
                    continue
                if item.external_id:
                    seen_ids.add(key)
                unique_items.append(item)
            result.items = unique_items

        return results


async def fetch_single_source(
    config: BotConfig,
    source: ExternalSource,
    *,
    session: aiohttp.ClientSession | None = None,
    session_factory: Callable[[], aiohttp.ClientSession] | None = None,
    timeout_sec: float = DEFAULT_HTTP_TIMEOUT_SEC,
) -> ExternalFetchResult:
    """Convenience helper to fetch a single ``ExternalSource``."""
    fetcher = ExternalRadarFetcher(
        config,
        session=session,
        session_factory=session_factory,
        timeout_sec=timeout_sec,
        max_concurrency=1,
        reddit_min_interval_sec=0.0,
        github_min_interval_sec=0.0,
    )
    results = await fetcher.fetch_sources([source])
    if results:
        return results[0]
    return ExternalFetchResult(
        source_type=source.source_type,
        target=source.target,
        error="Source is inactive or skipped",
    )


__all__ = [
    "MAX_FEED_BYTES",
    "DEFAULT_HTTP_TIMEOUT_SEC",
    "DEFAULT_MAX_CONCURRENCY",
    "parse_feed_xml",
    "RedditFetcher",
    "GitHubBountyFetcher",
    "RSSFetcher",
    "SuperteamEarnFetcher",
    "TelegramWebFetcher",
    "ExternalRadarFetcher",
    "fetch_single_source",
]
