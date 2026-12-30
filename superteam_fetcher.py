"""Async fetcher for the live public Superteam Earn crypto bounty API.

Endpoint:
    https://earn.superteam.fun/api/listings/?take={limit}&type={listing_type}

Provides:
    - ``parse_superteam_listings``: pure parser/filter helper for unit testing.
    - ``SuperteamEarnFetcher``: rate-limited async HTTP fetcher with ETag/If-Modified-Since
      conditional GET caching and HTTP 429 Retry-After deferral.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import re
import time
from typing import Any
from urllib.parse import urlparse

import aiohttp

from contracts import (
    BotConfig,
    DEFAULT_SUPERTEAM_LIMIT,
    ExternalFetchResult,
    ExternalItem,
    SOURCE_SUPERTEAM,
    normalize_source_target,
)

logger = logging.getLogger(__name__)

SUPERTEAM_API_BASE = "https://earn.superteam.fun/api/listings/"
SUPERTEAM_LISTING_URL_BASE = "https://earn.superteam.fun/listings/"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024  # 4 MB
DEFAULT_REQUEST_TIMEOUT_SEC = 20.0
DEFAULT_USER_AGENT = "tg-scout-radar/2.0 (+https://earn.superteam.fun)"
_MAX_DEFER_WAIT_SEC = 30.0
_DEFAULT_RETRY_AFTER_SEC = 60.0

_STABLECOINS: frozenset[str] = frozenset(
    {"USDC", "USDT", "USDG", "USDS", "DAI", "USD", "PYUSD", "BUSD"}
)

_NON_DEV_TITLE_RE = re.compile(
    r"(?:"
    r"\btik\s*tok\b|\byoutube\b|\bmeme(?:s)?\b|\btwitter\s+thread\b|\bx\s+thread\b"
    r"|\bthread\s+(?:contest|competition|bounty)\b|\bdesign\s+(?:a\s+)?logo\b|\blogo\s+design\b"
    r"|\binfographic(?:s)?\b|\bsticker(?:s)?\b|\bbanner\s+design\b|\bvideo\s+(?:contest|edit|bounty|challenge)\b"
    r"|\breel(?:s)?\b|\bshorts\b|\binstagram\b|\bpodcast\b|\bmascot\b|\billustration(?:s)?\b"
    r"|\bcomic(?:s)?\b|\bcartoon\b|\bart\s+contest\b|\bdesign\s+contest\b|\bcontent\s+(?:creation|bounty|challenge)\b"
    r"|\bcreator\s+(?:challenge|contest|bounty)\b|\bcommunity\s+(?:challenge|contest)\b"
    r"|\bshare\s+your\s+workflows?\b"
    r"|\bblog\s+post\b|\bwrite\s+(?:a\s+)?(?:thread|tweet|article|post)\b|\blinkedin\s+post\b"
    r"|\bsocial\s+media\b|\bambassador\b|\bgiveaway\b"
    r")",
    re.IGNORECASE,
)

_DEV_KEYWORD_RE = re.compile(
    r"(?:"
    r"\bdev(?:elop(?:er|ment|ing)?)?\b|\bbuild(?:er|ing)?\b|\bcode\b|\bcoding\b|\bprogram(?:mer|ming)?\b"
    r"|\bbot(?:s)?\b|\btelegram\b|\bai\b|\bagent(?:s)?\b|\bllm(?:s)?\b|\bmcp\b|\brag\b"
    r"|\bsdk(?:s)?\b|\bapi(?:s)?\b|\bcli\b|\bprotocol(?:s)?\b|\bsmart\s+contract(?:s)?\b"
    r"|\bsolana\b|\brust\b|\banchor\b|\bpython\b|\bgolang\b|\bgo\b|\btypescript\b|\bjavascript\b"
    r"|\bnode(?:\.js)?\b|\breact\b|\bnext(?:\.js)?\b|\bfrontend\b|\bbackend\b|\bfull[-\s]?stack\b"
    r"|\bsecurity\b|\baudit(?:s|ing)?\b|\bbug\s+bounty\b|\bvulnerabilit(?:y|ies)\b|\bexploit\b"
    r"|\btool(?:s|ing)?\b|\bworkflow(?:s)?\b|\bautomat(?:e|ion|ing)\b|\bscript(?:s|ing)?\b"
    r"|\bscraper\b|\bparser\b|\bindexer\b|\bdashboard\b|\banalytics\b|\bwebhook(?:s)?\b"
    r"|\bplugin(?:s)?\b|\bextension(?:s)?\b|\bdapp(?:s)?\b|\bweb\s*app\b|\bmobile\s+app\b"
    r"|\bandroid\b|\bios\b|\bflutter\b|\bintegrat(?:e|ion)\b|\bvalidator\b|\brpc\b"
    r"|\bzk\b|\binfra(?:structure)?\b|\bdevops\b|\bopen[-\s]?source\b|\bgithub\b|\bwidget\b"
    r")",
    re.IGNORECASE,
)


def _validate_http_url(url: str) -> str:
    """Validate that a URL strictly uses the http or https scheme with a non-empty host."""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Disallowed or invalid URL scheme: {url!r}")
    return url


def _parse_iso_datetime(raw: Any) -> datetime | None:
    """Parse an ISO 8601 timestamp into a timezone-aware UTC datetime."""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_float(value: Any) -> float | None:
    """Safely coerce a numeric API field to float."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN
        return None
    return num


