"""US Craigslist Paid Computer Gigs fetcher (12 major US cities, <=72h, full body).

Fetches live paid computer/dev/bot/scraper/web/automation gigs from 12 major US
Craigslist metros, strips survey/study/MLM/in-person spam at the title level,
fetches exact ISO posting timestamps and full <section id="postingbody"> text,
and enforces strict max_age_hours (default 72h = 3 days).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import html
import logging
import re
import urllib.parse
import urllib.request

from ai_order_reader import check_rub_or_rf, compute_age_hours
from contracts import ExternalFetchResult, ExternalItem, SOURCE_RSS

logger = logging.getLogger(__name__)

DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_US_CITIES: tuple[str, ...] = (
    "newyork",
    "sfbay",
    "losangeles",
    "chicago",
    "miami",
    "austin",
    "seattle",
    "boston",
    "dallas",
    "atlanta",
    "denver",
    "washingtondc",
)

DEV_QUERY = "python|bot|scraper|script|automation|website|shopify|wordpress|react|api|ai|developer|app|software|web"

_STATIC_RESULT_RE = re.compile(
    r'<li class="cl-static-search-result" title="([^"]+)">\s*<a href="([^"]+)">',
    re.IGNORECASE,
)
_POSTING_BODY_RE = re.compile(r'id="postingbody"[^>]*>(.*?)</section>', re.DOTALL | re.IGNORECASE)
_DATETIME_RE = re.compile(r'datetime="([^"]+)"')
_TAG_RE = re.compile(r"<[^>]+>")

# Deterministic title spam killer for Craigslist cpg (paid studies, MLM, onsite, etc.)
_CL_SPAM_TITLE_RE = re.compile(
    r"paid\s+(?:remote\s+)?study|research\s+study|webcam\s+study|remote\s+study|"
    r"2-week\s+study|short\s+(?:phone\s+)?entries|short\s+check-ins|winter\s+break|"
    r"side\s+gig|investing\s+app|test\s+new\s+apps|test-drive\s+ai\s+search|"
    r"buy\s+now\s+pay\s+later|quit\s+nondaily\s+smoking|booking\s+travel|"
    r"facebook\s+marketplace|home\s+camera|video\s+doorbell|website\s+feedback|"
    r"website\s+review\s+and\s+feedback|giving\s+away\s+websites|you\s+post\.\s*we\s+close|"
    r"ai\s+arbitrage|reps\s+needed|sales\s+representative|in-person|onsite|in-house|"
    r"adult\s+content|video\s+editor|marketing\s+coordinator|event\s+and\s+community|"
    r"residents\s+wanted|must\s+be\s+able\s+to\s+lift|field\s+technician|document\s+scanner|"
    r"open\s+audition|get\s+paid\s+up\s+to\s+\$\d+\s+to\s+test",
    re.IGNORECASE,
)


def _http_get_text(url: str, *, timeout: float = 10.0) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported scheme: {parsed.scheme}")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": DEFAULT_UA,
            "Accept": "text/html,application/xhtml+xml,*/*",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(400_000).decode("utf-8", errors="replace")


def _normalize_iso(dt_raw: str) -> str:
    raw = (dt_raw or "").strip()
    if not raw:
        return ""
    # Convert -0800 -> -08:00 for Python fromisoformat
    m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})([+-]\d{2})(\d{2})$", raw)
    if m:
        raw = f"{m.group(1)}{m.group(2)}:{m.group(3)}"
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except ValueError:
        return ""


def _fetch_city_sync(city: str, *, max_age_hours: int, limit: int) -> ExternalFetchResult:
    source_key = f"us_craigslist:{city}"
    query_enc = urllib.parse.quote(DEV_QUERY)
    search_url = f"https://{city}.craigslist.org/search/cpg?is_paid=yes&query={query_enc}"
    try:
        listing_html = _http_get_text(search_url, timeout=10.0)
    except Exception as exc:
        return ExternalFetchResult(source_type=SOURCE_RSS, target=source_key, error=str(exc))

    raw_matches = _STATIC_RESULT_RE.findall(listing_html)
    candidates: list[tuple[str, str]] = []
    seen_titles: set[str] = set()
    for raw_title, raw_url in raw_matches:
        title = html.unescape(raw_title).strip()
        if not title or _CL_SPAM_TITLE_RE.search(title):
            continue
        tkey = title.lower()
        if tkey in seen_titles:
            continue
        seen_titles.add(tkey)
        candidates.append((title, raw_url.strip()))
        if len(candidates) >= limit * 2:
            break

    items: list[ExternalItem] = []
    for title, url in candidates:
        try:
            detail_html = _http_get_text(url, timeout=8.0)
        except Exception:
            continue

        dates = _DATETIME_RE.findall(detail_html)
        published_at = _normalize_iso(dates[0]) if dates else ""
        if published_at and max_age_hours > 0:
            age_h = compute_age_hours(published_at)
            if age_h is not None and age_h > float(max_age_hours):
                continue

        sec = _POSTING_BODY_RE.search(detail_html)
        body_text = ""
        if sec:
            body_text = _TAG_RE.sub(" ", sec.group(1))
            body_text = html.unescape(body_text)
            body_text = re.sub(r"QR Code Link to This Post", "", body_text, flags=re.IGNORECASE)
            body_text = re.sub(r"\s+", " ", body_text).strip()

        if len(body_text) < 40:
            continue
        if check_rub_or_rf(title, body_text)[0]:
            continue

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key=source_key,
                external_id=url,
                title=title,
                text=f"{title}\n\n{body_text}",
                body=body_text,
                url=url,
                author=f"craigslist:{city}",
                contact=url,
                chat_title=f"Craigslist US ({city})",
                published_at=published_at,
                tags=["US_USD", "craigslist", city],
            )
        )
        if len(items) >= limit:
            break

    return ExternalFetchResult(source_type=SOURCE_RSS, target=source_key, items=items)


async def fetch_us_craigslist_gigs(
    *,
    cities: tuple[str, ...] = DEFAULT_US_CITIES,
    max_age_hours: int = 72,
    limit_per_city: int = 4,
    max_concurrency: int = 6,
) -> list[ExternalFetchResult]:
    """Fetch fresh paid remote-friendly US dev/bot/scraper/web gigs from Craigslist."""
    sem = asyncio.Semaphore(max(1, max_concurrency))

    async def _run_city(city: str) -> ExternalFetchResult:
        async with sem:
            return await asyncio.to_thread(_fetch_city_sync, city, max_age_hours=max_age_hours, limit=limit_per_city)

    return list(await asyncio.gather(*(_run_city(c) for c in cities)))
