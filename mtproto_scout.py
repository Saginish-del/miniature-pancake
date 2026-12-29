#!/usr/bin/env python3
"""Read-only MTProto scout (Contour 2) powered by Kurigram (Pyrogram fork).

What it does:
1. Reads the last 100 messages from a priority list of 10 public chats
   (no sending messages, no auto-joining, 2-5s pauses, FloodWait handling).
2. Filters messages by freelance order marker keywords and saves order share
   plus up to 3 recent examples per chat to chats_audit.json.
3. Calls channels.getChannelRecommendations for seed channels and saves new
   discovered public channels to recommended_channels.json (for /s/ checks).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pyrogram import Client
from pyrogram.errors import (
    ChannelInvalid,
    ChannelPrivate,
    FloodWait,
    RPCError,
    UsernameInvalid,
    UsernameNotOccupied,
)
from pyrogram.raw.functions.channels import GetChannelRecommendations, SearchPosts
from pyrogram.raw.functions.messages import SearchGlobal
from pyrogram.raw.types import InputMessagesFilterEmpty, InputPeerEmpty

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
CHATS_AUDIT_OUT = BASE_DIR / "chats_audit.json"
RECS_OUT = BASE_DIR / "recommended_channels.json"
SEARCH_OUT = BASE_DIR / "search_found_channels.json"
HASHTAG_OUT = BASE_DIR / "hashtag_found_channels.json"
CANDIDATES_OUT = BASE_DIR / "chats_candidates.json"
SKIPPED_PATH = BASE_DIR / "skipped.txt"
EXCHANGE_FEEDS_PATH = BASE_DIR / "exchange_feeds.txt"
LOW_DENSITY_PATH = BASE_DIR / "low_density_watch.txt"
CHANNELS_JSON_PATH = BASE_DIR / "channels.json"

PRIORITY_CHATS: list[str] = [
    "itmankz",
    "zapier_ru",
    "n8n_ru",
    "frilans_birzha",
    "python_zakazy",
    "frilans_ru",
    "it_freelance",
    "freelance_chat_it",
    "js_freelance",
    "tg_bots_chat",
]

RECOMMENDATION_SEEDS: list[str] = [
    "Vakansii_TehSpecialists",
    "job_developer",
    "program_job",
]

SEARCH_QUERIES: list[str] = [
    "заказ бот",
    "заказы разработка",
    "фриланс python",
    "парсер заказ",
    "тг бот заказ",
    "проекты it",
    "разработка сайтов заказы",
    "автоматизация заказ",
]

CANDIDATE_CHATS: list[str] = [
    "itmankz",
    "it_freelance",
    "freelance_chat_it",
    "python_zakazy",
    "js_freelance",
]

FRESH_ORDERS_CHATS: list[str] = [
    "itmankz",
    "freelance_chat_it",
]

FRESH_ORDERS_DEFAULT_DAYS = 14
FRESH_ORDERS_DEFAULT_LIMIT = 200
FRESH_ORDERS_OUT = BASE_DIR / "fresh_orders.json"

ORDER_EXCL_RE = re.compile(
    r"(ищу\s+работу|ищу\s+подработку|ищу\s+проект\w*\s+как|ищу\s+первые\s+коммерческие|"
    r"ищу\s+долгосрочное\s+сотрудничество|собираю\s+портфолио|рассмотрю\s+предложения|"
    r"мой\s+стек|мой\s+опыт|обо\s+мне|моё\s+портфолио|мое\s+портфолио|примеры\s+работ|"
    r"портфолио\s*[:—-]|предоставляю\s+услуги|оказываю\s+услуги|предлагаю\s+услуги|"
    r"предлагаем\s+услуги|услуги\s+программиста|услуги\s+разработ|"
    r"выполняю\s+(?:работы|полный\s+цикл)|сделаю\s+для\s+вас|разработаю\s+для\s+вас|"
    r"разработаю\s+под\s+ключ|разрабатываю\s+современные|создаю\s+(?:сайты|ботов|приложения|лендинги|telegram-ботов)|"
    r"делаю\s+(?:сайты|ботов|лендинги|современные)|пишу\s+ботов|занимаюсь\s+(?:разработкой|вайбкодингом)|"
    r"беру\s+(?:удалённые\s+)?заказы|берусь\s+за\s+разовые|возьму\s+заказ|свободен\s+для|"
    r"открыт\s+к\s+(?:предложениям|сотрудничеству)|у\s+меня\s+(?:как\s+раз\s+)?есть\s+готовый\s+шаблон|"
    r"могу\s+(?:помочь|написать|сделать|создать|разработать)|помогу\s+(?:быстро\s+реализовать|с\s+разработкой|вам\s+создать)|"
    r"готов\s+(?:взять|к\s+работе|выполнить|к\s+сотрудничеству)|готова\s+выполнить|"
    r"выполню\s+заказ|выполним\s+заказ|мы\s+(?:—\s+)?(?:агентство|команда)|наше\s+агентство|"
    r"наша\s+команда\s+разработчиков|меня\s+зовут\s+[а-яё]+|я\s+выпускник|начинающий\s+(?:разработчик|веб-разработчик)|"
    r"я\s+(?:python|web|frontend|backend|fullstack)[-\s]*разработчик|инженер-программист\s+с\s+опытом|"
    r"архитектор\s+1с|верстальщик\s+html/css/js|запускаюсь\s+на\s+fiverr|резюме\b|#резюме|"
    r"#поискработы|#ищуработу|#ищузаказы|#помогу|опыт\s+работы\s*[:—-]\s*\d|навыки\s*[:—-]|"
    r"продаётся\s+готовый|продам|продаю|куплю\s+аккаунт|"
    r"переезд\s+за\s+счёт|не\s+удалёнка|не\s+удаленка|жильё\s+за\s+счёт|открыт\s+набор\s+в\s+команду|"
    r"релокац|оффлайн|офлайн|офис\s+в\b|в\s+штат|тк\s+рф|дмс|5/2|партнёр-куратор|куратору\s+в\s+онлайн-школу|"
    r"хакатон|питчи|призовой\s+фонд|сертификат\s+jmix|сертификатом\s+cissp|следующими\s+сертификатами|"
    r"проведения\s+тренинга|специалиста\s+по\s+антивирусу|видеомонтаж|моушн-дизайн|"
    r"таргетолог|рилсмейкер|дизайнер\s+карточек|инфографик|нужны\s+люди\s+на\s+работу|"
    r"зп\s+\d+\$|online\s+paбota|\bкрипто(?:сигнал\w*|арбитраж\w*|скам\w*|обмен\w*)\b|"
    r"\b(?:сигнал\w*\s+крипт\w*|арбитраж\s+крипт\w*|крипт\w*\s+сигнал\w*)\b|"
    r"\bказино\b|\bставк[а-яё]*\s+на\s+спорт\b|\bбукмекер\w*|\bкаппер\w*|\bарбитраж\s+трафик\w*|\bнакрутк\w*|otc-партнер|"
    r"здравстуйте,\s*могу\s+помочь|по\s+боту\s+с\s+оплатой\s+и\s+доступом\s+в\s+клуб|"
    r"бот-антиреклама\s+для\s+вашей\s+группы|нужен\s+бот\s+или\s+сайт\s*—\s*но\s+нет\s+времени)",
    re.IGNORECASE,
)

ORDER_SELF_START_RE = re.compile(
    r"^\s*(?:всем\s+)?(?:привет|здравствуйте|добрый\s+день)[!.,:\s]*(?:я\b|меня\s+зовут|мы\s+(?:агентство|команда))",
    re.IGNORECASE,
)

ORDER_NEED_RE = re.compile(
    r"\b(ищу|ищем|нужен|нужна|нужно|нужны|требуется|требуются|необходим|необходима|кто\s+сможет|кто\s+может)\b",
    re.IGNORECASE,
)

ORDER_DEV_RE = re.compile(
    r"\b(разработ\w*|программист\w*|кодер\w*|бот\w*|чат-?бот\w*|парсер\w*|парсинг\w*|"
    r"скрипт\w*|сайт\w*|лендинг\w*|python|питон|node\.?js|php|react|vue|django|fastapi|"
    r"aiogram|tilda|wordpress|1с|1c|crm|api|mini\s*app|мини[\s-]?приложени\w*|"
    r"автоматизац\w*|интеграц\w*|ии-?агент\w*|ai-?агент\w*|приложени\w*|бэкенд\w*|"
    r"фронтенд\w*|фулстек\w*|n8n|верстальщик\w*|по\s+для|софт\w*|сервер\w*|тех\w*\s+специалист\w*)\b",
    re.IGNORECASE,
)

ORDER_TASK_RE = re.compile(
    r"\b(задача|проект|тз|техзадан\w*|доработ\w*|написать|создать|разработать|сделать|"
    r"починить|исправить|настроить|подключить|спарсить|автоматизировать|внедрить|"
    r"интегрировать|верстк\w*|вёрстк\w*|покалымить|бюджет|оплата|оплатим|платим)\b",
    re.IGNORECASE,
)

BUDGET_PATTERNS: list[re.Pattern[str]] = [
    re.compile(
        r"бюджет\s*[:—-]?\s*(?:от\s+|до\s+)?([\d\s.,]{2,15}\s*(?:руб\w*|₽|р\.|р\b|\$|usd|eur|€|тенге|₸|kzt|тыс\.?|к\b))",
        re.IGNORECASE,
    ),
    re.compile(
        r"((?:от|до)\s+)?\d[\d\s.,]{1,12}\s*(?:руб(?:лей|ля|\.)?|₽|\$|usd|eur|€|тенге|₸|kzt|тыс\.?\s*руб\w*)",
        re.IGNORECASE,
    ),
    re.compile(r"бюджет\s*[:—-]?\s*(договорн\w*|обсужда\w*)", re.IGNORECASE),
]

CANDIDATE_DROP_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"rutor\s+panel", re.IGNORECASE),
    re.compile(r"водитель", re.IGNORECASE),
    re.compile(r"коробки", re.IGNORECASE),
    re.compile(r"шкаф", re.IGNORECASE),
    re.compile(r"#ищузаказы", re.IGNORECASE),
    re.compile(r"#помогу", re.IGNORECASE),
    re.compile(r"#резюме", re.IGNORECASE),
    re.compile(r"ищу\s+работу", re.IGNORECASE),
    re.compile(r"открыт\s+к\s+сотрудничеству", re.IGNORECASE),
    re.compile(r"занимаюсь\s+разработкой", re.IGNORECASE),
    re.compile(r"мой\s+стек", re.IGNORECASE),
]

DIRECT_CONTACT_RE = re.compile(r"@([A-Za-z][A-Za-z0-9_]{3,31})")

DEFAULT_HASHTAGS: list[str] = [
    "ищуразработчика",
    "нуженразработчик",
    "нуженбот",
    "чатбот",
    "телеграмбот",
    "тгбот",
    "ищупрограммиста",
    "заказбот",
    "парсер",
    "парсинг",
    "автоматизация",
    "n8n",
    "aiogram",
    "заказ",
    "заказы",
]

HASHTAG_MAX_AGE_DAYS = 45
HASHTAG_PAUSE_RANGE_SEC = (3.0, 5.0)
MESSAGES_LIMIT = 100
CANDIDATES_LIMIT = 300
PAUSE_RANGE_SEC = (2.0, 5.0)
SEARCH_PAUSE_RANGE_SEC = (3.0, 6.0)
MAX_FLOOD_RETRIES = 3

ORDER_MARKERS: list[tuple[str, re.Pattern[str]]] = [
    ("нужен бот", re.compile(r"нужен\s+бот", re.IGNORECASE)),
    ("разработать", re.compile(r"разработать", re.IGNORECASE)),
    ("написать скрипт", re.compile(r"написать\s+скрипт", re.IGNORECASE)),
    ("парсер", re.compile(r"парсер", re.IGNORECASE)),
    ("автоматизация", re.compile(r"автоматизация", re.IGNORECASE)),
    ("интеграция", re.compile(r"интеграция", re.IGNORECASE)),
    ("бюджет", re.compile(r"бюджет", re.IGNORECASE)),
    ("оплата", re.compile(r"оплата", re.IGNORECASE)),
    ("тз", re.compile(r"(?<!\w)тз(?!\w)", re.IGNORECASE)),
    ("ищу разработчика", re.compile(r"ищу\s+разработчика", re.IGNORECASE)),
]


def load_dotenv(path: Path) -> None:
    """Minimal zero-dependency .env loader (does not overwrite existing env)."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def find_markers(text: str) -> list[str]:
    return [label for label, pattern in ORDER_MARKERS if pattern.search(text)]


