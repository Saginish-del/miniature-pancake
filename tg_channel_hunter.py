"""Automated verifier & snowball hunter for direct-contact public Telegram channels.

Scrapes public web previews (https://t.me/s/<channel>), audits message blocks
for KYC platform walls, legal-entity/paperwork requirements, direct contacts,
Kazakhstan/crypto payment signals, liveness, and candidate snowball mentions.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
import html
import json
import re
import sys
from typing import Iterable, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

try:
    import aiohttp  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - stdlib fallback
    aiohttp = None  # type: ignore[assignment]

from payment_policy import (
    detect_crypto_payment_extended,
    detect_kzt_payment_extended,
    detect_legal_docs_requirement,
)

__all__ = [
    "ChannelAuditResult",
    "PLATFORM_WALL_MARKERS",
    "analyze_channel_html",
    "fetch_channel_html",
    "format_leaderboard",
    "main",
]

_DEFAULT_MIN_DATE = "2026-10-01"
_DEFAULT_TIMEOUT_SEC = 20.0
_MAX_BODY_BYTES = 3 * 1024 * 1024
MAX_RESPONSE_BYTES = 4 * 1024 * 1024 + 1
_MAX_CONCURRENCY = 5
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

PLATFORM_WALL_MARKERS: tuple[str, ...] = (
    "fl.ru",
    "kwork.ru",
    "freelancehunt",
    "hh.ru",
    "intwork.top",
    "finder.work",
    "leadradar",
    "tg_lead0",
    "upwork",
    "deel",
)

_PLATFORM_WALL_HANDLES: frozenset[str] = frozenset(
    {
        "tg_lead0",
        "leadradar",
        "finder_work",
        "finderwork",
        "intwork",
        "kwork",
        "freelancehunt",
        "upwork",
        "deel",
    }
)

_RESERVED_TG_PATHS: frozenset[str] = frozenset(
    {
        "s",
        "c",
        "joinchat",
        "share",
        "addstickers",
        "addemoji",
        "addlist",
        "iv",
        "boost",
        "proxy",
        "socks",
        "login",
        "contact",
        "faq",
        "privacy",
        "blog",
        "apps",
        "tos",
        "setlanguage",
        "confirmphone",
        "bg",
        "theme",
        "nft",
        "stars",
        "premium",
    }
)

_WRAP_SPLIT_RE = re.compile(
    r'(?=<div[^>]+class="[^"]*tgme_widget_message_wrap\b)',
    re.IGNORECASE,
)
_DATA_POST_SPLIT_RE = re.compile(
    r'(?=<div[^>]+data-post="[^"]+/\d+")',
    re.IGNORECASE,
)
_DATA_POST_RE = re.compile(r'data-post="([^"/]+)/(\d+)"', re.IGNORECASE)
_TIME_RE = re.compile(r'<time[^>]+datetime="([^"]+)"', re.IGNORECASE)
_MSG_TEXT_RE = re.compile(
    r'<div[^>]+class="[^"]*tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
    re.IGNORECASE | re.DOTALL,
)
_HREF_RE = re.compile(r'<a\b[^>]*\bhref=["\']([^"\']+)["\']', re.IGNORECASE)
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_BLOCK_CLOSE_RE = re.compile(r"</(?:p|div|blockquote|pre|li)>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_H_WS_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")

_AT_HANDLE_RE = re.compile(r"(?<![A-Za-z0-9_])@([A-Za-z][A-Za-z0-9_]{3,31})\b")
_TME_LINK_RE = re.compile(
    r"(?:https?://)?(?:www\.)?t(?:elegram)?\.me/(?:s/)?([A-Za-z][A-Za-z0-9_]{3,31})(?=[/?#\"'\s<)]|$)",
    re.IGNORECASE,
)
_WAME_RE = re.compile(
    r"(?:https?://)?(?:wa\.me/\+?\d{7,15}|api\.whatsapp\.com/send\?[^\s\"'<>]*phone=\+?\d{7,15})",
    re.IGNORECASE,
)
_KZ_PHONE_RE = re.compile(
    r"(?<!\d)\+7[\s\-()]*7\d{2}[\s\-()]*\d{3}[\s\-()]*\d{2}[\s\-()]*\d{2}(?!\d)"
)
_PLATFORM_WALL_RE = re.compile(
    "(?:" + "|".join(re.escape(marker) for marker in PLATFORM_WALL_MARKERS) + ")",
    re.IGNORECASE,
)
_USERNAME_CLEAN_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?t(?:elegram)?\.me/(?:s/)?", re.IGNORECASE
)

_VERDICT_PRIORITY: dict[str, int] = {
    "RECOMMEND": 4,
    "BORDERLINE": 3,
    "REJECT_DOCS_HEAVY": 2,
    "REJECT_PLATFORM_WALL": 1,
    "REJECT_DEAD": 0,
}


@dataclass(slots=True)
class ChannelAuditResult:
    """Audit summary for a single public Telegram channel."""

    username: str
    is_alive: bool
    latest_date: str
    messages_checked: int
    platform_wall_count: int
    docs_blocked_count: int
    direct_contact_count: int
    kz_hits: int
    crypto_hits: int
    purity_score: int
    verdict: str
    discovered_mentions: list[str] = field(default_factory=list)


def _normalize_username(raw: str) -> str:
    """Normalize a Telegram channel handle or URL to bare lowercase username."""
    cleaned = (raw or "").strip()
    cleaned = _USERNAME_CLEAN_RE.sub("", cleaned)
    cleaned = cleaned.lstrip("@").split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    return cleaned.strip().lower()


def _clean_message_html(raw_html: str) -> str:
    """Convert Telegram message HTML into readable plain text."""
    if not raw_html:
        return ""
    text = _BR_RE.sub("\n", raw_html)
    text = _BLOCK_CLOSE_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    lines = [_H_WS_RE.sub(" ", line).strip() for line in text.splitlines()]
    cleaned = "\n".join(lines)
    cleaned = _MULTI_NL_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def _parse_iso_date(raw_dt: str) -> str:
    """Normalize an ISO-8601 timestamp string to UTC YYYY-MM-DD."""
    cleaned = (raw_dt or "").strip()
    if not cleaned:
        return ""
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError:
        if len(cleaned) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}$", cleaned[:10]):
            return cleaned[:10]
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).date().isoformat()


def _split_message_blocks(html_text: str) -> list[str]:
    """Split t.me/s HTML into individual message blocks."""
    wrap_parts = [
        part
        for part in _WRAP_SPLIT_RE.split(html_text)
        if "tgme_widget_message_wrap" in part.lower()
    ]
    if wrap_parts:
        return wrap_parts
    return [
        part
        for part in _DATA_POST_SPLIT_RE.split(html_text)
        if _DATA_POST_RE.search(part)
    ]


def _is_valid_handle(candidate: str, *, excluded: frozenset[str]) -> bool:
    low = candidate.lower().strip()
    if not low or len(low) < 4:
        return False
    if low in excluded or low in _RESERVED_TG_PATHS or low in _PLATFORM_WALL_HANDLES:
        return False
    if low.endswith("bot"):
        return False
    return True


def _block_has_platform_wall(block: str, hrefs: Sequence[str], plain_text: str) -> bool:
    """Return True if any link (including inline buttons) or text hits a KYC platform wall."""
    for href in hrefs:
        if _PLATFORM_WALL_RE.search(href):
            return True
    if plain_text and _PLATFORM_WALL_RE.search(plain_text):
        return True
    if block and _PLATFORM_WALL_RE.search(html.unescape(block)):
        # Guard against matching channel CSS/metadata outside message content when hrefs absent.
        return any(_PLATFORM_WALL_RE.search(h) for h in hrefs)
    return False


def _block_has_direct_contact(
    plain_text: str,
    hrefs: Sequence[str],
    *,
    excluded: frozenset[str],
) -> bool:
    """Return True if a message contains at least one direct human contact."""
    for match in _AT_HANDLE_RE.finditer(plain_text):
        if _is_valid_handle(match.group(1), excluded=excluded):
            return True

    for source in (plain_text, *hrefs):
        if _WAME_RE.search(source):
            return True
        for match in _TME_LINK_RE.finditer(source):
            if _is_valid_handle(match.group(1), excluded=excluded):
                return True

    if _KZ_PHONE_RE.search(plain_text):
        return True

    return False


def _extract_mentions(
    plain_text: str,
    hrefs: Sequence[str],
    *,
    excluded: frozenset[str],
) -> list[str]:
    """Extract candidate Telegram handles from links and @mentions."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(raw_handle: str) -> None:
        low = raw_handle.lower().strip()
        if low in seen or not _is_valid_handle(low, excluded=excluded):
            return
        seen.add(low)
        found.append(low)

    for href in hrefs:
        for match in _TME_LINK_RE.finditer(href):
            _add(match.group(1))
    for match in _TME_LINK_RE.finditer(plain_text):
        _add(match.group(1))
    for match in _AT_HANDLE_RE.finditer(plain_text):
        _add(match.group(1))

    return found


