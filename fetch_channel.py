#!/usr/bin/env python3
"""Lightweight t.me/s/<username> parser using stdlib only (no bs4 needed)."""
import sys
import re
import json
import html
import urllib.request
import urllib.error
from datetime import datetime, timezone

try:
    import payment_policy
except ImportError:
    payment_policy = None

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

IGNORE_HANDLES = {
    "s", "share", "joinchat", "addstickers", "addtheme", "proxy", "socks",
    "iv", "login", "contact", "faq", "privacy", "telegram", "botfather",
    "durov", "username", "channel", "c", "boost", "giftcode", "addemoji",
    "addlist", "setlanguage", "confirmphone", "web", "bg", "msg", "post",
}

def clean_html(s: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{2,}", "\n", s)
    return s.strip()

def extract_mentions_and_links(raw_html: str, self_user: str) -> list[str]:
    found = set()
    # t.me/<user> or t.me/s/<user>
    for m in re.finditer(r"https?://(?:www\.)?t(?:elegram)?\.me/(?:s/)?([A-Za-z0-9_]{4,32})", raw_html):
        u = m.group(1)
        if u.lower() not in IGNORE_HANDLES and u.lower() != self_user.lower():
            found.add(u)
    # @username
    for m in re.finditer(r"@([A-Za-z][A-Za-z0-9_]{4,31})", raw_html):
        u = m.group(1)
        if u.lower() not in IGNORE_HANDLES and u.lower() != self_user.lower():
            found.add(u)
    return sorted(found)

def parse_subscribers(page: str) -> str:
    # e.g. <div class="tgme_channel_info_counter"><span class="counter_value">12.3K</span><span class="counter_type">subscribers</span></div>
    m = re.search(
        r'<span class="counter_value">([^<]+)</span>\s*<span class="counter_type">\s*(?:subscribers|подписчик)',
        page,
        flags=re.I,
    )
    if m:
        return m.group(1).strip()
    m = re.search(r'<div class="tgme_page_extra">([^<]+)</div>', page)
    if m:
        return m.group(1).strip()
    return ""

def check_channel(username: str, max_posts: int = 12, timeout: int = 12) -> dict:
    username = username.strip().lstrip("@")
    username = re.sub(r"^https?://(?:www\.)?t(?:elegram)?\.me/(?:s/)?", "", username).split("/")[0].split("?")[0]
    url = f"https://t.me/s/{username}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ru,en;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            final_url = resp.geturl()
            body = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as e:
        return {"username": username, "status": "http_error", "code": e.code, "url": url}
    except Exception as e:
        return {"username": username, "status": "error", "error": str(e), "url": url}

    # Check if redirected away from /s/ (often a group/chat, personal account, bot, or non-existent)
    is_s_page = ("tgme_channel_history" in body) or ("tgme_widget_message_wrap" in body)
    if not is_s_page:
        title_m = re.search(r'<div class="tgme_page_title"[^>]*>\s*<span[^>]*>(.*?)</span>', body, flags=re.S)
        extra_m = re.search(r'<div class="tgme_page_extra"[^>]*>(.*?)</div>', body, flags=re.S)
        desc_m = re.search(r'<div class="tgme_page_description"[^>]*>(.*?)</div>', body, flags=re.S)
        title = clean_html(title_m.group(1)) if title_m else ""
        extra = clean_html(extra_m.group(1)) if extra_m else ""
        desc = clean_html(desc_m.group(1)) if desc_m else ""
        kind = "unknown"
        if re.search(r"\bmembers\b|\bmember\b|участник", extra, flags=re.I):
            kind = "chat_or_group"
        elif username.lower().endswith("bot") or "monthly users" in extra.lower():
            kind = "bot"
        elif title and extra.startswith("@"):
            kind = "user_or_no_preview"
        elif "If you have Telegram" in body and not title:
            kind = "not_found"
        return {"username": username, "status": "no_s_feed", "kind": kind, "final_url": final_url, "title": title, "extra": extra, "desc": desc[:250]}

    title_m = re.search(r'<div class="tgme_channel_info_header_title"[^>]*>\s*<span[^>]*>(.*?)</span>', body, flags=re.S)
    desc_m = re.search(r'<div class="tgme_channel_info_description"[^>]*>(.*?)</div>', body, flags=re.S)
    title = clean_html(title_m.group(1)) if title_m else username
    desc = clean_html(desc_m.group(1)) if desc_m else ""
    subs = parse_subscribers(body)

    blocks = body.split('tgme_widget_message_wrap')
    posts = []
    all_links = set()
    for blk in blocks[1:]:
        dt_m = re.search(r'<time datetime="([^"]+)"', blk)
        txt_m = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', blk, flags=re.S)
        post_id_m = re.search(r'data-post="([^"]+)"', blk)
        if not dt_m:
            continue
        dt = dt_m.group(1)
        raw_txt = txt_m.group(1) if txt_m else ""
        txt = clean_html(raw_txt)
        if raw_txt:
            for u in extract_mentions_and_links(raw_txt, username):
                all_links.add(u)
        posts.append({"id": post_id_m.group(1) if post_id_m else "", "date": dt, "text": txt[:300]})

    if desc_m:
        for u in extract_mentions_and_links(desc_m.group(1), username):
            all_links.add(u)

    recent_posts = posts[-max_posts:]
    last_date = recent_posts[-1]["date"] if recent_posts else ""

    res = {
        "username": username, "status": "ok", "title": title, "subscribers": subs,
        "description": desc[:300], "post_count_in_page": len(posts), "last_date": last_date,
        "recent_posts": recent_posts, "mentions": sorted(all_links)
    }

    if payment_policy:
        res["legal_docs_posts"] = sum(1 for p in recent_posts if payment_policy.detect_legal_docs_requirement(p["text"])[0])
        res["kzt_posts"] = sum(1 for p in recent_posts if payment_policy.detect_kzt_payment_extended(p["text"])[0])
        res["crypto_posts"] = sum(1 for p in recent_posts if payment_policy.detect_crypto_payment_extended(p["text"])[0])

    return res

if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print("Usage: fetch_channel.py <username> [<username>...]", file=sys.stderr)
        sys.exit(1)
    results = [check_channel(a) for a in args]
    print(json.dumps(results, ensure_ascii=False, indent=2))