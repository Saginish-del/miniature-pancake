#!/usr/bin/env python3
"""Lightweight t.me/s/<username> parser using stdlib only (no bs4 needed)."""
import sys
import re
import json
import html
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, timezone

try:
    import payment_policy
except ImportError:
    payment_policy = None

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

MAX_RESPONSE_BYTES = 4 * 1024 * 1024 + 1

IGNORE_HANDLES = {
    "s", "share", "joinchat", "addstickers", "addtheme", "proxy", "socks",
    "iv", "login", "contact", "faq", "privacy", "telegram", "botfather",
    "durov", "username", "channel", "c", "boost", "giftcode", "addemoji",
    "addlist", "setlanguage", "confirmphone", "web", "bg", "msg", "post",
}

_RE_BR = re.compile(r"<br\s*/?>", flags=re.I)
_RE_TAG = re.compile(r"<[^>]+>")
_RE_HSPACE = re.compile(r"[ \t]+")
_RE_MULTI_NL = re.compile(r"\n{2,}")
_RE_TME_LINK = re.compile(r"https?://(?:www\.)?t(?:elegram)?\.me/(?:s/)?([A-Za-z0-9_]{4,32})")
_RE_MENTION = re.compile(r"@([A-Za-z][A-Za-z0-9_]{4,31})")
_RE_SUBSCRIBERS = re.compile(
    r'<span class="counter_value">([^<]+)</span>\s*<span class="counter_type">\s*(?:subscribers|подписчик)',
    flags=re.I,
)
_RE_PAGE_EXTRA_SIMPLE = re.compile(r'<div class="tgme_page_extra">([^<]+)</div>')
_RE_TME_PREFIX = re.compile(r"^https?://(?:www\.)?t(?:elegram)?\.me/(?:s/)?")
_RE_PAGE_TITLE = re.compile(r'<div class="tgme_page_title"[^>]*>\s*<span[^>]*>(.*?)</span>', flags=re.S)
_RE_PAGE_EXTRA = re.compile(r'<div class="tgme_page_extra"[^>]*>(.*?)</div>', flags=re.S)
_RE_PAGE_DESC = re.compile(r'<div class="tgme_page_description"[^>]*>(.*?)</div>', flags=re.S)
_RE_MEMBERS = re.compile(r"\bmembers\b|\bmember\b|участник", flags=re.I)
_RE_CHANNEL_TITLE = re.compile(
    r'<div class="tgme_channel_info_header_title"[^>]*>\s*<span[^>]*>(.*?)</span>',
    flags=re.S,
)
_RE_CHANNEL_DESC = re.compile(
    r'<div class="tgme_channel_info_description"[^>]*>(.*?)</div>',
    flags=re.S,
)
_RE_MSG_TIME = re.compile(r'<time datetime="([^"]+)"')
_RE_MSG_TEXT = re.compile(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', flags=re.S)
_RE_MSG_POST_ID = re.compile(r'data-post="([^"]+)"')

def clean_html(s: str) -> str:
    s = _RE_BR.sub("\n", s)
    s = _RE_TAG.sub(" ", s)
    s = html.unescape(s)
    s = _RE_HSPACE.sub(" ", s)
    s = _RE_MULTI_NL.sub("\n", s)
    return s.strip()

def extract_mentions_and_links(raw_html: str, self_user: str) -> list[str]:
    found = set()
    # t.me/<user> or t.me/s/<user>
    for m in _RE_TME_LINK.finditer(raw_html):
        u = m.group(1)
        if u.lower() not in IGNORE_HANDLES and u.lower() != self_user.lower():
            found.add(u)
    # @username
    for m in _RE_MENTION.finditer(raw_html):
        u = m.group(1)
        if u.lower() not in IGNORE_HANDLES and u.lower() != self_user.lower():
            found.add(u)
    return sorted(found)

def parse_subscribers(page: str) -> str:
    # e.g. <div class="tgme_channel_info_counter"><span class="counter_value">12.3K</span><span class="counter_type">subscribers</span></div>
    m = _RE_SUBSCRIBERS.search(page)
    if m:
        return m.group(1).strip()
    m = _RE_PAGE_EXTRA_SIMPLE.search(page)
    if m:
        return m.group(1).strip()
    return ""

def check_channel(username: str, max_posts: int = 12, timeout: int = 12) -> dict:
    username = username.strip().lstrip("@")
    username = _RE_TME_PREFIX.sub("", username).split("/")[0].split("?")[0]
    url = f"https://t.me/s/{username}"
    parsed_url = urllib.parse.urlparse(url)
    if parsed_url.scheme not in ("http", "https"):
        return {"username": username, "status": "error", "error": f"invalid url scheme: {parsed_url.scheme}", "url": url}
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ru,en;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            final_url = resp.geturl()
            raw_bytes = resp.read(MAX_RESPONSE_BYTES)
            if len(raw_bytes) >= MAX_RESPONSE_BYTES:
                return {"username": username, "status": "error", "error": "response too large", "url": url}
            body = raw_bytes.decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as e:
        return {"username": username, "status": "http_error", "code": e.code, "url": url}
    except Exception as e:
        return {"username": username, "status": "error", "error": str(e), "url": url}

    # Check if redirected away from /s/ (often a group/chat, personal account, bot, or non-existent)
    is_s_page = ("tgme_channel_history" in body) or ("tgme_widget_message_wrap" in body)
    if not is_s_page:
        title_m = _RE_PAGE_TITLE.search(body)
        extra_m = _RE_PAGE_EXTRA.search(body)
        desc_m = _RE_PAGE_DESC.search(body)
        title = clean_html(title_m.group(1)) if title_m else ""
        extra = clean_html(extra_m.group(1)) if extra_m else ""
        desc = clean_html(desc_m.group(1)) if desc_m else ""
        kind = "unknown"
        if _RE_MEMBERS.search(extra):
            kind = "chat_or_group"
        elif username.lower().endswith("bot") or "monthly users" in extra.lower():
            kind = "bot"
        elif title and extra.startswith("@"):
            kind = "user_or_no_preview"
        elif "If you have Telegram" in body and not title:
            kind = "not_found"
        return {"username": username, "status": "no_s_feed", "kind": kind, "final_url": final_url, "title": title, "extra": extra, "desc": desc[:250]}

    title_m = _RE_CHANNEL_TITLE.search(body)
    desc_m = _RE_CHANNEL_DESC.search(body)
    title = clean_html(title_m.group(1)) if title_m else username
    desc = clean_html(desc_m.group(1)) if desc_m else ""
    subs = parse_subscribers(body)

    blocks = body.split('tgme_widget_message_wrap')
    posts = []
    all_links = set()
    for blk in blocks[1:]:
        dt_m = _RE_MSG_TIME.search(blk)
        txt_m = _RE_MSG_TEXT.search(blk)
        post_id_m = _RE_MSG_POST_ID.search(blk)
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