async def polite_pause(label: str = "") -> None:
    delay = random.uniform(*PAUSE_RANGE_SEC)
    if label:
        print(f"  ...pause {delay:.1f}s ({label})")
    await asyncio.sleep(delay)


async def with_flood_wait(coro_factory, context: str):
    for attempt in range(1, MAX_FLOOD_RETRIES + 1):
        try:
            return await coro_factory()
        except FloodWait as exc:
            wait_sec = float(exc.value) + random.uniform(1.0, 3.0)
            print(
                f"[FloodWait] {context}: sleeping {wait_sec:.1f}s "
                f"(attempt {attempt}/{MAX_FLOOD_RETRIES})"
            )
            await asyncio.sleep(wait_sec)
    raise RuntimeError(f"FloodWait retry limit exceeded for {context}")


async def audit_chat(app: Client, username: str, limit: int = MESSAGES_LIMIT) -> dict:
    """Read last `limit` messages from a public chat without joining it."""
    handle = f"@{username}"
    result: dict = {
        "username": username,
        "url": f"https://t.me/{username}",
        "status": "ok",
        "title": "",
        "total_messages": 0,
        "matched_count": 0,
        "order_share": "0/0",
        "order_share_pct": 0.0,
        "examples": [],
    }

    async def _fetch() -> tuple[str, list[dict]]:
        chat = await app.get_chat(username)
        title = getattr(chat, "title", None) or getattr(chat, "username", username)
        messages: list[dict] = []
        async for msg in app.get_chat_history(chat.id, limit=limit):
            text = (msg.text or msg.caption or "").strip()
            msg_date = msg.date.isoformat() if msg.date else ""
            messages.append({"id": msg.id, "date": msg_date, "text": text})
        return title, messages

    try:
        title, messages = await with_flood_wait(_fetch, handle)
    except (UsernameInvalid, UsernameNotOccupied, ChannelInvalid) as exc:
        result["status"] = "not_found"
        result["error"] = str(exc)
        return result
    except ChannelPrivate as exc:
        result["status"] = "private_or_not_accessible"
        result["error"] = str(exc)
        return result
    except RPCError as exc:
        result["status"] = "rpc_error"
        result["error"] = str(exc)
        return result

    matched: list[dict] = []
    for item in messages:
        text = item["text"]
        if not text:
            continue
        hits = find_markers(text)
        if hits:
            matched.append(
                {
                    "id": item["id"],
                    "date": item["date"],
                    "markers": hits,
                    "text": " ".join(text.split())[:300],
                }
            )

    total = len(messages)
    count = len(matched)
    # get_chat_history returns newest messages first
    result["title"] = title
    result["total_messages"] = total
    result["matched_count"] = count
    result["order_share"] = f"{count}/{total}"
    result["order_share_pct"] = round((count / total) * 100, 1) if total else 0.0
    result["examples"] = matched[:3]
    return result