def _format_number(value: float) -> str:
    """Format reward numbers cleanly (e.g. 1500 instead of 1500.0)."""
    if value.is_integer():
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _format_reward(
    reward_amount: float | None,
    min_ask: float | None,
    max_ask: float | None,
    token: str,
    compensation_type: str,
) -> str:
    """Build a concise human-readable reward string."""
    if reward_amount is not None:
        return f"{_format_number(reward_amount)} {token}"
    if min_ask is not None and max_ask is not None:
        if min_ask == max_ask:
            return f"{_format_number(min_ask)} {token}"
        return f"{_format_number(min_ask)}-{_format_number(max_ask)} {token}"
    if max_ask is not None:
        return f"up to {_format_number(max_ask)} {token}"
    if min_ask is not None:
        return f"from {_format_number(min_ask)} {token}"
    if compensation_type == "variable":
        return f"Variable ({token})"
    return f"Variable ({token})"


def _is_non_dev_contest(title: str) -> bool:
    """Return True if the title is clearly a non-dev social/video/meme/design-only contest."""
    if not title:
        return False
    return bool(_NON_DEV_TITLE_RE.search(title) and not _DEV_KEYWORD_RE.search(title))


def _extract_listings(payload: Any) -> list[dict[str, Any]]:
    """Normalize API payload into a list of listing dicts."""
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("listings", "data", "items"):
            val = payload.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
    return []


def parse_superteam_listings(
    payload: Any,
    *,
    target: str = "bounty",
    min_budget_usd: float = 0.0,
    now: datetime | None = None,
) -> list[ExternalItem]:
    """Parse and filter Superteam Earn API listing JSON into ExternalItem objects."""
    current_time = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)
    norm_target = normalize_source_target(SOURCE_SUPERTEAM, target) or target.strip().lower() or "bounty"
    min_reward_usd = max(10.0, float(min_budget_usd))

    items: list[ExternalItem] = []
    for raw in _extract_listings(payload):
        status = str(raw.get("status") or "").strip().upper()
        if status and status != "OPEN":
            continue

        if raw.get("isWinnersAnnounced") is True:
            continue

        deadline_dt = _parse_iso_datetime(raw.get("deadline"))
        if deadline_dt is not None and deadline_dt < current_time:
            continue

        title = str(raw.get("title") or "").strip()
        if not title:
            continue

        if _is_non_dev_contest(title):
            continue

        token = str(raw.get("token") or "USDC").strip().upper() or "USDC"
        compensation_type = str(raw.get("compensationType") or "").strip().lower()
        reward_amount = _to_float(raw.get("rewardAmount"))
        min_ask = _to_float(raw.get("minRewardAsk"))
        max_ask = _to_float(raw.get("maxRewardAsk"))

        # Reject clearly invalid zero/negative fixed rewards or below-floor stablecoin rewards.
        numeric_reward = reward_amount if reward_amount is not None else max_ask
        if numeric_reward is not None:
            if numeric_reward <= 0:
                continue
            if token in _STABLECOINS and numeric_reward < min_reward_usd:
                continue

        slug = str(raw.get("slug") or raw.get("id") or "").strip()
        if not slug:
            continue

        url = (
            slug
            if slug.startswith(("http://", "https://"))
            else f"{SUPERTEAM_LISTING_URL_BASE}{slug.lstrip('/')}"
        )
        external_id = str(raw.get("id") or slug).strip()
        listing_type = (
            str(raw.get("type") or (norm_target if norm_target in ("bounty", "project") else "bounty"))
            .strip()
            .lower()
            or "bounty"
        )

        sponsor = raw.get("sponsor") if isinstance(raw.get("sponsor"), dict) else {}
        sponsor_name = str(sponsor.get("name") or "").strip()

        counts = raw.get("_count") if isinstance(raw.get("_count"), dict) else {}
        submission_count = counts.get("Submission")

        reward_str = _format_reward(reward_amount, min_ask, max_ask, token, compensation_type)

        published_dt = _parse_iso_datetime(raw.get("publishedAt") or raw.get("createdAt"))
        published_at = published_dt.isoformat() if published_dt is not None else current_time.isoformat()

        lines = [
            f"[Crypto Bounty - {token} - No KYC]",
            title,
        ]
        if sponsor_name:
            lines.append(f"Sponsor: {sponsor_name}")
        lines.append(f"Reward: {reward_str}")
        if compensation_type:
            lines.append(f"Compensation: {compensation_type}")
        if deadline_dt is not None:
            lines.append(f"Deadline: {deadline_dt.strftime('%Y-%m-%d %H:%M UTC')}")
        if isinstance(submission_count, int) and not isinstance(submission_count, bool):
            lines.append(f"Submissions: {submission_count}")
        badges: list[str] = []
        if raw.get("isFeatured"):
            badges.append("Featured")
        if raw.get("isPro"):
            badges.append("Pro")
        if badges:
            lines.append(f"Badges: {', '.join(badges)}")
        lines.append(f"URL: {url}")

        body = "\n".join(lines)
        tags = ["superteam", listing_type, token.lower()]
        deduped_tags = list(dict.fromkeys(t for t in tags if t))

        items.append(
            ExternalItem(
                source_type=SOURCE_SUPERTEAM,
                source_key=f"superteam:{norm_target}",
                external_id=external_id,
                title=title,
                text=body,
                body=body,
                url=url,
                published_at=published_at,
                author=sponsor_name,
                contact=url,
                chat_title=f"Superteam Earn ({sponsor_name})" if sponsor_name else "Superteam Earn",
                tags=deduped_tags,
                budget_hint=reward_str,
                is_crypto_hint=True,
            )
        )

    return items


