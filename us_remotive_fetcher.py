from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta
import html
import json
import logging
import re
import urllib.parse
import urllib.request
from typing import Any

from contracts import ExternalItem, ExternalFetchResult, SOURCE_RSS

logger = logging.getLogger(__name__)

REMOTIVE_API_URL = "https://remotive.com/api/remote-jobs"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024 + 1

_EXCLUSIVE_COUNTRY_PATTERNS = (
    re.compile(r"\buk only\b"),
    re.compile(r"\bcanada only\b"),
    re.compile(r"\bgermany only\b"),
    re.compile(r"\busa only\b"),
    re.compile(r"\bus only\b"),
    re.compile(r"\bunited states only\b"),
    re.compile(r"\buke only\b"),
    re.compile(r"\bfrance only\b"),
    re.compile(r"\baustralia only\b"),
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_EMAIL_RE = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")
_TME_URL_RE = re.compile(r"https?://(?:t\.me|telegram\.me)/\w+")
_HTTP_URL_RE = re.compile(r"https?://\S+")


def is_location_worldwide_eligible(location: str) -> bool:
    """Check if location allows worldwide / remote / international access or is empty.

    Returns True for Worldwide, Anywhere, Global, EMEA/APAC/Americas, International, empty.
    Returns False for USA-only / US-only / UK-only / Europe-only / Americas-only without worldwide.
    """
    if not location or not str(location).strip():
        return True
    loc_lower = str(location).lower().strip()

    strict_us_single = {"us", "usa", "united states", "united states of america"}
    if loc_lower in strict_us_single:
        return False

    us_only_phrases = [
        "us only",
        "usa only",
        "united states only",
        "united states residents",
        "us citizen",
        "us resident",
        "usa resident",
        "only in the us",
        "only in usa",
        "must be based in us",
        "must reside in us",
    ]
    for phrase in us_only_phrases:
        if phrase in loc_lower:
            return False

    positive_indicators = [
        "worldwide",
        "anywhere",
        "global",
        "emea",
        "apac",
        "americas",
        "international",
        "remote",
        "flexible",
        "any location",
        "all regions",
        "everywhere",
    ]
    for pos in positive_indicators:
        if pos in loc_lower:
            return True

    for pat in _EXCLUSIVE_COUNTRY_PATTERNS:
        if pat.search(loc_lower):
            if not any(w in loc_lower for w in ["worldwide", "anywhere", "global", "international", "remote"]):
                return False

    return True


def strip_html_and_decode(text: str) -> str:
    """Strip HTML tags cleanly and decode HTML entities."""
    if not text:
        return ""
    no_tags = _HTML_TAG_RE.sub(" ", str(text))
    decoded = html.unescape(no_tags)
    cleaned = _WHITESPACE_RE.sub(" ", decoded).strip()
    return cleaned


def extract_contact_from_text(text: str, default_url: str = "") -> str:
    """Extract direct contact (email or direct url/t.me) from description if present."""
    if not text:
        return default_url or "не указан"
    email_match = _EMAIL_RE.search(text)
    if email_match:
        return email_match.group(0)
    tme_match = _TME_URL_RE.search(text)
    if tme_match:
        return tme_match.group(0)
    apply_url_match = _HTTP_URL_RE.search(text)
    if apply_url_match:
        return apply_url_match.group(0)
    return default_url or "не указан"


def parse_remotive_payload(
    data: dict[str, Any] | list[Any],
    *,
    limit: int = 50,
    max_age_hours: int = 168,
    worldwide_only: bool = True,
    contract_boost: bool = True,
) -> list[ExternalItem]:
    """Parse Remotive API response dictionary or job list into ExternalItem records."""
    items: list[ExternalItem] = []
    if not isinstance(data, dict):
        if isinstance(data, list):
            jobs = data
        else:
            return items
    else:
        jobs = data.get("jobs", [])

    if not isinstance(jobs, list):
        return items

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=max_age_hours)

    count = 0
    for job in jobs:
        if count >= limit:
            break
        if not isinstance(job, dict):
            continue

        job_id = job.get("id")
        if job_id is None:
            continue
        external_id = f"remotive:{job_id}"
        title = str(job.get("title", "")).strip()
        company = str(job.get("company_name", "")).strip()
        url = str(job.get("url", "")).strip()
        category = str(job.get("category", "")).strip()
        raw_tags = job.get("tags", [])
        if isinstance(raw_tags, list):
            tags = [str(t).strip() for t in raw_tags if t]
        else:
            tags = []

        job_type = str(job.get("job_type", "")).strip()
        location = str(job.get("candidate_required_location", "")).strip()
        salary = str(job.get("salary", "")).strip()
        raw_desc = str(job.get("description", ""))
        pub_date_str = str(job.get("publication_date", "")).strip()

        if worldwide_only and not is_location_worldwide_eligible(location):
            continue

        published_at = ""
        if pub_date_str:
            try:
                dt = datetime.fromisoformat(pub_date_str.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                published_at = dt.isoformat()
                if dt < cutoff:
                    continue
            except (ValueError, TypeError):
                published_at = pub_date_str

        clean_desc = strip_html_and_decode(raw_desc)
        body = clean_desc[:3500]

        contact = extract_contact_from_text(raw_desc, url)

        item_tags = list(tags)
        if category and category not in item_tags:
            item_tags.append(category)
        if job_type and job_type not in item_tags:
            item_tags.append(job_type)
        if location and location not in item_tags:
            item_tags.append(f"loc:{location}")

        item_tags.append("us_usd_source")
        if worldwide_only or is_location_worldwide_eligible(location):
            item_tags.append("worldwide_remote")

        jt_lower = job_type.lower()
        if "contract" in jt_lower or "freelance" in jt_lower or "bounty" in jt_lower:
            item_tags.append("contract")
        elif contract_boost:
            item_tags.append("contract")

        header_parts = []
        if title:
            header_parts.append(f"Title: {title}")
        if company:
            header_parts.append(f"Company: {company}")
        if location:
            header_parts.append(f"Location: {location}")
        if job_type:
            header_parts.append(f"Type: {job_type}")
        if salary:
            header_parts.append(f"Salary: {salary}")

        header_str = " | ".join(header_parts)
        text_content = f"{header_str}\n\n{body}" if header_str else body

        budget_hint = salary if salary else ""

        text_lower = (title + " " + body + " " + salary).lower()
        is_crypto = any(
            token in text_lower
            for token in ["crypto", "usdt", "usdc", "bitcoin", "btc", "eth", "solana", "ton", "web3"]
        )

        item = ExternalItem(
            source_type=SOURCE_RSS,
            source_key="us_remotive",
            external_id=external_id,
            title=f"{company}: {title}" if company else title,
            text=text_content,
            body=body,
            url=url,
            published_at=published_at,
            author=company,
            contact=contact,
            chat_title=f"Remotive ({category or 'Software Dev'})",
            flair=job_type,
            tags=item_tags,
            budget_hint=budget_hint,
            is_crypto_hint=is_crypto,
        )
        items.append(item)
        count += 1

    return items


class USRemotiveFetcher:
    """Live JSON API fetcher for Remotive remote jobs."""

    def __init__(
        self,
        *,
        api_url: str = REMOTIVE_API_URL,
        timeout: float = 15.0,
        user_agent: str = "tg-scout-us-radar/4.0",
    ) -> None:
        self.api_url = api_url
        self.timeout = float(timeout)
        self.user_agent = user_agent

    async def fetch(
        self,
        *,
        category: str = "",
        search: str = "",
        limit: int = 50,
        max_age_hours: int = 168,
        worldwide_only: bool = True,
    ) -> ExternalFetchResult:
        params: dict[str, str] = {}
        if category:
            params["category"] = category
        if search:
            params["search"] = search

        url = self.api_url
        if params:
            query_str = urllib.parse.urlencode(params)
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}{query_str}"

        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }

        loop = asyncio.get_running_loop()
        try:
            items = await loop.run_in_executor(
                None,
                self._fetch_sync,
                url,
                headers,
                limit,
                max_age_hours,
                worldwide_only,
            )
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target="remotive",
                items=items,
                error="",
            )
        except Exception as exc:
            logger.error("Error fetching from Remotive API %s: %s", url, exc)
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target="remotive",
                items=[],
                error=str(exc),
            )

    def _fetch_sync(
        self,
        url: str,
        headers: dict[str, str],
        limit: int,
        max_age_hours: int,
        worldwide_only: bool,
    ) -> list[ExternalItem]:
        parsed_url = urllib.parse.urlparse(url)
        if parsed_url.scheme.lower() not in ("http", "https"):
            raise ValueError(f"Unsupported URL scheme: {parsed_url.scheme!r}")

        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            max_body_bytes = MAX_RESPONSE_BYTES - 1
            content_length = resp.headers.get("Content-Length")
            if content_length:
                try:
                    if int(content_length) > max_body_bytes:
                        raise ValueError("Remotive response too large (>4MB)")
                except ValueError as exc:
                    if "too large" in str(exc):
                        raise

            raw_data = resp.read(MAX_RESPONSE_BYTES)
            if len(raw_data) >= MAX_RESPONSE_BYTES:
                raise ValueError("Remotive response exceeded 4MB limit")

            data = json.loads(raw_data.decode("utf-8", errors="ignore"))
            return parse_remotive_payload(
                data,
                limit=limit,
                max_age_hours=max_age_hours,
                worldwide_only=worldwide_only,
            )
