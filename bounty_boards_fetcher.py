"""Async public JSON board fetchers for RemoteOK and Remotive (zero API keys required)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import html
import json
import logging
import re
import time
from typing import Any, Sequence
import urllib.parse

import aiohttp

from contracts import BotConfig, ExternalFetchResult, ExternalItem, SOURCE_RSS

logger = logging.getLogger(__name__)

REMOTEOK_API_URL: str = "https://remoteok.com/api?tag=dev"
REMOTIVE_API_URL: str = "https://remotive.com/api/remote-jobs?category=software-dev&limit=25"
MAX_RESPONSE_BYTES: int = 6 * 1024 * 1024 + 1
DEFAULT_REQUEST_TIMEOUT_SEC: float = 20.0
DEFAULT_USER_AGENT: str = "tg-scout-radar/2.0 (+https://github.com/tg-scout)"

_HTML_BLOCK_RE = re.compile(r"</?(?:p|div|br|li|ul|ol|h[1-6]|tr|blockquote)[^>]*>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")

_US_ONLY_W2_RE = re.compile(
    r"\b(?:"
    r"w-?2(?:\s+only|\s+employee)?|"
    r"us(?:a)?[-\s]+only|"
    r"united\s+states\s+only|"
    r"must\s+be\s+(?:located|based)\s+in\s+(?:the\s+)?(?:us|usa|united\s+states)|"
    r"us\s+(?:citizens?|work\s+authorization)\s+only|"
    r"no\s+(?:c2c|corp-to-corp)"
    r")\b",
    re.IGNORECASE,
)
_REGION_LOCK_RE = re.compile(
    r"\b(?:"
    r"usa\s+only|us\s+only|united\s+states\s+only|"
    r"eu\s+only|europe\s+only|uk\s+only|canada\s+only|"
    r"apac\s+only|latam\s+only|americas\s+only|emea\s+only|"
    r"germany\s+only|australia\s+only|india\s+only"
    r")\b",
    re.IGNORECASE,
)
_WORLDWIDE_RE = re.compile(r"\b(?:worldwide|anywhere|global|remote\s+anywhere)\b", re.IGNORECASE)

_REMOTEOK_TARGET_RE = re.compile(
    r"\b(?:"
    r"contract|contractor|freelance|freelancer|bounty|bounties|"
    r"crypto|cryptocurrency|web3|defi|blockchain|solidity|smart\s+contract|"
    r"ton|solana|ethereum|bitcoin|btc|eth|usdt|usdc|"
    r"bot|bots|telegram|python|golang|go|android|kotlin|security|pentest|audit|rust"
    r")\b",
    re.IGNORECASE,
)
_FREELANCE_OR_CONTRACT_RE = re.compile(
    r"\b(?:freelance|freelancer|contract|contractor|bounty|bounties)\b",
    re.IGNORECASE,
)
_CONTRACT_OR_CRYPTO_RE = re.compile(
    r"\b(?:"
    r"freelance|freelancer|contract|contractor|bounty|bounties|"
    r"crypto|cryptocurrency|web3|defi|blockchain|solidity|smart\s+contract|"
    r"ton|solana|ethereum|usdt|usdc|btc"
    r")\b",
    re.IGNORECASE,
)
_CRYPTO_HINT_RE = re.compile(
    r"\b(?:"
    r"crypto|cryptocurrency|web3|defi|blockchain|solidity|smart\s+contract|"
    r"bounty|bounties|ton|solana|ethereum|bitcoin|btc|eth|usdt|usdc|dao|nft|token"
    r")\b",
    re.IGNORECASE,
)


def is_json_board_url(url: str) -> bool:
    """Return True if the URL points to a supported JSON job/bounty board API."""
    raw = (url or "").strip()
    if not raw:
        return False
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = (parsed.path or "").rstrip("/").lower()
    if host == "remoteok.com" and path == "/api":
        return True
    if host == "remotive.com" and path == "/api/remote-jobs":
        return True
    return False


def _strip_html(raw_html: str, *, max_chars: int = 4000) -> str:
    if not raw_html:
        return ""
    text = _HTML_BLOCK_RE.sub("\n", raw_html)
    text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    cleaned = _MULTI_NL_RE.sub("\n\n", cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip() + "..."
    return cleaned


def _normalize_iso_timestamp(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)):
        try:
            dt = datetime.fromtimestamp(float(value), tz=timezone.utc)
            return dt.isoformat()
        except (OSError, OverflowError, ValueError):
            return ""
    raw = str(value).strip()
    if not raw:
        return ""
    if raw.isdigit():
        try:
            dt = datetime.fromtimestamp(int(raw), tz=timezone.utc)
            return dt.isoformat()
        except (OSError, OverflowError, ValueError):
            return ""
    candidate = raw.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except ValueError:
        return raw


def _normalize_tags(raw_tags: Any) -> list[str]:
    if not isinstance(raw_tags, list):
        return []
    tags: list[str] = []
    seen: set[str] = set()
    for tag in raw_tags:
        cleaned = str(tag or "").strip().lower()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            tags.append(cleaned)
    return tags


def _format_remoteok_salary(item: dict[str, Any]) -> str:
    s_min = item.get("salary_min")
    s_max = item.get("salary_max")
    try:
        min_val = float(s_min) if s_min not in (None, "", 0, "0") else 0.0
    except (TypeError, ValueError):
        min_val = 0.0
    try:
        max_val = float(s_max) if s_max not in (None, "", 0, "0") else 0.0
    except (TypeError, ValueError):
        max_val = 0.0
    if min_val > 0 and max_val > 0:
        if int(min_val) == int(max_val):
            return f"${int(min_val):,}"
        return f"${int(min_val):,} - ${int(max_val):,}"
    if min_val > 0:
        return f"from ${int(min_val):,}"
    if max_val > 0:
        return f"up to ${int(max_val):,}"
    return ""


def parse_remoteok_json(payload: Any, *, limit: int = 25) -> list[ExternalItem]:
    """Parse RemoteOK `/api?tag=dev` JSON array into normalized ExternalItem records."""
    if not isinstance(payload, list) or limit <= 0:
        return []

    items: list[ExternalItem] = []
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        raw_id = entry.get("id")
        position = str(entry.get("position") or "").strip()
        if not raw_id or not position:
            # Index 0 in RemoteOK API is a legal/metadata object without id/position.
            continue

        company = str(entry.get("company") or "").strip()
        location = str(entry.get("location") or "").strip()
        tags = _normalize_tags(entry.get("tags"))
        body = _strip_html(str(entry.get("description") or ""))

        combined = " ".join(part for part in (position, location, " ".join(tags), body) if part)
        is_contract_or_crypto = bool(_CONTRACT_OR_CRYPTO_RE.search(combined))
        if _US_ONLY_W2_RE.search(combined) and not is_contract_or_crypto:
            continue
        if _REGION_LOCK_RE.search(location) and not _WORLDWIDE_RE.search(location) and not is_contract_or_crypto:
            continue
        if not _REMOTEOK_TARGET_RE.search(combined):
            continue

        item_id = str(raw_id).strip()
        url = str(entry.get("url") or entry.get("apply_url") or "").strip()
        if not url:
            url = f"https://remoteok.com/remote-jobs/{item_id}"
        elif url.startswith("/"):
            url = f"https://remoteok.com{url}"

        published_at = _normalize_iso_timestamp(entry.get("date") or entry.get("epoch"))
        budget_hint = _format_remoteok_salary(entry)
        is_crypto_hint = bool(_CRYPTO_HINT_RE.search(combined))

        meta_parts: list[str] = []
        if company:
            meta_parts.append(f"Company: {company}")
        if location:
            meta_parts.append(f"Location: {location}")
        if budget_hint:
            meta_parts.append(f"Budget: {budget_hint}")
        if tags:
            meta_parts.append(f"Tags: {', '.join(tags[:10])}")
        meta_line = " | ".join(meta_parts)

        text_parts = [position]
        if meta_line:
            text_parts.append(meta_line)
        if body:
            text_parts.append(body)
        full_text = "\n\n".join(text_parts)

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key="rss:remoteok",
                external_id=f"remoteok:{item_id}",
                title=position,
                text=full_text,
                body=body,
                url=url,
                published_at=published_at,
                author=company,
                chat_title="RemoteOK",
                tags=tags,
                budget_hint=budget_hint,
                is_crypto_hint=is_crypto_hint,
            )
        )
        if len(items) >= limit:
            break

    return items


def parse_remotive_json(payload: Any, *, limit: int = 25) -> list[ExternalItem]:
    """Parse Remotive `/api/remote-jobs` JSON payload into normalized ExternalItem records."""
    if not isinstance(payload, dict) or limit <= 0:
        return []
    raw_jobs = payload.get("jobs")
    if not isinstance(raw_jobs, list):
        return []

    items: list[ExternalItem] = []
    for job in raw_jobs:
        if not isinstance(job, dict):
            continue
        raw_id = job.get("id")
        title = str(job.get("title") or "").strip()
        if not raw_id or not title:
            continue

        company = str(job.get("company_name") or "").strip()
        job_type = str(job.get("job_type") or "").strip().lower()
        location = str(job.get("candidate_required_location") or "").strip()
        salary = str(job.get("salary") or "").strip()
        tags = _normalize_tags(job.get("tags"))
        category = str(job.get("category") or "").strip()
        if category and category.lower() not in tags:
            tags.append(category.lower())
        body = _strip_html(str(job.get("description") or ""))

        combined = " ".join(part for part in (title, job_type, location, " ".join(tags), body) if part)
        is_freelance_or_contract = job_type in {"freelance", "contract", "contractor"} or bool(
            _FREELANCE_OR_CONTRACT_RE.search(combined)
        )
        is_crypto_or_web3 = bool(_CRYPTO_HINT_RE.search(combined))
        is_worldwide = bool(_WORLDWIDE_RE.search(location))
        is_region_locked = bool(_REGION_LOCK_RE.search(location)) or (
            bool(location)
            and not is_worldwide
            and not is_freelance_or_contract
            and not is_crypto_or_web3
        )

        if _US_ONLY_W2_RE.search(combined) and not is_freelance_or_contract:
            continue
        if is_region_locked and not is_worldwide:
            continue
        if not (is_freelance_or_contract or is_crypto_or_web3 or is_worldwide):
            continue

        job_id = str(raw_id).strip()
        url = str(job.get("url") or "").strip()
        if not url:
            url = f"https://remotive.com/remote-jobs/software-dev/{job_id}"
        published_at = _normalize_iso_timestamp(job.get("publication_date"))

        meta_parts: list[str] = []
        if company:
            meta_parts.append(f"Company: {company}")
        if job_type:
            meta_parts.append(f"Type: {job_type}")
        if location:
            meta_parts.append(f"Location: {location}")
        if salary:
            meta_parts.append(f"Salary: {salary}")
        if tags:
            meta_parts.append(f"Tags: {', '.join(tags[:10])}")
        meta_line = " | ".join(meta_parts)

        text_parts = [title]
        if meta_line:
            text_parts.append(meta_line)
        if body:
            text_parts.append(body)
        full_text = "\n\n".join(text_parts)

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key="rss:remotive",
                external_id=f"remotive:{job_id}",
                title=title,
                text=full_text,
                body=body,
                url=url,
                published_at=published_at,
                author=company,
                chat_title="Remotive",
                flair=job_type,
                tags=tags,
                budget_hint=salary,
                is_crypto_hint=is_crypto_or_web3,
            )
        )
        if len(items) >= limit:
            break

    return items


class JsonBoardFetcher:
    """Async fetcher for public RemoteOK and Remotive JSON APIs with caching and backoff."""

    REMOTEOK_URL: str = REMOTEOK_API_URL
    REMOTIVE_URL: str = REMOTIVE_API_URL
    MAX_BODY_BYTES: int = MAX_RESPONSE_BYTES

    def __init__(self, config: BotConfig, *, min_interval_sec: float = 1.5) -> None:
        self.config = config
        self._min_interval_sec = max(0.0, float(min_interval_sec))
        self._etag_cache: dict[str, str] = {}
        self._last_modified_cache: dict[str, str] = {}
        self._last_request_ts: float = 0.0
        self._rate_lock = asyncio.Lock()
        self._session: aiohttp.ClientSession | None = None
        self._owns_session: bool = False

    @staticmethod
    def is_json_board_url(url: str) -> bool:
        return is_json_board_url(url)

    async def _get_session(self, session: aiohttp.ClientSession | None = None) -> aiohttp.ClientSession:
        if session is not None:
            return session
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=DEFAULT_REQUEST_TIMEOUT_SEC)
            self._session = aiohttp.ClientSession(
                timeout=timeout,
                headers={"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"},
            )
            self._owns_session = True
        return self._session

    async def close(self) -> None:
        if self._owns_session and self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None
            self._owns_session = False

    async def __aenter__(self) -> "JsonBoardFetcher":
        await self._get_session()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    async def _throttle(self) -> None:
        if self._min_interval_sec <= 0:
            return
        async with self._rate_lock:
            now = time.monotonic()
            elapsed = now - self._last_request_ts
            if elapsed < self._min_interval_sec:
                await asyncio.sleep(self._min_interval_sec - elapsed)
            self._last_request_ts = time.monotonic()

    async def _read_limited_json(self, response: aiohttp.ClientResponse) -> Any:
        content_length = response.headers.get("Content-Length")
        if content_length:
            try:
                if int(content_length) > self.MAX_BODY_BYTES:
                    raise ValueError(
                        f"Response Content-Length {content_length} exceeds {self.MAX_BODY_BYTES} bytes limit"
                    )
            except ValueError as exc:
                if "exceeds" in str(exc):
                    raise

        chunks: list[bytes] = []
        total_bytes = 0
        async for chunk in response.content.iter_chunked(65536):
            total_bytes += len(chunk)
            if total_bytes > self.MAX_BODY_BYTES:
                raise ValueError(f"Response body exceeded {self.MAX_BODY_BYTES} bytes limit")
            chunks.append(chunk)

        raw_bytes = b"".join(chunks)
        return json.loads(raw_bytes.decode("utf-8", errors="replace"))

    async def _fetch_json_with_cache(
        self,
        url: str,
        *,
        session: aiohttp.ClientSession | None = None,
        max_retries: int = 2,
    ) -> tuple[Any, bool, str]:
        """Fetch JSON with ETag/If-Modified-Since caching and 429 backoff.

        Returns (payload, not_modified, error_message).
        """
        parsed_url = urllib.parse.urlsplit((url or "").strip())
        if parsed_url.scheme.lower() not in {"http", "https"} or not parsed_url.netloc:
            return None, False, f"Invalid URL scheme (expected http:// or https://): {url}"

        client = await self._get_session(session)
        headers: dict[str, str] = {
            "Accept": "application/json",
            "User-Agent": DEFAULT_USER_AGENT,
        }
        if url in self._etag_cache:
            headers["If-None-Match"] = self._etag_cache[url]
        if url in self._last_modified_cache:
            headers["If-Modified-Since"] = self._last_modified_cache[url]

        for attempt in range(max_retries + 1):
            await self._throttle()
            try:
                async with client.get(url, headers=headers) as resp:
                    if resp.status == 304:
                        return None, True, ""

                    if resp.status == 429:
                        if attempt >= max_retries:
                            return None, False, f"HTTP 429 Too Many Requests from {url}"
                        retry_after = resp.headers.get("Retry-After", "").strip()
                        delay = min(30.0, 1.5 * (2**attempt))
                        if retry_after:
                            try:
                                delay = max(0.5, min(30.0, float(retry_after)))
                            except ValueError:
                                pass
                        logger.warning("Rate limited (429) on %s, backing off %.1fs", url, delay)
                        await asyncio.sleep(delay)
                        continue

                    if resp.status >= 400:
                        return None, False, f"HTTP {resp.status} from {url}"

                    payload = await self._read_limited_json(resp)
                    etag = resp.headers.get("ETag")
                    if etag:
                        self._etag_cache[url] = etag
                    last_mod = resp.headers.get("Last-Modified")
                    if last_mod:
                        self._last_modified_cache[url] = last_mod
                    return payload, False, ""

            except (aiohttp.ClientError, asyncio.TimeoutError, json.JSONDecodeError, ValueError) as exc:
                return None, False, str(exc)
            except Exception as exc:  # pragma: no cover - defensive guard
                return None, False, f"Unexpected error fetching {url}: {exc}"

        return None, False, f"Failed to fetch {url} after retries"

    async def fetch_board(
        self,
        url: str,
        *,
        limit: int | None = None,
        session: aiohttp.ClientSession | None = None,
    ) -> ExternalFetchResult:
        """Fetch and parse either RemoteOK or Remotive JSON board URL."""
        target_url = (url or "").strip()
        if not is_json_board_url(target_url):
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=target_url,
                items=[],
                error=f"Unsupported JSON board URL: {target_url}",
            )

        effective_limit = self.config.rss_limit if limit is None else max(1, int(limit))
        payload, not_modified, error = await self._fetch_json_with_cache(target_url, session=session)
        if error:
            return ExternalFetchResult(source_type=SOURCE_RSS, target=target_url, items=[], error=error)
        if not_modified:
            return ExternalFetchResult(source_type=SOURCE_RSS, target=target_url, items=[], error="")

        host = (urllib.parse.urlsplit(target_url).hostname or "").lower().removeprefix("www.")
        if host == "remoteok.com":
            items = parse_remoteok_json(payload, limit=effective_limit)
        else:
            items = parse_remotive_json(payload, limit=effective_limit)

        return ExternalFetchResult(source_type=SOURCE_RSS, target=target_url, items=items, error="")

    async def fetch(
        self,
        session: aiohttp.ClientSession,
        target: str,
    ) -> ExternalFetchResult:
        """Adapter matching RSSFetcher.fetch(session, target) interface."""
        return await self.fetch_board(target, session=session)

    async def fetch_remoteok(
        self,
        *,
        url: str = REMOTEOK_API_URL,
        limit: int | None = None,
        session: aiohttp.ClientSession | None = None,
    ) -> ExternalFetchResult:
        """Fetch and parse RemoteOK dev listings."""
        return await self.fetch_board(url, limit=limit, session=session)

    async def fetch_remotive(
        self,
        *,
        url: str = REMOTIVE_API_URL,
        limit: int | None = None,
        session: aiohttp.ClientSession | None = None,
    ) -> ExternalFetchResult:
        """Fetch and parse Remotive software-dev listings."""
        return await self.fetch_board(url, limit=limit, session=session)

    async def fetch_all(
        self,
        urls: Sequence[str] | None = None,
        *,
        limit: int | None = None,
    ) -> list[ExternalFetchResult]:
        """Fetch all configured JSON boards sequentially/rate-limited."""
        targets = list(urls) if urls is not None else [self.REMOTEOK_URL, self.REMOTIVE_URL]
        results: list[ExternalFetchResult] = []
        for target in targets:
            results.append(await self.fetch_board(target, limit=limit))
        return results
