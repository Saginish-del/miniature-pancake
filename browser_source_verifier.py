#!/usr/bin/env python3
"""Real Chrome (Playwright) + Live API/RSS/TG Source Verifier for tg-scout v6.

Takes candidate sources produced by `source_discovery_swarm.py` (plus existing
catalog entries), tests EVERY single one LIVE:
- Discourse boards: auto-discovers real category JSON via /categories.json when
  needed and counts fresh topics (<=72h and <=14d).
- Reddit RSS: verifies dedicated hiring/task subreddits return live XML entries
  (filtering out generic chat subreddits).
- Kazakhstan TG Web channels (t.me/s/<ch>): verifies public web preview exists,
  has fresh messages (<=72h), and is NOT dominated by Russian RUB posts.
- JS/HTML & Paid-OSS boards: launches real headless /usr/bin/google-chrome via
  Playwright, checks HTTP 200, rejects Cloudflare/CAPTCHA/login walls, and
  extracts rendered gig links/titles.

Writes verified live catalog to `us_direct_sources_catalog.json` (v6 schema,
preserving backward-compatible `boards` key for Discourse boards + new v6
sections `reddit_hiring_subs`, `kz_tg_channels`, `rss_feeds`, `browser_boards`).
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from ai_order_reader import check_rub_or_rf, compute_age_hours
from source_discovery_swarm import is_blocked_candidate_url

CHROME_PATH = "/usr/bin/google-chrome"
DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
CATALOG_PATH = Path(__file__).resolve().parent / "us_direct_sources_catalog.json"
CANDIDATES_PATH = Path(__file__).resolve().parent / "_discovered_source_candidates.json"
VERIFY_REPORT_PATH = Path(__file__).resolve().parent / "_browser_verification_report.json"

# Dedicated hiring/gig subreddits (exclude generic chat subs like r/shopify, r/startups, r/nocode)
HIRING_SUBREDDIT_WHITELIST_HINTS: tuple[str, ...] = (
    "forhire",
    "slavelabour",
    "donedirtcheap",
    "freelance_forhire",
    "jobbit",
    "webdevjobs",
    "pythonjobs",
    "programmingtasks",
    "hireadeveloper",
    "hireaprogrammer",
    "hiring",
    "freelancejobs",
    "designjobs",
    "gamedevclassifieds",
    "inat",
    "wordpressjobs",
    "shopifyjobs",
    "botrequests",
    "automationjobs",
    "bounties",
)

_DISCOURSE_JOB_SLUGS = (
    "job",
    "jobs",
    "hire",
    "hiring",
    "marketplace",
    "freelance",
    "service",
    "services",
    "paid",
    "work",
    "gigs",
    "gig",
    "partner",
    "consultant",
    "bount",
)

_BLOCKED_PAGE_MARKERS = (
    "just a moment...",
    "attention required! | cloudflare",
    "verify you are human",
    "enable javascript and cookies to continue",
    "cf-browser-verification",
    "access denied",
    "please sign in to continue",
)


def _http_get_sync(url: str, *, timeout: float = 12.0, accept: str = "*/*") -> tuple[int, bytes, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": DEFAULT_UA,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(getattr(resp, "status", 200)), resp.read(2 * 1024 * 1024), ""
    except urllib.error.HTTPError as exc:
        return int(exc.code), b"", f"HTTP {exc.code}"
    except Exception as exc:
        return 0, b"", f"{type(exc).__name__}: {str(exc)[:100]}"


def _verify_discourse_sync(cand: dict[str, Any]) -> dict[str, Any]:
    raw_url = cand.get("url") or ""
    feed_url = cand.get("feed_or_json_url") or ""
    parsed = urllib.parse.urlsplit(feed_url or raw_url)
    base_url = f"{parsed.scheme}://{parsed.netloc}"

    # Never accept generic /latest.json (general support forum) — require a dedicated job/hire category!
    json_url = feed_url if feed_url.endswith(".json") else (raw_url.rstrip("/") + ".json")
    status = 0
    body = b""
    err = ""
    topics: list[dict[str, Any]] = []
    if not json_url.rstrip("/").lower().endswith("/latest.json"):
        status, body, err = _http_get_sync(json_url, timeout=10.0, accept="application/json")
        if status == 200:
            try:
                payload = json.loads(body.decode("utf-8", errors="replace"))
                topics = list((payload.get("topic_list") or {}).get("topics") or [])
            except Exception:
                topics = []

    if not topics:
        c_status, c_body, c_err = _http_get_sync(f"{base_url}/categories.json", timeout=10.0, accept="application/json")
        if c_status == 200:
            try:
                cdata = json.loads(c_body.decode("utf-8", errors="replace"))
                cats = (cdata.get("category_list") or {}).get("categories") or []
                best_cat = None
                for cat in cats:
                    slug = str(cat.get("slug") or "").lower()
                    name = str(cat.get("name") or "").lower()
                    if any(k in slug or k in name for k in _DISCOURSE_JOB_SLUGS):
                        best_cat = cat
                        break
                    for sub in cat.get("subcategory_list") or []:
                        ss = str(sub.get("slug") or "").lower()
                        sn = str(sub.get("name") or "").lower()
                        if any(k in ss or k in sn for k in _DISCOURSE_JOB_SLUGS):
                            best_cat = sub
                            break
                    if best_cat:
                        break
                if best_cat and best_cat.get("id"):
                    slug = best_cat.get("slug") or "jobs"
                    cid = best_cat["id"]
                    json_url = f"{base_url}/c/{slug}/{cid}.json"
                    status, body, err = _http_get_sync(json_url, timeout=10.0, accept="application/json")
                    if status == 200:
                        payload = json.loads(body.decode("utf-8", errors="replace"))
                        topics = list((payload.get("topic_list") or {}).get("topics") or [])
            except Exception as exc:
                err = f"categories_parse:{exc}"
        elif not err:
            err = c_err

    if status != 200 or not topics:
        return {**cand, "verified": False, "http_status": status, "error": err or "no_topics", "fresh_72h": 0, "fresh_14d": 0}

    fresh_72h = 0
    fresh_14d = 0
    auto_closed_count = 0
    non_pinned = 0
    sample_titles: list[str] = []
    for t in topics:
        if t.get("pinned") or t.get("pinned_globally"):
            continue
        non_pinned += 1
        created = str(t.get("created_at") or t.get("bumped_at") or "")
        age_h = compute_age_hours(created)
        if age_h is not None:
            if age_h <= 72.0:
                fresh_72h += 1
            if age_h <= 336.0:
                fresh_14d += 1
        if t.get("closed"):
            auto_closed_count += 1
        if len(sample_titles) < 4:
            sample_titles.append(str(t.get("title") or "")[:90])

    allow_auto_closed = non_pinned > 0 and (auto_closed_count / max(1, non_pinned)) >= 0.4
    alive = fresh_14d >= 1
    return {
        **cand,
        "verified": alive,
        "base_url": base_url,
        "category_json_url": json_url,
        "allow_auto_closed": allow_auto_closed,
        "http_status": status,
        "fresh_72h": fresh_72h,
        "fresh_14d": fresh_14d,
        "sample_titles": sample_titles,
        "error": "" if alive else "stale_no_posts_14d",
    }


def _extract_sub_name(url: str) -> str:
    m = re.search(r"reddit\.com/r/([A-Za-z0-9_]+)", url, re.IGNORECASE)
    return m.group(1) if m else ""


def _verify_reddit_rss_sync(cand: dict[str, Any]) -> dict[str, Any]:
    sub = _extract_sub_name(cand.get("url") or cand.get("feed_or_json_url") or "")
    if not sub:
        return {**cand, "verified": False, "http_status": 0, "error": "no_subreddit", "fresh_72h": 0, "fresh_14d": 0}

    sub_low = sub.lower()
    if not any(h in sub_low for h in HIRING_SUBREDDIT_WHITELIST_HINTS):
        return {**cand, "verified": False, "http_status": 0, "error": f"non_hiring_subreddit:r/{sub}", "fresh_72h": 0, "fresh_14d": 0}

    rss_url = f"https://www.reddit.com/r/{sub}/new/.rss?limit=25"
    status, body, err = _http_get_sync(rss_url, timeout=12.0, accept="application/atom+xml,application/xml,text/xml")
    if status != 200 or not body:
        return {**cand, "verified": False, "http_status": status, "error": err or "empty_rss", "fresh_72h": 0, "fresh_14d": 0}

    fresh_72h = 0
    fresh_14d = 0
    hiring_hits = 0
    sample_titles: list[str] = []
    try:
        root = ET.fromstring(body)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        entries = root.findall("atom:entry", ns) or root.findall(".//item")
        for ent in entries:
            title_el = ent.find("atom:title", ns)
            if title_el is None:
                title_el = ent.find("title")
            title = (title_el.text or "").strip() if title_el is not None else ""
            upd_el = ent.find("atom:updated", ns)
            if upd_el is None:
                upd_el = ent.find("atom:published", ns)
            if upd_el is None:
                upd_el = ent.find("pubDate")
            dt_str = (upd_el.text or "").strip() if upd_el is not None else ""
            age_h = compute_age_hours(dt_str)
            if age_h is not None:
                if age_h <= 72.0:
                    fresh_72h += 1
                if age_h <= 336.0:
                    fresh_14d += 1
            if re.search(r"\[(?:hiring|task|paid)\]", title, re.IGNORECASE):
                hiring_hits += 1
                if len(sample_titles) < 4:
                    sample_titles.append(title[:90])
    except Exception as exc:
        return {**cand, "verified": False, "http_status": status, "error": f"xml_error:{exc}", "fresh_72h": 0, "fresh_14d": 0}

    alive = fresh_72h >= 1 or fresh_14d >= 3
    return {
        **cand,
        "verified": alive,
        "subreddit": sub,
        "rss_url": rss_url,
        "http_status": status,
        "fresh_72h": fresh_72h,
        "fresh_14d": fresh_14d,
        "hiring_hits": hiring_hits,
        "sample_titles": sample_titles,
        "error": "" if alive else "stale_subreddit",
    }


def _verify_tg_web_sync(cand: dict[str, Any]) -> dict[str, Any]:
    url = (cand.get("url") or "").strip()
    m = re.search(r"t\.me/(?:s/)?([A-Za-z0-9_]{3,})", url)
    if not m:
        return {**cand, "verified": False, "http_status": 0, "error": "invalid_tg_url", "fresh_72h": 0, "fresh_14d": 0}
    channel = m.group(1)
    web_url = f"https://t.me/s/{channel}"
    status, body, err = _http_get_sync(web_url, timeout=12.0, accept="text/html")
    if status != 200 or not body:
        return {**cand, "verified": False, "http_status": status, "error": err or "empty_html", "fresh_72h": 0, "fresh_14d": 0}

    html_text = body.decode("utf-8", errors="replace")
    if "tgme_widget_message" not in html_text:
        return {**cand, "verified": False, "http_status": status, "error": "not_public_channel", "fresh_72h": 0, "fresh_14d": 0}

    # Extract timestamps and text snippets from t.me/s/
    times = re.findall(r'datetime="([^"]+)"', html_text)
    fresh_72h = 0
    fresh_14d = 0
    for ts in times:
        age_h = compute_age_hours(ts)
        if age_h is not None:
            if age_h <= 72.0:
                fresh_72h += 1
            if age_h <= 336.0:
                fresh_14d += 1

    # Check if channel is Russian RUB-dominated (reject RF channels!)
    msg_texts = re.findall(r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', html_text, re.DOTALL)
    clean_msgs = [re.sub(r"<[^>]+>", " ", t).strip() for t in msg_texts[-15:]]
    rub_count = sum(1 for t in clean_msgs if check_rub_or_rf("", t)[0])
    kz_count = sum(
        1
        for t in clean_msgs
        if re.search(r"(?:₸|\b(?:kzt|тенге|тг|kaspi|каспи|алматы|астана|казахстан|kz|halyk|freedom)\b)", t, re.IGNORECASE)
    )
    rub_ratio = rub_count / max(1, len(clean_msgs))
    if rub_ratio >= 0.35 and kz_count == 0:
        return {
            **cand,
            "verified": False,
            "channel": channel,
            "http_status": status,
            "fresh_72h": fresh_72h,
            "fresh_14d": fresh_14d,
            "error": f"russian_rub_channel:rub={rub_count}/{len(clean_msgs)}",
        }

    alive = fresh_72h >= 1 or fresh_14d >= 3
    return {
        **cand,
        "verified": alive,
        "channel": channel,
        "url": web_url,
        "http_status": status,
        "fresh_72h": fresh_72h,
        "fresh_14d": fresh_14d,
        "kz_signals": kz_count,
        "rub_signals": rub_count,
        "sample_titles": [t[:90] for t in clean_msgs[-3:]],
        "error": "" if alive else "stale_tg_channel",
    }


def _verify_rss_sync(cand: dict[str, Any]) -> dict[str, Any]:
    feed_url = (cand.get("feed_or_json_url") or cand.get("url") or "").strip()
    status, body, err = _http_get_sync(feed_url, timeout=12.0, accept="application/rss+xml,application/atom+xml,application/xml,text/xml")
    if status != 200 or not body:
        return {**cand, "verified": False, "http_status": status, "error": err or "empty_feed", "fresh_72h": 0, "fresh_14d": 0}
    try:
        root = ET.fromstring(body)
    except Exception as exc:
        return {**cand, "verified": False, "http_status": status, "error": f"not_xml:{exc}", "fresh_72h": 0, "fresh_14d": 0}

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    entries = root.findall("atom:entry", ns) or root.findall(".//item")
    fresh_72h = 0
    fresh_14d = 0
    sample_titles: list[str] = []
    for ent in entries[:25]:
        t_el = ent.find("atom:title", ns)
        if t_el is None:
            t_el = ent.find("title")
        title = (t_el.text or "").strip() if t_el is not None else ""
        if title and len(sample_titles) < 4:
            sample_titles.append(title[:90])
        for tag in ("atom:updated", "atom:published", "pubDate"):
            el = ent.find(tag, ns) if ":" in tag else ent.find(tag)
            if el is not None and el.text:
                age_h = compute_age_hours(el.text.strip())
                if age_h is not None:
                    if age_h <= 72.0:
                        fresh_72h += 1
                    if age_h <= 336.0:
                        fresh_14d += 1
                    break
    alive = len(entries) >= 2 and (fresh_14d >= 1 or len(sample_titles) >= 3)
    return {
        **cand,
        "verified": alive,
        "feed_url": feed_url,
        "http_status": status,
        "fresh_72h": fresh_72h,
        "fresh_14d": fresh_14d,
        "sample_titles": sample_titles,
        "error": "" if alive else "stale_or_empty_rss",
    }


async def _verify_browser_batch_async(cands: list[dict[str, Any]], *, concurrency: int = 4) -> list[dict[str, Any]]:
    """Open HTML/JS and Paid-OSS candidate pages in real headless Chrome via Playwright."""
    if not cands:
        return []
    from playwright.async_api import async_playwright

    results: list[dict[str, Any]] = []
    sem = asyncio.Semaphore(max(1, concurrency))

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path=CHROME_PATH,
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        )
        try:
            async def _check_one(cand: dict[str, Any]) -> dict[str, Any]:
                url = (cand.get("url") or "").strip()
                async with sem:
                    context = await browser.new_context(
                        user_agent=DEFAULT_UA,
                        viewport={"width": 1280, "height": 900},
                    )
                    page = await context.new_page()
                    try:
                        resp = await page.goto(url, wait_until="domcontentloaded", timeout=18000)
                        status = resp.status if resp is not None else 0
                        await page.wait_for_timeout(1800)
                        title = (await page.title() or "").strip()
                        body_text = (await page.inner_text("body") or "")[:4000]
                        low = (title + "\n" + body_text).lower()
                        for marker in _BLOCKED_PAGE_MARKERS:
                            if marker in low:
                                return {
                                    **cand,
                                    "verified": False,
                                    "http_status": status,
                                    "browser_title": title[:100],
                                    "error": f"blocked_or_captcha:{marker}",
                                    "fresh_72h": 0,
                                    "fresh_14d": 0,
                                }
                        if status != 200 or len(body_text.strip()) < 200:
                            return {
                                **cand,
                                "verified": False,
                                "http_status": status,
                                "browser_title": title[:100],
                                "error": f"http_{status}_or_empty",
                                "fresh_72h": 0,
                                "fresh_14d": 0,
                            }

                        # Check if it's actually a Discourse instance we didn't recognize
                        is_discourse = await page.evaluate(
                            "() => Boolean(document.querySelector('meta[name=\"generator\"][content*=\"Discourse\"]'))"
                        )
                        if is_discourse:
                            disc_res = await asyncio.to_thread(_verify_discourse_sync, cand)
                            if disc_res.get("verified"):
                                disc_res["source_kind"] = "discourse"
                                disc_res["browser_checked"] = True
                                return disc_res

                        # Extract candidate post links from rendered DOM
                        links = await page.evaluate(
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
                                    if (out.length >= 20) break;
                                }
                                return out;
                            }"""
                        )
                        # Check for freelance/bounty/order signals in extracted links
                        order_links = [
                            lk
                            for lk in links
                            if re.search(
                                r"\b(hire|hiring|bounty|paid|freelance|build|developer|script|bot|fix|needed|looking\s+for|project|automation|\$\d+)\b",
                                lk["title"],
                                re.IGNORECASE,
                            )
                        ]
                        alive = len(order_links) >= 2
                        return {
                            **cand,
                            "verified": alive,
                            "browser_checked": True,
                            "http_status": status,
                            "browser_title": title[:100],
                            "rendered_links_count": len(links),
                            "order_links_count": len(order_links),
                            "sample_titles": [lk["title"][:90] for lk in order_links[:4]],
                            "fresh_72h": len(order_links),
                            "fresh_14d": len(order_links),
                            "error": "" if alive else "no_order_listings_in_dom",
                        }
                    except Exception as exc:
                        return {
                            **cand,
                            "verified": False,
                            "browser_checked": True,
                            "http_status": 0,
                            "error": f"browser_error:{type(exc).__name__}:{str(exc)[:90]}",
                            "fresh_72h": 0,
                            "fresh_14d": 0,
                        }
                    finally:
                        await context.close()

            results = list(await asyncio.gather(*(_check_one(c) for c in cands)))
        finally:
            await browser.close()
    return results


