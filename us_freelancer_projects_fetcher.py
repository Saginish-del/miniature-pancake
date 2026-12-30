"""Live fetcher for real one-off US-client USD freelance projects via Freelancer Projects API.

Uses only the Python standard library and ``contracts.py``.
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

from contracts import ExternalFetchResult, ExternalItem, SOURCE_RSS

logger = logging.getLogger(__name__)

FREELANCER_PROJECTS_API_URL: str = "https://www.freelancer.com/api/projects/0.1/projects/active/"
DEFAULT_US_GIG_QUERIES: tuple[str, ...] = (
    "python OR automation OR scraper OR bot",
    "react OR nextjs OR website OR shopify OR wordpress",
    "api OR backend OR ai OR dashboard",
)
DEFAULT_USER_AGENT: str = (
    "Mozilla/5.0 (compatible; tg-scout-radar/2.0; +https://www.freelancer.com)"
)
SOURCE_KEY_US_FREELANCE: str = "us_freelance_projects"
MAX_RESPONSE_BYTES: int = 4 * 1024 * 1024 + 1

_CRYPTO_RE = re.compile(
    r"\b(?:"
    r"crypto(?:currency|currencies)?|web3|nft|nfts|solana|sol\s+token|"
    r"usdt|usdc|bitcoin|btc|ethereum|eth|defi|smart\s*contracts?|"
    r"tokenomics|memecoin|airdrop|dapp|blockchain|metamask|"
    r"phantom\s*wallet|solidity|wallet\s*connect|on-?chain"
    r")\b",
    re.IGNORECASE,
)
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")


def _format_amount(value: float) -> str:
    """Format a dollar amount cleanly without trailing '.0' for whole numbers."""
    if value == int(value):
        return f"{int(value):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _format_budget_hint(budget: dict[str, Any], project_type: str) -> str:
    """Format budget dict as '$250-$750 USD fixed' or '$35-$60/hr USD'."""
    try:
        min_val = float(budget.get("minimum") or 0.0)
    except (TypeError, ValueError):
        min_val = 0.0
    try:
        max_val = float(budget.get("maximum") or 0.0)
    except (TypeError, ValueError):
        max_val = 0.0

    is_hourly = str(project_type or "").strip().lower() == "hourly"

    if min_val > 0 and max_val > 0 and max_val != min_val:
        low_str = _format_amount(min(min_val, max_val))
        high_str = _format_amount(max(min_val, max_val))
        span = f"${low_str}-${high_str}"
    elif max_val > 0:
        span = f"${_format_amount(max_val)}"
    elif min_val > 0:
        span = f"${_format_amount(min_val)}"
    else:
        return "USD hourly" if is_hourly else "USD fixed"

    return f"{span}/hr USD" if is_hourly else f"{span} USD fixed"


def _format_submitdate(raw: Any) -> str:
    """Convert Unix timestamp in seconds to ISO-8601 UTC string."""
    if raw is None:
        return ""
    try:
        ts = float(raw)
        if ts <= 0:
            return ""
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _clean_text(text: str) -> str:
    """Unescape HTML entities and normalize excessive whitespace."""
    cleaned = html.unescape(str(text or "")).replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
    cleaned = _MULTI_NL_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def build_freelancer_us_url(
    query: str,
    *,
    limit: int = 30,
    offset: int = 0,
    base_url: str = FREELANCER_PROJECTS_API_URL,
) -> str:
    """Build a Freelancer Projects API URL filtered to USD projects from US clients."""
    params: list[tuple[str, str]] = [
        ("query", query.strip()),
        ("currencies[]", "1"),
        ("countries[]", "United States"),
        ("full_description", "true"),
        ("job_details", "true"),
        ("limit", str(max(1, min(100, int(limit))))),
        ("offset", str(max(0, int(offset)))),
    ]
    return f"{base_url}?{urllib.parse.urlencode(params)}"


def parse_freelancer_us_projects(
    data: dict[str, Any],
    *,
    limit: int = 30,
    min_budget_usd: float = 100.0,
    exclude_crypto: bool = True,
) -> list[ExternalItem]:
    """Parse active projects JSON from Freelancer API into ``ExternalItem`` objects.

    Filters strictly to USD projects with ``budget.maximum >= min_budget_usd``
    and optionally excludes crypto/Web3/NFT/Solana/USDT gigs.
    """
    if not isinstance(data, dict) or limit <= 0:
        return []

    result = data.get("result")
    if not isinstance(result, dict):
        return []

    projects = result.get("projects")
    if not isinstance(projects, list):
        return []

    items: list[ExternalItem] = []
    seen_ids: set[str] = set()

    for proj in projects:
        if not isinstance(proj, dict):
            continue

        raw_id = proj.get("id")
        if raw_id is None:
            continue
        pid = str(raw_id).strip()
        if not pid or pid in seen_ids:
            continue

        currency = proj.get("currency")
        if not isinstance(currency, dict):
            continue
        currency_code = str(currency.get("code") or "").strip().upper()
        if currency_code != "USD":
            continue

        budget = proj.get("budget")
        if not isinstance(budget, dict):
            continue
        try:
            max_budget = float(budget.get("maximum") or 0.0)
        except (TypeError, ValueError):
            continue
        if max_budget < min_budget_usd:
            continue

        title = _clean_text(proj.get("title") or "")
        description = _clean_text(
            proj.get("description") or proj.get("preview_description") or ""
        )
        if not title:
            continue

        jobs = proj.get("jobs")
        skill_names: list[str] = []
        seen_skills: set[str] = set()
        if isinstance(jobs, list):
            for job in jobs:
                if isinstance(job, dict):
                    name = str(job.get("name") or "").strip()
                    low_name = name.lower()
                    if name and low_name not in seen_skills:
                        seen_skills.add(low_name)
                        skill_names.append(name)

        if exclude_crypto:
            combined_check = f"{title}\n{description}\n{' '.join(skill_names)}"
            if _CRYPTO_RE.search(combined_check):
                continue

        seen_ids.add(pid)

        seo_url = str(proj.get("seo_url") or "").strip().lstrip("/")
        url = (
            f"https://www.freelancer.com/projects/{seo_url}"
            if seo_url
            else f"https://www.freelancer.com/projects/{pid}"
        )
        project_type = str(proj.get("type") or "fixed").strip().lower()
        budget_hint = _format_budget_hint(budget, project_type)
        published_at = _format_submitdate(proj.get("submitdate"))

        tags = ["us_usd_gig", "one_off_project", "us_client", *skill_names]

        parts = [title, f"Budget: {budget_hint}"]
        if skill_names:
            parts.append(f"Skills: {', '.join(skill_names)}")
        if description:
            parts.append(description)
        text = "\n\n".join(parts)

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key=SOURCE_KEY_US_FREELANCE,
                external_id=f"freelancer_us:{pid}",
                title=title,
                text=text,
                body=description,
                url=url,
                published_at=published_at,
                author="",
                contact=url,
                chat_title="Freelancer.com (US/USD)",
                flair="US USD Project",
                tags=tags,
                budget_hint=budget_hint,
                is_crypto_hint=False,
            )
        )

        if len(items) >= limit:
            break

    return items


class USFreelancerProjectsFetcher:
    """Async fetcher for active US-client USD projects on Freelancer.com."""

    def __init__(
        self,
        *,
        timeout_sec: float = 20.0,
        user_agent: str = DEFAULT_USER_AGENT,
        base_url: str = FREELANCER_PROJECTS_API_URL,
    ) -> None:
        self.timeout_sec = max(1.0, float(timeout_sec))
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.base_url = base_url or FREELANCER_PROJECTS_API_URL

    def _fetch_json(self, url: str) -> dict[str, Any]:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Unsupported URL scheme or missing host: {url!r}")
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/json",
            },
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            raw_bytes = resp.read(MAX_RESPONSE_BYTES)
        if len(raw_bytes) >= MAX_RESPONSE_BYTES:
            raise ValueError(f"Response exceeded {MAX_RESPONSE_BYTES - 1} byte limit")
        raw = raw_bytes.decode("utf-8", errors="replace")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("Unexpected non-object JSON payload from Freelancer API")
        return payload

    async def fetch(
        self,
        *,
        queries: Sequence[str] | None = None,
        limit: int = 30,
        min_budget_usd: float = 100.0,
        exclude_crypto: bool = True,
    ) -> ExternalFetchResult:
        """Fetch, filter, and deduplicate active US/USD projects across queries."""
        active_queries = tuple(q.strip() for q in (queries or DEFAULT_US_GIG_QUERIES) if q and q.strip())
        if not active_queries or limit <= 0:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=SOURCE_KEY_US_FREELANCE,
                items=[],
                error="",
            )

        collected: list[ExternalItem] = []
        seen_external_ids: set[str] = set()
        errors: list[str] = []
        per_query_limit = max(1, min(100, int(limit)))

        for query in active_queries:
            if len(collected) >= limit:
                break
            url = build_freelancer_us_url(
                query,
                limit=per_query_limit,
                base_url=self.base_url,
            )
            try:
                payload = await asyncio.to_thread(self._fetch_json, url)
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
                msg = f"{query!r}: {exc}"
                logger.warning("Freelancer US projects fetch failed for %s", msg)
                errors.append(msg)
                continue

            parsed = parse_freelancer_us_projects(
                payload,
                limit=limit,
                min_budget_usd=min_budget_usd,
                exclude_crypto=exclude_crypto,
            )
            for item in parsed:
                if item.external_id in seen_external_ids:
                    continue
                seen_external_ids.add(item.external_id)
                collected.append(item)
                if len(collected) >= limit:
                    break

        error_str = "; ".join(errors) if (errors and not collected) else ""
        return ExternalFetchResult(
            source_type=SOURCE_RSS,
            target=SOURCE_KEY_US_FREELANCE,
            items=collected[:limit],
            error=error_str,
        )


__all__ = [
    "FREELANCER_PROJECTS_API_URL",
    "DEFAULT_US_GIG_QUERIES",
    "SOURCE_KEY_US_FREELANCE",
    "build_freelancer_us_url",
    "parse_freelancer_us_projects",
    "USFreelancerProjectsFetcher",
]