async def fetch_recommendations(app: Client, seeds: list[str]) -> dict:
    """Call channels.getChannelRecommendations for each seed channel."""
    seed_lower = {s.lower() for s in seeds}
    discovered: dict[int, dict] = {}
    seed_status: list[dict] = []

    for idx, seed in enumerate(seeds):
        if idx > 0:
            await polite_pause("between recommendations")
        print(f"[recs] Checking recommendations for @{seed}...")

        async def _call(s: str = seed):
            peer = await app.resolve_peer(s)
            return await app.invoke(GetChannelRecommendations(channel=peer))

        try:
            resp = await with_flood_wait(_call, f"recs:@{seed}")
        except Exception as exc:
            print(f"  [!] @{seed}: {exc}")
            seed_status.append({"seed": seed, "status": "error", "error": str(exc)})
            continue

        chats = getattr(resp, "chats", []) or []
        added_from_seed = 0
        for ch in chats:
            ch_id = getattr(ch, "id", None)
            username = getattr(ch, "username", None)
            title = getattr(ch, "title", "") or ""
            participants = getattr(ch, "participants_count", None)
            if not ch_id or not username:
                continue
            if username.lower() in seed_lower:
                continue
            if ch_id not in discovered:
                discovered[ch_id] = {
                    "id": ch_id,
                    "username": username,
                    "title": title,
                    "participants_count": participants,
                    "s_url": f"https://t.me/s/{username}",
                    "source_seeds": [seed],
                }
                added_from_seed += 1
            elif seed not in discovered[ch_id]["source_seeds"]:
                discovered[ch_id]["source_seeds"].append(seed)

        seed_status.append(
            {
                "seed": seed,
                "status": "ok",
                "raw_chats_returned": len(chats),
                "new_public_channels": added_from_seed,
            }
        )
        print(f"  [ok] @{seed}: returned {len(chats)} chats, {added_from_seed} new public channels")

    channels_list = sorted(
        discovered.values(),
        key=lambda x: (-(x["participants_count"] or 0), x["username"].lower()),
    )
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seeds": seed_status,
        "count": len(channels_list),
        "channels": channels_list,
    }


