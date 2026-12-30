"""Zero-MTProto public Telegram channel scraper using https://t.me/s/{channel}."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import html
import logging
import re
import time
from typing import Any
from urllib.parse import urlparse

import aiohttp

from contracts import (
    BotConfig,
    ExternalFetchResult,
    ExternalItem,
    SOURCE_TG_WEB,
    normalize_chat_id,
    normalize_source_target,
)

__all__ = ["TelegramWebFetcher", "parse_tg_web_html"]

logger = logging.getLogger(__name__)

_MAX_BODY_BYTES = 3 * 1024 * 1024
MAX_RESPONSE_BYTES = 6 * 1024 * 1024 + 1
_DEFAULT_TIMEOUT_SEC = 20.0
_DEFAULT_RETRY_AFTER_SEC = 30.0
_MAX_RETRY_AFTER_SEC = 300.0
_MIN_MESSAGE_CHARS = 15
_TITLE_MAX_CHARS = 100

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

_RESERVED_TG_PATHS: frozenset[str] = frozenset(
    {
        "s",
        "c",
        "joinchat",
        "share",
        "addstickers",
        "addemoji",
        "addlist",
        "iv",
        "boost",
        "proxy",
        "socks",
        "login",
        "contact",
        "faq",
        "privacy",
        "blog",
        "apps",
        "tos",
        "setlanguage",
        "confirmphone",
        "bg",
        "theme",
        "nft",
        "stars",
        "premium",
    }
)

_CHANNEL_TITLE_RE = re.compile(
    r'<div[^>]+class="[^"]*tgme_channel_info_header_title[^"]*"[^>]*>(.*?)</div>',
    re.IGNORECASE | re.DOTALL,
)
_WRAP_SPLIT_RE = re.compile(
    r'(?=<div[^>]+class="[^"]*tgme_widget_message_wrap\b)',
    re.IGNORECASE,
)
_DATA_POST_SPLIT_RE = re.compile(
    r'(?=<div[^>]+data-post="[^"]+/\d+")',
    re.IGNORECASE,
)
_DATA_POST_RE = re.compile(
    r'data-post="([^"/]+)/(\d+)"',
    re.IGNORECASE,
)
_TIME_RE = re.compile(
    r'<time[^>]+datetime="([^"]+)"',
    re.IGNORECASE,
)
_MSG_TEXT_RE = re.compile(
    r'<div[^>]+class="[^"]*tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
    re.IGNORECASE | re.DOTALL,
)
_BR_RE = re.compile(r'<br\s*/?>', re.IGNORECASE)
_BLOCK_CLOSE_RE = re.compile(r'</(?:p|div|blockquote|pre|li)>', re.IGNORECASE)
_TAG_RE = re.compile(r'<[^>]+>')
_H_WS_RE = re.compile(r'[ \t\r\f\v]+')
_MULTI_NL_RE = re.compile(r'\n{3,}')
_AT_HANDLE_RE = re.compile(r'(?<![A-Za-z0-9_])@([A-Za-z][A-Za-z0-9_]{3,31})\b')
_TME_LINK_RE = re.compile(
    r'(?:https?://)?(?:www\.)?t(?:elegram)?\.me/([A-Za-z][A-Za-z0-9_]{3,31})(?=[/?#"\'\s<)]|$)',
    re.IGNORECASE,
)
from payment_policy import detect_crypto_payment_extended

def _has_real_crypto_hint(text: str) -> bool:
    is_crypto, _ = detect_crypto_payment_extended(text)
    return is_crypto


def _strip_tags(raw_html: str) -> str:
    """Strip HTML tags, unescape entities, and collapse horizontal whitespace."""
    if not raw_html:
        return ""
    text = _TAG_RE.sub("", raw_html)
    text = html.unescape(text)
    return _H_WS_RE.sub(" ", text).strip()


def _clean_message_html(raw_html: str) -> str:
    """Convert Telegram message HTML into readable plain text."""
    if not raw_html:
        return ""
    text = _BR_RE.sub("\n", raw_html)
    text = _BLOCK_CLOSE_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    lines = [_H_WS_RE.sub(" ", line).strip() for line in text.splitlines()]
    cleaned = "\n".join(lines)
    cleaned = _MULTI_NL_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def _normalize_iso_utc(raw_dt: str) -> str:
    """Normalize an ISO-8601 timestamp string to UTC."""
    cleaned = (raw_dt or "").strip()
    if not cleaned:
        return ""
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


_HREF_URL_RE = re.compile(r'href="(https?://[^"\s<>]+)"', re.IGNORECASE)
_WA_LINK_RE = re.compile(r"(?:https?://)?(?:wa\.me|api\.whatsapp\.com/send\?phone=)/?(\+?\d{10,15})", re.IGNORECASE)
_KZ_PHONE_RE = re.compile(r"(?<!\d)(?:\+7|8)[\s\-()]*7\d{2}[\s\-()]*\d{3}[\s\-()]*\d{2}[\s\-()]*\d{2}(?!\d)")


def _extract_outbound_urls(block_html: str, *, excluded_usernames: frozenset[str]) -> list[str]:
    """Extract non-internal outbound HTTP(S) URLs from message HTML and inline buttons."""
    urls: list[str] = []
    seen: set[str] = set()
    for match in _HREF_URL_RE.finditer(block_html or ""):
        raw = html.unescape(match.group(1)).strip()
        low = raw.lower()
        if not raw or low in seen:
            continue
        if any(
            skip in low
            for skip in (
                "telegram.org",
                "telesco.pe",
                "cdn4.telesco.pe",
                "cdn5.telesco.pe",
                "t.me/s/",
            )
        ):
            continue
        if any(f"t.me/{ch}" in low for ch in excluded_usernames if ch):
            continue
        seen.add(low)
        urls.append(raw)
    return urls


def _extract_direct_contacts(
    text: str,
    raw_html: str,
    *,
    excluded_usernames: frozenset[str],
) -> list[str]:
    """Extract direct @username, WhatsApp, and KZ phone contacts excluding channel itself & bots."""
    contacts: list[str] = []
    seen: set[str] = set()

    def _add_handle(candidate: str) -> None:
        low = candidate.lower().strip()
        if not low or low in seen:
            return
        if low in excluded_usernames or low in _RESERVED_TG_PATHS or low.endswith("bot"):
            return
        seen.add(low)
        contacts.append(f"@{candidate}")

    for m in _AT_HANDLE_RE.finditer(text):
        _add_handle(m.group(1))
    for m in _TME_LINK_RE.finditer(text):
        _add_handle(m.group(1))
    for m in _TME_LINK_RE.finditer(raw_html):
        _add_handle(m.group(1))

    if not contacts:
        for m in _WA_LINK_RE.finditer(f"{text}\n{raw_html}"):
            digits = re.sub(r"\D", "", m.group(1))
            if digits and f"wa:{digits}" not in seen:
                seen.add(f"wa:{digits}")
                contacts.append(f"https://wa.me/{digits}")
        for m in _KZ_PHONE_RE.finditer(text):
            raw_phone = m.group(0).strip()
            digits = re.sub(r"\D", "", raw_phone)
            if digits and f"tel:{digits}" not in seen:
                seen.add(f"tel:{digits}")
                contacts.append(raw_phone)

    return contacts


def _build_title(text: str) -> str:
    """Extract the first non-empty line, truncated to _TITLE_MAX_CHARS."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:_TITLE_MAX_CHARS]
    return text.strip()[:_TITLE_MAX_CHARS]


