"""Multi-format personalized freelance proposal generator (zero third-party deps).

Builds ready-to-send pitch packs tailored to the detected niche, tech stack,
language (RU/EN), and payment rail (direct Kaspi/KZT or no-KYC crypto).
"""

from __future__ import annotations

from dataclasses import dataclass
import html
import re

from contracts import Lead, SOURCE_GITHUB, SOURCE_REDDIT, SOURCE_SUPERTEAM
from order_heuristics import classify_order_niche
from payment_policy import detect_crypto_payment_extended, detect_kzt_payment_extended
from us_outreach_composer import compose_us_outreach

__all__ = [
    "MAX_SHORT_DM_LEN",
    "MAX_DETAILED_BID_LEN",
    "MAX_GITHUB_CLAIM_LEN",
    "ProposalPack",
    "generate_proposal_pack",
    "format_proposal_pack_html",
]

MAX_SHORT_DM_LEN: int = 235
MAX_DETAILED_BID_LEN: int = 650
MAX_GITHUB_CLAIM_LEN: int = 550

_WS_RE = re.compile(r"\s+")
_CYR_RE = re.compile(r"[а-яА-ЯёЁ]")
_LAT_RE = re.compile(r"[a-zA-Z]")
_CRYPTO_DISPLAY: dict[str, str] = {
    "usdt": "USDT",
    "usdc": "USDC",
    "usdg": "USDG",
    "ton": "TON",
    "sol": "SOL",
    "btc": "BTC",
    "eth": "ETH",
    "trx": "TRX",
    "ltc": "LTC",
}
_PREFERRED_RAILS: tuple[str, ...] = ("usdt", "usdc", "ton", "sol", "btc", "eth", "trx", "ltc", "usdg")


@dataclass(slots=True)
class ProposalPack:
    """Structured multi-format pitch pack for a freelance order or bounty."""

    short_dm: str
    detailed_bid: str
    github_claim: str
    language: str
    niche: str
    payment_hook: str
    follow_up: str = ""

    @property
    def full_proposal(self) -> str:
        """Alias for detailed_bid."""
        return self.detailed_bid