def analyze_channel_html(
    username: str,
    html_text: str,
    *,
    min_date: str = _DEFAULT_MIN_DATE,
) -> ChannelAuditResult:
    """Pure offline analyzer for public Telegram web preview HTML (https://t.me/s/<ch>)."""
    norm_user = _normalize_username(username)
    norm_min_date = _parse_iso_date(min_date) if min_date else ""

    if not html_text or not norm_user:
        return ChannelAuditResult(
            username=norm_user or str(username or "").strip().lower(),
            is_alive=False,
            latest_date="",
            messages_checked=0,
            platform_wall_count=0,
            docs_blocked_count=0,
            direct_contact_count=0,
            kz_hits=0,
            crypto_hits=0,
            purity_score=0,
            verdict="REJECT_DEAD",
            discovered_mentions=[],
        )

    blocks = _split_message_blocks(html_text)
    messages_checked = 0
    platform_wall_count = 0
    docs_blocked_count = 0
    direct_contact_count = 0
    kz_hits = 0
    crypto_hits = 0
    latest_date = ""
    mention_counts: Counter[str] = Counter()

    for block in blocks:
        text_match = _MSG_TEXT_RE.search(block)
        raw_msg_html = text_match.group(1) if text_match else ""
        plain_text = _clean_message_html(raw_msg_html)
        hrefs = [html.unescape(m.group(1)) for m in _HREF_RE.finditer(block)]

        if not plain_text and not hrefs:
            continue

        messages_checked += 1

        time_match = _TIME_RE.search(block)
        if time_match:
            msg_date = _parse_iso_date(time_match.group(1))
            if msg_date and msg_date > latest_date:
                latest_date = msg_date

        post_match = _DATA_POST_RE.search(block)
        post_channel = post_match.group(1).strip().lower() if post_match else ""
        excluded = frozenset({h for h in (norm_user, post_channel) if h})

        if _block_has_platform_wall(block, hrefs, plain_text):
            platform_wall_count += 1

        if plain_text:
            is_docs_blocked, _ = detect_legal_docs_requirement(plain_text)
            if is_docs_blocked:
                docs_blocked_count += 1

            is_kz, _ = detect_kzt_payment_extended(plain_text)
            if is_kz:
                kz_hits += 1

            is_crypto, _ = detect_crypto_payment_extended(plain_text)
            if is_crypto:
                crypto_hits += 1

        if _block_has_direct_contact(plain_text, hrefs, excluded=excluded):
            direct_contact_count += 1

        for mention in _extract_mentions(plain_text, hrefs, excluded=excluded):
            mention_counts[mention] += 1

    is_alive = messages_checked > 0 and (
        not norm_min_date or (bool(latest_date) and latest_date >= norm_min_date)
    )

    if not is_alive:
        purity_score = 0
        verdict = "REJECT_DEAD"
    else:
        wall_ratio = platform_wall_count / messages_checked
        docs_ratio = docs_blocked_count / messages_checked
        direct_ratio = direct_contact_count / messages_checked
        bonus_ratio = min(1.0, (kz_hits + crypto_hits) / messages_checked)

        raw_score = (
            40.0
            + 45.0 * direct_ratio
            + 15.0 * bonus_ratio
            - 90.0 * wall_ratio
            - 60.0 * docs_ratio
        )
        purity_score = max(0, min(100, int(round(raw_score))))

        if wall_ratio >= 0.30:
            verdict = "REJECT_PLATFORM_WALL"
        elif docs_ratio >= 0.35:
            verdict = "REJECT_DOCS_HEAVY"
        elif purity_score >= 65 and direct_contact_count >= 1:
            verdict = "RECOMMEND"
        else:
            verdict = "BORDERLINE"

    discovered_mentions = [
        handle for handle, _ in sorted(mention_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    return ChannelAuditResult(
        username=norm_user,
        is_alive=is_alive,
        latest_date=latest_date,
        messages_checked=messages_checked,
        platform_wall_count=platform_wall_count,
        docs_blocked_count=docs_blocked_count,
        direct_contact_count=direct_contact_count,
        kz_hits=kz_hits,
        crypto_hits=crypto_hits,
        purity_score=purity_score,
        verdict=verdict,
        discovered_mentions=discovered_mentions,
    )


def _fetch_channel_html_urllib(username: str, timeout: float) -> str:
    url = f"https://t.me/s/{username}"
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")
    req = Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ru,en-US;q=0.9,en;q=0.8",
        },
    )
    try:
        with urlopen(req, timeout=timeout) as resp:  # nosec B310
            data = resp.read(_MAX_BODY_BYTES)
            return data.decode("utf-8", errors="replace")
    except (HTTPError, URLError, TimeoutError, OSError):
        return ""