def load_excluded_usernames(*paths: Path) -> set[str]:
    """Load @usernames to skip from skipped.txt / exchange_feeds.txt."""
    excluded: set[str] = set()
    for p in paths:
        if not p.exists():
            continue
        for raw_line in p.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            token = line.split()[0].lstrip("@").rstrip(",;:")
            if token:
                excluded.add(token.lower())
    return excluded


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").strip()


def should_drop_candidate(norm_text: str) -> bool:
    return any(p.search(norm_text) for p in CANDIDATE_DROP_PATTERNS)


def extract_direct_contacts(norm_text: str, self_username: str = "") -> list[str]:
    found = []
    seen = set()
    for m in DIRECT_CONTACT_RE.findall(norm_text):
        ml = m.lower()
        if ml == self_username.lower() or ml.endswith("bot"):
            continue
        if ml not in seen:
            seen.add(ml)
            found.append(f"@{m}")
    return found


async def search_global_channels(app: Client, queries: list[str]) -> dict:
    """Call messages.searchGlobal (broadcasts_only=True) to discover new public channels."""
    excluded = load_excluded_usernames(SKIPPED_PATH, EXCHANGE_FEEDS_PATH)
    print(f"[search] Loaded {len(excluded)} excluded usernames (skipped + exchange_feeds)")
    discovered: dict[int, dict] = {}
    query_stats: list[dict] = []

    for idx, q in enumerate(queries):
        if idx > 0:
            delay = random.uniform(*SEARCH_PAUSE_RANGE_SEC)
            print(f"  ...pause {delay:.1f}s (between searchGlobal queries)")
            await asyncio.sleep(delay)

        print(f"[search {idx + 1}/{len(queries)}] query={q!r}...")

        async def _call(query_str: str = q):
            return await app.invoke(
                SearchGlobal(
                    q=query_str,
                    filter=InputMessagesFilterEmpty(),
                    min_date=0,
                    max_date=0,
                    offset_rate=0,
                    offset_peer=InputPeerEmpty(),
                    offset_id=0,
                    limit=100,
                    broadcasts_only=True,
                )
            )

        try:
            resp = await with_flood_wait(_call, f"searchGlobal:{q}")
        except Exception as exc:
            print(f"  [!] query={q!r}: {exc}")
            query_stats.append({"query": q, "status": "error", "error": str(exc)})
            continue

        chats = getattr(resp, "chats", []) or []
        new_count = 0
        for ch in chats:
            ch_id = getattr(ch, "id", None)
            username = getattr(ch, "username", None)
            title = getattr(ch, "title", "") or ""
            participants = getattr(ch, "participants_count", None)
            is_broadcast = bool(getattr(ch, "broadcast", False))
            if not ch_id or not username:
                continue
            if username.lower() in excluded:
                continue
            if not is_broadcast:
                continue
            if ch_id not in discovered:
                discovered[ch_id] = {
                    "id": ch_id,
                    "username": username,
                    "title": title,
                    "participants_count": participants,
                    "s_url": f"https://t.me/s/{username}",
                    "matched_queries": [q],
                }
                new_count += 1
            elif q not in discovered[ch_id]["matched_queries"]:
                discovered[ch_id]["matched_queries"].append(q)

        query_stats.append(
            {
                "query": q,
                "status": "ok",
                "raw_chats_returned": len(chats),
                "new_public_channels": new_count,
            }
        )
        print(f"  [ok] query={q!r}: returned {len(chats)} chats, {new_count} new channels")

    channels_list = sorted(
        discovered.values(),
        key=lambda x: (-(x["participants_count"] or 0), x["username"].lower()),
    )
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "excluded_count": len(excluded),
        "queries": query_stats,
        "count": len(channels_list),
        "channels": channels_list,
    }


