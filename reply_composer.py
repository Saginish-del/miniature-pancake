"""Compact RU/EN freelance reply composer for 1-tap Telegram CopyTextButton (<= 235 chars)."""

from __future__ import annotations

import re

from contracts import Lead, SOURCE_GITHUB, SOURCE_SUPERTEAM

MAX_REPLY_LEN: int = 235

_WS_RE = re.compile(r"\s+")
_CYR_RE = re.compile(r"[а-яА-ЯёЁ]")
_LAT_RE = re.compile(r"[a-zA-Z]")
_QUOTE_CHARS = '"\'«»`“”‘’'

_NICHE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("mini_app", ("mini app", "mini-app", "webapp", "tma", "мини-прилож", "мини прилож")),
    ("telegram_bot", ("telegram bot", "tg bot", "aiogram", "pyrogram", "telethon", "тг бот", "телеграм бот", "бота")),
    ("parser_scraper", ("parser", "scraper", "scraping", "crawler", "парсер", "парсинг", "скрапер")),
    ("automation_n8n", ("n8n", "make.com", "zapier", "automation", "автоматизац", "интеграц")),
    ("ai_agent", ("ai agent", "llm", "openai", "gpt", "claude", "langchain", "rag", "нейросет", "ии агент")),
    ("android_mobile", ("android", "kotlin", "flutter", "apk", "mobile app", "андроид", "мобильн")),
    ("web3_crypto", ("web3", "solana", "tonconnect", "smart contract", "solidity", "ton", "смарт-контракт", "блокчейн")),
    ("appsec_audit", ("appsec", "pentest", "audit", "vulnerability", "security", "аудит", "пентест", "уязвим")),
    ("backend_api", ("fastapi", "django", "flask", "backend", "graphql", "rest api", "api", "бэкенд")),
)

_RU_OPENERS: dict[str, tuple[str, str]] = {
    "telegram_bot": ("Привет! Делаю Telegram-ботов под ключ (aiogram/Python, оплаты, БД).", "Есть ТЗ или пример сценария?"),
    "mini_app": ("Привет! Разрабатываю Telegram Mini Apps (React/TS + Python API, оплаты).", "Есть макет или описание экранов?"),
    "parser_scraper": ("Привет! Пишу быстрые парсеры и скраперы с обходом защиты и экспортом.", "Какой сайт/формат данных нужен?"),
    "automation_n8n": ("Привет! Настраиваю автоматизации на n8n/Python, связываю CRM, API и ботов.", "Какие сервисы нужно связать?"),
    "ai_agent": ("Привет! Внедряю ИИ-агентов и RAG на базе LLM с интеграцией в ваши процессы.", "На каких данных должен работать агент?"),
    "android_mobile": ("Привет! Разрабатываю Android/мобильные приложения (Kotlin/Flutter, API).", "Есть ТЗ или ориентир по срокам?"),
    "web3_crypto": ("Привет! Работаю с Web3/TON/Solana: боты, кошельки, смарт-контракты и API.", "Какая сеть и ключевая механика?"),
    "appsec_audit": ("Привет! Провожу аудит безопасности и пентест веб/API-сервисов с отчётом.", "Какой стек и контур проверяем?"),
    "backend_api": ("Привет! Проектирую и дорабатываю бэкенд на Python/FastAPI, БД и интеграции.", "Есть текущее репо или ТЗ?"),
    "github_pr": ("Привет! Готов взять задачу в работу и сдать чистый PR с тестами.", "Есть нюансы, кроме описания в issue?"),
    "superteam": ("Привет! Готов реализовать проект под ключ с чистым кодом и демо.", "Какие критерии приёмки в приоритете?"),
    "general": ("Привет! Сделаю задачу под ключ: чистый код, быстрая связь и аккуратный деплой.", "Можете скинуть ТЗ и желаемый срок?"),
}