async def fetch_channel_html(
    username: str,
    *,
    timeout: float = _DEFAULT_TIMEOUT_SEC,
    session: "aiohttp.ClientSession | None" = None,  # type: ignore[name-defined]
) -> str:
    """Fetch public Telegram channel HTML using aiohttp when available, else urllib."""
    norm_user = _normalize_username(username)
    if not norm_user:
        return ""

    if aiohttp is None:
        return await asyncio.to_thread(_fetch_channel_html_urllib, norm_user, timeout)

    url = f"https://t.me/s/{norm_user}"
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru,en-US;q=0.9,en;q=0.8",
    }
    client_timeout = aiohttp.ClientTimeout(total=timeout)

    async def _do_get(active_session: "aiohttp.ClientSession") -> str:  # type: ignore[name-defined]
        try:
            async with active_session.get(
                url, headers=headers, timeout=client_timeout, allow_redirects=True
            ) as resp:
                if int(getattr(resp, "status", 0)) != 200:
                    return ""
                content = getattr(resp, "content", None)
                if content is not None and hasattr(content, "read"):
                    data = await content.read(MAX_RESPONSE_BYTES)
                else:
                    data = await resp.read(MAX_RESPONSE_BYTES)
                if len(data) > _MAX_BODY_BYTES:
                    data = data[:_MAX_BODY_BYTES]
                return data.decode("utf-8", errors="replace")
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            return ""

    if session is not None:
        return await _do_get(session)
    async with aiohttp.ClientSession() as owned_session:
        return await _do_get(owned_session)


