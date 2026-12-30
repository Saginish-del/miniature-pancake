"""RemoteOK live JSON API fetcher for USD freelance and remote software orders.

Integrates with https://remoteok.com/api adhering to radar deduplication,
worldwide location eligibility, HTML sanitization, salary normalization,
and crypto exclusion rules.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import html
import json
import logging
import re
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from contracts import ExternalFetchResult, ExternalItem

logger = logging.getLogger(__name__)

REMOTEOK_API_URL: str = "https://remoteok.com/api"
MAX_READ_BYTES: int = 8 * 1024 * 1024  # 8 MB bound
MAX_RESPONSE_BYTES: int = 6 * 1024 * 1024 + 1  # 6 MB + 1 byte overflow sentinel
DEFAULT_USER_AGENT: str = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)

_SCRIPT_STYLE_RE: re.Pattern[str] = re.compile(
    r"<(script|style)[^>]*>[\s\S]*?</\1>", re.IGNORECASE
)
_BLOCK_TAG_RE: re.Pattern[str] = re.compile(
    r"<(?:br|p|div|li|tr)[^>]*>", re.IGNORECASE
)
_HTML_TAG_RE: re.Pattern[str] = re.compile(r"<[^>]+>")
_HORIZONTAL_WS_RE: re.Pattern[str] = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE: re.Pattern[str] = re.compile(r"\n\s*\n+")
_TAG_CLEAN_RE: re.Pattern[str] = re.compile(r"[^\w\s-]")

_WORLDWIDE_KEYWORDS: frozenset[str] = frozenset(
    {
        "worldwide",
        "anywhere",
        "global",
        "everywhere",
        "all",
        "wfa",
        "remote",
        "work from anywhere",
        "worldwide remote",
    }
)

_EXCLUDED_LOCATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(us|usa|u\.s\.|u\.s\.a\.|united states|north america|na|eu|europe|uk|united kingdom|canada|latam|emea|apac|australia|germany|france|netherlands|brazil|india)\s+only\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(only\s+(?:in\s+)?(?:the\s+)?(us|usa|u\.s\.|united states|uk|eu|canada|north america))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(us\s+citizens?|us\s+residents?|us\s+based|eu\s+only|uk\s+only|north\s+america\s+only)\b",
        re.IGNORECASE,
    ),
)

_STRICT_RESTRICTED_LOCATIONS: frozenset[str] = frozenset(
    {
        "us",
        "usa",
        "u.s.",
        "u.s.a.",
        "united states",
        "united states of america",
        "north america",
        "north america only",
        "us only",
        "usa only",
        "eu",
        "europe",
        "eu only",
        "europe only",
        "uk",
        "united kingdom",
        "uk only",
        "canada",
        "canada only",
        "germany",
        "france",
        "australia",
        "india",
        "latam",
        "latam only",
        "emea",
        "emea only",
        "apac",
        "apac only",
    }
)

_US_STATE_SUFFIX_RE: re.Pattern[str] = re.compile(
    r",\s*(al|ak|az|ar|ca|co|ct|de|fl|ga|hi|id|il|in|ia|ks|ky|la|me|md|ma|mi|mn|ms|mo|mt|ne|nv|nh|nj|nm|ny|nc|nd|oh|ok|or|pa|ri|sc|sd|tn|tx|ut|vt|va|wa|wv|wi|wy)\b",
    re.IGNORECASE,
)

_CRYPTO_KEYWORDS: frozenset[str] = frozenset(
    {
        "crypto",
        "cryptocurrency",
        "web3",
        "defi",
        "blockchain",
        "solidity",
        "ethereum",
        "eth",
        "bitcoin",
        "btc",
        "nft",
        "smart contract",
        "smart contracts",
        "smart-contract",
        "smart-contracts",
        "token",
        "tokens",
        "tokenomics",
        "dao",
        "solana",
        "ton",
        "wallet",
        "rust/solana",
    }
)

_CRYPTO_TEXT_RE: re.Pattern[str] = re.compile(
    r"\b(crypto|cryptocurrency|web3|defi|blockchain|solidity|ethereum|bitcoin|nft|smart\s*contracts?|tokenomics|dao|solana)\b",
    re.IGNORECASE,
)


def is_remoteok_location_eligible(location: str) -> bool:
    """Determine whether a RemoteOK job location is open worldwide / not restricted to a single country.

    Returns True for empty, Worldwide, Anywhere, Global, Remote, etc.
    Returns False for 'US Only', 'USA', 'United States', 'North America Only', 'EU Only', 'UK', etc.
    """
    if not location:
        return True
    loc = location.strip().lower()
    if not loc:
        return True

    if loc in _WORLDWIDE_KEYWORDS:
        return True

    for pat in _EXCLUDED_LOCATION_PATTERNS:
        if pat.search(loc):
            return False

    if loc in _STRICT_RESTRICTED_LOCATIONS:
        return False

    if any(kw in loc for kw in ("worldwide", "anywhere", "global", "everywhere")):
        return True

    if _US_STATE_SUFFIX_RE.search(loc):
        return False

    if loc.startswith("remote"):
        tail = loc[6:].strip(" -/(),:;")
        if not tail:
            return True
        if any(kw in tail for kw in ("worldwide", "anywhere", "global")):
            return True
        for pat in _EXCLUDED_LOCATION_PATTERNS:
            if pat.search(tail):
                return False
        if tail in _STRICT_RESTRICTED_LOCATIONS:
            return False

    return False


def _clean_html(raw_html: str) -> str:
    """Strip HTML tags, decode entities, and normalize whitespace."""
    if not raw_html:
        return ""
    text = _SCRIPT_STYLE_RE.sub(" ", raw_html)
    text = _BLOCK_TAG_RE.sub("\n", text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = _HORIZONTAL_WS_RE.sub(" ", text)
    text = _MULTI_NEWLINE_RE.sub("\n\n", text)
    return text.strip()


def _format_remoteok_budget(salary_min: Any, salary_max: Any) -> str:
    """Format budget string as USD/yr or USD/hr from salary_min / salary_max."""
    try:
        s_min = float(salary_min) if salary_min is not None else 0.0
    except (ValueError, TypeError):
        s_min = 0.0
    try:
        s_max = float(salary_max) if salary_max is not None else 0.0
    except (ValueError, TypeError):
        s_max = 0.0

    if s_min <= 0 and s_max <= 0:
        return ""

    unit = "USD/yr" if (s_min >= 1000 or s_max >= 1000) else "USD/hr"

    if s_min > 0 and s_max > 0:
        if s_min == s_max:
            return f"${s_min:,.0f} {unit}"
        return f"${s_min:,.0f} - ${s_max:,.0f} {unit}"
    if s_min > 0:
        return f"From ${s_min:,.0f} {unit}"
    return f"Up to ${s_max:,.0f} {unit}"


def parse_remoteok_payload(
    data: list[Any],
    *,
    limit: int = 50,
    max_age_hours: int = 168,
    worldwide_only: bool = True,
    exclude_crypto: bool = True,
) -> list[ExternalItem]:
    """Parse verified RemoteOK JSON API payload into ExternalItem instances.

    RemoteOK returns a JSON list where index 0 is metadata/legal dict and
    subsequent dicts contain individual job entries.
    """
    if not isinstance(data, list):
        return []

    now_dt = datetime.now(timezone.utc)
    items: list[ExternalItem] = []

    for entry in data:
        if len(items) >= limit:
            break
        if not isinstance(entry, dict):
            continue

        position = str(entry.get("position") or "").strip()
        if not position:
            # Skip metadata/legal header dict or malformed row
            continue

        company = str(entry.get("company") or "").strip()
        raw_tags = entry.get("tags") or []
        if not isinstance(raw_tags, list):
            raw_tags = [str(raw_tags)]
        tags_clean = [str(t).strip().lower() for t in raw_tags if str(t).strip()]

        # Crypto filtering
        if exclude_crypto:
            if any(t in _CRYPTO_KEYWORDS for t in tags_clean):
                continue
            if _CRYPTO_TEXT_RE.search(position):
                continue

        # Location eligibility check
        location = str(entry.get("location") or "").strip()
        if worldwide_only and not is_remoteok_location_eligible(location):
            continue

        # Publication time & age filter
        epoch = entry.get("epoch")
        item_dt: datetime | None = None
        published_at = ""

        if isinstance(epoch, (int, float)) and epoch > 0:
            try:
                item_dt = datetime.fromtimestamp(epoch, tz=timezone.utc)
                published_at = item_dt.isoformat()
            except (ValueError, OSError, OverflowError):
                item_dt = None

        if item_dt is None:
            raw_date = entry.get("date")
            if isinstance(raw_date, str) and raw_date.strip():
                date_str = raw_date.strip().replace("Z", "+00:00")
                try:
                    item_dt = datetime.fromisoformat(date_str)
                    if item_dt.tzinfo is None:
                        item_dt = item_dt.replace(tzinfo=timezone.utc)
                    published_at = item_dt.isoformat()
                except ValueError:
                    item_dt = None

        if item_dt is not None and max_age_hours > 0:
            age_hours = (now_dt - item_dt).total_seconds() / 3600.0
            if age_hours > max_age_hours:
                continue

        job_id = str(entry.get("id") or "").strip()
        slug = str(entry.get("slug") or "").strip()
        external_id = f"remoteok:{job_id or slug or position}"

        url = str(entry.get("url") or "").strip()
        apply_url = str(entry.get("apply_url") or "").strip()
        if url and not url.startswith(("http://", "https://")):
            url = f"https://remoteok.com{url}"
        if not url:
            url = apply_url or f"https://remoteok.com/remote-jobs/{job_id or slug}"

        raw_desc = str(entry.get("description") or "")
        body = _clean_html(raw_desc)[:3500].strip()

        budget_hint = _format_remoteok_budget(
            entry.get("salary_min"),
            entry.get("salary_max"),
        )

        item_tags = ["us_usd_source"]
        if is_remoteok_location_eligible(location):
            item_tags.append("worldwide_remote")

        is_contract = (
            any("contract" in t or "freelance" in t for t in tags_clean)
            or "contract" in position.lower()
            or "freelance" in position.lower()
        )
        if is_contract:
            item_tags.append("contract")

        for t in tags_clean:
            clean_t = _TAG_CLEAN_RE.sub("", t).strip()
            if clean_t and clean_t not in item_tags:
                item_tags.append(clean_t)

        title = f"{position} at {company}" if company else position
        chat_title = f"RemoteOK ({company})" if company else "RemoteOK"

        text_parts = [
            f"Title: {title}",
            f"Company: {company}" if company else "",
            f"Location: {location}" if location else "Location: Worldwide Remote",
            f"Salary: {budget_hint}" if budget_hint else "",
            f"Tags: {', '.join(item_tags)}",
            f"URL: {url}",
            f"Apply: {apply_url}" if apply_url and apply_url != url else "",
            f"\n{body[:2500]}",
        ]
        text = "\n".join(p for p in text_parts if p).strip()

        item = ExternalItem(
            source_type="rss",
            source_key="us_remoteok",
            external_id=external_id,
            title=title,
            text=text,
            body=body,
            url=url,
            published_at=published_at,
            author=company,
            contact=apply_url or url,
            chat_title=chat_title,
            flair="",
            tags=item_tags,
            budget_hint=budget_hint,
            is_crypto_hint=False,
        )
        items.append(item)

    return items


class USRemoteOKFetcher:
    """Async live fetcher for RemoteOK API with bound HTTP reading and fallback caching."""

    def __init__(  # type: ignore[no-any-unimported]
        self,
        cache: Any = None,
        timeout: float = 15.0,
        user_agent: str | None = None,
        api_url: str = REMOTEOK_API_URL,
    ) -> None:
        self.cache = cache
        self.timeout = float(timeout)
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.api_url = api_url

    def _fetch_sync(self) -> bytes:
        parsed = urllib.parse.urlparse(self.api_url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Unsupported or invalid RemoteOK URL scheme: {self.api_url!r}")
        req = urllib.request.Request(
            self.api_url,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = resp.read(MAX_RESPONSE_BYTES)
            if len(data) >= MAX_RESPONSE_BYTES:
                raise ValueError(
                    f"RemoteOK response exceeded maximum allowed size ({MAX_RESPONSE_BYTES - 1} bytes)"
                )
            return data

    async def fetch(
        self,
        *,
        limit: int = 50,
        max_age_hours: int = 168,
        worldwide_only: bool = True,
        exclude_crypto: bool = True,
    ) -> ExternalFetchResult:
        """Fetch and parse live RemoteOK job offerings."""
        try:
            raw_bytes = await asyncio.to_thread(self._fetch_sync)
            raw_text = raw_bytes.decode("utf-8", errors="replace")
            payload = json.loads(raw_text)
            if not isinstance(payload, list):
                return ExternalFetchResult(
                    source_type="rss",
                    target=self.api_url,
                    items=[],
                    error=f"Unexpected RemoteOK root payload type: {type(payload).__name__}",
                )

            items = parse_remoteok_payload(
                payload,
                limit=limit,
                max_age_hours=max_age_hours,
                worldwide_only=worldwide_only,
                exclude_crypto=exclude_crypto,
            )
            return ExternalFetchResult(
                source_type="rss",
                target=self.api_url,
                items=items,
                error="",
            )
        except Exception as exc:
            logger.warning("Failed to fetch RemoteOK jobs from %s: %s", self.api_url, exc)
            return ExternalFetchResult(
                source_type="rss",
                target=self.api_url,
                items=[],
                error=str(exc),
            )