async def verify_all_candidates(
    candidates: list[dict[str, Any]],
    *,
    existing_catalog_path: Path = CATALOG_PATH,
    browser_concurrency: int = 4,
) -> dict[str, Any]:
    """Verify all candidates (fast HTTP/RSS/Discourse + real Chrome Playwright)."""
    started = time.monotonic()

    # Merge existing catalog boards so proven boards are re-verified too
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    if existing_catalog_path.is_file():
        try:
            old = json.loads(existing_catalog_path.read_text(encoding="utf-8"))
            for b in old.get("boards") or []:
                u = (b.get("category_json_url") or b.get("base_url") or "").strip()
                if u and u.lower() not in seen:
                    seen.add(u.lower())
                    merged.append(
                        {
                            "id": b.get("id", ""),
                            "name": b.get("name", ""),
                            "url": u.removesuffix(".json"),
                            "feed_or_json_url": u,
                            "source_kind": "discourse",
                            "region": "US_USD",
                            "niche": b.get("niche", "fullstack_saas_mvp"),
                            "why": b.get("notes", ""),
                            "discovered_by": "existing_v5",
                        }
                    )
        except Exception:
            pass

    for c in candidates:
        u = (c.get("url") or "").strip()
        if not u:
            continue
        blocked, _ = is_blocked_candidate_url(u)
        if blocked:
            continue
        key = u.rstrip("/").lower()
        if key in seen:
            continue
        seen.add(key)
        merged.append(c)

    discourse_cands = [c for c in merged if c.get("source_kind") == "discourse"]
    reddit_cands = [c for c in merged if c.get("source_kind") == "reddit_rss"]
    tg_cands = [c for c in merged if c.get("source_kind") == "tg_web"]
    rss_cands = [c for c in merged if c.get("source_kind") == "rss"]
    browser_cands = [c for c in merged if c.get("source_kind") in ("html_js", "paid_oss")]

    sem_http = asyncio.Semaphore(12)

    async def _run_sync_in_sem(fn: Any, item: dict[str, Any]) -> dict[str, Any]:
        async with sem_http:
            return await asyncio.to_thread(fn, item)

    disc_res, red_res, tg_res, rss_res, br_res = await asyncio.gather(
        asyncio.gather(*(_run_sync_in_sem(_verify_discourse_sync, c) for c in discourse_cands)),
        asyncio.gather(*(_run_sync_in_sem(_verify_reddit_rss_sync, c) for c in reddit_cands)),
        asyncio.gather(*(_run_sync_in_sem(_verify_tg_web_sync, c) for c in tg_cands)),
        asyncio.gather(*(_run_sync_in_sem(_verify_rss_sync, c) for c in rss_cands)),
        _verify_browser_batch_async(browser_cands, concurrency=browser_concurrency),
    )

    all_res = [*disc_res, *red_res, *tg_res, *rss_res, *br_res]

    # Deduplicate verified items by normalized endpoint
    verified_discourse: list[dict[str, Any]] = []
    seen_disc: set[str] = set()
    for r in sorted(all_res, key=lambda x: (-int(x.get("fresh_72h", 0)), -int(x.get("fresh_14d", 0)))):
        if not r.get("verified"):
            continue
        if r.get("source_kind") == "discourse" and r.get("category_json_url"):
            k = r["category_json_url"].lower()
            if k in seen_disc:
                continue
            seen_disc.add(k)
            verified_discourse.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "base_url": r["base_url"],
                    "category_json_url": r["category_json_url"],
                    "niche": r.get("niche", "fullstack_saas_mvp"),
                    "region": r.get("region", "US_USD"),
                    "priority": 10 if r.get("fresh_72h", 0) >= 2 else 8,
                    "enabled": True,
                    "fetch_topic_details": True,
                    "allow_auto_closed": bool(r.get("allow_auto_closed", False)),
                    "fresh_72h": int(r.get("fresh_72h", 0)),
                    "fresh_14d": int(r.get("fresh_14d", 0)),
                    "notes": r.get("why", ""),
                }
            )

    verified_reddit: list[dict[str, Any]] = []
    seen_sub: set[str] = set()
    for r in red_res:
        if not r.get("verified"):
            continue
        sub = str(r.get("subreddit") or "").lower()
        if not sub or sub in seen_sub:
            continue
        seen_sub.add(sub)
        verified_reddit.append(
            {
                "id": f"reddit_{sub}",
                "subreddit": r["subreddit"],
                "rss_url": r["rss_url"],
                "region": "US_USD",
                "enabled": True,
                "fresh_72h": int(r.get("fresh_72h", 0)),
                "hiring_hits": int(r.get("hiring_hits", 0)),
            }
        )

    verified_kz_tg: list[dict[str, Any]] = []
    seen_tg: set[str] = set()
    for r in tg_res:
        if not r.get("verified"):
            continue
        ch = str(r.get("channel") or "").lower()
        if not ch or ch in seen_tg:
            continue
        seen_tg.add(ch)
        verified_kz_tg.append(
            {
                "id": f"kz_tg_{ch}",
                "channel": r["channel"],
                "url": r["url"],
                "region": "KZ_KZT",
                "enabled": True,
                "fresh_72h": int(r.get("fresh_72h", 0)),
                "kz_signals": int(r.get("kz_signals", 0)),
                "rub_signals": int(r.get("rub_signals", 0)),
            }
        )

    verified_rss: list[dict[str, Any]] = []
    seen_rss: set[str] = set()
    for r in rss_res:
        if not r.get("verified"):
            continue
        fu = str(r.get("feed_url") or "").lower()
        if not fu or fu in seen_rss:
            continue
        seen_rss.add(fu)
        verified_rss.append(
            {
                "id": r["id"],
                "name": r["name"],
                "feed_url": r["feed_url"],
                "region": r.get("region", "US_USD"),
                "enabled": True,
                "fresh_72h": int(r.get("fresh_72h", 0)),
            }
        )

    verified_browser: list[dict[str, Any]] = []
    seen_br: set[str] = set()
    for r in br_res:
        if not r.get("verified") or r.get("source_kind") == "discourse":
            continue
        u = str(r.get("url") or "").rstrip("/").lower()
        if not u or u in seen_br:
            continue
        seen_br.add(u)
        verified_browser.append(
            {
                "id": r["id"],
                "name": r["name"],
                "url": r["url"],
                "region": r.get("region", "US_USD"),
                "niche": r.get("niche", "fullstack_saas_mvp"),
                "enabled": True,
                "order_links_count": int(r.get("order_links_count", 0)),
                "browser_title": r.get("browser_title", ""),
            }
        )

    elapsed = round(time.monotonic() - started, 2)
    catalog_v6 = {
        "version": "6.0",
        "schema": "tg-scout.v6-verified-catalog",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "regions": ["US_USD", "KZ_KZT"],
        "excluded_currencies": ["RUB", "RUR"],
        "max_age_hours": 72,
        "boards": verified_discourse,
        "reddit_hiring_subs": verified_reddit,
        "kz_tg_channels": verified_kz_tg,
        "rss_feeds": verified_rss,
        "browser_boards": verified_browser,
    }
    return {
        "elapsed_sec": elapsed,
        "total_tested": len(all_res),
        "verified_counts": {
            "discourse": len(verified_discourse),
            "reddit_hiring": len(verified_reddit),
            "kz_tg": len(verified_kz_tg),
            "rss": len(verified_rss),
            "browser_js": len(verified_browser),
        },
        "catalog": catalog_v6,
        "details": all_res,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify candidate sources live with Chrome + HTTP probes.")
    parser.add_argument("--candidates", type=Path, default=CANDIDATES_PATH)
    parser.add_argument("--catalog-out", type=Path, default=CATALOG_PATH)
    parser.add_argument("--report-out", type=Path, default=VERIFY_REPORT_PATH)
    parser.add_argument("--browser-concurrency", type=int, default=4)
    parser.add_argument("--write-catalog", action="store_true")
    args = parser.parse_args(argv)

    data = json.loads(args.candidates.read_text(encoding="utf-8"))
    cands = data.get("candidates") or []
    result = asyncio.run(
        verify_all_candidates(
            cands,
            existing_catalog_path=args.catalog_out,
            browser_concurrency=args.browser_concurrency,
        )
    )
    args.report_out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.write_catalog:
        args.catalog_out.write_text(
            json.dumps(result["catalog"], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    print(
        f"Browser + Live Verification DONE in {result['elapsed_sec']}s | "
        f"tested={result['total_tested']} | verified={result['verified_counts']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