def _sort_results(results: Iterable[ChannelAuditResult]) -> list[ChannelAuditResult]:
    return sorted(
        results,
        key=lambda r: (
            _VERDICT_PRIORITY.get(r.verdict, 0),
            r.purity_score,
            r.direct_contact_count,
            -r.platform_wall_count,
            -r.docs_blocked_count,
        ),
        reverse=True,
    )


def format_leaderboard(results: Sequence[ChannelAuditResult]) -> str:
    """Format audit results into a clean console leaderboard table."""
    ordered = _sort_results(results)
    header = (
        f"{'CHANNEL':<24} {'VERDICT':<21} {'SCORE':>5} {'DATE':<10} "
        f"{'MSG':>3} {'DIR':>3} {'WALL':>4} {'DOCS':>4} {'KZ':>3} {'CR':>3}"
    )
    sep = "-" * len(header)
    lines = [header, sep]
    for item in ordered:
        date_str = item.latest_date or "-"
        lines.append(
            f"@{item.username:<23} {item.verdict:<21} {item.purity_score:>5} {date_str:<10} "
            f"{item.messages_checked:>3} {item.direct_contact_count:>3} "
            f"{item.platform_wall_count:>4} {item.docs_blocked_count:>4} "
            f"{item.kz_hits:>3} {item.crypto_hits:>3}"
        )
    return "\n".join(lines)