def _split_message_blocks(html_text: str) -> list[str]:
    """Split t.me/s HTML into individual message blocks."""
    wrap_parts = [p for p in _WRAP_SPLIT_RE.split(html_text) if "data-post=" in p]
    if wrap_parts:
        return wrap_parts
    return [p for p in _DATA_POST_SPLIT_RE.split(html_text) if _DATA_POST_RE.search(p)]


def parse_tg_web_html(
    html_text: str,
    *,
    channel: str,
    limit: int = 25,
) -> list[ExternalItem]:
    """Parse public Telegram web preview HTML (https://t.me/s/{channel}) into ExternalItem list.

    Returns at most `limit` messages ordered newest-first.
    """
    norm_channel = normalize_source_target(SOURCE_TG_WEB, channel) or normalize_chat_id(channel)
    if not html_text or not norm_channel or limit <= 0:
        return []

    title_match = _CHANNEL_TITLE_RE.search(html_text)
    chat_title = _strip_tags(title_match.group(1)) if title_match else ""
    if not chat_title:
        chat_title = f"@{norm_channel}"

    blocks = _split_message_blocks(html_text)
    parsed_by_id: dict[int, ExternalItem] = {}

    for block in blocks:
        post_match = _DATA_POST_RE.search(block)
        if not post_match:
            continue

        post_channel = post_match.group(1).strip().lower()
        msg_id_str = post_match.group(2).strip()
        if not msg_id_str.isdigit():
            continue
        msg_id = int(msg_id_str)

        text_match = _MSG_TEXT_RE.search(block)
        if not text_match:
            continue
        raw_msg_html = text_match.group(1)
        cleaned_text = _clean_message_html(raw_msg_html)
        if len(cleaned_text.strip()) < _MIN_MESSAGE_CHARS:
            continue

        time_match = _TIME_RE.search(block)
        published_at = _normalize_iso_utc(time_match.group(1)) if time_match else ""

        excluded = frozenset({norm_channel.lower(), post_channel})
        contacts = _extract_direct_contacts(cleaned_text, block, excluded_usernames=excluded)
        direct_contact = contacts[0] if contacts else ""
        outbound_urls = _extract_outbound_urls(block, excluded_usernames=excluded)

        # Preserve hidden non-Telegram outbound links (e.g. inline buttons to fl.ru/kwork.ru/intwork.top)
        # so downstream Anti-Docs/KYC shields can inspect them accurately.
        hidden_external_urls = [
            u for u in outbound_urls
            if "t.me/" not in u.lower() and u not in cleaned_text
        ]
        enriched_text = cleaned_text
        if hidden_external_urls:
            enriched_text = f"{cleaned_text}\nLinks: {' '.join(hidden_external_urls[:4])}"

        tags = ["tg_web", f"@{norm_channel}"]
        for ext_u in outbound_urls[:5]:
            tags.append(f"url:{ext_u}")

        item = ExternalItem(
            source_type=SOURCE_TG_WEB,
            source_key=f"tg_web:{norm_channel}",
            external_id=f"{norm_channel}/{msg_id}",
            title=_build_title(cleaned_text),
            text=enriched_text,
            body=cleaned_text,
            url=f"https://t.me/{norm_channel}/{msg_id}",
            published_at=published_at,
            author=direct_contact,
            contact=direct_contact,
            chat_title=chat_title,
            tags=tags,
            budget_hint="",
            is_crypto_hint=_has_real_crypto_hint(cleaned_text),
        )
        parsed_by_id[msg_id] = item

    # Order newest-first by numeric Telegram message id.
    ordered_ids = sorted(parsed_by_id.keys(), reverse=True)
    return [parsed_by_id[mid] for mid in ordered_ids[: max(0, int(limit))]]