async def extract_sender_info(msg) -> tuple[str | None, int | None]:
    """Extract (sender_username, sender_id) safely for Kurigram/Pyrogram and Telethon-like messages."""
    sender = getattr(msg, "from_user", None) or getattr(msg, "sender_chat", None)
    if sender is None and hasattr(msg, "get_sender"):
        try:
            sender = await msg.get_sender()
        except Exception:
            sender = None
    if sender is None:
        return None, None
    username = getattr(sender, "username", None)
    sender_id = getattr(sender, "id", None)
    return (username or None), (int(sender_id) if sender_id is not None else None)


def extract_budget(text: str) -> str:
    for pat in BUDGET_PATTERNS:
        m = pat.search(text)
        if m:
            val = m.group(1) if pat.groups and m.group(1) and "бюджет" in pat.pattern.lower() else m.group(0)
            return re.sub(r"\s+", " ", val).strip(" ,.;:")
    return "не указан"


def is_real_client_order(text: str) -> bool:
    if len(text) < 35:
        return False
    if ORDER_EXCL_RE.search(text) or ORDER_SELF_START_RE.search(text):
        return False
    try:
        from docs_and_kyc_shield import inspect_docs_and_kyc

        verdict = inspect_docs_and_kyc(text, strict_platform_wall=True)
        if verdict.blocked:
            return False
    except Exception:
        pass
    try:
        from payment_policy import detect_legal_docs_requirement

        has_legal_docs, _ = detect_legal_docs_requirement(text)
        if has_legal_docs:
            return False
    except Exception:
        pass
    if not ORDER_NEED_RE.search(text):
        return False
    if not ORDER_DEV_RE.search(text):
        return False
    return bool(ORDER_TASK_RE.search(text) or re.search(r"#(ищу|запрос|заказ)\b", text, re.IGNORECASE))


async def dump_candidates(app: Client, chats: list[str], limit: int = CANDIDATES_LIMIT) -> dict:
    """Dump last `limit` messages per candidate chat, NFKC-normalized and noise-filtered."""
    results: list[dict] = []
    for idx, username in enumerate(chats):
        if idx > 0:
            await polite_pause("between candidate chats")
        print(f"[dump {idx + 1}/{len(chats)}] @{username} (last {limit} messages)...")

        async def _fetch(u: str = username):
            chat = await app.get_chat(u)
            title = getattr(chat, "title", None) or u
            msgs = []
            async for msg in app.get_chat_history(chat.id, limit=limit):
                raw = (msg.text or msg.caption or "").strip()
                msg_date = msg.date.isoformat() if msg.date else ""
                sender_username, sender_id = await extract_sender_info(msg)
                msgs.append(
                    {
                        "id": msg.id,
                        "date": msg_date,
                        "sender_username": sender_username,
                        "sender_id": sender_id,
                        "msg_link": f"https://t.me/{u}/{msg.id}",
                        "text": raw,
                    }
                )
            return title, msgs

        try:
            title, msgs = await with_flood_wait(_fetch, f"dump:@{username}")
        except (UsernameInvalid, UsernameNotOccupied, ChannelInvalid) as exc:
            print(f"  [not_found] @{username}: {exc}")
            results.append({"username": username, "status": "not_found", "error": str(exc), "messages": []})
            continue
        except ChannelPrivate as exc:
            print(f"  [private] @{username}: {exc}")
            results.append({"username": username, "status": "private_or_not_accessible", "error": str(exc), "messages": []})
            continue
        except RPCError as exc:
            print(f"  [rpc_error] @{username}: {exc}")
            results.append({"username": username, "status": "rpc_error", "error": str(exc), "messages": []})
            continue

        kept: list[dict] = []
        dropped = 0
        for m in msgs:
            norm = normalize_text(m["text"])
            if not norm:
                dropped += 1
                continue
            if should_drop_candidate(norm):
                dropped += 1
                continue
            contacts = extract_direct_contacts(norm, self_username=username)
            kept.append(
                {
                    "id": m["id"],
                    "date": m["date"],
                    "sender_username": m["sender_username"],
                    "sender_id": m["sender_id"],
                    "msg_link": m["msg_link"],
                    "has_direct_contact": bool(contacts),
                    "direct_contacts": contacts,
                    "text": norm,
                }
            )

        with_contact = sum(1 for item in kept if item["has_direct_contact"])
        print(
            f"  [ok] {title}: fetched={len(msgs)}, kept={len(kept)}, "
            f"dropped={dropped}, with_direct_contact={with_contact}"
        )
        results.append(
            {
                "username": username,
                "url": f"https://t.me/{username}",
                "title": title,
                "status": "ok",
                "fetched_count": len(msgs),
                "kept_count": len(kept),
                "dropped_count": dropped,
                "with_direct_contact_count": with_contact,
                "messages": kept,
            }
        )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "messages_limit": limit,
        "chats": results,
    }


