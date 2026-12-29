"""Zero-dependency non-dev freelance noise and editorial digest filter.

Filters out obvious non-engineering freelance postings (SMM/marketing,
sales/HR, video/photo, copywriting/translation, logo/marketplace cards) and
editorial news/digest posts at 0 LLM tokens, while never rejecting genuine
software development, AppSec, bot, parser, or automation orders.
"""

from __future__ import annotations

import re

__all__ = [
    "has_strong_dev_signal",
    "detect_non_dev_or_news",
]

_MAX_SCAN_CHARS = 4000
_HEAD_SCAN_CHARS = 240

_W_START = r"(?<![\wа-яё])"
_W_END = r"(?![\wа-яё])"

# ---------------------------------------------------------------------------
# 1. Strong engineering / dev / AppSec / automation signal detection
# ---------------------------------------------------------------------------

_STRONG_DEV_SIGNAL_RE = re.compile(
    rf"{_W_START}(?:"
    r"python|aiogram|telethon|pyrogram|kurigram"
    r"|fastapi|django|flask"
    r"|golang|rust|solidity|typescript"
    r"|node\.?js|react|next\.?js"
    r"|flutter|kotlin|android"
    r"|telegram[-\s]?bots?|тг[-\s]?бот\w*|телеграм[-\s]?бот\w*"
    r"|парсер\w*|парсинг\w*|скрапинг\w*|скрапер\w*"
    r"|playwright|selenium"
    r"|rest[-\s]?api|webhook\w*|вебхук\w*"
    r"|sql|postgres(?:ql)?|docker"
    r"|smart[-\s]?contracts?|смарт[-\s]?контракт\w*"
    r"|web3|solana|mcp|llm|ai[-\s]?agents?|ии[-\s]?агент\w*|n8n"
    r"|appsec|pentest|пентест\w*|audit|аудит\s+(?:безопасности|кода)"
    r"|bug[-\s]?bounty|cli[-\s]?tool"
    r"|скрипт\w*|автоматизац\w*"
    r"|бэкенд\w*|бэкэнд\w*|backend"
    r"|sdk|microservice\w*|микросервис\w*"
    rf"){_W_END}",
    re.IGNORECASE,
)

# Strict TON matchers (avoid "a ton of", "tons of", "button", "python", etc.)
_TON_UPPER_RE = re.compile(r"\bTON\b")
_TON_CONTEXT_RE = re.compile(
    r"\bton(?:connect|\s+(?:connect|wallet|blockchain|coin|bot|network|jetton|smart))\b",
    re.IGNORECASE,
)


def has_strong_dev_signal(text: str) -> bool:
    """Return True if text contains a strong engineering/dev/AppSec/automation signal."""
    if not text:
        return False
    sample = text[:_MAX_SCAN_CHARS]
    if _STRONG_DEV_SIGNAL_RE.search(sample):
        return True
    if _TON_UPPER_RE.search(sample) or _TON_CONTEXT_RE.search(sample):
        return True
    return False


# ---------------------------------------------------------------------------
# 2. Editorial news / digest detection (checked on title + first 240 chars)
# ---------------------------------------------------------------------------

