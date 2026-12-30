"""Async fetcher for TON Society GitHub bounties and Web3 security audit contests."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import re
import time
from typing import Any, Sequence
from urllib.parse import urlsplit

import httpx

from contracts import ExternalItem, SOURCE_GITHUB, SOURCE_RSS
from payment_policy import detect_bounty_trap

TON_BOUNTIES_API_URL = (
    "https://api.github.com/repos/ton-society/grants-and-bounties/issues?state=open&per_page=25"
)
MAX_RESPONSE_BYTES = 6 * 1024 * 1024 + 1

_BUDGET_RE = re.compile(
    r"(?:\$\s*\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s*(?:USD[TC]?|TON))",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_CLOSED_STATUSES = frozenset({"finished", "completed", "closed", "ended", "judging", "escalating"})
_OPEN_STATUSES = frozenset({"open", "active", "live", "upcoming", "created"})
_ALLOWED_SCHEMES = frozenset({"http", "https"})


def _validate_http_url(url: str) -> str:
    cleaned = str(url or "").strip()
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES or not parsed.netloc:
        raise ValueError(f"Unsupported URL scheme for {url!r}; only http and https are allowed")
    return cleaned


def _extract_budget_hint(*parts: str) -> str:
    for part in parts:
        if part:
            match = _BUDGET_RE.search(part)
            if match:
                return match.group(0).strip()
    return ""


def _parse_datetime(value: Any) -> datetime | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    raw = str(value).strip()
    if not raw:
        return None
    if raw.isdigit():
        return _parse_datetime(int(raw))
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _parse_prize_amount(raw: Any) -> tuple[float, str]:
    if raw is None or isinstance(raw, bool):
        return 0.0, ""
    if isinstance(raw, (int, float)):
        val = float(raw)
        return (val, f"${val:,.0f} USDC") if val > 0 else (0.0, "")
    text = str(raw).strip()
    nums = _NUMBER_RE.findall(text)
    if not nums:
        return 0.0, ""
    try:
        val = float(nums[0].replace(",", ""))
    except ValueError:
        return 0.0, ""
    if val <= 0:
        return 0.0, ""
    hint = text if any(c in text.upper() for c in ("$", "USD", "USDC", "USDT")) else f"${val:,.0f} USDC"
    return val, hint


def parse_ton_bounties_issues(raw_issues: Sequence[Any], *, limit: int = 25) -> list[ExternalItem]:
    """Convert open non-PR GitHub issues from ton-society/grants-and-bounties into ExternalItems."""
    items: list[ExternalItem] = []
    for issue in raw_issues:
        if len(items) >= max(1, limit):
            break
        if not isinstance(issue, dict) or issue.get("pull_request") is not None:
            continue
        state = str(issue.get("state") or "open").strip().lower()
        if state != "open":
            continue
        title = str(issue.get("title") or "").strip()
        body = str(issue.get("body") or "").strip()
        if not title:
            continue
        comments_count = int(issue.get("comments") or 0)
        raw_labels = issue.get("labels") or []
        labels = [
            str(lbl.get("name") if isinstance(lbl, dict) else lbl).strip()
            for lbl in raw_labels
            if (lbl.get("name") if isinstance(lbl, dict) else lbl)
        ]
        is_trap, _ = detect_bounty_trap(title, body, comments_count=comments_count, labels=labels)
        if is_trap:
            continue
        url = str(issue.get("html_url") or "").strip()
        number = issue.get("number") or issue.get("id") or url
        user = issue.get("user")
        author = str(user.get("login") if isinstance(user, dict) else "").strip()
        published_at = str(issue.get("created_at") or issue.get("updated_at") or "").strip()
        budget_hint = _extract_budget_hint(title, " ".join(labels), body[:500])
        snippet = body[:1200] if body else title
        items.append(
            ExternalItem(
                source_type=SOURCE_GITHUB,
                source_key="github:ton-society/grants-and-bounties",
                external_id=f"ton-society/grants-and-bounties#{number}",
                title=title,
                text=f"{title}\n\n{snippet}" if body else title,
                body=body,
                url=url,
                published_at=published_at,
                author=author,
                contact=url,
                chat_title="TON Society Grants & Bounties",
                tags=labels,
                budget_hint=budget_hint,
                is_crypto_hint=True,
            )
        )
    return items


def parse_audit_contests_json(
    payload: Any,
    *,
    platform: str = "sherlock",
    limit: int = 15,
) -> list[ExternalItem]:
    """Parse open Web3 security audit contests with future deadlines and USD/USDC prize pools."""
    if isinstance(payload, dict):
        raw_list = (
            payload.get("contests")
            or payload.get("data")
            or payload.get("items")
            or payload.get("results")
            or []
        )
    elif isinstance(payload, list):
        raw_list = payload
    else:
        return []

    now = datetime.now(timezone.utc)
    plat = (platform or "sherlock").strip().lower()
    items: list[ExternalItem] = []

    for entry in raw_list:
        if len(items) >= max(1, limit):
            break
        if not isinstance(entry, dict):
            continue
        status = str(entry.get("status") or "").strip().lower()
        if status in _CLOSED_STATUSES:
            continue

        deadline: datetime | None = None
        for key in ("ends_at", "end_time", "endsAt", "endDate", "deadline", "end"):
            if key in entry:
                deadline = _parse_datetime(entry.get(key))
                if deadline is not None:
                    break
        if deadline is not None and deadline <= now:
            continue
        if deadline is None and status not in _OPEN_STATUSES:
            continue

        prize_val = 0.0
        prize_hint = ""
        for key in ("prize_pool", "prizePool", "total_rewards", "rewards", "bounty", "max_reward", "prize", "amount"):
            if key in entry:
                prize_val, prize_hint = _parse_prize_amount(entry.get(key))
                if prize_val > 0:
                    break
        if prize_val <= 0:
            continue

        title = str(entry.get("title") or entry.get("name") or entry.get("project") or "").strip()
        if not title:
            continue
        cid = str(entry.get("id") or entry.get("slug") or title).strip()
        url = str(entry.get("url") or entry.get("html_url") or entry.get("link") or entry.get("contest_url") or "").strip()
        desc = str(entry.get("short_description") or entry.get("description") or entry.get("summary") or "").strip()
        raw_tags = entry.get("tags") or entry.get("languages") or entry.get("tech_stack") or []
        tags = [str(t).strip() for t in raw_tags if t] if isinstance(raw_tags, list) else []
        published_at = str(entry.get("starts_at") or entry.get("start_time") or entry.get("created_at") or "").strip()
        deadline_str = deadline.isoformat() if deadline else "open"
        text = f"[{plat.upper()} Audit] {title} | Prize: {prize_hint} | Ends: {deadline_str}"
        if desc:
            text = f"{text}\n\n{desc[:1000]}"

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key=f"rss:{plat}",
                external_id=f"{plat}:{cid}",
                title=title,
                text=text,
                body=desc,
                url=url,
                published_at=published_at,
                author=plat,
                contact=url,
                chat_title=f"{plat.capitalize()} Audit Contests",
                tags=tags,
                budget_hint=prize_hint,
                is_crypto_hint=True,
            )
        )
    return items


class SecurityBountiesFetcher:
    """Async HTTP fetcher with ETag/304 caching and rate limiting for crypto security bounties."""

    def __init__(
        self,
        *,
        github_token: str = "",
        min_interval_sec: float = 1.0,
        timeout_sec: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._github_token = github_token.strip()
        self._min_interval_sec = max(0.0, float(min_interval_sec))
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=timeout_sec, follow_redirects=True)
        self._etags: dict[str, str] = {}
        self._cache: dict[str, list[ExternalItem]] = {}
        self._last_request_at: float = 0.0
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> SecurityBountiesFetcher:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _get_json(self, url: str, *, use_github_auth: bool = False) -> Any | None:
        safe_url = _validate_http_url(url)
        async with self._lock:
            elapsed = time.monotonic() - self._last_request_at
            if elapsed < self._min_interval_sec:
                await asyncio.sleep(self._min_interval_sec - elapsed)
            headers: dict[str, str] = {"Accept": "application/json"}
            if use_github_auth and self._github_token:
                headers["Authorization"] = f"Bearer {self._github_token}"
            if safe_url in self._etags:
                headers["If-None-Match"] = self._etags[safe_url]
            resp = await self._client.get(safe_url, headers=headers)
            self._last_request_at = time.monotonic()

        if resp.status_code == 304:
            return None
        if resp.status_code in (429, 403):
            retry_after = resp.headers.get("Retry-After")
            if retry_after and retry_after.isdigit():
                await asyncio.sleep(min(float(retry_after), 10.0))
            resp.raise_for_status()
        resp.raise_for_status()
        content_length = resp.headers.get("Content-Length")
        if content_length and content_length.isdigit() and int(content_length) >= MAX_RESPONSE_BYTES:
            raise ValueError(f"Response exceeds maximum allowed size ({MAX_RESPONSE_BYTES - 1} bytes)")
        raw_content = getattr(resp, "content", None)
        if isinstance(raw_content, (bytes, bytearray)) and len(raw_content) >= MAX_RESPONSE_BYTES:
            raise ValueError(f"Response exceeds maximum allowed size ({MAX_RESPONSE_BYTES - 1} bytes)")
        etag = resp.headers.get("ETag")
        if etag:
            self._etags[safe_url] = etag
        return resp.json()

    async def fetch_ton_bounties(
        self,
        *,
        url: str = TON_BOUNTIES_API_URL,
        limit: int = 25,
    ) -> list[ExternalItem]:
        payload = await self._get_json(url, use_github_auth=True)
        if payload is None:
            return list(self._cache.get(url, []))
        items = parse_ton_bounties_issues(payload if isinstance(payload, list) else [], limit=limit)
        self._cache[url] = items
        return list(items)

    async def fetch_audit_contests(
        self,
        url: str,
        *,
        platform: str = "sherlock",
        limit: int = 15,
    ) -> list[ExternalItem]:
        payload = await self._get_json(url, use_github_auth=False)
        if payload is None:
            return list(self._cache.get(url, []))
        items = parse_audit_contests_json(payload, platform=platform, limit=limit)
        self._cache[url] = items
        return list(items)

    async def fetch_all(
        self,
        *,
        contest_feeds: Sequence[tuple[str, str]] = (),
        limit_ton: int = 25,
        limit_contests: int = 15,
    ) -> list[ExternalItem]:
        results = await self.fetch_ton_bounties(limit=limit_ton)
        for platform, feed_url in contest_feeds:
            results.extend(await self.fetch_audit_contests(feed_url, platform=platform, limit=limit_contests))
        return results
