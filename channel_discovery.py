"""Channel discovery and validation for tg-scout (Python 3.12+, stdlib only).

Discovers public Telegram channels and groups with freelance IT/development
orders from local JSON catalogs, catalog HTML pages, cross-channel mentions,
seed channels, and optional duck-typed MTProto client queries.

Includes hardened username anti-spam/anti-gibberish filtering and strict
HTML preview validation so crypto/casino/spam accounts, gibberish handles,
and personal profiles cannot pollute the channels table.

Kurigram/Pyrogram is never imported at module import time.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
import html
import http.client
import json
import math
from pathlib import Path
import re
import socket
import ssl
from typing import Any
from urllib.parse import urljoin, urlsplit

from contracts import (
    BASE_DIR,
    DiscoveredChannel,
    DiscoveryReport,
    LeadStorageProtocol,
    normalize_chat_id,
)

__all__ = [
    "DEFAULT_DISCOVERY_KEYWORDS",
    "DEFAULT_CATALOG_FILES",
    "RESERVED_TG_HANDLES",
    "is_suspicious_username",
    "normalize_channel_link",
    "parse_subscribers_count",
    "extract_channel_links_from_text",
    "discover_from_catalog_files",
    "discover_from_catalog_html",
    "discover_from_mentions",
    "validate_channel_html",
    "ChannelDiscoveryService",
]

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

DEFAULT_DISCOVERY_KEYWORDS: tuple[str, ...] = (
    "заказ бот",
    "заказы разработка",
    "фриланс python",
    "парсер заказ",
    "тг бот заказ",
    "проекты it",
    "разработка сайтов заказы",
    "автоматизация заказ",
    "фриланс чат it",
    "telegram bot freelance",
    "python freelance orders",
    "it freelance jobs",
)

DEFAULT_CATALOG_FILES: tuple[str, ...] = (
    "channels.json",
    "recommended_channels.json",
    "search_found_channels.json",
    "hashtag_found_channels.json",
)

EXCLUDED_LIST_FILES: tuple[str, ...] = (
    "skipped.txt",
    "exchange_feeds.txt",
    "low_density_watch.txt",
)

RESERVED_TG_HANDLES: frozenset[str] = frozenset(
    {
        "s",
        "c",
        "joinchat",
        "share",
        "addstickers",
        "addtheme",
        "proxy",
        "socks",
        "iv",
        "login",
        "contact",
        "faq",
        "privacy",
        "telegram",
        "botfather",
        "durov",
        "username",
        "channel",
        "boost",
        "giftcode",
        "addemoji",
        "addlist",
        "setlanguage",
        "confirmphone",
        "web",
        "bg",
        "msg",
        "post",
    }
)

_USERNAME_RE = re.compile(r"^[a-z][a-z0-9_]{3,31}$")
_TME_LINK_RE = re.compile(
    r"(?:https?://)?(?:www\.)?t(?:elegram)?\.me/(?:s/)?([A-Za-z0-9_+][A-Za-z0-9_+-]{0,63})(?:/[^\s\"'<>\)\]]*)?",
    re.IGNORECASE,
)
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_.])@([A-Za-z][A-Za-z0-9_]{3,31})")
_SUBS_SUFFIX_RE = re.compile(
    r"(?<![\d.,])(\d+(?:[\s\u00a0]\d{3})*(?:[.,]\d+)?)(?:\s*([kKmMbBкКмМ])(?![a-zA-Zа-яА-ЯёЁ]))?"
)

# Substrings that are almost never part of legitimate IT/freelance channel handles.
_SPAM_USERNAME_SUBSTRINGS: tuple[str, ...] = (
    "usdt",
    "usdc",
    "xaut",
    "buyerr",
    "buyer",
    "obmen",
    "exchange",
    "casino",
    "kazino",
    "betting",
    "stavki",
    "crypto",
    "kripto",
    "airdrop",
    "forex",
    "binary",
    "gambling",
    "roulette",
    "jackpot",
    "arbitrage",
    "arbitrazh",
    "tradebot",
)

# Tokens matched ONLY on word/underscore/digit boundaries so e.g. 'python'
# (contains 'ton') and 'solution_it' (contains 'sol') are never rejected.
_SPAM_USERNAME_TOKENS: frozenset[str] = frozenset(
    {
        "btc",
        "eth",
        "icp",
        "sui",
        "bch",
        "xaut",
        "ton",
        "sol",
        "trx",
        "inj",
        "apt",
        "usdt",
        "usdc",
        "doge",
        "pepe",
        "shib",
        "xrp",
        "ada",
        "bnb",
        "avax",
        "matic",
        "ltc",
        "dot",
        "atom",
        "arb",
        "p2p",
        "buyer",
        "buyerr",
        "sell",
        "seller",
        "exchange",
        "obmen",
        "casino",
        "kazino",
        "bet",
        "bets",
        "betting",
        "poker",
        "slots",
        "crypto",
        "kripto",
        "invest",
        "investor",
        "pump",
        "dump",
        "drop",
        "airdrop",
        "scam",
        "phish",
        "forex",
    }
)

_USER_HEX_RE = re.compile(r"^user[0-9a-f]{8,}")
_LONG_HEX_RE = re.compile(r"[0-9a-f]{12,}")
_TICKER_DIGITS_RE = re.compile(r"[a-z]\d{3,}[a-z]")
_ALPHA_NUM_TOKEN_RE = re.compile(r"[a-z]+|\d+")
_CONSONANT_RUN_RE = re.compile(r"[bcdfghjklmnpqrstvwxz]+")
_STRICT_VOWELS = frozenset("aeiou")
_ARABIC_BLOCK_RE = re.compile(r"[\u0600-\u06FF]{4,}")

_ORDER_SIGNAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("заказ", re.compile(r"заказ", re.IGNORECASE)),
    ("фриланс", re.compile(r"фриланс", re.IGNORECASE)),
    ("тз", re.compile(r"(?<!\w)тз(?!\w)", re.IGNORECASE)),
    ("разработ", re.compile(r"разработ", re.IGNORECASE)),
    ("python", re.compile(r"\bpython\b|питон", re.IGNORECASE)),
    ("бот", re.compile(r"\bбот\w*|\bbots?\b", re.IGNORECASE)),
    ("сайт", re.compile(r"\bсайт\w*|\bwebsite\b|лендинг", re.IGNORECASE)),
    ("верстка", re.compile(r"в[её]рстк", re.IGNORECASE)),
    ("парсер", re.compile(r"парсер|парсинг|scrap(?:er|ing)", re.IGNORECASE)),
    ("бюджет", re.compile(r"бюджет|оплат|budget", re.IGNORECASE)),
    (
        "ищу разработчика",
        re.compile(r"ищу\s+разработ|нужен\s+(?:разработ|бот|скрипт|программист)", re.IGNORECASE),
    ),
    ("freelance", re.compile(r"\bfreelance\b", re.IGNORECASE)),
    ("it", re.compile(r"\bit\b|\bит\b", re.IGNORECASE)),
    ("проект", re.compile(r"проект|project", re.IGNORECASE)),
    ("автоматизац", re.compile(r"автоматизац|automation|n8n", re.IGNORECASE)),
    ("скрипт", re.compile(r"скрипт|интеграц|\bapi\b|aiogram|fastapi|django", re.IGNORECASE)),
)

_SPAM_SIGNAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "crypto",
        re.compile(
            r"\bcrypto\b|крипт[аоыеу]|\busdt\b|\busdc\b|bitcoin|биткоин|\bbtc\b"
            r"|ethereum|эфир|\beth\b|altcoin|альткоин|airdrop|аирдроп|\bdefi\b"
            r"|memecoin|мемкоин|стейкинг|staking|binance|bybit|\bokx\b"
            r"|\btrx\b|\bsolana\b|\bxaut\b|toncoin|\bicp\b|\bsui\b|\bbch\b",
            re.IGNORECASE,
        ),
    ),
    (
        "exchange",
        re.compile(
            r"обмен(?:ник)?\s*(?:крипт|usdt|валют|btc|eth)"
            r"|p2p\s*(?:обмен|арбитраж|связк|спред)"
            r"|arbitrage|арбитраж\s*(?:крипт|трафик|связк)"
            r"|\bforex\b|форекс"
            r"|сигнал\w*\s*(?:трейд|крипт|фьючерс|бинанс)"
            r"|trading\s*signals?|futures\s*signals?"
            r"|pump\s*(?:&|and)\s*dump|\bx100\b|\b100x\b",
            re.IGNORECASE,
        ),
    ),
    (
        "casino",
        re.compile(
            r"казино|\bcasino\b|ставк[иа]\s*на\s*спорт|букмекер|беттинг|\bbetting\b"
            r"|\bslots\b|слоты|рулетк[аи]|roulette|джакпот|jackpot"
            r"|1xbet|1win|melbet|pin-?up|mostbet|вавада|vavada"
            r"|промокод\w*\s*(?:казино|ставк|депозит)|free\s*spins?|фриспин",
            re.IGNORECASE,
        ),
    ),
    (
        "scam",
        re.compile(
            r"быстрый\s*заработок"
            r"|заработок\s*от\s*\d+\s*(?:тыс|к|k|\$|usd|руб)\s*(?:в\s*день|ежедневно)"
            r"|без\s*вложений|легк\w+\s*деньг|финансовая\s*пирамид"
            r"|успешный\s*успех|гарантированн\w+\s*(?:доход|прибыль|заработок)"
            r"|раскрутк[аи]\s*счет|двойной\s*депозит"
            r"|guaranteed\s*profit|double\s*your",
            re.IGNORECASE,
        ),
    ),
    (
        "token_pump",
        re.compile(
            r"token\s*(?:sale|pump|launch)|buy\s*(?:now|token|usdt)|токен\w*\s*(?:продаж|памп|листинг)",
            re.IGNORECASE,
        ),
    ),
)

_STRONG_SPAM_LABELS: frozenset[str] = frozenset({"casino", "scam", "exchange", "token_pump"})


def _clean_html(raw: str) -> str:
    """Strip HTML tags, decode entities, and collapse whitespace."""
    if not raw:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", raw, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


_DEV_JOB_HANDLE_RE = re.compile(
    r"(?:jobs?|devs?|freelance|frilans|orders?|zakaz\w*|bount(?:y|ies)|hiring|work|bots?|code|it_)",
    re.IGNORECASE,
)
_HARD_SCAM_SUBSTRINGS: tuple[str, ...] = (
    "buyerr",
    "buyer",
    "obmen",
    "exchange",
    "casino",
    "kazino",
    "betting",
    "stavki",
    "airdrop",
    "forex",
    "binary",
    "gambling",
    "roulette",
    "jackpot",
    "arbitrage",
    "arbitrazh",
    "tradebot",
    "drainer",
    "signal",
    "scam",
    "phish",
    "slots",
    "poker",
)


def is_suspicious_username(username: str) -> bool:
    """Return True if a Telegram username looks like crypto/spam, hex ID, or gibberish.

    Designed to reject spammy handles (e.g. ``euro_buyerr``, ``btc94370eth``,
    ``apt139usdt_01``, ``nnwseclmk5hg``, ``userc4ae7848dba42910unityorbit00``)
    while allowing legitimate IT/freelance/Web3-dev handles (e.g. ``pythonportal``,
    ``python_zakazy``, ``itmankz``, ``cryptodevjobs``, ``cryptojobslist``, ``tondev_jobs``).
    """
    if not username:
        return True
    u = username.strip().lstrip("@").lower()
    if not u:
        return True

    # 1. Random hex/user ID handles.
    if _USER_HEX_RE.match(u) or _LONG_HEX_RE.search(u):
        return True

    # 2. Excessive digit ratio or numeric run sandwiched between letters (ticker+digits+ticker).
    alnum = [ch for ch in u if ch.isalnum()]
    if alnum:
        digit_count = sum(1 for ch in alnum if ch.isdigit())
        if digit_count / len(alnum) >= 0.35:
            return True
    if _TICKER_DIGITS_RE.search(u):
        return True

    # 3. Hard-banned scam/casino/exchange substrings (never allowed even with dev/job words).
    for bad in _HARD_SCAM_SUBSTRINGS:
        if bad in u:
            return True

    is_dev_job_handle = bool(_DEV_JOB_HANDLE_RE.search(u))

    # 4. Unambiguous crypto/spam substrings (allowed only when clearly a dev/job/freelance channel).
    if not is_dev_job_handle:
        for bad in _SPAM_USERNAME_SUBSTRINGS:
            if bad in u:
                return True

    # 5. Boundary-safe token matching (separates on '_' and letter/digit transitions).
    tokens = _ALPHA_NUM_TOKEN_RE.findall(u)
    if not is_dev_job_handle:
        for tok in tokens:
            if tok in _SPAM_USERNAME_TOKENS:
                return True

    # 6. Anti-gibberish vowel / consonant-cluster checks on longer alpha tokens.
    for tok in tokens:
        if not tok.isalpha():
            continue
        if len(tok) >= 7:
            strict_vowel_count = sum(1 for ch in tok if ch in _STRICT_VOWELS)
            if strict_vowel_count == 0 or (strict_vowel_count / len(tok)) < 0.14:
                return True
        if len(tok) >= 6:
            max_cons_run = max((len(m.group(0)) for m in _CONSONANT_RUN_RE.finditer(tok)), default=0)
            if max_cons_run >= 6:
                return True

    # 6. Overall vowel ratio across joined letters for handles broken up by digits.
    letters_only = "".join(ch for ch in u if ch.isalpha())
    if len(letters_only) >= 10:
        total_vowels = sum(1 for ch in letters_only if ch in _STRICT_VOWELS)
        if (total_vowels / len(letters_only)) < 0.14:
            return True

    return False


def normalize_channel_link(raw: str) -> tuple[str, str] | None:
    """Normalize a Telegram handle or URL into ``(username, url)`` or ``None``.

    Accepts ``@user``, ``user``, ``https://t.me/user``, ``https://t.me/s/user/123``,
    ``http://telegram.me/user?ref=1``, and ``t.me/user``.
    Rejects invite links (``+...``, ``joinchat``), bots (``*bot``), reserved handles,
    suspicious crypto/spam/gibberish usernames, numeric IDs, and usernames not
    matching ``^[a-z][a-z0-9_]{3,31}$``.
    """
    if not raw:
        return None
    cleaned_raw = raw.strip()
    if not cleaned_raw:
        return None

    lower_raw = cleaned_raw.lower()
    if "/joinchat/" in lower_raw or lower_raw.startswith("joinchat/"):
        return None
    if "t.me/+" in lower_raw or "telegram.me/+" in lower_raw or cleaned_raw.startswith("+"):
        return None

    username = normalize_chat_id(cleaned_raw)
    if not username:
        return None
    if username.startswith("+") or username in RESERVED_TG_HANDLES:
        return None
    if username.endswith("bot"):
        return None
    if not _USERNAME_RE.match(username):
        return None
    if is_suspicious_username(username):
        return None

    return username, f"https://t.me/{username}"


def parse_subscribers_count(raw: str | int | float | None) -> int:
    """Parse subscriber counts from ints, floats, or formatted strings.

    Examples:
        ``"4.24K"`` -> ``4240``
        ``"1.5M"`` -> ``1500000``
        ``"12 345 subscribers"`` -> ``12345``
        ``"980"`` -> ``980``
    """
    if raw is None or isinstance(raw, bool):
        return 0
    if isinstance(raw, int):
        return max(0, raw)
    if isinstance(raw, float):
        if not math.isfinite(raw):
            return 0
        return max(0, int(raw))

    text = html.unescape(str(raw)).strip()
    if not text:
        return 0
    match = _SUBS_SUFFIX_RE.search(text)
    if not match:
        return 0

    num_str = match.group(1).replace("\u00a0", " ").replace(" ", "")
    suffix = (match.group(2) or "").lower()

    multiplier = 1
    if suffix in {"k", "к"}:
        multiplier = 1_000
    elif suffix in {"m", "м"}:
        multiplier = 1_000_000
    elif suffix == "b":
        multiplier = 1_000_000_000

    if "," in num_str and "." not in num_str:
        parts = num_str.split(",")
        if multiplier == 1 and len(parts) > 1 and all(len(p) == 3 for p in parts[1:]):
            num_str = "".join(parts)
        else:
            num_str = num_str.replace(",", ".")
    elif "," in num_str and "." in num_str:
        if num_str.rfind(",") > num_str.rfind("."):
            num_str = num_str.replace(".", "").replace(",", ".")
        else:
            num_str = num_str.replace(",", "")

    try:
        value = float(num_str) * multiplier
    except ValueError:
        return 0
    if not math.isfinite(value):
        return 0
    return max(0, int(round(value)))


def extract_channel_links_from_text(text: str, *, exclude_username: str = "") -> list[str]:
    """Extract normalized unique Telegram usernames from plain text or HTML."""
    if not text:
        return []
    unescaped = html.unescape(text)
    exclude_norm = normalize_chat_id(exclude_username) if exclude_username else ""

    found: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        normalized = normalize_channel_link(candidate)
        if normalized is None:
            return
        username, _ = normalized
        if username == exclude_norm or username in seen:
            return
        seen.add(username)
        found.append(username)

    for match in _TME_LINK_RE.finditer(unescaped):
        _add(match.group(1))
    for match in _MENTION_RE.finditer(unescaped):
        _add(match.group(1))

    return found


def _normalize_excluded_set(excluded: set[str] | None) -> set[str]:
    if not excluded:
        return set()
    result: set[str] = set()
    for item in excluded:
        norm = normalize_chat_id(item)
        if norm:
            result.add(norm)
    return result


def discover_from_catalog_files(
    base_dir: Path = BASE_DIR,
    catalog_files: Sequence[str] = DEFAULT_CATALOG_FILES,
    excluded: set[str] | None = None,
) -> list[DiscoveredChannel]:
    """Load candidate channels from local JSON catalog files."""
    excluded_norm = _normalize_excluded_set(excluded)
    discovered: list[DiscoveredChannel] = []
    seen: set[str] = set()

    for filename in catalog_files:
        path = Path(base_dir) / filename
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        items = payload.get("channels")
        if not isinstance(items, list):
            continue

        for item in items:
            if not isinstance(item, dict):
                continue
            raw_user = (
                item.get("username")
                or item.get("url")
                or item.get("s_url")
                or ""
            )
            normalized = normalize_channel_link(str(raw_user))
            if normalized is None:
                continue
            username, url = normalized
            if username in excluded_norm or username in seen:
                continue
            seen.add(username)

            subs_raw = item.get("subscribers")
            if subs_raw is None:
                subs_raw = item.get("participants_count")
            title = str(item.get("title") or username).strip()
            note_parts = [
                str(part).strip()
                for part in (item.get("note"), item.get("niche"), item.get("description"))
                if part
            ]
            discovered.append(
                DiscoveredChannel(
                    username=username,
                    url=url,
                    title=title,
                    source="catalog",
                    subscribers=parse_subscribers_count(subs_raw),
                    is_active=True,
                    is_validated=False,
                    notes=" | ".join(note_parts)[:500],
                )
            )

    return discovered


def discover_from_catalog_html(
    html_text: str,
    *,
    source: str = "catalog",
    excluded: set[str] | None = None,
) -> list[DiscoveredChannel]:
    """Extract Telegram channel candidates from catalog HTML (tgstat, telemetr, etc.)."""
    if not html_text:
        return []
    excluded_norm = _normalize_excluded_set(excluded)
    discovered: list[DiscoveredChannel] = []
    seen: set[str] = set()

    for username in extract_channel_links_from_text(html_text):
        if username in excluded_norm or username in seen:
            continue
        seen.add(username)
        discovered.append(
            DiscoveredChannel(
                username=username,
                url=f"https://t.me/{username}",
                title=username,
                source=source,
                subscribers=0,
                is_active=True,
                is_validated=False,
            )
        )

    return discovered


def discover_from_mentions(
    texts: Sequence[str],
    *,
    source: str = "mention",
    excluded: set[str] | None = None,
) -> list[DiscoveredChannel]:
    """Extract Telegram channel candidates from mentions across multiple texts."""
    excluded_norm = _normalize_excluded_set(excluded)
    discovered: list[DiscoveredChannel] = []
    seen: set[str] = set()

    for text in texts:
        if not text:
            continue
        for username in extract_channel_links_from_text(text):
            if username in excluded_norm or username in seen:
                continue
            seen.add(username)
            discovered.append(
                DiscoveredChannel(
                    username=username,
                    url=f"https://t.me/{username}",
                    title=username,
                    source=source,
                    subscribers=0,
                    is_active=True,
                    is_validated=False,
                )
            )

    return discovered


def _parse_subscribers_from_page(page: str) -> int:
    match = re.search(
        r'<span class="counter_value">([^<]+)</span>\s*'
        r'<span class="counter_type">\s*(?:subscribers|подписчик)',
        page,
        flags=re.IGNORECASE,
    )
    if match:
        return parse_subscribers_count(match.group(1))
    match = re.search(r'<div class="tgme_page_extra"[^>]*>(.*?)</div>', page, flags=re.DOTALL)
    if match:
        return parse_subscribers_count(_clean_html(match.group(1)))
    return 0


def _count_order_signals(text: str) -> tuple[int, list[str]]:
    hits: list[str] = []
    for label, pattern in _ORDER_SIGNAL_PATTERNS:
        if pattern.search(text):
            hits.append(label)
    return len(hits), hits


def _count_spam_signals(text: str) -> tuple[int, list[str]]:
    hits: list[str] = []
    for label, pattern in _SPAM_SIGNAL_PATTERNS:
        if pattern.search(text):
            hits.append(label)
    return len(hits), hits


def _is_spam_dominated(
    title: str,
    description: str,
    recent_posts: Sequence[str],
    order_signal_count: int,
) -> tuple[bool, int, list[str]]:
    header_text = "\n".join([title, description])
    header_spam_count, header_spam = _count_spam_signals(header_text)
    combined_text = "\n".join([title, description, *recent_posts])
    spam_count, spam_signals = _count_spam_signals(combined_text)

    has_arabic_header = bool(_ARABIC_BLOCK_RE.search(header_text))
    if has_arabic_header and (header_spam_count > 0 or spam_count > 0):
        signals = sorted(set(spam_signals) | {"arabic_spam"})
        return True, max(spam_count, 1), signals

    if any(label in _STRONG_SPAM_LABELS for label in header_spam):
        return True, spam_count, spam_signals

    if header_spam_count > 0:
        header_order_count, _ = _count_order_signals(header_text)
        if header_spam_count >= header_order_count and order_signal_count <= spam_count + 1:
            return True, spam_count, spam_signals

    if spam_count >= 2 and spam_count >= order_signal_count:
        return True, spam_count, spam_signals

    if recent_posts:
        spam_posts = 0
        for post in recent_posts:
            p_spam_count, _ = _count_spam_signals(post)
            if p_spam_count > 0:
                spam_posts += 1
        if spam_posts / len(recent_posts) >= 0.5:
            return True, spam_count, spam_signals

    return False, spam_count, spam_signals


def validate_channel_html(
    username: str,
    html_body: str,
    *,
    min_order_signals: int = 2,
    min_posts: int = 3,
) -> tuple[bool, dict[str, Any]]:
    """Strictly validate a public ``t.me/s/<username>`` HTML page for freelance IT relevance.

    Requirements:
    - Valid, non-suspicious channel username.
    - Real public channel/chat preview containing ``tgme_channel_info``
      (rejects personal profiles, no-preview pages, bots, and not-found pages).
    - At least ``min_posts`` real non-empty ``tgme_widget_message_text`` posts.
    - At least ``min_order_signals`` distinct IT/freelance order signals across
      title + description + recent posts.
    - Not dominated by crypto/casino/betting/scam spam.
    """
    normalized = normalize_channel_link(username)
    canon = normalized[0] if normalized is not None else normalize_chat_id(username)

    base_info: dict[str, Any] = {
        "username": canon,
        "url": f"https://t.me/{canon}" if canon else "",
        "status": "invalid",
        "kind": "unknown",
        "title": "",
        "subscribers": 0,
        "description": "",
        "recent_posts": [],
        "mentions": [],
        "order_signal_count": 0,
        "order_signals": [],
        "spam_signal_count": 0,
        "spam_signals": [],
    }

    if normalized is None:
        base_info["status"] = "invalid_username"
        return False, base_info

    if not html_body or not html_body.strip():
        base_info["status"] = "empty_html"
        return False, base_info

    has_channel_info = "tgme_channel_info" in html_body
    is_s_page = ("tgme_channel_history" in html_body) or ("tgme_widget_message_wrap" in html_body)

    if not has_channel_info:
        title_m = re.search(
            r'<div class="tgme_page_title"[^>]*>\s*<span[^>]*>(.*?)</span>',
            html_body,
            flags=re.DOTALL,
        )
        extra_m = re.search(
            r'<div class="tgme_page_extra"[^>]*>(.*?)</div>',
            html_body,
            flags=re.DOTALL,
        )
        desc_m = re.search(
            r'<div class="tgme_page_description"[^>]*>(.*?)</div>',
            html_body,
            flags=re.DOTALL,
        )
        title = _clean_html(title_m.group(1)) if title_m else ""
        extra = _clean_html(extra_m.group(1)) if extra_m else ""
        description = _clean_html(desc_m.group(1)) if desc_m else ""

        base_info["title"] = title
        base_info["description"] = description[:500]
        base_info["subscribers"] = parse_subscribers_count(extra)

        if "If you have Telegram" in html_body and not title:
            base_info["status"] = "not_found"
            base_info["kind"] = "not_found"
        elif "monthly users" in extra.lower() or canon.endswith("bot"):
            base_info["status"] = "bot"
            base_info["kind"] = "bot"
        elif title and extra.startswith("@"):
            base_info["status"] = "user_or_no_preview"
            base_info["kind"] = "user_or_no_preview"
        elif is_s_page:
            base_info["status"] = "no_channel_info"
            base_info["kind"] = "unknown"
        else:
            base_info["status"] = "user_or_no_preview" if title else "unsupported_page"
            base_info["kind"] = "user_or_no_preview" if title else "unknown"
        return False, base_info

    mentions_set: set[str] = set()
    recent_posts: list[str] = []

    kind = "channel"
    title_m = re.search(
        r'<div class="tgme_channel_info_header_title"[^>]*>\s*<span[^>]*>(.*?)</span>',
        html_body,
        flags=re.DOTALL,
    )
    desc_m = re.search(
        r'<div class="tgme_channel_info_description"[^>]*>(.*?)</div>',
        html_body,
        flags=re.DOTALL,
    )
    title = _clean_html(title_m.group(1)) if title_m else canon
    description = _clean_html(desc_m.group(1)) if desc_m else ""
    subscribers = _parse_subscribers_from_page(html_body)

    for block in html_body.split("tgme_widget_message_wrap")[1:]:
        txt_m = re.search(
            r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
            block,
            flags=re.DOTALL,
        )
        if not txt_m:
            continue
        raw_txt = txt_m.group(1)
        cleaned_txt = _clean_html(raw_txt)
        if cleaned_txt:
            recent_posts.append(cleaned_txt[:500])
        for mention in extract_channel_links_from_text(raw_txt, exclude_username=canon):
            mentions_set.add(mention)

    if desc_m:
        for mention in extract_channel_links_from_text(desc_m.group(1), exclude_username=canon):
            mentions_set.add(mention)

    combined_text = "\n".join([title, description, *recent_posts])
    signal_count, signals = _count_order_signals(combined_text)
    spam_dominated, spam_count, spam_signals = _is_spam_dominated(
        title=title,
        description=description,
        recent_posts=recent_posts,
        order_signal_count=signal_count,
    )

    base_info.update(
        {
            "kind": kind,
            "title": title or canon,
            "subscribers": subscribers,
            "description": description[:500],
            "recent_posts": recent_posts,
            "mentions": sorted(mentions_set),
            "order_signal_count": signal_count,
            "order_signals": signals,
            "spam_signal_count": spam_count,
            "spam_signals": spam_signals,
        }
    )

    if len(recent_posts) < max(0, int(min_posts)):
        base_info["status"] = "too_few_posts"
        return False, base_info

    if spam_dominated:
        base_info["status"] = "spam_detected"
        return False, base_info

    is_valid = signal_count >= max(0, int(min_order_signals))
    base_info["status"] = "ok" if is_valid else "low_relevance"
    return is_valid, base_info


class _IPv4HTTPConnection(http.client.HTTPConnection):
    """HTTPConnection restricted to IPv4 sockets."""

    def connect(self) -> None:
        infos = socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_STREAM)
        if not infos:
            raise OSError(f"No IPv4 address resolved for {self.host}:{self.port}")
        last_err: OSError | None = None
        for family, socktype, proto, _, sockaddr in infos:
            sock: socket.socket | None = None
            try:
                sock = socket.socket(family, socktype, proto)
                sock.settimeout(self.timeout)
                sock.connect(sockaddr)
                self.sock = sock
                return
            except OSError as exc:
                last_err = exc
                if sock is not None:
                    sock.close()
        if last_err is not None:
            raise last_err
        raise OSError(f"Failed to connect to {self.host}:{self.port}")


class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection restricted to IPv4 sockets."""

    def connect(self) -> None:
        infos = socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_STREAM)
        if not infos:
            raise OSError(f"No IPv4 address resolved for {self.host}:{self.port}")
        last_err: OSError | None = None
        context = ssl.create_default_context()
        for family, socktype, proto, _, sockaddr in infos:
            raw_sock: socket.socket | None = None
            try:
                raw_sock = socket.socket(family, socktype, proto)
                raw_sock.settimeout(self.timeout)
                raw_sock.connect(sockaddr)
                self.sock = context.wrap_socket(raw_sock, server_hostname=self.host)
                return
            except OSError as exc:
                last_err = exc
                if raw_sock is not None:
                    raw_sock.close()
        if last_err is not None:
            raise last_err
        raise OSError(f"Failed to connect to {self.host}:{self.port}")


