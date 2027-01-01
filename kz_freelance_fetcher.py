"""Kazakhstan Freelance.kz SSR order fetcher (KZT/USD, zero RUB/RF, open orders only).

Scrapes public server-rendered project listings on https://freelance.kz across
software development, AI/bots, and recent all-projects feeds, strictly skipping
closed orders ("Заказ завершен") and fetching full order descriptions so the
v6 AI Order Reader can evaluate the complete task text.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import html
import logging
import re
import urllib.parse
import urllib.request

from ai_order_reader import check_rub_or_rf
from contracts import ExternalFetchResult, ExternalItem, SOURCE_RSS

logger = logging.getLogger(__name__)

DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BASE_URL = "https://freelance.kz"
DEFAULT_CATEGORY_PATHS: tuple[tuple[str, str], ...] = (
    ("software", "/ru/jobs/remote-software-developers?page=1"),
    ("ai", "/ru/jobs/remote-ai-engineers?page=1"),
    ("all", "/ru/jobs/all?page=1&size=20"),
)

_LINK_BLOCK_RE = re.compile(r'<a[^>]+href="(/ru/jobs/project/[^"?#]+)"[^>]*>(.*?)</a>', re.DOTALL | re.IGNORECASE)
_STRIP_SCRIPT_STYLE_RE = re.compile(r"<(?:script|style|noscript)[^>]*>.*?</(?:script|style|noscript)>", re.DOTALL | re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_CLOSED_MARKERS = ("заказ завершен", "заказ завершён", "архив", "заказ закрыт")


def _clean_html_text(raw: str) -> str:
    no_js = _STRIP_SCRIPT_STYLE_RE.sub(" ", raw or "")
    text = _TAG_RE.sub(" ", no_js)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _http_get_text(url: str, *, timeout: float = 12.0) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Invalid scheme: {parsed.scheme}")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": DEFAULT_UA,
            "Accept": "text/html,application/xhtml+xml,*/*",
            "Accept-Language": "ru-RU,ru;q=0.9,kk;q=0.8,en;q=0.7",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(750_000).decode("utf-8", errors="replace")


def parse_freelance_kz_listing(listing_html: str) -> list[dict[str, str]]:
    """Group anchor blocks by project href and keep ONLY open (non-closed) orders."""
    grouped: dict[str, list[str]] = {}
    order: list[str] = []
    for href, inner in _LINK_BLOCK_RE.findall(listing_html or ""):
        clean_href = href.strip()
        if clean_href not in grouped:
            grouped[clean_href] = []
            order.append(clean_href)
        txt = _clean_html_text(inner)
        if txt:
            grouped[clean_href].append(txt)

    open_projects: list[dict[str, str]] = []
    for href in order:
        chunks = grouped[href]
        joined = " ".join(chunks)
        low = joined.lower()
        if any(m in low for m in _CLOSED_MARKERS):
            continue
        if not chunks:
            continue
        # First meaningful chunk is the title; longest chunk is usually the snippet
        title = chunks[0][:140]
        snippet = max(chunks, key=len)[:1200]
        open_projects.append(
            {
                "path": href,
                "url": BASE_URL + href,
                "title": title,
                "snippet": snippet,
            }
        )
    return open_projects


def _enrich_project_detail_sync(proj: dict[str, str]) -> dict[str, str] | None:
    """Fetch full order detail page; drop if closed or RUB/RF."""
    try:
        raw = _http_get_text(proj["url"], timeout=10.0)
    except Exception:
        return proj

    clean = _clean_html_text(raw)
    low = clean.lower()
    if any(m in low for m in _CLOSED_MARKERS):
        return None

    # Trim header/nav boilerplate before "Стоимость:" or title
    title_clean = proj["title"].strip()
    start_idx = clean.find(title_clean) if title_clean else -1
    if start_idx != -1:
        body = clean[start_idx : start_idx + 4000]
    else:
        body = clean[:4000]

    # Trim footer boilerplate if present
    for stop_marker in ("Похожие заказы", "Связаться с поддержкой", "Пользовательское соглашение"):
        cut = body.find(stop_marker)
        if cut > 120:
            body = body[:cut].strip()
            break

    if check_rub_or_rf(title_clean, body)[0]:
        return None

    return {**proj, "full_text": body}


def _fetch_category_sync(cat_name: str, path: str, *, limit: int) -> ExternalFetchResult:
    source_key = f"kz_freelance:{cat_name}"
    url = BASE_URL + path
    try:
        listing_html = _http_get_text(url, timeout=12.0)
    except Exception as exc:
        return ExternalFetchResult(source_type=SOURCE_RSS, target=source_key, error=str(exc))

    open_projs = parse_freelance_kz_listing(listing_html)
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    items: list[ExternalItem] = []

    for proj in open_projs[:limit]:
        if check_rub_or_rf(proj["title"], proj["snippet"])[0]:
            continue
        enriched = _enrich_project_detail_sync(proj)
        if enriched is None:
            continue
        full_text = enriched.get("full_text") or f"{proj['title']}\n\n{proj['snippet']}"
        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key=source_key,
                external_id=proj["path"],
                title=proj["title"],
                text=full_text,
                body=full_text,
                url=proj["url"],
                author="freelance.kz",
                contact=proj["url"],
                chat_title=f"Freelance.kz ({cat_name})",
                published_at=now_iso,
                tags=["KZ_KZT", "freelance_kz", cat_name],
            )
        )

    return ExternalFetchResult(source_type=SOURCE_RSS, target=source_key, items=items)


async def fetch_kz_freelance_orders(*, limit_per_category: int = 12) -> list[ExternalFetchResult]:
    """Fetch open Kazakhstan IT/AI/general orders from freelance.kz concurrently."""
    tasks = [
        asyncio.to_thread(_fetch_category_sync, cat_name, path, limit=limit_per_category)
        for cat_name, path in DEFAULT_CATEGORY_PATHS
    ]
    return list(await asyncio.gather(*tasks))