_NICHE_PLAYBOOKS: dict[str, dict[str, object]] = {
    "telegram_bot": {
        "ru_dm": "Привет! Сделаю Telegram-бота{stack_ru} под ключ: логика, БД, оплаты и деплой.",
        "en_dm": "Hi! I can build this Telegram bot{stack_en} end-to-end with clean DB, payments, and deploy.",
        "ru_q": "Скинете ТЗ или сценарий?",
        "en_q": "Can you share the flow or specs?",
        "ru_steps": (
            "Зафиксирую сценарии, роли и схему БД.",
            "Соберу хэндлеры, интеграции и админ-команды.",
            "Протестирую краевые кейсы и разверну на сервере.",
        ),
        "en_steps": (
            "Lock down user flows, state machine, and DB schema.",
            "Build handlers, integrations, and admin controls.",
            "Test edge cases and deploy with clean logs.",
        ),
        "ru_eta": "2–5 дней",
        "en_eta": "2–5 days",
        "gh_plan": "implement the bot command/handler flow, persist state safely, and add regression tests for error paths",
    },
    "mini_app": {
        "ru_dm": "Привет! Соберу Telegram Mini App{stack_ru}: интерфейс, бэкенд и привязку initData.",
        "en_dm": "Hi! I can ship this Telegram Mini App{stack_en} with UI, backend API, and initData auth.",
        "ru_q": "Есть макет или список экранов?",
        "en_q": "Do you have wireframes or key screens?",
        "ru_steps": (
            "Соберу структуру экранов и валидацию Telegram initData.",
            "Подключу API, платежи и сохранение состояния.",
            "Проверю на iOS/Android WebView и задеплою.",
        ),
        "en_steps": (
            "Wire up screens and Telegram initData verification.",
            "Connect backend API, state sync, and payment callbacks.",
            "Verify on iOS/Android WebView and ship.",
        ),
        "ru_eta": "4–7 дней",
        "en_eta": "4–7 days",
        "gh_plan": "wire up the Mini App UI, validate initData server-side, and cover API/state transitions with tests",
    },
    "parser_scraper": {
        "ru_dm": "Привет! Напишу стабильный парсер{stack_ru} с обходом лимитов и чистым экспортом.",
        "en_dm": "Hi! I can build a reliable scraper{stack_en} with retries, anti-bot handling, and clean export.",
        "ru_q": "Какой источник и формат выгрузки?",
        "en_q": "What target site and output format?",
        "ru_steps": (
            "Разберу запросы/вёрстку источника и пагинацию.",
            "Реализую сборщик с ретраями, дедупликацией и экспортом.",
            "Прогоню тестовый срез и сдам инструкцию по запуску.",
        ),
        "en_steps": (
            "Inspect endpoints/DOM, pagination, and rate limits.",
            "Build scraper with retries, dedup, and structured export.",
            "Run a verified sample batch with clear run docs.",
        ),
        "ru_eta": "1–3 дня",
        "en_eta": "1–3 days",
        "gh_plan": "implement deterministic extraction with retry/backoff handling and fixture-based unit tests",
    },
    "automation_n8n": {
        "ru_dm": "Привет! Настрою автоматизацию{stack_ru}: свяжу API, CRM и уведомления без рутины.",
        "en_dm": "Hi! I can build this automation{stack_en} connecting your APIs, CRM, and alerts cleanly.",
        "ru_q": "Какие сервисы нужно связать?",
        "en_q": "Which tools/APIs are in scope?",
        "ru_steps": (
            "Опишу триггеры, маппинг полей и обработку ошибок.",
            "Соберу воркфлоу, вебхуки и алерты при сбоях.",
            "Проведу сквозной тест на реальных событиях.",
        ),
        "en_steps": (
            "Map triggers, payload transforms, and failure paths.",
            "Build workflows, webhooks, and retry/error alerts.",
            "Run end-to-end tests on sample events before handover.",
        ),
        "ru_eta": "1–4 дня",
        "en_eta": "1–4 days",
        "gh_plan": "build the webhook/workflow integration with idempotency checks and automated smoke tests",
    },
    "ai_agent": {
        "ru_dm": "Привет! Соберу ИИ-агента/RAG{stack_ru} под ваши данные с предсказуемым выводом.",
        "en_dm": "Hi! I can ship this AI agent/RAG flow{stack_en} with structured outputs and clean evals.",
        "ru_q": "Какие данные и целевой сценарий?",
        "en_q": "What data sources and core task?",
        "ru_steps": (
            "Подготовлю пайплайн контекста, промпты и JSON-схему.",
            "Подключу вызовы инструментов, лимиты токенов и кэш.",
            "Прогоню тест-кейсы на точность и стабильность ответов.",
        ),
        "en_steps": (
            "Design retrieval/context pipeline, prompts, and output schema.",
            "Wire tool calls, rate limits, and fallback handling.",
            "Validate accuracy and latency on a focused test set.",
        ),
        "ru_eta": "3–6 дней",
        "en_eta": "3–6 days",
        "gh_plan": "add the agent/tool pipeline with strict schema validation and deterministic mock-LLM tests",
    },
    "android_mobile": {
        "ru_dm": "Привет! Реализую Android/мобильный функционал{stack_ru} с аккуратным UI и API.",
        "en_dm": "Hi! I can build this mobile feature{stack_en} with clean state handling and API sync.",
        "ru_q": "Есть проект/макет и срок?",
        "en_q": "Do you have an existing repo or deadline?",
        "ru_steps": (
            "Согласую экраны, навигацию и контракты API.",
            "Реализую логику, кэш и обработку ошибок сети.",
            "Соберу APK/билд и проверю на реальном устройстве.",
        ),
        "en_steps": (
            "Align screens, navigation flow, and API contracts.",
            "Implement state, offline caching, and network errors.",
            "Deliver a tested build verified on target devices.",
        ),
        "ru_eta": "3–7 дней",
        "en_eta": "3–7 days",
        "gh_plan": "implement the UI/state changes cleanly and verify with unit tests and a debug build",
    },
    "web3_crypto": {
        "ru_dm": "Привет! Делаю Web3/крипто-интеграции{stack_ru}: кошельки, боты, RPC и контракты.",
        "en_dm": "Hi! I can build this Web3 integration{stack_en}: wallets, RPC flows, bots, or contracts.",
        "ru_q": "Какая сеть и основная механика?",
        "en_q": "Which chain and core flow?",
        "ru_steps": (
            "Уточню сеть, контракт/ABI и лимиты газа/комиссий.",
            "Реализую подписание, индексацию и обработку реоргов/ошибок.",
            "Протестирую на тестнете и подготовлю безопасный деплой.",
        ),
        "en_steps": (
            "Confirm chain, contract ABI, and fee/slippage rules.",
            "Implement signing, indexing, and failure recovery.",
            "Test end-to-end on testnet before mainnet rollout.",
        ),
        "ru_eta": "2–6 дней",
        "en_eta": "2–6 days",
        "gh_plan": "implement the on-chain/RPC logic with strict input checks and testnet/fork verification",
    },
    "appsec_audit": {
        "ru_dm": "Привет! Проведу точечный аудит безопасности{stack_ru} с воспроизведением и фиксами.",
        "en_dm": "Hi! I can run a focused security audit{stack_en} with PoCs and concrete remediation diffs.",
        "ru_q": "Какой скоуп и репозиторий проверяем?",
        "en_q": "What is the exact scope/repo?",
        "ru_steps": (
            "Зафиксирую скоуп, поверхность атаки и модель угроз.",
            "Проверю авторизацию, ввод, бизнес-логику и зависимости.",
            "Сдам отчёт с PoC, приоритетами и патчами.",
        ),
        "en_steps": (
            "Define attack surface, trust boundaries, and critical paths.",
            "Audit auth, input validation, business logic, and deps.",
            "Deliver report with reproducible PoCs and fix guidance.",
        ),
        "ru_eta": "2–5 дней",
        "en_eta": "2–5 days",
        "gh_plan": "audit the target paths, reproduce issues with minimal PoCs, and propose tight regression fixes",
    },
    "cli_tool": {
        "ru_dm": "Привет! Напишу быструю CLI-утилиту{stack_ru} с понятными флагами и сборкой.",
        "en_dm": "Hi! I can build this CLI tool{stack_en} with crisp flags, exit codes, and docs.",
        "ru_q": "Какие команды и ОС в приоритете?",
        "en_q": "What target OS and commands matter most?",
        "ru_steps": (
            "Зафиксирую аргументы, формат вывода и коды возврата.",
            "Реализую команды, конфиг и понятные сообщения об ошибках.",
            "Покрою ключевые кейсы тестами и соберу бинарник/пакет.",
        ),
        "en_steps": (
            "Lock flags, output formats, and exit code semantics.",
            "Implement commands, config loading, and error handling.",
            "Add CLI tests and clean packaging instructions.",
        ),
        "ru_eta": "1–3 дня",
        "en_eta": "1–3 days",
        "gh_plan": "implement the CLI command/flags cleanly with edge-case tests for stdout, stderr, and exit codes",
    },
    "backend_api": {
        "ru_dm": "Привет! Сделаю и доработаю бэкенд/API{stack_ru}: эндпоинты, БД, валидация, деплой.",
        "en_dm": "Hi! I can build or extend this backend API{stack_en} with clean schemas, DB, and tests.",
        "ru_q": "Есть репо или спецификация?",
        "en_q": "Can you share the repo or API spec?",
        "ru_steps": (
            "Разберу контракты эндпоинтов, миграции и права доступа.",
            "Реализую сервисную логику с валидацией и логами.",
            "Напишу автотесты и подготовлю аккуратный деплой.",
        ),
        "en_steps": (
            "Review endpoint contracts, migrations, and auth rules.",
            "Implement handlers/services with strict validation.",
            "Add automated tests and verify deployment setup.",
        ),
        "ru_eta": "2–5 дней",
        "en_eta": "2–5 days",
        "gh_plan": "implement the endpoint/service logic, add schema validation, and cover success/error paths with tests",
    },
    "general_dev": {
        "ru_dm": "Привет! Возьму задачу{stack_ru} в работу: чистый код, быстрая связь и аккуратная сдача.",
        "en_dm": "Hi! I can take this on{stack_en}: clean code, fast updates, and a tested handover.",
        "ru_q": "Можете скинуть детали и срок?",
        "en_q": "Could you share specs and timeline?",
        "ru_steps": (
            "Уточню требования, входные данные и критерии приёмки.",
            "Реализую решение минимальным чистым диффом без лишнего.",
            "Протестирую основные и краевые кейсы, сдам документацию.",
        ),
        "en_steps": (
            "Confirm requirements, edge cases, and acceptance criteria.",
            "Build the solution cleanly with minimal surface area.",
            "Verify behavior with tests and deliver clear usage notes.",
        ),
        "ru_eta": "2–5 дней",
        "en_eta": "2–5 days",
        "gh_plan": "implement the requested changes cleanly, keep the diff focused, and add targeted unit/integration tests",
    },
}