async def _audit_channels_async(
    channels: Sequence[str],
    *,
    min_date: str,
    timeout: float,
) -> list[ChannelAuditResult]:
    normalized = [_normalize_username(ch) for ch in channels]
    unique_channels = list(dict.fromkeys(ch for ch in normalized if ch))
    if not unique_channels:
        return []

    sem = asyncio.Semaphore(_MAX_CONCURRENCY)

    async def _bounded_fetch(
        ch: str, session: "aiohttp.ClientSession | None" = None  # type: ignore[name-defined]
    ) -> str:
        async with sem:
            return await fetch_channel_html(ch, timeout=timeout, session=session)

    if aiohttp is not None:
        async with aiohttp.ClientSession() as session:
            tasks = [_bounded_fetch(ch, session=session) for ch in unique_channels]
            html_pages = await asyncio.gather(*tasks)
    else:
        html_pages = [await _bounded_fetch(ch) for ch in unique_channels]

    return [
        analyze_channel_html(ch, page_html, min_date=min_date)
        for ch, page_html in zip(unique_channels, html_pages)
    ]


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint: python tg_channel_hunter.py ch1 ch2 ..."""
    parser = argparse.ArgumentParser(
        description="Verify public Telegram channels for direct contacts & zero platform walls."
    )
    parser.add_argument(
        "channels",
        nargs="+",
        help="Telegram channel usernames or t.me URLs to audit.",
    )
    parser.add_argument(
        "--min-date",
        default=_DEFAULT_MIN_DATE,
        help=f"Minimum latest message date (YYYY-MM-DD) to treat channel as alive (default: {_DEFAULT_MIN_DATE}).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=_DEFAULT_TIMEOUT_SEC,
        help=f"Per-channel HTTP timeout in seconds (default: {_DEFAULT_TIMEOUT_SEC}).",
    )
    parser.add_argument(
        "--snowball",
        action="store_true",
        help="Print top discovered snowball candidate mentions across audited channels.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output JSON array instead of text table.",
    )
    args = parser.parse_args(argv)

    results = asyncio.run(
        _audit_channels_async(
            args.channels,
            min_date=args.min_date,
            timeout=args.timeout,
        )
    )
    ordered = _sort_results(results)

    if args.json:
        payload = [
            {
                "username": r.username,
                "is_alive": r.is_alive,
                "latest_date": r.latest_date,
                "messages_checked": r.messages_checked,
                "platform_wall_count": r.platform_wall_count,
                "docs_blocked_count": r.docs_blocked_count,
                "direct_contact_count": r.direct_contact_count,
                "kz_hits": r.kz_hits,
                "crypto_hits": r.crypto_hits,
                "purity_score": r.purity_score,
                "verdict": r.verdict,
                "discovered_mentions": r.discovered_mentions,
            }
            for r in ordered
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(format_leaderboard(ordered))

    if args.snowball:
        audited_set = {r.username for r in ordered}
        candidates: Counter[str] = Counter()
        for r in ordered:
            for mention in r.discovered_mentions:
                if mention not in audited_set:
                    candidates[mention] += 1
        if candidates:
            top = ", ".join(f"@{name} ({cnt})" for name, cnt in candidates.most_common(20))
            print(f"\nSnowball candidates: {top}")
        else:
            print("\nSnowball candidates: none")

    return 0


if __name__ == "__main__":
    sys.exit(main())