class ChannelDiscoveryService:
    """Coordinates channel discovery, validation, deduplication, and persistence."""

    def __init__(
        self,
        storage: LeadStorageProtocol,
        *,
        base_dir: Path = BASE_DIR,
        excluded_usernames: set[str] | None = None,
        http_fetcher: Callable[[str], str | None] | None = None,
        timeout_sec: float = 10.0,
    ) -> None:
        self.storage = storage
        self.base_dir = Path(base_dir)
        self._excluded_usernames = _normalize_excluded_set(excluded_usernames)
        self.timeout_sec = max(1.0, float(timeout_sec))
        self.http_fetcher = http_fetcher if http_fetcher is not None else self._default_http_fetch

    def _default_http_fetch(self, url: str) -> str | None:
        """Fetch a URL over IPv4 using stdlib http.client with redirect handling."""
        current_url = url
        headers = {
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept-Language": "ru,en;q=0.9",
        }
        for _ in range(5):
            parts = urlsplit(current_url)
            if parts.scheme not in {"http", "https"} or not parts.hostname:
                return None
            path = parts.path or "/"
            if parts.query:
                path = f"{path}?{parts.query}"
            port = parts.port or (443 if parts.scheme == "https" else 80)
            conn: http.client.HTTPConnection | None = None
            try:
                if parts.scheme == "https":
                    conn = _IPv4HTTPSConnection(parts.hostname, port, timeout=self.timeout_sec)
                else:
                    conn = _IPv4HTTPConnection(parts.hostname, port, timeout=self.timeout_sec)
                conn.request("GET", path, headers=headers)
                resp = conn.getresponse()
                if resp.status in {301, 302, 303, 307, 308}:
                    location = resp.getheader("Location")
                    if not location:
                        return None
                    current_url = urljoin(current_url, location)
                    continue
                if resp.status >= 400:
                    return None
                data = resp.read(4 * 1024 * 1024)
                return data.decode("utf-8", errors="replace")
            except Exception:
                return None
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
        return None

    def load_excluded(self) -> set[str]:
        """Load excluded usernames from list files merged with constructor exclusions."""
        excluded = set(self._excluded_usernames)
        for filename in EXCLUDED_LIST_FILES:
            path = self.base_dir / filename
            if not path.is_file():
                continue
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for raw_line in lines:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                token = line.split()[0].lstrip("@").rstrip(",;:")
                norm = normalize_chat_id(token)
                if norm:
                    excluded.add(norm)
        return excluded

    def validate_channel(
        self,
        raw_channel: str,
        *,
        source: str = "manual",
        require_order_signal: bool = True,
        min_order_signals: int = 2,
        min_posts: int = 3,
    ) -> tuple[bool, DiscoveredChannel | None, list[str]]:
        """Validate a single channel by fetching ``https://t.me/s/<username>``."""
        normalized = normalize_channel_link(raw_channel)
        if normalized is None:
            return False, None, []
        username, url = normalized
        html_body = self.http_fetcher(f"https://t.me/s/{username}")
        if not html_body:
            return False, None, []

        effective_min_signals = max(0, int(min_order_signals)) if require_order_signal else 0
        is_valid, info = validate_channel_html(
            username,
            html_body,
            min_order_signals=effective_min_signals,
            min_posts=min_posts,
        )
        mentions = list(info.get("mentions") or [])
        if not is_valid:
            return False, None, mentions

        signals = info.get("order_signals") or []
        notes = f"kind={info.get('kind', 'unknown')}" + (
            f"; signals={','.join(signals[:8])}" if signals else ""
        )
        channel = DiscoveredChannel(
            username=username,
            url=url,
            title=str(info.get("title") or username),
            source=source,
            subscribers=int(info.get("subscribers") or 0),
            is_active=True,
            is_validated=True,
            notes=notes[:500],
        )
        return True, channel, mentions

    async def discover_and_save(
        self,
        *,
        keywords: Sequence[str] | None = None,
        seed_channels: Sequence[str] | None = None,
        catalog_urls: Sequence[str] | None = None,
        extra_texts: Sequence[str] | None = None,
        mtproto_client: Any | None = None,
        validate_web: bool = True,
        include_local_catalogs: bool = True,
        max_new_channels: int = 30,
    ) -> DiscoveryReport:
        """Run full channel discovery pipeline and persist new channels into storage."""
        report = DiscoveryReport()
        excluded = self.load_excluded()
        candidates: dict[str, DiscoveredChannel] = {}

        def _register(ch: DiscoveredChannel) -> None:
            normalized = normalize_channel_link(ch.username or ch.url)
            if normalized is None:
                return
            username, url = normalized
            if username in excluded:
                return
            if username not in candidates:
                ch.username = username
                ch.url = url
                candidates[username] = ch

        # (a) Local JSON catalogs
        if include_local_catalogs:
            for ch in discover_from_catalog_files(self.base_dir, excluded=excluded):
                _register(ch)

        # (b) Remote catalog HTML pages
        if catalog_urls:
            for cat_url in catalog_urls:
                try:
                    html_text = await asyncio.to_thread(self.http_fetcher, cat_url)
                except Exception as exc:
                    report.errors.append(f"catalog_url {cat_url}: {exc}")
                    continue
                if not html_text:
                    report.errors.append(f"catalog_url {cat_url}: empty response")
                    continue
                for ch in discover_from_catalog_html(html_text, source="catalog", excluded=excluded):
                    _register(ch)

        # (c) Extra texts (mentions)
        if extra_texts:
            for ch in discover_from_mentions(extra_texts, source="mention", excluded=excluded):
                _register(ch)

        # (d) Seed channels cross-channel mentions via t.me/s/<seed>
        if seed_channels and validate_web:
            for seed in seed_channels:
                norm_seed = normalize_channel_link(seed)
                if norm_seed is None:
                    continue
                seed_user, _ = norm_seed
                try:
                    seed_html = await asyncio.to_thread(self.http_fetcher, f"https://t.me/s/{seed_user}")
                except Exception as exc:
                    report.errors.append(f"seed @{seed_user}: {exc}")
                    continue
                if not seed_html:
                    continue
                for mention in extract_channel_links_from_text(seed_html, exclude_username=seed_user):
                    if mention in excluded:
                        continue
                    _register(
                        DiscoveredChannel(
                            username=mention,
                            url=f"https://t.me/{mention}",
                            title=mention,
                            source="seed_mention",
                            subscribers=0,
                            is_active=True,
                            is_validated=False,
                        )
                    )

        # (e) Optional MTProto discovery (lazy import so Kurigram is never required)
        if mtproto_client is not None:
            await self._discover_via_mtproto(
                mtproto_client=mtproto_client,
                keywords=list(keywords) if keywords is not None else list(DEFAULT_DISCOVERY_KEYWORDS),
                seed_channels=list(seed_channels) if seed_channels else [],
                excluded=excluded,
                register=_register,
                report=report,
            )

        report.candidates_found = len(candidates)

        accepted: list[DiscoveredChannel] = []
        new_checked = 0
        limit = max(0, int(max_new_channels))

        for username, candidate in candidates.items():
            if self.storage.get_channel(username) is not None:
                report.skipped_duplicates += 1
                continue
            if limit > 0 and new_checked >= limit:
                break
            new_checked += 1

            if validate_web:
                try:
                    is_valid, validated_ch, _ = await asyncio.to_thread(
                        self.validate_channel,
                        username,
                        source=candidate.source,
                        require_order_signal=True,
                    )
                except Exception as exc:
                    report.errors.append(f"validate @{username}: {exc}")
                    report.rejected_count += 1
                    continue
                if is_valid and validated_ch is not None:
                    if not validated_ch.notes and candidate.notes:
                        validated_ch.notes = candidate.notes
                    if validated_ch.subscribers == 0 and candidate.subscribers > 0:
                        validated_ch.subscribers = candidate.subscribers
                    accepted.append(validated_ch)
                    report.validated_count += 1
                else:
                    report.rejected_count += 1
            else:
                candidate.is_validated = False
                accepted.append(candidate)

        if accepted:
            report.saved_channels = self.storage.save_channels(accepted)
        return report

    async def _discover_via_mtproto(
        self,
        *,
        mtproto_client: Any,
        keywords: list[str],
        seed_channels: list[str],
        excluded: set[str],
        register: Callable[[DiscoveredChannel], None],
        report: DiscoveryReport,
    ) -> None:
        try:
            import mtproto_scout
        except Exception as exc:
            report.errors.append(f"mtproto import error: {exc}")
            return

        if keywords:
            try:
                search_payload = await mtproto_scout.search_global_channels(mtproto_client, keywords)
                for item in (search_payload or {}).get("channels", []) or []:
                    if not isinstance(item, dict):
                        continue
                    raw_user = item.get("username") or item.get("s_url") or ""
                    norm = normalize_channel_link(str(raw_user))
                    if norm is None or norm[0] in excluded:
                        continue
                    username, url = norm
                    register(
                        DiscoveredChannel(
                            username=username,
                            url=url,
                            title=str(item.get("title") or username),
                            source="mtproto_search",
                            subscribers=parse_subscribers_count(item.get("participants_count")),
                            is_active=True,
                            is_validated=False,
                        )
                    )
            except Exception as exc:
                report.errors.append(f"mtproto search_global_channels: {exc}")

        if seed_channels:
            clean_seeds: list[str] = []
            for s in seed_channels:
                norm = normalize_channel_link(s)
                if norm is not None:
                    clean_seeds.append(norm[0])
            if clean_seeds:
                try:
                    recs_payload = await mtproto_scout.fetch_recommendations(mtproto_client, clean_seeds)
                    for item in (recs_payload or {}).get("channels", []) or []:
                        if not isinstance(item, dict):
                            continue
                        raw_user = item.get("username") or item.get("s_url") or ""
                        norm = normalize_channel_link(str(raw_user))
                        if norm is None or norm[0] in excluded:
                            continue
                        username, url = norm
                        register(
                            DiscoveredChannel(
                                username=username,
                                url=url,
                                title=str(item.get("title") or username),
                                source="mtproto_recs",
                                subscribers=parse_subscribers_count(item.get("participants_count")),
                                is_active=True,
                                is_validated=False,
                            )
                        )
                except Exception as exc:
                    report.errors.append(f"mtproto fetch_recommendations: {exc}")