def _cap_single_line(text: str, max_len: int) -> str:
    cleaned = _WS_RE.sub(" ", (text or "")).strip()
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[: max_len - 1].rsplit(" ", 1)[0].rstrip(" ,;:-—")
    return f"{cut or cleaned[: max_len - 1].rstrip()}…"


def _cap_multiline(text: str, max_len: int) -> str:
    cleaned = "\n".join(line.rstrip() for line in (text or "").strip().splitlines()).strip()
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[: max_len - 1].rsplit(" ", 1)[0].rstrip(" ,;:-—")
    return f"{cut or cleaned[: max_len - 1].rstrip()}…"


def _detect_language(lead: Lead) -> str:
    if lead.source_type in (SOURCE_GITHUB, SOURCE_SUPERTEAM, SOURCE_REDDIT):
        return "en"
    raw_lang = (lead.language or "").strip().lower()
    if raw_lang.startswith("en"):
        return "en"
    if raw_lang.startswith("ru"):
        return "ru"
    sample = f"{lead.title} {lead.text}"
    cyr = len(_CYR_RE.findall(sample))
    lat = len(_LAT_RE.findall(sample))
    return "ru" if (cyr >= 8 or (cyr > 0 and cyr >= lat)) else "en"


def _extract_top_stack(lead: Lead, limit: int = 3) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in lead.stack:
        item = str(raw or "").strip()
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
            if len(out) >= limit:
                break
    return out


