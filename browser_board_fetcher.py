"""v6 Multi-Channel Direct Order Fetcher (Playwright Chrome + Reddit [Hiring] RSS + KZ TG Web + RSS).

Reads the Chrome-verified v6 sections of `us_direct_sources_catalog.json`:
- `reddit_hiring_subs`: US USD direct [Hiring] subreddits via Atom/RSS (full post body)
- `kz_tg_channels`: Kazakhstan direct KZT/USD Telegram channels via public t.me/s/ (zero RUB/RF)
- `rss_feeds`: verified direct-order RSS/Atom feeds
- `browser_boards`: JS-rendered direct-order boards fetched via real headless Chrome (Playwright)

All items are normalized to `contracts.ExternalItem` and bounded strictly to
`max_age_hours` (default 72h = 3 days).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import html
import json
import logging
from pathlib import Path
import re
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from ai_order_reader import check_rub_or_rf, compute_age_hours
from contracts import ExternalFetchResult, ExternalItem, SOURCE_REDDIT, SOURCE_RSS, SOURCE_TG_WEB

logger = logging.getLogger(__name__)

CATALOG_PATH = Path(__file__).resolve().parent / "us_direct_sources_catalog.json"
CHROME_PATH = "/usr/bin/google-chrome"
DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MAX_HTTP_BYTES = 2 * 1024 * 1024
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_FOR_HIRE_RE = re.compile(r"^\s*\[?\s*for\s+hire\s*\]?", re.IGNORECASE)
_ORDER_LINK_RE = re.compile(
    r"\b(hire|hiring|bounty|paid|freelance|build|developer|script|bot|fix|needed|looking\s+for|project|automation|\$\d+)\b",
    re.IGNORECASE,
)


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", raw, flags=re.IGNORECASE)
    text = re.sub(r"</p\s*>", "\n", text, flags=re.IGNORECASE)
    text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _parse_iso_or_rfc2822(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    try:
        norm = s[:-1] + "+00:00" if s.endswith("Z") else s
        dt = datetime.fromisoformat(norm)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except Exception:
        return ""


def _http_get_sync(url: str, *, timeout: float = 12.0) -> bytes:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme}")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": DEFAULT_UA,
            "Accept": "application/atom+xml,application/rss+xml,application/xml,text/html,*/*",
            "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(MAX_HTTP_BYTES)


def load_v6_catalog(path: Path = CATALOG_PATH) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("Failed to load v6 catalog %s: %s", path, exc)
        return {}


def _fetch_reddit_sub_sync(entry: dict[str, Any], *, max_age_hours: int, limit: int) -> ExternalFetchResult:
    sub = str(entry.get("subreddit") or "").strip()
    rss_url = str(entry.get("rss_url") or f"https://www.reddit.com/r/{sub}/new/.rss?limit=25").strip()
    source_key = f"us_reddit:r/{sub}"
    try:
        body = _http_get_sync(rss_url, timeout=12.0)
        root = ET.fromstring(body)
    except Exception as exc:
        return ExternalFetchResult(source_type=SOURCE_REDDIT, target=source_key, error=str(exc))

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    entries = root.findall("atom:entry", ns) or root.findall(".//item")
    items: list[ExternalItem] = []
    for ent in entries:
        t_el = ent.find("atom:title", ns)
        if t_el is None:
            t_el = ent.find("title")
        title = html.unescape((t_el.text or "").strip()) if t_el is not None else ""
        if not title or _FOR_HIRE_RE.search(title):
            continue

        # On mixed subs (forhire/slavelabour/DoneDirtCheap), require [Hiring] or [Task]
        sub_low = sub.lower()
        if sub_low in ("forhire", "freelance_forhire", "designjobs", "jobbit"):
            if not re.search(r"\[hiring\]", title, re.IGNORECASE):
                continue
        elif sub_low in ("slavelabour", "donedirtcheap"):
            if not re.search(r"\[(?:task|hiring)\]", title, re.IGNORECASE):
                continue

        link = ""
        l_el = ent.find("atom:link", ns)
        if l_el is not None:
            link = (l_el.attrib.get("href") or "").strip()
        else:
            l_el2 = ent.find("link")
            if l_el2 is not None and l_el2.text:
                link = l_el2.text.strip()

        pub_raw = ""
        for tag in ("atom:published", "atom:updated", "pubDate"):
            el = ent.find(tag, ns) if ":" in tag else ent.find(tag)
            if el is not None and el.text:
                pub_raw = el.text.strip()
                break
        published_at = _parse_iso_or_rfc2822(pub_raw)
        if published_at and max_age_hours > 0:
            age_h = compute_age_hours(published_at)
            if age_h is not None and age_h > float(max_age_hours):
                continue

        c_el = ent.find("atom:content", ns)
        if c_el is None:
            c_el = ent.find("description")
        body_text = _strip_html(c_el.text or "") if c_el is not None else ""
        # Strip standard Reddit RSS footer noise
        body_text = re.sub(r"submitted by\s+/u/\S+\s*\[link\]\s*\[comments\]", "", body_text, flags=re.IGNORECASE).strip()

        author = ""
        a_el = ent.find("atom:author/atom:name", ns)
        if a_el is not None and a_el.text:
            author = a_el.text.strip()

        ext_id = ""
        id_el = ent.find("atom:id", ns)
        if id_el is not None and id_el.text:
            ext_id = id_el.text.strip()
        if not ext_id:
            ext_id = link or title[:80]

        if check_rub_or_rf(title, body_text)[0]:
            continue

        items.append(
            ExternalItem(
                source_type=SOURCE_REDDIT,
                source_key=source_key,
                external_id=ext_id,
                title=title,
                text=f"{title}\n\n{body_text}".strip(),
                body=body_text,
                url=link,
                author=author,
                contact=link,
                chat_title=f"Reddit r/{sub}",
                published_at=published_at,
                tags=["US_USD", f"r/{sub}"],
            )
        )
        if len(items) >= limit:
            break

    return ExternalFetchResult(source_type=SOURCE_REDDIT, target=source_key, items=items)


def _fetch_kz_tg_channel_sync(entry: dict[str, Any], *, max_age_hours: int, limit: int) -> ExternalFetchResult:
    channel = str(entry.get("channel") or "").strip().lstrip("@")
    web_url = f"https://t.me/s/{channel}"
    source_key = f"kz_tg:@{channel}"
    try:
        raw_html = _http_get_sync(web_url, timeout=12.0).decode("utf-8", errors="replace")
    except Exception as exc:
        return ExternalFetchResult(source_type=SOURCE_TG_WEB, target=source_key, error=str(exc))

    # Split message blocks cleanly
    blocks = re.split(r'(?=<div class="tgme_widget_message_wrap)', raw_html)
    items: list[ExternalItem] = []
    for blk in reversed(blocks):
        if "tgme_widget_message_text" not in blk:
            continue
        post_m = re.search(r'data-post="([^"]+)"', blk)
        post_slug = post_m.group(1) if post_m else ""
        msg_url = f"https://t.me/{post_slug}" if post_slug else web_url

        dt_m = re.search(r'datetime="([^"]+)"', blk)
        published_at = _parse_iso_or_rfc2822(dt_m.group(1)) if dt_m else ""
        if published_at and max_age_hours > 0:
            age_h = compute_age_hours(published_at)
            if age_h is not None and age_h > float(max_age_hours):
                continue

        txt_m = re.search(
            r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
            blk,
            re.DOTALL,
        )
        if not txt_m:
            continue
        clean_text = _strip_html(txt_m.group(1))
        if len(clean_text) < 40:
            continue

        # Hard RUB / Russian bank / RF killer BEFORE even sending to AI
        if check_rub_or_rf("", clean_text)[0]:
            continue

        first_line = next((ln.strip() for ln in clean_text.splitlines() if ln.strip()), clean_text[:90])
        title = first_line[:110]

        items.append(
            ExternalItem(
                source_type=SOURCE_TG_WEB,
                source_key=source_key,
                external_id=post_slug or msg_url,
                title=title,
                text=clean_text,
                body=clean_text,
                url=msg_url,
                author=f"@{channel}",
                contact=msg_url,
                chat_title=f"KZ TG @{channel}",
                published_at=published_at,
                tags=["KZ_KZT", channel],
            )
        )
        if len(items) >= limit:
            break

    return ExternalFetchResult(source_type=SOURCE_TG_WEB, target=source_key, items=items)


def _fetch_rss_entry_sync(entry: dict[str, Any], *, max_age_hours: int, limit: int) -> ExternalFetchResult:
    feed_id = str(entry.get("id") or "rss_feed").strip()
    feed_url = str(entry.get("feed_url") or "").strip()
    region = str(entry.get("region") or "US_USD").strip()
    source_key = f"us_rss:{feed_id}"
    try:
        body = _http_get_sync(feed_url, timeout=12.0)
        root = ET.fromstring(body)
    except Exception as exc:
        return ExternalFetchResult(source_type=SOURCE_RSS, target=source_key, error=str(exc))

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    entries = root.findall("atom:entry", ns) or root.findall(".//item")
    items: list[ExternalItem] = []
    for ent in entries:
        t_el = ent.find("atom:title", ns)
        if t_el is None:
            t_el = ent.find("title")
        title = html.unescape((t_el.text or "").strip()) if t_el is not None else ""
        if not title:
            continue
        link = ""
        l_el = ent.find("atom:link", ns)
        if l_el is not None:
            link = (l_el.attrib.get("href") or "").strip()
        else:
            l2 = ent.find("link")
            if l2 is not None and l2.text:
                link = l2.text.strip()
        pub_raw = ""
        for tag in ("atom:published", "atom:updated", "pubDate"):
            el = ent.find(tag, ns) if ":" in tag else ent.find(tag)
            if el is not None and el.text:
                pub_raw = el.text.strip()
                break
        published_at = _parse_iso_or_rfc2822(pub_raw)
        if published_at and max_age_hours > 0:
            age_h = compute_age_hours(published_at)
            if age_h is not None and age_h > float(max_age_hours):
                continue

        c_el = ent.find("atom:content", ns)
        if c_el is None:
            c_el = ent.find("atom:summary", ns)
        if c_el is None:
            c_el = ent.find("description")
        body_text = _strip_html(c_el.text or "") if c_el is not None else ""
        if check_rub_or_rf(title, body_text)[0]:
            continue

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key=source_key,
                external_id=link or title[:80],
                title=title,
                text=f"{title}\n\n{body_text}".strip(),
                body=body_text,
                url=link,
                author="",
                contact=link,
                chat_title=f"RSS: {feed_id}",
                published_at=published_at,
                tags=[region, feed_id],
            )
        )
        if len(items) >= limit:
            break

    return ExternalFetchResult(source_type=SOURCE_RSS, target=source_key, items=items)


async def _fetch_browser_boards_async(
    boards: list[dict[str, Any]],
    *,
    limit_per_board: int = 8,
    concurrency: int = 3,
) -> list[ExternalFetchResult]:
    """Fetch JS-rendered boards via real headless Chrome (Playwright)."""
    enabled = [b for b in boards if b.get("enabled", True) and b.get("url")]
    if not enabled:
        return []
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        logger.warning("Playwright not available; skipping browser_boards")
        return []

    sem = asyncio.Semaphore(max(1, concurrency))
    results: list[ExternalFetchResult] = []
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path=CHROME_PATH,
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        )
        try:
            async def _scrape_board(board: dict[str, Any]) -> ExternalFetchResult:
                bid = str(board.get("id") or "js_board")
                url = str(board.get("url") or "").strip()
                region = str(board.get("region") or "US_USD")
                source_key = f"browser_js:{bid}"
                async with sem:
                    context = await browser.new_context(user_agent=DEFAULT_UA)
                    page = await context.new_page()
                    try:
                        await page.goto(url, wait_until="domcontentloaded", timeout=15000)
                        await page.wait_for_timeout(1500)
                        raw_links = await page.evaluate(
                            """() => {
                                const out = [];
                                const seen = new Set();
                                for (const a of document.querySelectorAll('a[href]')) {
                                    const txt = (a.innerText || '').trim().replace(/\\s+/g, ' ');
                                    const href = a.href || '';
                                    if (txt.length < 18 || txt.length > 180) continue;
                                    if (!href.startsWith('http')) continue;
                                    if (seen.has(href)) continue;
                                    seen.add(href);
                                    out.push({title: txt, url: href});
                                    if (out.length >= 25) break;
                                }
                                return out;
                            }"""
                        )
                        items: list[ExternalItem] = []
                        for lk in raw_links:
                            t = str(lk.get("title") or "").strip()
                            u = str(lk.get("url") or "").strip()
                            if not t or not u or not _ORDER_LINK_RE.search(t):
                                continue
                            if check_rub_or_rf(t, "")[0]:
                                continue
                            # Fetch detail page text for top candidates so AI Reader reads full post
                            detail_text = t
                            try:
                                dpage = await context.new_page()
                                try:
                                    await dpage.goto(u, wait_until="domcontentloaded", timeout=10000)
                                    await dpage.wait_for_timeout(700)
                                    body_txt = (await dpage.inner_text("main, article, body") or "").strip()
                                    if len(body_txt) > 80:
                                        detail_text = f"{t}\n\n{body_txt[:4500]}"
                                finally:
                                    await dpage.close()
                            except Exception:
                                pass
                            if check_rub_or_rf(t, detail_text)[0]:
                                continue
                            items.append(
                                ExternalItem(
                                    source_type=SOURCE_RSS,
                                    source_key=source_key,
                                    external_id=u,
                                    title=t,
                                    text=detail_text,
                                    body=detail_text,
                                    url=u,
                                    author="",
                                    contact=u,
                                    chat_title=f"Browser JS: {bid}",
                                    published_at=now_iso,
                                    tags=[region, "browser_js", bid],
                                )
                            )
                            if len(items) >= limit_per_board:
                                break
                        return ExternalFetchResult(source_type=SOURCE_RSS, target=source_key, items=items)
                    except Exception as exc:
                        return ExternalFetchResult(source_type=SOURCE_RSS, target=source_key, error=str(exc))
                    finally:
                        await context.close()

            results = list(await asyncio.gather(*(_scrape_board(b) for b in enabled)))
        finally:
            await browser.close()
    return results


async def fetch_v6_extra_sources(
    *,
    catalog_path: Path = CATALOG_PATH,
    max_age_hours: int = 72,
    limit_per_source: int = 15,
    include_browser_boards: bool = True,
) -> list[ExternalFetchResult]:
    """Fetch Reddit [Hiring] RSS, KZ TG Web channels, RSS feeds, and Chrome JS boards from v6 catalog."""
    cat = load_v6_catalog(catalog_path)
    reddit_subs = [r for r in (cat.get("reddit_hiring_subs") or []) if r.get("enabled", True)]
    kz_channels = [c for c in (cat.get("kz_tg_channels") or []) if c.get("enabled", True)]
    rss_feeds = [f for f in (cat.get("rss_feeds") or []) if f.get("enabled", True)]
    browser_boards = [b for b in (cat.get("browser_boards") or []) if b.get("enabled", True)]

    sem = asyncio.Semaphore(10)

    async def _run(fn: Any, entry: dict[str, Any]) -> ExternalFetchResult:
        async with sem:
            return await asyncio.to_thread(fn, entry, max_age_hours=max_age_hours, limit=limit_per_source)

    tasks: list[Any] = [
        *(_run(_fetch_reddit_sub_sync, r) for r in reddit_subs),
        *(_run(_fetch_kz_tg_channel_sync, c) for c in kz_channels),
        *(_run(_fetch_rss_entry_sync, f) for f in rss_feeds),
    ]
    http_results: list[ExternalFetchResult] = list(await asyncio.gather(*tasks)) if tasks else []

    browser_results: list[ExternalFetchResult] = []
    if include_browser_boards and browser_boards:
        browser_results = await _fetch_browser_boards_async(
            browser_boards,
            limit_per_board=min(6, limit_per_source),
            concurrency=3,
        )

    return [*http_results, *browser_results]