_EDITORIAL_NEWS_RE = re.compile(
    rf"{_W_START}(?:"
    r"свежие\s+заказы\s+с\s+бюджетом(?:\s*[·•|\-–—]\s*\d{1,2}:\d{2})?"
    r"|как\s+искусственн(?:ый|ого)\s+интеллект\s+влияет\s+на"
    r"|фрилансер(?:ам|ы)\s+могут\s+дать\s+официальн\w*\s+правов\w*\s+статус"
    r"|налогов(?:ые|ых)\s+режим(?:ы|ов)?\s+для\s+бизнеса"
    r"|подборка\s+(?:новостей|вакансий|заказов|статей|сервисов)"
    r"|дайджест\s+(?:новостей|вакансий|заказов|недели|дня)"
    r"|еженедельн(?:ый|ая)\s+(?:дайджест|подборка)"
    r"|новости\s+(?:рынка|фриланса|it|ии)\s+за\s+(?:день|неделю|месяц)"
    r"|обзор\s+новостей"
    rf"){_W_END}",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# 3. Non-dev freelance category rules (suppressed when strong dev signal exists)
# ---------------------------------------------------------------------------

_NON_DEV_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "non_dev_smm_marketing",
        re.compile(
            rf"{_W_START}(?:"
            r"smm|смм"
            r"|таргетолог\w*|таргет(?:инг|а|у|ом)?"
            r"|рилсмейкер\w*|мобилограф\w*|контент[-\s]?мейкер\w*|сторисмейкер\w*"
            r"|продюсер\w*\s+запуск(?:а|ов)"
            r"|медиабайер\w*|контекстолог\w*|авитолог\w*"
            r"|яндекс[.\s-]*директ\w*|директолог\w*|(?<!в\s)директ"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "non_dev_sales_hr",
        re.compile(
            rf"{_W_START}(?:"
            r"отдел(?:а|у|ом|е)?\s+продаж"
            r"|менеджер(?:а|у|ом|ы)?\s+по\s+продажам"
            r"|роп|колл[-\s]?центр\w*|холодн(?:ые|ых|ым)\s+звонк(?:и|ов|ам)"
            r"|рекрутер\w*|hr[-\s]?менеджер\w*|аккаунт[-\s]?менеджер\w*"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "non_dev_video_photo",
        re.compile(
            rf"{_W_START}(?:"
            r"видеомонтаж[её]р\w*|видеомонтаж\w*"
            r"|монтаж\s+(?:видео|рилс|reels|youtube|ютуб)"
            r"|фотограф\w*|ретуш[её]р\w*"
            r"|3d[-\s]?моделлер\w*\s+интерьер(?:а|ов)"
            r"|диктор\w*|озвучк\w*"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "non_dev_copy_translate",
        re.compile(
            rf"{_W_START}(?:"
            r"копирайтер\w*|рерайтер\w*"
            r"|отредактировать\s+стать[юи]"
            r"|написани[ея]\s+(?:текстов|статей|постов)"
            r"|переводчик\w*\s+текст(?:а|ов)"
            r"|транскрибаци[яи]\s+аудио"
            r"|корректор\w*"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "non_dev_design_cards",
        re.compile(
            rf"{_W_START}(?:"
            r"карточк(?:и|у|а|ек)?\s+для\s+(?:wb|ozon|wildberries|kaspi(?:\s+магазина)?|озон|вб|каспи)"
            r"|инфографик(?:а|и|у|е)?\s+для\s+маркетплейс(?:а|ов)"
            r"|дизайн\s+логотип(?:а|ов)"
            r"|фирменн(?:ый|ого|ому)\s+стил(?:ь|я|ю)"
            r"|полиграфи[яию]|визитк(?:и|а|у|ок)"
            r"|дизайн\s+интерьер(?:а|ов)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
)


def detect_non_dev_or_news(text: str, *, title: str = "") -> tuple[bool, str]:
    """Classify whether a posting is editorial news/digest or non-dev freelance noise.

    Returns ``(True, reason_code)`` if the posting should be filtered out, or
    ``(False, "")`` if it should be kept.
    """
    title_clean = (title or "").strip()[:_MAX_SCAN_CHARS]
    body_clean = (text or "").strip()[:_MAX_SCAN_CHARS]
    if not title_clean and not body_clean:
        return False, ""

    head = (
        f"{title_clean}\n{body_clean[:_HEAD_SCAN_CHARS]}".strip()
        if title_clean
        else body_clean[:_HEAD_SCAN_CHARS]
    )
    if _EDITORIAL_NEWS_RE.search(head):
        return True, "editorial_news_or_digest"

    combined = f"{title_clean}\n{body_clean}"[:_MAX_SCAN_CHARS] if title_clean else body_clean
    if has_strong_dev_signal(combined):
        return False, ""

    for reason_code, pattern in _NON_DEV_RULES:
        if pattern.search(combined):
            return True, reason_code

    return False, ""