class SuperteamEarnFetcher:
    """Async fetcher for the public Superteam Earn listings API."""

    def __init__(self, config: BotConfig, *, min_interval_sec: float = 1.5) -> None:
        self.config = config
        self.min_interval_sec = max(0.0, float(min_interval_sec))
        self._etag_cache: dict[str, tuple[str, str]] = {}
        self._last_request_ts: float = 0.0
        self._defer_until_ts: float = 0.0
        self._lock = asyncio.Lock()

    def _build_url(self, norm_target: str) -> str:
        if norm_target.startswith(("http://", "https://")):
            return _validate_http_url(norm_target)
        limit = max(1, min(100, int(getattr(self.config, "superteam_limit", DEFAULT_SUPERTEAM_LIMIT))))
        if norm_target in ("bounty", "project"):
            return f"{SUPERTEAM_API_BASE}?take={limit}&type={norm_target}"
        return f"{SUPERTEAM_API_BASE}?take={limit}"

    async def _acquire_slot(self) -> float:
        """Wait for minimum inter-request spacing; return >0 if deferred beyond wait cap."""
        async with self._lock:
            now = time.monotonic()
            if now < self._defer_until_ts:
                remaining = self._defer_until_ts - now
                if remaining > _MAX_DEFER_WAIT_SEC:
                    return remaining
                await asyncio.sleep(remaining)
                now = time.monotonic()

            elapsed = now - self._last_request_ts
            if self._last_request_ts > 0.0 and elapsed < self.min_interval_sec:
                await asyncio.sleep(self.min_interval_sec - elapsed)

            self._last_request_ts = time.monotonic()
            return 0.0

    @staticmethod
    def _parse_retry_after(header_value: str | None) -> float:
        if not header_value:
            return _DEFAULT_RETRY_AFTER_SEC
        try:
            seconds = float(header_value.strip())
            return max(1.0, min(600.0, seconds))
        except (TypeError, ValueError):
            return _DEFAULT_RETRY_AFTER_SEC

    @staticmethod
    async def _read_response_bytes(resp: Any, max_bytes: int = MAX_RESPONSE_BYTES) -> bytes:
        """Read response payload up to max_bytes using bounded reads."""
        content = getattr(resp, "content", None)
        iter_chunked = getattr(content, "iter_chunked", None) if content is not None else None
        if callable(iter_chunked):
            try:
                chunks: list[bytes] = []
                total = 0
                async for chunk in iter_chunked(65536):
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(f"Response exceeded {max_bytes} bytes limit")
                    chunks.append(chunk)
                return b"".join(chunks)
            except TypeError:
                # Mock content object was not async-iterable; fall through to bounded read.
                pass

        content_read = getattr(content, "read", None) if content is not None else None
        if callable(content_read):
            data = await content_read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError(f"Response exceeded {max_bytes} bytes limit")
            return bytes(data)

        try:
            data = await resp.read(max_bytes + 1)
        except TypeError as exc:
            raise ValueError(
                f"Response object does not support bounded read (limit {max_bytes} bytes)"
            ) from exc
        if len(data) > max_bytes:
            raise ValueError(f"Response exceeded {max_bytes} bytes limit")
        return bytes(data)

    async def fetch(self, session: aiohttp.ClientSession, target: str) -> ExternalFetchResult:
        """Fetch and parse open Superteam Earn listings for the given target."""
        norm = normalize_source_target(SOURCE_SUPERTEAM, target)
        if not norm:
            return ExternalFetchResult(
                source_type=SOURCE_SUPERTEAM,
                target=target,
                error=f"Invalid Superteam target: {target!r}",
            )

        deferred_sec = await self._acquire_slot()
        if deferred_sec > 0.0:
            return ExternalFetchResult(
                source_type=SOURCE_SUPERTEAM,
                target=norm,
                error=f"Rate limit deferral active ({deferred_sec:.0f}s remaining)",
            )

        try:
            url = _validate_http_url(self._build_url(norm))
        except ValueError as exc:
            return ExternalFetchResult(
                source_type=SOURCE_SUPERTEAM,
                target=norm,
                error=str(exc),
            )

        headers: dict[str, str] = {
            "Accept": "application/json",
            "User-Agent": DEFAULT_USER_AGENT,
        }
        cached = self._etag_cache.get(url)
        if cached:
            etag, last_modified = cached
            if etag:
                headers["If-None-Match"] = etag
            if last_modified:
                headers["If-Modified-Since"] = last_modified

        timeout = aiohttp.ClientTimeout(total=DEFAULT_REQUEST_TIMEOUT_SEC)
        try:
            async with session.get(url, headers=headers, timeout=timeout) as resp:
                if resp.status == 304:
                    return ExternalFetchResult(
                        source_type=SOURCE_SUPERTEAM,
                        target=norm,
                        items=[],
                    )

                if resp.status == 429:
                    retry_after = self._parse_retry_after(resp.headers.get("Retry-After"))
                    async with self._lock:
                        self._defer_until_ts = max(
                            self._defer_until_ts,
                            time.monotonic() + retry_after,
                        )
                    return ExternalFetchResult(
                        source_type=SOURCE_SUPERTEAM,
                        target=norm,
                        error=f"HTTP 429 rate limited (retry after {retry_after:.0f}s)",
                    )

                if resp.status >= 400:
                    return ExternalFetchResult(
                        source_type=SOURCE_SUPERTEAM,
                        target=norm,
                        error=f"HTTP {resp.status} from Superteam Earn API",
                    )

                new_etag = resp.headers.get("ETag", "") or ""
                new_last_mod = resp.headers.get("Last-Modified", "") or ""
                if new_etag or new_last_mod:
                    self._etag_cache[url] = (new_etag, new_last_mod)

                raw_bytes = await self._read_response_bytes(resp, MAX_RESPONSE_BYTES)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            logger.warning("Superteam fetch failed for %s: %s", norm, exc)
            return ExternalFetchResult(
                source_type=SOURCE_SUPERTEAM,
                target=norm,
                error=str(exc),
            )
        except Exception as exc:
            logger.exception("Unexpected Superteam fetch error for %s", norm)
            return ExternalFetchResult(
                source_type=SOURCE_SUPERTEAM,
                target=norm,
                error=f"{type(exc).__name__}: {exc}",
            )

        try:
            payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            return ExternalFetchResult(
                source_type=SOURCE_SUPERTEAM,
                target=norm,
                error=f"Invalid JSON from Superteam Earn API: {exc}",
            )

        items = parse_superteam_listings(
            payload,
            target=norm,
            min_budget_usd=float(getattr(self.config, "min_budget_usd", 0.0)),
        )
        return ExternalFetchResult(
            source_type=SOURCE_SUPERTEAM,
            target=norm,
            items=items,
        )


__all__ = ["SuperteamEarnFetcher", "parse_superteam_listings"]