def _build_payment_terms(lead: Lead, lang: str) -> tuple[str, str]:
    haystack = f"{lead.title} {lead.text} {' '.join(lead.payment_methods)}"
    is_kzt, _ = detect_kzt_payment_extended(haystack)
    is_crypto, crypto_methods = detect_crypto_payment_extended(haystack, source_key=lead.source_key)
    is_kzt = is_kzt or lead.is_kzt_payment
    is_crypto = is_crypto or lead.is_crypto_payment

    if is_kzt:
        if lang == "ru":
            return ("Оплата напрямую на Kaspi/KZT по этапам.", "Kaspi/KZT ок.")
        return ("Direct Kaspi/KZT transfer works cleanly, milestone-based.", "Kaspi/KZT ok.")

    if is_crypto:
        ordered = [r for r in _PREFERRED_RAILS if r in crypto_methods]
        labels = [_CRYPTO_DISPLAY[r] for r in ordered[:3]] or ["USDT", "USDC", "TON"]
        rails = "/".join(labels)
        if lang == "ru":
            return (f"Оплата напрямую в {rails} без KYC, по этапам.", f"{rails} без KYC ок.")
        return (f"Direct {rails} (no KYC) works great, milestone-based.", f"Direct {rails} (no KYC) ok.")

    if lang == "ru":
        return ("Удобно напрямую: Kaspi/KZT или USDT/USDC/TON без KYC, по этапам.", "Kaspi/KZT или USDT без KYC.")
    return ("Direct USDT/USDC/TON (no KYC) or Kaspi/KZT transfer works great.", "Direct USDT/TON (no KYC) ok.")


def _format_github_claim(lead: Lead, niche_cfg: dict[str, object], top_stack: list[str], payment_hook: str) -> str:
    title_clean = _cap_single_line(lead.title or lead.text, 72)
    stack_note = f" ({', '.join(top_stack)})" if top_stack else ""
    plan = str(niche_cfg["gh_plan"])
    claim = (
        f"Hi! I'd like to take this issue{stack_note}: \"{title_clean}\".\n"
        f"Plan:\n"
        f"1) Reproduce/inspect current behavior and keep changes scoped.\n"
        f"2) {plan[0].upper()}{plan[1:]}.\n"
        f"3) Open a clean PR with concise notes.\n"
        f"Test plan: run existing suite + add targeted tests for new/edge cases.\n"
        f"Payment: {payment_hook}"
    )
    return _cap_multiline(claim, MAX_GITHUB_CLAIM_LEN)


