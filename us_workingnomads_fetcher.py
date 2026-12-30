"""Live JSON API fetcher for Working Nomads remote jobs (US / Worldwide / APAC non-crypto radar)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import html
import json
import logging
import re
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from contracts import ExternalFetchResult, ExternalItem, SOURCE_RSS

try:
    import aiohttp  # type: ignore
except ImportError:  # pragma: no cover
    aiohttp = None  # type: ignore

logger = logging.getLogger(__name__)

WORKINGNOMADS_API_URL: str = "https://www.workingnomads.com/api/exposed_jobs/"
SOURCE_KEY_WORKINGNOMADS: str = "us_workingnomads"
MAX_RESPONSE_BYTES: int = 4 * 1024 * 1024  # 4 MB bounded read

_HTML_BLOCK_RE = re.compile(r"<(?:br\s*/?|/?(?:p|div|li|ul|ol|h[1-6]|tr|section|article))\b[^>]*>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")

_ELIGIBLE_LOCATION_RE = re.compile(
    r"\b(?:anywhere|worldwide|global|apac|asia|kazakhstan|eurasia|international|all\s+regions)\b",
    re.IGNORECASE,
)
_REMOTE_ONLY_RE = re.compile(r"^(?:remote(?:\s+only)?|work\s+from\s+anywhere)$", re.IGNORECASE)
_RESTRICTED_LOCATION_RE = re.compile(
    r"\b(?:us|usa|u\.s\.|u\.s\.a\.|united\s+states|uk|u\.k\.|united\s+kingdom|europe|eu|emea|"
    r"americas|north\s+america|south\s+america|latam|canada|australia|nz|new\s+zealand|"
    r"germany|france|spain|poland|brazil|india|africa|only)\b",
    re.IGNORECASE,
)

_CRYPTO_RE = re.compile(
    r"\b(?:crypto|cryptocurrency|web3|blockchain|defi|nft|nfts|solidity|ethereum|solana|"
    r"bitcoin|btc|usdt|usdc|tokenomics|smart\s+contracts?|dao|dapp|dex|cex|metaverse|"
    r"zkp|zero[- ]knowledge|toncoin|binance|coinbase)\b",
    re.IGNORECASE,
)


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value))
    return _MULTI_SPACE_RE.sub(" ", text).strip()


def _strip_html(raw: Any) -> str:
    if raw is None:
        return ""
    text = str(raw)
    text = _HTML_BLOCK_RE.sub("\n", text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    return _MULTI_NEWLINE_RE.sub("\n\n", cleaned).strip()


def _parse_pub_date(raw: Any) -> tuple[datetime | None, str]:
    text = str(raw or "").strip()
    if not text:
        return None, ""
    iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt_utc = dt.astimezone(timezone.utc)
        return dt_utc, dt_utc.isoformat()
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(text)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            dt_utc = dt.astimezone(timezone.utc)
            return dt_utc, dt_utc.isoformat()
    except (TypeError, ValueError):
        pass
    return None, text


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported or invalid URL scheme for Working Nomads API: {parsed.scheme!r}")
    return url


def is_workingnomads_location_eligible(location: str) -> bool:
    """Return True if Working Nomads location allows Anywhere/Worldwide/Global/APAC/Asia."""
    loc = _clean_text(location)
    if not loc:
        return True
    if _ELIGIBLE_LOCATION_RE.search(loc):
        return True
    if _REMOTE_ONLY_RE.match(loc):
        return True
    if _RESTRICTED_LOCATION_RE.search(loc):
        return False
    return False


def parse_workingnomads_payload(
    data: list[Any],
    *,
    limit: int = 50,
    max_age_hours: int = 168,
    worldwide_only: bool = True,
    exclude_crypto: bool = True,
) -> list[ExternalItem]:
    """Parse Working Nomads exposed_jobs JSON list into normalized ExternalItem records."""
    if not isinstance(data, list) or limit <= 0:
        return []

    now_utc = datetime.now(timezone.utc)
    items: list[ExternalItem] = []
    seen_ids: set[str] = set()

    for raw_entry in data:
        if len(items) >= limit:
            break
        if not isinstance(raw_entry, dict):
            continue

        title = _clean_text(raw_entry.get("title"))
        url = str(raw_entry.get("url") or "").strip()
        if not title or not url:
            continue

        location = _clean_text(raw_entry.get("location"))
        if worldwide_only and not is_workingnomads_location_eligible(location):
            continue

        pub_dt, published_at = _parse_pub_date(raw_entry.get("pub_date"))
        if max_age_hours > 0 and pub_dt is not None:
            age_hours = (now_utc - pub_dt).total_seconds() / 3600.0
            if age_hours > max_age_hours:
                continue

        company = _clean_text(raw_entry.get("company_name"))
        category = _clean_text(raw_entry.get("category_name"))
        description = _strip_html(raw_entry.get("description"))

        raw_tags = raw_entry.get("tags")
        if isinstance(raw_tags, list):
            tags = [_clean_text(t) for t in raw_tags if _clean_text(t)]
        else:
            tags = [_clean_text(t) for t in str(raw_tags or "").split(",") if _clean_text(t)]

        if exclude_crypto:
            crypto_haystack = " ".join([title, category, " ".join(tags), description[:1500]])
            if _CRYPTO_RE.search(crypto_haystack):
                continue

        external_id = url
        if external_id in seen_ids:
            continue
        seen_ids.add(external_id)

        header_parts: list[str] = [title]
        if company:
            header_parts.append(f"Company: {company}")
        if location:
            header_parts.append(f"Location: {location}")
        if category:
            header_parts.append(f"Category: {category}")
        if tags:
            header_parts.append(f"Tags: {', '.join(tags[:10])}")
        header = "\n".join(header_parts)
        full_text = f"{header}\n\n{description}" if description else header

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key=SOURCE_KEY_WORKINGNOMADS,
                external_id=external_id,
                title=title,
                text=full_text[:4000],
                body=description[:4000],
                url=url,
                published_at=published_at,
                author=company,
                contact="",
                chat_title="Working Nomads",
                flair=category,
                tags=tags,
                budget_hint="",
                is_crypto_hint=False,
            )
        )

    return items


class USWorkingNomadsFetcher:
    """Async fetcher for Working Nomads exposed_jobs JSON API."""

    def __init__(
        self,
        *,
        api_url: str = WORKINGNOMADS_API_URL,
        timeout: float = 15.0,
        user_agent: str = "tg-scout-us-radar/4.0",
    ) -> None:
        self.api_url = (api_url or WORKINGNOMADS_API_URL).strip()
        self.timeout = max(1.0, float(timeout))
        self.user_agent = (user_agent or "tg-scout-us-radar/4.0").strip()

    async def _download_json_bytes(self) -> bytes:
        url = _validate_http_url(self.api_url)
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }
        if aiohttp is not None:
            client_timeout = aiohttp.ClientTimeout(total=self.timeout)
            async with aiohttp.ClientSession(timeout=client_timeout, headers=headers) as session:
                async with session.get(url) as resp:
                    if resp.status >= 400:
                        raise RuntimeError(f"HTTP {resp.status} from Working Nomads API")
                    buf = bytearray()
                    async for chunk in resp.content.iter_chunked(65536):
                        buf.extend(chunk)
                        if len(buf) > MAX_RESPONSE_BYTES:
                            raise ValueError("Working Nomads response exceeded 4MB limit")
                    return bytes(buf)

        def _sync_fetch() -> bytes:
            safe_url = _validate_http_url(url)
            req = urllib.request.Request(safe_url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                status = getattr(resp, "status", 200)
                if status >= 400:
                    raise RuntimeError(f"HTTP {status} from Working Nomads API")
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise ValueError("Working Nomads response exceeded 4MB limit")
                return raw

        return await asyncio.to_thread(_sync_fetch)

    async def fetch(
        self,
        *,
        limit: int = 50,
        max_age_hours: int = 168,
        worldwide_only: bool = True,
    ) -> ExternalFetchResult:
        """Fetch and parse Working Nomads jobs without raising unhandled exceptions."""
        try:
            raw_bytes = await self._download_json_bytes()
            payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            if not isinstance(payload, list):
                return ExternalFetchResult(
                    source_type=SOURCE_RSS,
                    target=SOURCE_KEY_WORKINGNOMADS,
                    items=[],
                    error=f"Unexpected JSON root type: {type(payload).__name__}",
                )
            items = parse_workingnomads_payload(
                payload,
                limit=limit,
                max_age_hours=max_age_hours,
                worldwide_only=worldwide_only,
                exclude_crypto=True,
            )
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=SOURCE_KEY_WORKINGNOMADS,
                items=items,
                error="",
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Working Nomads fetch failed: %s", exc)
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=SOURCE_KEY_WORKINGNOMADS,
                items=[],
                error=str(exc),
            )