_EN_OPENERS: dict[str, tuple[str, str]] = {
    "telegram_bot": ("Hi! I build production Telegram bots (Python/aiogram, payments, DB).", "Do you have specs or a flow outline?"),
    "mini_app": ("Hi! I build Telegram Mini Apps end-to-end (React/TS + Python API).", "Do you have wireframes or key screens?"),
    "parser_scraper": ("Hi! I build reliable scrapers/parsers with anti-bot handling and clean export.", "What target site and output format?"),
    "automation_n8n": ("Hi! I build n8n/Python automations connecting APIs, CRMs, and bots.", "Which tools/APIs need to be wired up?"),
    "ai_agent": ("Hi! I ship LLM/AI agents and RAG pipelines integrated into real workflows.", "What data sources should the agent use?"),
    "android_mobile": ("Hi! I develop Android & cross-platform apps (Kotlin/Flutter, REST API).", "Do you have specs or a target deadline?"),
    "web3_crypto": ("Hi! I build Web3/TON/Solana integrations, wallets, bots, and smart contracts.", "Which chain and core flow are you targeting?"),
    "appsec_audit": ("Hi! I run focused AppSec/API audits and deliver actionable fix reports.", "What is the stack and scope for review?"),
    "backend_api": ("Hi! I build and scale Python/FastAPI backends, databases, and integrations.", "Can you share the repo or API specs?"),
    "github_pr": ("Hi! Happy to pick this up and submit a clean, tested PR.", "Any constraints beyond the issue thread?"),
    "superteam": ("Hi! I can deliver this end-to-end with clean code and a working demo.", "What are the top acceptance criteria?"),
    "general": ("Hi! I can deliver this cleanly end-to-end with fast communication.", "Could you share the specs and timeline?"),
}


def sanitize_reply(text: str, max_len: int = MAX_REPLY_LEN) -> str:
    """Normalize whitespace, strip surrounding quotes, and cap length cleanly."""
    if max_len <= 0:
        return ""
    cleaned = _WS_RE.sub(" ", text or "").strip().strip(_QUOTE_CHARS).strip()
    if len(cleaned) <= max_len:
        return cleaned
    cutoff = cleaned[: max_len - 1].rsplit(" ", 1)[0].rstrip(" ,;:-—")
    if not cutoff:
        cutoff = cleaned[: max_len - 1].rstrip()
    return f"{cutoff}…".strip(_QUOTE_CHARS)


def _detect_language(lead: Lead) -> str:
    lang = (lead.language or "").strip().lower()
    if lang.startswith("ru"):
        return "ru"
    if lang.startswith("en"):
        return "en"
    sample = f"{lead.title} {lead.text}"
    cyr = len(_CYR_RE.findall(sample))
    lat = len(_LAT_RE.findall(sample))
    if cyr > 0 and cyr >= lat:
        return "ru"
    return "en"


def _detect_niche(lead: Lead, niche: str) -> str:
    explicit = (niche or "").strip().lower()
    if explicit in _EN_OPENERS:
        return explicit
    if lead.source_type == SOURCE_GITHUB:
        return "github_pr"
    if lead.source_type == SOURCE_SUPERTEAM:
        return "superteam"
    haystack = f"{lead.title} {lead.text} {lead.category} {' '.join(lead.stack)}".lower()
    for key, keywords in _NICHE_KEYWORDS:
        if any(kw in haystack for kw in keywords):
            return key
    return "general"


def _payment_note(lead: Lead, lang: str, *, short: bool = False) -> str:
    if lead.is_kzt_payment:
        if lang == "ru":
            return "KZT/Kaspi ок." if short else "Оплата в KZT / на Kaspi удобна."
        return "KZT/Kaspi works." if short else "KZT / Kaspi payment works great."
    if lead.is_crypto_payment:
        if lang == "ru":
            return "USDT/TON напрямую ок." if short else "Оплата в USDT/TON напрямую удобна."
        return "Direct USDT/TON works." if short else "Direct USDT/USDC/TON works great."
    return ""


def compose_smart_reply(lead: Lead, *, niche: str = "") -> str:
    """Compose a crisp, high-conversion RU/EN reply strictly <= 235 characters."""
    lang = _detect_language(lead)
    resolved_niche = _detect_niche(lead, niche)
    templates = _RU_OPENERS if lang == "ru" else _EN_OPENERS
    opener, question = templates.get(resolved_niche, templates["general"])

    pay = _payment_note(lead, lang, short=False)
    parts = [opener, pay, question] if pay else [opener, question]
    candidate = " ".join(parts)
    if len(candidate) <= MAX_REPLY_LEN:
        return sanitize_reply(candidate, MAX_REPLY_LEN)

    if pay:
        short_pay = _payment_note(lead, lang, short=True)
        candidate = f"{opener} {short_pay} {question}"
        if len(candidate) <= MAX_REPLY_LEN:
            return sanitize_reply(candidate, MAX_REPLY_LEN)

    return sanitize_reply(f"{opener} {question}", MAX_REPLY_LEN)