def generate_proposal_pack(lead: Lead, us_usd_card_mode: bool = False) -> ProposalPack:
    """Generate short DM, detailed bid, and English GitHub bounty claim for a lead."""
    niche = classify_order_niche(f"{lead.title} {lead.text}", stack=lead.stack)
    if us_usd_card_mode:
        us_pack = compose_us_outreach(
            lead.title,
            lead.text,
            company=str(getattr(lead, "company", "") or ""),
            contact=str(getattr(lead, "contact", "") or getattr(lead, "author", "") or ""),
            budget_usd=getattr(lead, "budget_usd", None),
            stack=lead.stack,
            detected_rails=getattr(lead, "payment_methods", ()) or (),
        )
        return ProposalPack(
            short_dm=us_pack.short_dm,
            detailed_bid=us_pack.cold_email,
            github_claim=us_pack.github_claim,
            language="en",
            niche=niche,
            payment_hook=us_pack.payment_clause,
            follow_up=us_pack.follow_up_email,
        )

    lang = _detect_language(lead)
    cfg = _NICHE_PLAYBOOKS.get(niche, _NICHE_PLAYBOOKS["general_dev"])
    top_stack = _extract_top_stack(lead, limit=3)
    payment_hook, short_pay = _build_payment_terms(lead, lang)

    stack_ru = f" ({', '.join(top_stack)})" if top_stack else ""
    stack_en = f" ({', '.join(top_stack)})" if top_stack else ""

    if lang == "ru":
        dm_base = str(cfg["ru_dm"]).format(stack_ru=stack_ru)
        dm_q = str(cfg["ru_q"])
        steps = cfg["ru_steps"]
        eta = str(cfg["ru_eta"])
        short_dm = _cap_single_line(f"{dm_base} {short_pay} {dm_q}", MAX_SHORT_DM_LEN)
        if len(short_dm) >= MAX_SHORT_DM_LEN:
            short_dm = _cap_single_line(f"{dm_base} {dm_q}", MAX_SHORT_DM_LEN)
        header = f"По задаче ({niche.replace('_', ' ')}{stack_ru}):"
        detailed = (
            f"{header}\n"
            f"План работы:\n"
            f"1) {steps[0]}\n"
            f"2) {steps[1]}\n"
            f"3) {steps[2]}\n"
            f"Срок: {eta} (демо по промежуточным шагам).\n"
            f"Оплата: {payment_hook}\n"
            f"{dm_q}"
        )
    else:
        dm_base = str(cfg["en_dm"]).format(stack_en=stack_en)
        dm_q = str(cfg["en_q"])
        steps = cfg["en_steps"]
        eta = str(cfg["en_eta"])
        short_dm = _cap_single_line(f"{dm_base} {short_pay} {dm_q}", MAX_SHORT_DM_LEN)
        if len(short_dm) >= MAX_SHORT_DM_LEN:
            short_dm = _cap_single_line(f"{dm_base} {dm_q}", MAX_SHORT_DM_LEN)
        header = f"Approach ({niche.replace('_', ' ')}{stack_en}):"
        detailed = (
            f"{header}\n"
            f"1) {steps[0]}\n"
            f"2) {steps[1]}\n"
            f"3) {steps[2]}\n"
            f"Timeline: {eta} with an early working checkpoint.\n"
            f"Payment: {payment_hook}\n"
            f"{dm_q}"
        )

    detailed_bid = _cap_multiline(detailed, MAX_DETAILED_BID_LEN)
    en_payment_hook, _ = _build_payment_terms(lead, "en")
    github_claim = _format_github_claim(lead, cfg, top_stack, en_payment_hook)

    return ProposalPack(
        short_dm=short_dm,
        detailed_bid=detailed_bid,
        github_claim=github_claim,
        language=lang,
        niche=niche,
        payment_hook=payment_hook,
    )


def format_proposal_pack_html(pack: ProposalPack) -> str:
    """Render a ProposalPack as a clean Telegram HTML card with <pre> blocks."""
    niche = html.escape(pack.niche)
    lang = html.escape(pack.language.upper())
    pay = html.escape(pack.payment_hook)
    dm = html.escape(pack.short_dm)
    bid = html.escape(pack.detailed_bid)
    gh = html.escape(pack.github_claim)
    return (
        f"<b>Pitch Pack</b> · <code>{niche}</code> · <code>{lang}</code>\n"
        f"<i>{pay}</i>\n\n"
        f"<b>Short DM</b>\n<pre>{dm}</pre>\n\n"
        f"<b>Detailed Bid</b>\n<pre>{bid}</pre>\n\n"
        f"<b>GitHub / Bounty Claim</b>\n<pre>{gh}</pre>"
    )