def _to_utc_dt(dt_val: datetime | str | None) -> datetime | None:
    if dt_val is None:
        return None
    if isinstance(dt_val, str):
        if not dt_val:
            return None
        try:
            dt_val = datetime.fromisoformat(dt_val)
        except ValueError:
            return None
    if dt_val.tzinfo is None:
        return dt_val.replace(tzinfo=timezone.utc)
    return dt_val.astimezone(timezone.utc)


def filter_fresh_orders_from_dump(dump_payload: dict, days: int = FRESH_ORDERS_DEFAULT_DAYS) -> list[dict]:
    """Filter real client orders from dump_candidates payload within the last `days` days."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    orders: list[dict] = []
    seen_texts: set[str] = set()

    for ch in dump_payload.get("chats", []):
        if ch.get("status") != "ok":
            continue
        chat_u = ch.get("username", "")
        for m in ch.get("messages", []):
            dt = _to_utc_dt(m.get("date"))
            if dt is None or dt < cutoff:
                continue
            text = (m.get("text") or "").strip()
            if not is_real_client_order(text):
                continue
            norm_key = re.sub(r"\s+", " ", text.lower())[:140]
            if norm_key in seen_texts:
                continue
            seen_texts.add(norm_key)

            sender_u = m.get("sender_username")
            author_disp = f"@{sender_u}" if sender_u else (
                f"id:{m['sender_id']}" if m.get("sender_id") is not None else "—"
            )
            direct_contacts = m.get("direct_contacts") or []
            if not sender_u and direct_contacts:
                author_disp = ", ".join(direct_contacts[:2])

            summary = re.sub(r"\s+", " ", text)[:220].strip()
            orders.append(
                {
                    "chat": f"@{chat_u}",
                    "date": (m.get("date") or "")[:16].replace("T", " "),
                    "date_iso": m.get("date") or "",
                    "budget": extract_budget(text),
                    "msg_link": m.get("msg_link") or f"https://t.me/{chat_u}/{m.get('id')}",
                    "sender_username": sender_u,
                    "sender_id": m.get("sender_id"),
                    "author": author_disp,
                    "summary": summary,
                }
            )

    orders.sort(key=lambda x: x["date_iso"], reverse=True)
    return orders


def load_already_saved_usernames() -> set[str]:
    """Collect usernames already saved in channels.json, recommended_channels.json, search_found_channels.json, hashtag_found_channels.json."""
    saved: set[str] = set()
    for p in (CHANNELS_JSON_PATH, RECS_OUT, SEARCH_OUT, HASHTAG_OUT):
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for item in data.get("channels", []) or []:
            u = (item.get("username") or "").strip().lstrip("@")
            if u:
                saved.add(u.lower())
    return saved


async def search_posts_by_hashtags(app: Client, hashtags: list[str]) -> dict:
    """Call channels.SearchPosts with hashtag=... (without '#') for each tag."""
    excluded = (
        load_excluded_usernames(SKIPPED_PATH, EXCHANGE_FEEDS_PATH, LOW_DENSITY_PATH)
        | load_already_saved_usernames()
    )
    print(f"[hashtags] Loaded {len(excluded)} excluded/already-saved usernames")

    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=HASHTAG_MAX_AGE_DAYS)
    cutoff_ts = int(cutoff_dt.timestamp())
    print(f"[hashtags] Freshness cutoff: {cutoff_dt.date().isoformat()} (last {HASHTAG_MAX_AGE_DAYS} days)")

    discovered: dict[int, dict] = {}
    tag_stats: list[dict] = []
    premium_blocked = False

    for idx, raw_tag in enumerate(hashtags):
        tag = raw_tag.strip().lstrip("#")
        if not tag:
            continue
        if idx > 0:
            delay = random.uniform(*HASHTAG_PAUSE_RANGE_SEC)
            print(f"  ...pause {delay:.1f}s (between SearchPosts hashtags)")
            await asyncio.sleep(delay)

        print(f"[hashtags {idx + 1}/{len(hashtags)}] hashtag={tag!r}...")

        async def _call(t: str = tag):
            return await app.invoke(
                SearchPosts(
                    hashtag=t,
                    offset_rate=0,
                    offset_peer=InputPeerEmpty(),
                    offset_id=0,
                    limit=100,
                )
            )

        try:
            resp = await with_flood_wait(_call, f"SearchPosts:#{tag}")
        except RPCError as exc:
            err_text = str(exc)
            if "PREMIUM_ACCOUNT_REQUIRED" in err_text.upper():
                print(
                    "\n[STOP] Telegram вернул PREMIUM_ACCOUNT_REQUIRED для channels.SearchPosts. "
                    "Глобальный поиск по хештегам требует Telegram Premium на аккаунте сессии. "
                    "Останавливаюсь корректно."
                )
                premium_blocked = True
                tag_stats.append({"hashtag": tag, "status": "premium_required", "error": err_text})
                break
            print(f"  [!] hashtag={tag!r}: {err_text}")
            tag_stats.append({"hashtag": tag, "status": "error", "error": err_text})
            continue
        except Exception as exc:
            print(f"  [!] hashtag={tag!r}: {exc}")
            tag_stats.append({"hashtag": tag, "status": "error", "error": str(exc)})
            continue

        chats_by_id: dict[int, object] = {}
        for ch in getattr(resp, "chats", []) or []:
            ch_id = getattr(ch, "id", None)
            if ch_id is not None:
                chats_by_id[ch_id] = ch

        messages = getattr(resp, "messages", []) or []
        fresh_posts_count = 0
        new_channels_count = 0

        for msg in messages:
            msg_ts = getattr(msg, "date", None)
            if not msg_ts or msg_ts < cutoff_ts:
                continue
            peer = getattr(msg, "peer_id", None)
            ch_id = getattr(peer, "channel_id", None)
            if ch_id is None:
                continue
            ch = chats_by_id.get(ch_id)
            if ch is None:
                continue
            username = getattr(ch, "username", None)
            is_broadcast = bool(getattr(ch, "broadcast", False))
            if not username or not is_broadcast:
                continue
            if username.lower() in excluded:
                continue

            fresh_posts_count += 1
            msg_dt_iso = datetime.fromtimestamp(msg_ts, tz=timezone.utc).isoformat()
            text = normalize_text(getattr(msg, "message", "") or "")
            sample = " ".join(text.split())[:260]
            title = getattr(ch, "title", "") or ""
            subs = getattr(ch, "participants_count", None)

            if ch_id not in discovered:
                discovered[ch_id] = {
                    "id": ch_id,
                    "username": username,
                    "title": title,
                    "subscribers": subs,
                    "s_url": f"https://t.me/s/{username}",
                    "latest_post_date": msg_dt_iso,
                    "latest_post_ts": msg_ts,
                    "matched_posts_count": 1,
                    "matched_hashtags": [tag],
                    "sample_text": sample,
                }
                new_channels_count += 1
            else:
                entry = discovered[ch_id]
                entry["matched_posts_count"] += 1
                if tag not in entry["matched_hashtags"]:
                    entry["matched_hashtags"].append(tag)
                if msg_ts > entry["latest_post_ts"]:
                    entry["latest_post_ts"] = msg_ts
                    entry["latest_post_date"] = msg_dt_iso
                    if sample:
                        entry["sample_text"] = sample
                if subs is not None and not entry.get("subscribers"):
                    entry["subscribers"] = subs

        tag_stats.append(
            {
                "hashtag": tag,
                "status": "ok",
                "raw_messages_returned": len(messages),
                "fresh_channel_posts": fresh_posts_count,
                "new_public_channels": new_channels_count,
            }
        )
        print(
            f"  [ok] hashtag={tag!r}: msgs={len(messages)}, "
            f"fresh_channel_posts={fresh_posts_count}, new_channels={new_channels_count}"
        )

    channels_list = sorted(
        discovered.values(),
        key=lambda x: (-x["latest_post_ts"], -x["matched_posts_count"], x["username"].lower()),
    )
    for item in channels_list:
        item.pop("latest_post_ts", None)

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "max_age_days": HASHTAG_MAX_AGE_DAYS,
        "cutoff_date": cutoff_dt.date().isoformat(),
        "premium_required_stopped": premium_blocked,
        "excluded_count": len(excluded),
        "hashtags": tag_stats,
        "count": len(channels_list),
        "channels": channels_list,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Read-only Kurigram MTProto scout")
    parser.add_argument(
        "--only-chats",
        action="store_true",
        help="Only scan priority chats (skip recommendations)",
    )
    parser.add_argument(
        "--only-recs",
        action="store_true",
        help="Only fetch channel recommendations (skip chats)",
    )
    parser.add_argument(
        "--search-channels",
        action="store_true",
        help="Run messages.searchGlobal (broadcasts_only=True) -> search_found_channels.json",
    )
    parser.add_argument(
        "--search-hashtags",
        action="store_true",
        help="Run channels.SearchPosts by hashtags -> hashtag_found_channels.json",
    )
    parser.add_argument(
        "--hashtags",
        type=str,
        default="",
        help="Comma-separated custom hashtags for --search-hashtags (e.g. --hashtags tag1,tag2)",
    )
    parser.add_argument(
        "--dump-candidates",
        action="store_true",
        help="Dump last N filtered messages from candidate chats -> chats_candidates.json",
    )
    parser.add_argument(
        "--fresh-orders",
        action="store_true",
        help="Fetch recent messages from @itmankz and @freelance_chat_it, update chats_candidates.json, and print real orders for last --days days",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=FRESH_ORDERS_DEFAULT_DAYS,
        help=f"Lookback window in days for --fresh-orders (default: {FRESH_ORDERS_DEFAULT_DAYS})",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Override messages limit per chat for --dump-candidates / --fresh-orders",
    )
    return parser.parse_args()


def load_config() -> tuple[int, str, str]:
    load_dotenv(ENV_PATH)
    raw_id = os.getenv("TG_API_ID", "").strip()
    api_hash = os.getenv("TG_API_HASH", "").strip()
    session_name = os.getenv("TG_SESSION_NAME", "tg_scout_readonly").strip() or "tg_scout_readonly"

    if not raw_id or not api_hash or api_hash == "your_api_hash_here":
        print(
            "Error: set TG_API_ID and TG_API_HASH in ~/projects/tg-scout/.env "
            "(copy from .env.example).",
            file=sys.stderr,
        )
        sys.exit(2)
    try:
        api_id = int(raw_id)
    except ValueError:
        print(f"Error: TG_API_ID must be an integer, got: {raw_id!r}", file=sys.stderr)
        sys.exit(2)

    return api_id, api_hash, session_name


async def main() -> None:
    args = parse_args()
    special_mode = (
        args.search_channels
        or args.search_hashtags
        or args.dump_candidates
        or args.fresh_orders
    )
    run_chats = (not special_mode and not args.only_recs) or args.only_chats
    run_recs = (not special_mode and not args.only_chats) or args.only_recs

    api_id, api_hash, session_name = load_config()
    session_path = str(BASE_DIR / session_name)

    app = Client(name=session_path, api_id=api_id, api_hash=api_hash)

    async with app:
        if run_chats:
            print(f"Scanning {len(PRIORITY_CHATS)} priority chats (last {MESSAGES_LIMIT} messages each)...")
            chat_results: list[dict] = []
            for idx, username in enumerate(PRIORITY_CHATS):
                if idx > 0:
                    await polite_pause("between chats")
                print(f"[chat {idx + 1}/{len(PRIORITY_CHATS)}] @{username}...")
                res = await audit_chat(app, username, limit=MESSAGES_LIMIT)
                chat_results.append(res)
                if res["status"] == "ok":
                    print(
                        f"  [ok] {res['title']}: {res['order_share']} "
                        f"({res['order_share_pct']}%)"
                    )
                else:
                    print(f"  [{res['status']}] {res.get('error', '')}")

            audit_payload = {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "messages_limit": MESSAGES_LIMIT,
                "markers": [label for label, _ in ORDER_MARKERS],
                "chats": chat_results,
            }
            CHATS_AUDIT_OUT.write_text(
                json.dumps(audit_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            print(f"Saved chat audit -> {CHATS_AUDIT_OUT}")

        if run_recs:
            await polite_pause("before recommendations")
            recs_payload = await fetch_recommendations(app, RECOMMENDATION_SEEDS)
            RECS_OUT.write_text(
                json.dumps(recs_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            print(
                f"Saved {recs_payload['count']} recommended channels -> {RECS_OUT}"
            )

        if args.search_channels:
            search_payload = await search_global_channels(app, SEARCH_QUERIES)
            SEARCH_OUT.write_text(
                json.dumps(search_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            print(
                f"Saved {search_payload['count']} discovered channels -> {SEARCH_OUT}"
            )

        if args.search_hashtags:
            custom_tags = [t.strip().lstrip("#") for t in args.hashtags.split(",") if t.strip().lstrip("#")]
            tags_to_run = custom_tags if custom_tags else DEFAULT_HASHTAGS
            hashtag_payload = await search_posts_by_hashtags(app, tags_to_run)
            HASHTAG_OUT.write_text(
                json.dumps(hashtag_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            print(
                f"Saved {hashtag_payload['count']} hashtag-discovered channels -> {HASHTAG_OUT}"
            )

        if args.dump_candidates:
            cand_limit = args.limit if args.limit > 0 else CANDIDATES_LIMIT
            cand_payload = await dump_candidates(app, CANDIDATE_CHATS, limit=cand_limit)
            CANDIDATES_OUT.write_text(
                json.dumps(cand_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            print(f"Saved filtered candidate messages -> {CANDIDATES_OUT}")

        if args.fresh_orders:
            fresh_limit = args.limit if args.limit > 0 else FRESH_ORDERS_DEFAULT_LIMIT
            cand_payload = await dump_candidates(app, FRESH_ORDERS_CHATS, limit=fresh_limit)
            CANDIDATES_OUT.write_text(
                json.dumps(cand_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            print(f"Saved filtered candidate messages -> {CANDIDATES_OUT}")

            orders = filter_fresh_orders_from_dump(cand_payload, days=args.days)
            fresh_payload = {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "chats": FRESH_ORDERS_CHATS,
                "days": args.days,
                "messages_limit": fresh_limit,
                "count": len(orders),
                "orders": orders,
            }
            FRESH_ORDERS_OUT.write_text(
                json.dumps(fresh_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            print(f"\n=== Свежие реальные заказы за {args.days} дн. ({len(orders)}) ===")
            print("дата | бюджет | ссылка на сообщение | @username автора | суть задачи")
            for o in orders:
                print(
                    f"{o['date']} | {o['budget']} | {o['msg_link']} | {o['author']} | {o['summary']}"
                )
            print(f"\nSaved fresh orders -> {FRESH_ORDERS_OUT}")


if __name__ == "__main__":
    asyncio.run(main())