def _parse_retry_after(header_value: str | None) -> float:
    """Parse HTTP Retry-After header seconds with safe bounds."""
    if not header_value:
        return _DEFAULT_RETRY_AFTER_SEC
    try:
        seconds = float(header_value.strip())
    except (TypeError, ValueError):
        return _DEFAULT_RETRY_AFTER_SEC
    if seconds <= 0:
        return _DEFAULT_RETRY_AFTER_SEC
    return min(seconds, _MAX_RETRY_AFTER_SEC)


class TelegramWebFetcher:
    """Async scraper for public Telegram channels via https://t.me/s/{channel}."""

    def __init__(self, config: BotConfig, *, min_interval_sec: float = 1.2) -> None:
        self.config = config
        self.min_interval_sec = max(0.0, float(min_interval_sec))
        self._etag_cache: dict[str, dict[str, str]] = {}
        self._rate_lock = asyncio.Lock()
        self._next_allowed_at: float = 0.0

    async def _wait_for_rate_limit(self) -> None:
        async with self._rate_lock:
            now = time.monotonic()
            if now < self._next_allowed_at:
                await asyncio.sleep(self._next_allowed_at - now)
                now = time.monotonic()
            self._next_allowed_at = now + self.min_interval_sec

    async def _defer_rate_limit(self, delay_sec: float) -> None:
        async with self._rate_lock:
            target = time.monotonic() + max(0.0, float(delay_sec))
            if target > self._next_allowed_at:
                self._next_allowed_at = target

    async def _read_body_limited(self, resp: Any) -> bytes:
        content = getattr(resp, "content", None)
        iter_chunked = getattr(content, "iter_chunked", None) if content is not None else None
        if callable(iter_chunked):
            chunks: list[bytes] = []
            total = 0
            async for chunk in iter_chunked(65536):
                total += len(chunk)
                if total > _MAX_BODY_BYTES:
                    raise ValueError(f"response body exceeds {_MAX_BODY_BYTES} bytes")
                chunks.append(chunk)
            return b"".join(chunks)
        content_read = getattr(content, "read", None) if content is not None else None
        if callable(content_read):
            chunks = []
            total = 0
            while True:
                remaining = _MAX_BODY_BYTES + 1 - total
                chunk = await content_read(min(65536, remaining))
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_BODY_BYTES:
                    raise ValueError(f"response body exceeds {_MAX_BODY_BYTES} bytes")
                chunks.append(chunk)
            return b"".join(chunks)
        try:
            data = await resp.read(MAX_RESPONSE_BYTES)
        except TypeError:
            data = await resp.read()
        if len(data) > _MAX_BODY_BYTES:
            raise ValueError(f"response body exceeds {_MAX_BODY_BYTES} bytes")
        return data

    async def fetch(
        self,
        session: aiohttp.ClientSession,
        target: str,
    ) -> ExternalFetchResult:
        """Fetch and parse recent messages from a public Telegram channel web preview."""
        channel = normalize_source_target(SOURCE_TG_WEB, target)
        if not channel:
            return ExternalFetchResult(
                source_type=SOURCE_TG_WEB,
                target=str(target or "").strip(),
                error="invalid telegram channel target",
            )

        url = f"https://t.me/s/{channel}"
        parsed_url = urlparse(url)
        if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
            return ExternalFetchResult(
                source_type=SOURCE_TG_WEB,
                target=channel,
                error="invalid URL scheme",
            )

        headers: dict[str, str] = {
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ru,en-US;q=0.9,en;q=0.8",
        }
        cached = self._etag_cache.get(url)
        if cached:
            if cached.get("etag"):
                headers["If-None-Match"] = cached["etag"]
            if cached.get("last_modified"):
                headers["If-Modified-Since"] = cached["last_modified"]

        await self._wait_for_rate_limit()

        try:
            timeout = aiohttp.ClientTimeout(total=_DEFAULT_TIMEOUT_SEC)
            async with session.get(url, headers=headers, timeout=timeout, allow_redirects=True) as resp:
                status = int(getattr(resp, "status", 0))
                resp_headers = getattr(resp, "headers", {}) or {}

                if status == 304:
                    return ExternalFetchResult(
                        source_type=SOURCE_TG_WEB,
                        target=channel,
                        items=[],
                        error="",
                    )

                if status == 429:
                    retry_after = _parse_retry_after(resp_headers.get("Retry-After"))
                    await self._defer_rate_limit(retry_after)
                    logger.warning("TG web 429 for @%s; backing off %.1fs", channel, retry_after)
                    return ExternalFetchResult(
                        source_type=SOURCE_TG_WEB,
                        target=channel,
                        items=[],
                        error=f"HTTP 429 rate limited (retry after {retry_after:.0f}s)",
                    )

                if status == 404:
                    return ExternalFetchResult(
                        source_type=SOURCE_TG_WEB,
                        target=channel,
                        items=[],
                        error="HTTP 404 channel not found",
                    )

                if status != 200:
                    return ExternalFetchResult(
                        source_type=SOURCE_TG_WEB,
                        target=channel,
                        items=[],
                        error=f"HTTP {status}",
                    )

                try:
                    body = await self._read_body_limited(resp)
                except ValueError as exc:
                    return ExternalFetchResult(
                        source_type=SOURCE_TG_WEB,
                        target=channel,
                        items=[],
                        error=str(exc),
                    )

                etag = str(resp_headers.get("ETag") or "").strip()
                last_mod = str(resp_headers.get("Last-Modified") or "").strip()
                if etag or last_mod:
                    entry: dict[str, str] = {}
                    if etag:
                        entry["etag"] = etag
                    if last_mod:
                        entry["last_modified"] = last_mod
                    self._etag_cache[url] = entry

        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
            return ExternalFetchResult(
                source_type=SOURCE_TG_WEB,
                target=channel,
                items=[],
                error=f"{type(exc).__name__}: {exc}",
            )

        html_text = body.decode("utf-8", errors="replace")
        items = parse_tg_web_html(
            html_text,
            channel=channel,
            limit=self.config.tg_web_limit,
        )
        return ExternalFetchResult(
            source_type=SOURCE_TG_WEB,
            target=channel,
            items=items,
            error="",
        )
