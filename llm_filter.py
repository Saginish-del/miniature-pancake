"""Gemini 3.5 Flash-Lite multilingual freelance post filtering pipeline via local router.

Pure stdlib implementation supporting Telegram (RU), Reddit (EN), GitHub Bounties (EN),
and RSS feeds (RU/EN) with:
- Strict 0-token regex pre-filtering for target dev orders (Python, Go, Android/Kotlin,
  Telegram bots, Mini Apps, scrapers, automation, CLI/API/AI, GitHub bounties)
- Hard rejections for [For Hire]/self-promo, RU/EN scams, KYC/ID traps, geo/age gates,
  non-target stacks, vacancies/W-2, aggregator stubs, and low budgets
- Crypto-payment friendly filtering (allows USDT/BTC/USDC/ETH payments while blocking
  crypto signals, arbitrage, pump-and-dump, drainers, and "double your BTC" scams)
- KZT/Kaspi payment detector (regex + LLM OR) with +15 score boost (capped at 100)
- Crypto payment, payment methods, USD budget, language, and draft reply extraction
- 1500-character truncation and conservative token estimation
- High-throughput sliding-window TPM rate limiter (default 250K TPM for multi-key pool)
- Structured JSON-only single & batch classification with responseMimeType='application/json'
- IPv4-only (AF_INET) HTTP(S) client with X-Reasoning-Effort: low header and retry support
- Concurrent batch filtering via asyncio.Semaphore preserving input order with progress logging
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
import http.client
import json
import logging
import re
import socket
import ssl
import threading
import time
from typing import Any, Awaitable, Callable, Sequence
import urllib.parse

from contracts import (
    DEFAULT_FILTER_TPM_LIMIT,
    DEFAULT_LLM_BATCH_SIZE,
    DEFAULT_LLM_CONCURRENCY,
    DEFAULT_LLM_FILTER_MODEL,
    DEFAULT_MAX_POST_CHARS,
    DEFAULT_MIN_POST_CHARS,
    DEFAULT_ROUTER_URL,
    Lead,
    PostFilterProtocol,
    PostFilterResult,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TELEGRAM,
    SOURCE_TG_WEB,
    SourceType,
)
from mtproto_scout import is_real_client_order
from payment_policy import (
    detect_bounty_trap,
    detect_kzt_payment_extended,
    detect_legal_docs_requirement,
)
from scoring import NOT_SPECIFIED, analyze_lead_text

try:
    from scoring import detect_crypto_payment as _scoring_detect_crypto_payment
except ImportError:
    _scoring_detect_crypto_payment = None

try:
    from scoring import detect_lead_language as _scoring_detect_lead_language
except ImportError:
    _scoring_detect_lead_language = None

try:
    from scoring import extract_budget_usd as _scoring_extract_budget_usd
except ImportError:
    _scoring_extract_budget_usd = None

logger = logging.getLogger(__name__)

MIN_POST_CHARS: int = DEFAULT_MIN_POST_CHARS
MAX_POST_CHARS: int = DEFAULT_MAX_POST_CHARS
BATCH_POST_MAX_CHARS: int = 900
LLM_BATCH_SIZE: int = DEFAULT_LLM_BATCH_SIZE
DEFAULT_TPM_LIMIT: int = DEFAULT_FILTER_TPM_LIMIT
MAX_OUTPUT_TOKENS: int = 4096
DEFAULT_TIMEOUT_SEC: float = 60.0
DEFAULT_MAX_RETRIES: int = 0
KZT_SCORE_BOOST: int = 15
MAX_DRAFT_REPLY_CHARS: int = 230

_RETRYABLE_HTTP_STATUSES: frozenset[int] = frozenset({429, 503})
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.IGNORECASE | re.DOTALL)
_JSON_DECODER = json.JSONDecoder(strict=False)

_DIRECT_USERNAME_RE = re.compile(r"(?<![A-Za-z0-9_])@[A-Za-z][A-Za-z0-9_]{3,}\b")
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_LATIN_RE = re.compile(r"[A-Za-z]")

KZT_PAYMENT_RE: re.Pattern[str] = re.compile(
    r"(?:"
    r"₸"
    r"|\bтенге\b"
    r"|\bkzt\b"
    r"|\bkaspi\b"
    r"|\bкаспи\b"
    r"|\d[\d\s.,]*[кk]?\s*тг\b"
    r"|\b(?:оплат[аыеу]|бюджет|цена|стоимость|перевод)\s+(?:в\s+)?тг\b"
    r")",
    re.IGNORECASE,
)

_CRYPTO_METHOD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("usdt", re.compile(r"\b(?:usdt|tether|trc-?20|erc-?20)\b", re.IGNORECASE)),
    ("usdc", re.compile(r"\busdc\b", re.IGNORECASE)),
    ("btc", re.compile(r"\b(?:btc|bitcoin|биткоин\w*|биток|satoshi|sats|lightning)\b", re.IGNORECASE)),
    ("eth", re.compile(r"\b(?:eth|ethereum|эфир\w*)\b", re.IGNORECASE)),
    ("sol", re.compile(r"\b(?:sol|solana)\b", re.IGNORECASE)),
    ("ton", re.compile(r"\bton(?:coin)?\b", re.IGNORECASE)),
    ("ltc", re.compile(r"\b(?:ltc|litecoin)\b", re.IGNORECASE)),
    ("xmr", re.compile(r"\b(?:xmr|monero)\b", re.IGNORECASE)),
    ("bch", re.compile(r"\b(?:bch|bitcoin\s+cash)\b", re.IGNORECASE)),
    ("crypto", re.compile(r"\b(?:crypto(?:currency)?|крипт(?:ой|е|у|а|овалют\w*))\b", re.IGNORECASE)),
)

_FALLBACK_USD_HOURLY_RE = re.compile(
    r"(?:\$\s*(\d+(?:[.,]\d{1,2})?)|(\d+(?:[.,]\d{1,2})?)\s*(?:usd|dollars?))\s*(?:/\s*(?:hr|h|hour)|per\s+hour|\bhourly\b)",
    re.IGNORECASE,
)
_FALLBACK_USD_FIXED_RE = re.compile(
    r"(?:\$\s*(\d{1,3}(?:,\d{3})+|\d+(?:[.,]\d{1,2})?)(?!\s*(?:k\b|\+|/|\s*per\s+hour|\s*hourly))"
    r"|(\d{1,3}(?:,\d{3})+|\d+(?:[.,]\d{1,2})?)\s*(?:usd|usdt|usdc|dollars?)\b)",
    re.IGNORECASE,
)
_FALLBACK_USD_K_RE = re.compile(r"\$\s*(\d+(?:[.,]\d+)?)\s*k\b", re.IGNORECASE)

AGGREGATOR_STUB_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("узнать больше", re.compile(r"\bузнать\s+больше\b", re.IGNORECASE)),
    (
        "больше проектов в боте",
        re.compile(
            r"\bбольше\s+(?:проектов|заказов|заявок|лидов)\s+в\s+(?:нашем\s+)?боте\b",
            re.IGNORECASE,
        ),
    ),
    (
        "переход в бота",
        re.compile(
            r"\b(?:откликнуться|подробнее|перейти|смотреть|забрать\s+заказ|полное\s+описание|доступно|открыть\s+контакт)\s+в\s+(?:нашем\s+)?боте\b",
            re.IGNORECASE,
        ),
    ),
    (
        "контакт в боте/агрегаторе",
        re.compile(
            r"(?:контакт\s+заказчика.{0,55}\bв\s+@?\w+|\bleadradar\b|\bдоступно\s+по\s+подписке\b|витрина\s*\(задержка)",
            re.IGNORECASE,
        ),
    ),
)

_CLOSED_OR_FOR_HIRE_FLAIR_RE = re.compile(
    r"^\s*(?:for\s*hire|offer|offering|available|service|services|closed|filled|expired|hired|completed|resolved|meta)\s*$",
    re.IGNORECASE,
)

FOR_HIRE_STOP_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "for_hire_tag",
        re.compile(
            r"(?:\[\s*(?:for\s*hire|offer|offering|available|service|services|closed|filled|expired)\s*\]"
            r"|\(\s*(?:for\s*hire|offer|offering|available|closed|filled|expired)\s*\)"
            r"|^\s*(?:for\s*hire|offer|offering)\s*[:\-—|])",
            re.IGNORECASE,
        ),
    ),
    ("looking_for_work", re.compile(r"\blooking\s+for\s+(?:work|jobs?|gigs?|clients?|projects?|opportunities)\b", re.IGNORECASE)),
    ("available_for_hire", re.compile(r"\bavailable\s+for\s+(?:hire|work|projects?|freelance|commissions?)\b", re.IGNORECASE)),
    ("hire_me", re.compile(r"\bhire\s+me\b", re.IGNORECASE)),
    ("my_portfolio", re.compile(r"\b(?:my\s+portfolio|portfolio\s*[:\-—])\b", re.IGNORECASE)),
    ("open_for_commissions", re.compile(r"\bopen\s+for\s+(?:commissions?|work|hire|projects?)\b", re.IGNORECASE)),
    ("offering_my_services", re.compile(r"\boffering\s+(?:my|our)\s+services\b", re.IGNORECASE)),
)

CRYPTO_SCAM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "crypto_scam_ru",
        re.compile(
            r"(?:\bкриптосигнал\w*"
            r"|\bкриптоарбитраж\w*"
            r"|\bкриптоскам\w*"
            r"|\bкрипт[ауыеой]+\s+сигнал\w*"
            r"|\bсигнал\w*\s+(?:по\s+|на\s+)?крипт\w*"
            r"|\bарбитраж\w*\s+крипт\w*"
            r"|\bкрипт[ауыеой]+\s+арбитраж\w*"
            r"|\bp2p\s*арбитраж\w*"
            r"|\bгарантированн\w*\s+доход\w*)",
            re.IGNORECASE,
        ),
    ),
    (
        "crypto_scam_en",
        re.compile(
            r"(?:\b(?:flip|double)\s+(?:your\s+)?(?:btc|bitcoin|eth|crypto|money)\b"
            r"|\bcrypto\s+signals?\b"
            r"|\bpump\s+and\s+dump\b"
            r"|\bwallet\s+drainer\b"
            r"|\b(?:crypto|token)\s+drainer\b"
            r"|\bseed\s+phrase\s+stealer\b)",
            re.IGNORECASE,
        ),
    ),
)

EN_SCAM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("id_verification", re.compile(r"\b(?:id|identity)\s+verif(?:y|ication)\b", re.IGNORECASE)),
    ("passport", re.compile(r"\bpassport\b", re.IGNORECASE)),
    ("selfie", re.compile(r"\bselfie\b", re.IGNORECASE)),
    ("account_verification", re.compile(r"\b(?:account\s+verification|verify\s+(?:your\s+|an?\s+|my\s+)?account)\b", re.IGNORECASE)),
    ("ai_trainer_platform", re.compile(r"\b(?:outlier|remotasks|scale\s+ai|dataannotation)\b", re.IGNORECASE)),
    (
        "rent_account",
        re.compile(
            r"\brent(?:ing)?\s+(?:your\s+|an?\s+)?(?:upwork|linkedin|bank|binance|coinbase|paypal|freelancer)\s+account\b",
            re.IGNORECASE,
        ),
    ),
    ("phone_sms_verify", re.compile(r"\b(?:phone|sms|otp)\s+verif(?:y|ication)\b", re.IGNORECASE)),
    ("referral_signup", re.compile(r"\b(?:referral\s+(?:bonus|link|code|signup|sign-up)|sign[-\s]?up\s+bonus)\b", re.IGNORECASE)),
    (
        "fake_reviews",
        re.compile(
            r"\b(?:fake|google|trustpilot|amazon|yelp|app\s+store)\s+reviews?\b"
            r"|\b(?:buy|leave|post|write)\s+(?:5[-\s]?star\s+)?reviews?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "buy_followers_upvote",
        re.compile(
            r"\b(?:upvote|buy\s+followers|buying\s+followers|fake\s+followers|sell(?:ing)?\s+followers)\b",
            re.IGNORECASE,
        ),
    ),
    ("paid_surveys", re.compile(r"\bpaid\s+surveys?\b", re.IGNORECASE)),
    ("watch_videos", re.compile(r"\bwatch\s+videos?\s+(?:for|to\s+earn)\b|\bpaid\s+to\s+watch\s+videos?\b", re.IGNORECASE)),
    ("stealer_phishing", re.compile(r"\b(?:stealer|phishing|carding|hack\s+someone|ddos)\b", re.IGNORECASE)),
    ("academic_cheating", re.compile(r"\b(?:write\s+(?:my|an?)\s+essay|essay\s+writing|homework|proctored\s+exam)\b", re.IGNORECASE)),
    ("onlyfans_chatter", re.compile(r"\bonlyfans\s+chatter\b|\bof\s+chatter\b", re.IGNORECASE)),
    ("cold_caller", re.compile(r"\bcold\s+call(?:er|ing)\b", re.IGNORECASE)),
    ("virtual_assistant", re.compile(r"\bvirtual\s+assistant\b", re.IGNORECASE)),
    (
        "unpaid_equity",
        re.compile(
            r"\b(?:equity\s+only|rev(?:enue)?\s+share\s+only|pure\s+rev(?:enue)?\s+share|unpaid|for\s+exposure)\b",
            re.IGNORECASE,
        ),
    ),
)

_KYC_RE = re.compile(r"\bkyc\b", re.IGNORECASE)
_KYC_NEGATION_RE = re.compile(
    r"(?:\bno[-\s]+|\bwithout\s+|\bnon[-\s]+|\bбез\s+)kyc\b",
    re.IGNORECASE,
)

GEO_AGE_STOP_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "us_only",
        re.compile(
            r"(?:\b(?:us|usa|u\.s\.|u\.s\.a\.|united\s+states)\s+only\b"
            r"|\b(?:us|usa|u\.s\.|united\s+states)\s+(?:residents?|citizens?|based)\s+only\b"
            r"|\bmust\s+(?:live|reside|be\s+located|be\s+based)\s+in\s+(?:the\s+)?(?:us|usa|u\.s\.|united\s+states)\b"
            r"|\b(?:uk|eu|europe|canada|australia|north\s+america)\s+only\b"
            r"|\bus\s*/\s*uk\s+only\b"
            r"|\buk\s*/\s*us\s+only\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "us_tax_employment",
        re.compile(
            r"(?:\bw-?2\b|\b1099\b|\bssn\s+required\b|\bwork\s+authorization\b|\bsecurity\s+clearance\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "age_gate",
        re.compile(
            r"(?:\bover\s+(?:18|21|25|30)\b"
            r"|\bmust\s+be\s+(?:18|21|25|30)\+?"
            r"|\bminimum\s+age\b"
            r"|\baged?\s+(?:18|21|25|30)\+"
            r"|(?<!\w)(?:18|21|25|30)\s*\+(?!\s*(?:pages?|endpoints?|items?|rows?|fields?|urls?|sites?|channels?|users?|stars?|files?|lines?|bugs?|issues?|tests?|days?|hours?|mins?|minutes?|sec|seconds?|gb|mb|kb|px|fps|ms|x|%|usd|eur|kzt|rub)\b))",
            re.IGNORECASE,
        ),
    ),
)

SELF_PROMO_STOP_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # --- Самореклама / резюме ---
    ("ищу работу", re.compile(r"\bищу\s+работу\b", re.IGNORECASE)),
    ("ищу подработку", re.compile(r"\bищу\s+подработку\b", re.IGNORECASE)),
    (
        "портфолио",
        re.compile(
            r"(?:\bмо[её]\s+портфолио\b|\bпортфолио\s*[:—\-]|\bпримеры\s+работ\b|\bсобираю\s+портфолио\b)",
            re.IGNORECASE,
        ),
    ),
    ("мой стек", re.compile(r"\bмой\s+стек\b", re.IGNORECASE)),
    ("мой опыт", re.compile(r"\bмой\s+опыт\b", re.IGNORECASE)),
    ("оказываю услуги", re.compile(r"\bоказыва(?:ю|ем)\s+услуги\b", re.IGNORECASE)),
    ("предоставляю услуги", re.compile(r"\bпредоставля(?:ю|ем)\s+услуги\b", re.IGNORECASE)),
    ("предлагаю услуги", re.compile(r"\bпредлага(?:ю|ем)\s+услуги\b", re.IGNORECASE)),
    ("сделаю на заказ", re.compile(r"\bсдела(?:ю|ем)\s+на\s+заказ\b", re.IGNORECASE)),
    ("сделаю для вас", re.compile(r"\bсдела(?:ю|ем)\s+для\s+вас\b", re.IGNORECASE)),
    ("разработаю под ключ", re.compile(r"\bразработа(?:ю|ем)\s+(?:под\s+ключ|для\s+вас)\b", re.IGNORECASE)),
    ("возьму заказ", re.compile(r"\bвозьм(?:у|ем)\s+(?:ваш\s+|любой\s+)?заказ(?:ы)?\b", re.IGNORECASE)),
    ("беру заказы", re.compile(r"\bбер(?:у|ём|ем)\s+(?:удалённые\s+|удаленные\s+)?заказ(?:ы)?\b", re.IGNORECASE)),
    ("готов взять", re.compile(r"\bготов[аы]?\s+(?:взять|к\s+работе|выполнить|к\s+сотрудничеству)\b", re.IGNORECASE)),
    ("мы агентство", re.compile(r"(?:\bмы\s+(?:—\s+|-\s+)?агентство\b|\bнаше\s+агентство\b)", re.IGNORECASE)),
    ("наша команда", re.compile(r"\bнаша\s+команда(?:\s+разработчиков)?\b", re.IGNORECASE)),
    ("открыт к сотрудничеству", re.compile(r"\bоткрыт[аы]?\s+к\s+(?:сотрудничеству|предложениям)\b", re.IGNORECASE)),
    ("резюме", re.compile(r"(?<![А-Яа-яЁё\w])резюме(?![А-Яа-яЁё\w])", re.IGNORECASE)),
    ("#резюме", re.compile(r"(?<![А-Яа-яЁё\w])#резюме\b", re.IGNORECASE)),
    ("#помогу", re.compile(r"(?<![А-Яа-яЁё\w])#помогу\b", re.IGNORECASE)),
    ("#ищузаказы", re.compile(r"(?<![А-Яа-яЁё\w])#ищузаказы\b", re.IGNORECASE)),
    ("#ищуработу", re.compile(r"(?<![А-Яа-яЁё\w])#ищуработу\b", re.IGNORECASE)),
    # --- Спам / серые ниши ---
    ("продам", re.compile(r"(?<![А-Яа-яЁё\w])(?:продам|продаю|прода[её]тся)(?![А-Яа-яЁё\w])", re.IGNORECASE)),
    ("казино", re.compile(r"\bказино\b", re.IGNORECASE)),
    (
        "ставки",
        re.compile(
            r"(?:\bставк[а-яё]*\s+на\s+спорт\b|\bбукмекер\w*|\bкаппер\w*|\bдоговорн\w*\s+матч\w*)",
            re.IGNORECASE,
        ),
    ),
    *CRYPTO_SCAM_PATTERNS,
    ("накрутка", re.compile(r"\bнакрутк\w*", re.IGNORECASE)),
    # --- Вакансии / найм / постоянная занятость ---
    ("#вакансия", re.compile(r"(?<![А-Яа-яЁё\w])#ваканси[яи]\b", re.IGNORECASE)),
    ("#fulltime", re.compile(r"(?<![A-Za-z0-9_])#fulltime\b", re.IGNORECASE)),
    ("#работа", re.compile(r"(?<![А-Яа-яЁё\w])#работа\b", re.IGNORECASE)),
    ("вакансия", re.compile(r"\bваканси[яиюей]\b", re.IGNORECASE)),
    ("в штат", re.compile(r"\bв\s+штат\b", re.IGNORECASE)),
    ("офис 5/2", re.compile(r"(?:\bофис\s+5/2\b|\bофис\s+в\b|\b5/2\b)", re.IGNORECASE)),
    ("тк рф", re.compile(r"\bтк\s+рф\b", re.IGNORECASE)),
    (
        "оформление по тк/ип/договору",
        re.compile(
            r"(?:\bоформлени[ея]\s+по\s+(?:тк|ип|гпх|договор\w*)\b|\bпо\s+договору\s+гпх\b|\bофициальное\s+трудоустройство\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "оклад/зарплата",
        re.compile(
            r"(?:\bоклад\w*\b|\bз/п\b|\bзарплат\w*\b|\bзп\s+(?:от|до|\d))",
            re.IGNORECASE,
        ),
    ),
    (
        "полная/частичная занятость",
        re.compile(
            r"(?:\b(?:полн(?:ая|ой)|частичн(?:ая|ой))\s+занятост\w*\b|\bfull[-\s]?time\b|\bpart[-\s]?time\b|\bфулл?[-\s]?тайм\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "собеседование/интервью/анкета",
        re.compile(
            r"(?:\bсобеседовани[ея]\b|\bинтервью\b|\bзаполн(?:и|ите)\s+анкету\b|\bанкет[аыу]\s+кандидата\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "коммерческий опыт от N лет",
        re.compile(
            r"(?:\bкоммерческ\w*\s+опыт\w*\s+(?:работы\s+)?от\s+\d+|\bопыт\s+(?:коммерческой\s+)?разработк\w*\s+от\s+\d+\s*(?:год|года|лет)\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "постоянная поддержка на месяц",
        re.compile(
            r"(?:\bпостоянн\w*\s+поддержк\w*\s+на\s+месяц\b|\bежемесячн\w*\s+сопровождени\w*)",
            re.IGNORECASE,
        ),
    ),
    (
        "процент с продаж",
        re.compile(r"(?:\bпроцент\s+с\s+продаж\b|%\s*с\s+продаж\b)", re.IGNORECASE),
    ),
    (
        "агентства ищут подрядчиков на поток",
        re.compile(
            r"(?:\bподрядчик\w*\s+на\s+поток\b|\bищем\s+подрядчик\w*\s+на\s+постоянн\w*\b)",
            re.IGNORECASE,
        ),
    ),
    # --- Нецелевой стек / задачи ---
    ("битрикс", re.compile(r"\b(?:битрикс\w*|bitrix\w*)\b", re.IGNORECASE)),
    ("1с", re.compile(r"(?<![А-Яа-яЁёA-Za-z0-9])1[сc](?![А-Яа-яЁёA-Za-z0-9])", re.IGNORECASE)),
    ("тильда", re.compile(r"\b(?:тильд[ауеыой]|tilda)\b", re.IGNORECASE)),
    ("getcourse", re.compile(r"\b(?:getcourse|геткурс\w*)\b", re.IGNORECASE)),
    ("wordpress", re.compile(r"\b(?:wordpress|вордпресс\w*|wp[-\s]+сайт\w*)\b", re.IGNORECASE)),
    ("bothelp/salebot", re.compile(r"\b(?:bothelp|ботхелп|salebot|сейлбот\w*)\b", re.IGNORECASE)),
    ("unity", re.compile(r"\bunity\b", re.IGNORECASE)),
    (
        "java/spring",
        re.compile(
            r"(?:\bjava\s*/\s*spring\b|\bspring\s+boot\b|\bjava[-\s]+разработ\w*\b|\bjava\s+developer\b)",
            re.IGNORECASE,
        ),
    ),
    ("hpe/железо", re.compile(r"\bhpe\b", re.IGNORECASE)),
    ("pdf-вёрстка", re.compile(r"\bpdf[-\s]*(?:в[её]рстк\w*|верстать)\b", re.IGNORECASE)),
    # --- EN For Hire / Scam / Geo / Age ---
    *FOR_HIRE_STOP_PATTERNS,
    *EN_SCAM_PATTERNS,
    *GEO_AGE_STOP_PATTERNS,
)

_EN_ORDER_SIGNAL_RE = re.compile(
    r"(?:\[\s*(?:hiring|task|paid|bounty)\s*\]"
    r"|\b(?:hiring|looking\s+for|need\s+(?:a|an|someone)|seeking|bounty|reward|paying|budget|paid\s+task)\b"
    r"|\b(?:build|create|develop|write|fix|scrape|automate|implement|script|bot|scraper|parser|api|cli|backend|android|kotlin|golang|python)\b)",
    re.IGNORECASE,
)
_EN_DEV_TECH_RE = re.compile(
    r"\b(?:python|go|golang|android|kotlin|telegram|tg\s+bot|mini\s*app|scraper|scraping|parser|automation|script|cli|backend|fastapi|django|api|webhook|ai|llm|gpt|claude|gemini|bot|bounty|algora|opire)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class _RouterResponse:
    text: str
    finish_reason: str = ""
    model_version: str = ""
    raw_preview: str = ""


def _normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def detect_kzt_payment(text: str) -> bool:
    """Return True if text explicitly indicates payment/budget in KZT/tenge/Kaspi/Halyk/Freedom.

    Carefully avoids false positives on non-monetary Telegram mentions like
    'бот в тг', 'писать в тг', 'канал в тг'.
    """
    if not text:
        return False
    is_kzt, _ = detect_kzt_payment_extended(text)
    return bool(is_kzt or KZT_PAYMENT_RE.search(text))


def _detect_crypto_and_methods(text: str) -> tuple[bool, list[str]]:
    """Detect crypto payment intent and normalized payment methods via scoring.py or fallback."""
    if not text:
        return False, []
    methods: list[str] = []
    is_crypto = False
    if _scoring_detect_crypto_payment is not None:
        try:
            res = _scoring_detect_crypto_payment(text)
            if isinstance(res, tuple) and len(res) >= 2:
                is_crypto = bool(res[0])
                methods = _normalize_payment_methods(res[1])
            else:
                is_crypto = bool(res)
        except Exception:
            pass

    for name, pat in _CRYPTO_METHOD_PATTERNS:
        if pat.search(text):
            if name not in methods:
                methods.append(name)
            if name != "crypto" or not is_crypto:
                is_crypto = True
    return is_crypto, methods


def _detect_language(text: str, source_type: SourceType = SOURCE_TELEGRAM) -> str:
    """Detect lead language ('ru' or 'en') via scoring.py or character-ratio fallback."""
    if _scoring_detect_lead_language is not None:
        try:
            lang = str(_scoring_detect_lead_language(text, source_type=source_type) or "").strip().lower()
            if lang in {"ru", "en"}:
                return lang
        except Exception:
            pass
    if not text:
        return "en" if source_type in (SOURCE_REDDIT, SOURCE_GITHUB, SOURCE_SUPERTEAM) else "ru"
    cyr = len(_CYRILLIC_RE.findall(text))
    lat = len(_LATIN_RE.findall(text))
    if cyr >= 3 and cyr * 2 >= lat:
        return "ru"
    if lat > 0:
        return "en"
    return "en" if source_type in (SOURCE_REDDIT, SOURCE_GITHUB, SOURCE_SUPERTEAM) else "ru"


def _extract_budget_usd(text: str) -> tuple[float | None, bool]:
    """Extract explicit USD budget as (amount, is_hourly) via scoring.py or fallback."""
    if not text:
        return None, False
    if _scoring_extract_budget_usd is not None:
        try:
            res = _scoring_extract_budget_usd(text)
            if isinstance(res, tuple) and len(res) >= 2:
                raw_amt, raw_hourly = res[0], res[1]
                amt = float(raw_amt) if raw_amt is not None else None
                return amt, bool(raw_hourly)
        except Exception:
            pass

    m_hr = _FALLBACK_USD_HOURLY_RE.search(text)
    if m_hr:
        raw = (m_hr.group(1) or m_hr.group(2) or "").replace(",", ".")
        try:
            return float(raw), True
        except ValueError:
            pass

    m_k = _FALLBACK_USD_K_RE.search(text)
    if m_k:
        try:
            return float(m_k.group(1).replace(",", ".")) * 1000.0, False
        except ValueError:
            pass

    m_fix = _FALLBACK_USD_FIXED_RE.search(text)
    if m_fix:
        raw = (m_fix.group(1) or m_fix.group(2) or "").replace(",", "")
        try:
            return float(raw), False
        except ValueError:
            pass

    return None, False


def _has_kyc_trap(text: str) -> bool:
    """Return True if text demands KYC (ignoring 'no KYC' / 'without KYC' / 'non-KYC' / 'без KYC')."""
    for match in _KYC_RE.finditer(text):
        prefix = text[max(0, match.start() - 12) : match.end()]
        if _KYC_NEGATION_RE.search(prefix):
            continue
        return True
    return False


def _apply_kzt_boost(score: int, is_order: bool, is_kzt_payment: bool) -> int:
    clamped = max(0, min(100, int(score)))
    if is_order and is_kzt_payment:
        return min(100, clamped + KZT_SCORE_BOOST)
    return clamped


def _is_en_client_order(
    text: str,
    *,
    title: str = "",
    flair: str = "",
    source_type: SourceType = SOURCE_TELEGRAM,
) -> bool:
    """Lightweight English heuristic fallback for Reddit / GitHub / Superteam / RSS orders."""
    combined = _normalize_whitespace(f"{title} {text}" if title else text)
    if not combined:
        return False
    if source_type in (SOURCE_GITHUB, SOURCE_SUPERTEAM):
        return True
    flair_low = (flair or "").strip().lower()
    if flair_low in {"hiring", "task", "paid", "bounty"}:
        return bool(_EN_DEV_TECH_RE.search(combined))
    return bool(_EN_ORDER_SIGNAL_RE.search(combined) and _EN_DEV_TECH_RE.search(combined))


def prefilter_post(
    text: str,
    *,
    min_chars: int = MIN_POST_CHARS,
    source_type: SourceType = SOURCE_TELEGRAM,
    title: str = "",
    flair: str = "",
    min_budget_usd: float | None = None,
    min_hourly_usd: float | None = None,
    no_legal_docs_only: bool = True,
    url: str = "",
    contact: str = "",
    outbound_urls: Sequence[str] = (),
    source_key: str = "",
    strict_platform_wall: bool = True,
    us_usd_card_mode: bool = False,
) -> tuple[bool, str]:
    """Fast zero-token regex pre-filter executed before any LLM request."""
    combined = _normalize_whitespace(f"{title} {text}" if title else text)
    if len(combined) < min_chars:
        return False, "too_short"
    if not re.search(r"[A-Za-zА-Яа-яЁё0-9]", combined):
        return False, "no_text"
    scan_text = combined[:2000]

    flair_clean = _normalize_whitespace(flair)
    if flair_clean and _CLOSED_OR_FOR_HIRE_FLAIR_RE.match(flair_clean):
        return False, f"stop_flair:{flair_clean.lower()}"

    if us_usd_card_mode:
        try:
            from us_usd_policy import inspect_us_usd_order

            us_verdict = inspect_us_usd_order(
                scan_text,
                title=title,
                url=url,
                source_key=source_key,
                require_explicit_usd=False,
            )
            if not us_verdict.allowed and us_verdict.reject_reason:
                return False, us_verdict.reject_reason
        except Exception:
            pass

    if _has_kyc_trap(scan_text):
        return False, "stop_word:kyc"

    if no_legal_docs_only:
        try:
            from docs_and_kyc_shield import inspect_docs_and_kyc

            shield = inspect_docs_and_kyc(
                scan_text,
                title="",
                url=url,
                contact=contact,
                outbound_urls=outbound_urls,
                source_key=source_key,
                strict_platform_wall=strict_platform_wall,
            )
            if shield.blocked:
                sig = shield.matched_signals[0] if shield.matched_signals else shield.category
                return False, f"{shield.category}:{sig}"
        except Exception:
            pass

        has_legal_docs, legal_reason = detect_legal_docs_requirement(scan_text)
        if has_legal_docs:
            return False, f"legal_docs:{legal_reason}"

    try:
        from order_heuristics import detect_disguised_hr

        is_hr, hr_reason = detect_disguised_hr(scan_text)
        if is_hr:
            return False, f"disguised_hr:{hr_reason}"
    except Exception:
        pass

    try:
        from non_dev_filter import detect_non_dev_or_news

        is_non_dev, non_dev_reason = detect_non_dev_or_news(scan_text, title=title)
        if is_non_dev:
            return False, f"non_dev:{non_dev_reason}"
    except Exception:
        pass

    try:
        from scam_guard import assess_order_risk

        risk = assess_order_risk(scan_text, title=title)
        if risk.should_block:
            flag = risk.flags[0] if risk.flags else "high_risk"
            return False, f"scam_guard:{flag}"
    except Exception:
        pass

    if re.search(
        r"\b(?:compliance\s+engineer|program\s+manager|product\s+manager|account\s+executive|intern(?:ships?)?)\b",
        scan_text,
        re.IGNORECASE,
    ) and source_type not in (SOURCE_GITHUB,):
        return False, "stop_word:corporate_non_dev_role"

    if source_type in (SOURCE_GITHUB, SOURCE_SUPERTEAM):
        is_trap, trap_reason = detect_bounty_trap(title or scan_text[:160], scan_text)
        if is_trap:
            return False, f"bounty_trap:{trap_reason}"

    for label, pattern in SELF_PROMO_STOP_PATTERNS:
        if pattern.search(scan_text):
            return False, f"stop_word:{label}"

    if source_type in (SOURCE_TELEGRAM, SOURCE_TG_WEB):
        has_direct_user = bool(_DIRECT_USERNAME_RE.search(scan_text))
        for label, pattern in AGGREGATOR_STUB_PATTERNS:
            if label == "контакт в боте/агрегаторе":
                if pattern.search(scan_text):
                    return False, f"aggregator_stub:{label}"
            elif not has_direct_user and pattern.search(scan_text):
                return False, f"aggregator_stub:{label}"

    if (min_budget_usd is not None and min_budget_usd > 0) or (
        min_hourly_usd is not None and min_hourly_usd > 0
    ):
        amt, is_hourly = _extract_budget_usd(scan_text)
        if amt is not None:
            if not is_hourly and min_budget_usd is not None and min_budget_usd > 0 and amt < min_budget_usd:
                return False, f"low_budget:${amt:g}<${min_budget_usd:g}"
            if is_hourly and min_hourly_usd is not None and min_hourly_usd > 0 and amt < min_hourly_usd:
                return False, f"low_hourly:${amt:g}<${min_hourly_usd:g}"

    return True, "ok"


def truncate_post_text(text: str, max_chars: int = MAX_POST_CHARS) -> str:
    """Collapse excessive whitespace and truncate strictly to <= max_chars."""
    cleaned = _normalize_whitespace(text)
    limit = max(1, int(max_chars))
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit].rstrip()


def estimate_tokens(text: str) -> int:
    """Conservative token estimate for mixed Russian/English text."""
    return max(1, (len(text) + 2) // 3 + 12)


class TpmRateLimiter:
    """Thread-safe sliding-window tokens-per-minute (TPM) rate limiter."""

    def __init__(
        self,
        tpm_limit: int = DEFAULT_TPM_LIMIT,
        *,
        window_sec: float = 60.0,
        safety_factor: float = 0.85,
        clock: Callable[[], float] | None = None,
        sync_sleep: Callable[[float], None] | None = None,
        async_sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self.tpm_limit = max(500, int(tpm_limit))
        self.window_sec = max(1.0, float(window_sec))
        self.safety_factor = max(0.1, min(1.0, float(safety_factor)))
        self.effective_budget = max(500, int(self.tpm_limit * self.safety_factor))
        self._clock: Callable[[], float] = clock or time.monotonic
        self._sync_sleep: Callable[[float], None] = sync_sleep or time.sleep
        self._async_sleep: Callable[[float], Awaitable[None]] = async_sleep or asyncio.sleep
        self._lock = threading.Lock()
        self._events: deque[tuple[float, int]] = deque()

    def _prune_locked(self, now: float) -> None:
        cutoff = now - self.window_sec
        while self._events and self._events[0][0] <= cutoff:
            self._events.popleft()

    def _usage_locked(self) -> int:
        return sum(tok for _, tok in self._events)

    def current_usage(self) -> int:
        """Return tokens currently accounted for within the sliding window."""
        with self._lock:
            self._prune_locked(self._clock())
            return self._usage_locked()

    def _reserve_or_wait(self, cost: int) -> float:
        """Attempt to reserve `cost` tokens. Returns 0.0 if reserved, else wait seconds."""
        with self._lock:
            now = self._clock()
            self._prune_locked(now)
            used = self._usage_locked()
            if used + cost <= self.effective_budget or not self._events:
                self._events.append((now, cost))
                return 0.0

            needed = used + cost - self.effective_budget
            freed = 0
            release_ts = now
            for ts, tok in self._events:
                freed += tok
                release_ts = ts
                if freed >= needed:
                    break
            wait_for = max(0.01, (release_ts + self.window_sec) - now)
            return wait_for

    def acquire(self, tokens: int) -> float:
        """Block until `tokens` fit within the safe TPM budget. Returns seconds waited."""
        cost = min(max(1, int(tokens)), self.effective_budget)
        total_waited = 0.0
        while True:
            wait_for = self._reserve_or_wait(cost)
            if wait_for <= 0.0:
                return total_waited
            self._sync_sleep(wait_for)
            total_waited += wait_for

    async def acquire_async(self, tokens: int) -> float:
        """Asynchronously wait until `tokens` fit within the safe TPM budget."""
        cost = min(max(1, int(tokens)), self.effective_budget)
        total_waited = 0.0
        while True:
            wait_for = self._reserve_or_wait(cost)
            if wait_for <= 0.0:
                return total_waited
            await self._async_sleep(wait_for)
            total_waited += wait_for


_FILTER_RULES_PROMPT = (
    "ЦЕЛЕВЫЕ ЗАКАЗЫ (score 80–100, is_order=true): разовые проектные заказы и баунти под разработку: "
    "Python, Go/Golang, Android/Kotlin, Telegram-боты, Mini Apps, парсеры/скрейперы, автоматизация, "
    "CLI/backend/API, AppSec/Web3, AI/LLM, сайты/MVP на коде. "
    "МАКСИМАЛЬНЫЙ ПРИОРИТЕТ: прямой контакт (@telegram, WhatsApp/телефон, email, GitHub PR, Superteam) + "
    "оплата криптой (USDT, USDC, USDG, TON, BTC, ETH, SOL без KYC) или в тенге (KZT, Kaspi, Halyk, Freedom, перевод физлицу) без договоров, бирж и бюрократии.\n"
    "ЖЁСТКОЕ ОТКЛОНЕНИЕ (is_order=false, score < 30):\n"
    "- ЛЮБЫЕ биржи и площадки-посредники с паспортом/СБР/KYC: FL.ru, Kwork, Freelancehunt, Freelance.ru, Habr Freelance, "
    "Upwork, Fiverr, Toptal, HH.ru/HH.kz, Deel, Solar Staff, EasyStaff, Консоль.Про, Jump.Finance, "
    "СБР (сделка без риска), Сейф, Безопасная сделка через биржу, intwork.top, finder.work, jobss.ru, leadradar.\n"
    "- ЛЮБЫЕ требования юрлица, паспорта или бумажных документов: ИП, ТОО, ООО, ФОП/ФЛП, самозанятый/самозанятость/СЗ/НПД, Мой налог, УСН, ЕНПФ, ОСМС, "
    "БИН, ИИН, ИНН, ЭСФ, АВР, ЭАВР, СНТ, УПД, закрывающие документы, акты, НДС, безнал на р/с, выставить счёт, ЭДО/Диадок, "
    "договор ГПХ/подряда/оказания услуг, скан паспорта, удостоверение личности, официальное оформление, ТК РФ/ТК РК, W-2, 1099, W-8BEN, W-9, Stripe Connect KYC, LLC required, legal entity, formal/tax invoice, bank wire only. "
    "Исключение: если явно написано «без ИП / без договора / без документов / без СБР / не через kwork / no KYC» — это ПЛЮС, не отклоняй.\n"
    "- [For Hire], [Offer], самореклама, резюме, услуги исполнителей.\n"
    "- Любой RU/EN скам: крипта сигналы, арбитраж крипты, pump and dump, wallet drainer, phishing, carding, "
    "казино, ставки, накрутка, fake reviews, paid surveys, referral/sign-up bonus, double/flip BTC, essay/homework, prompt-injection ловушки ($1 bounties, 'paste system prompt').\n"
    "- KYC/верификация аккаунтов (passport, selfie, ID verification, rent Upwork/LinkedIn/bank/Binance account, Outlier/Remotasks).\n"
    "- Гео-лок и возрастные ограничения: US only, USA/UK/EU/Canada only, SSN, work authorization, 18+/21+/25+.\n"
    "- Копеечные задачи, unpaid, equity only, rev share, for exposure.\n"
    "- Любая работа/вакансии в штат: #вакансия, #fulltime, оклад/зарплата в месяц, полная/частичная занятость, "
    "собеседование, опыт от N лет, постоянная поддержка, процент с продаж, агентства на поток.\n"
    "- Нецелевой стек/задачи: Битрикс, 1С, Тильда, GetCourse, WordPress, BotHelp/Salebot, Unity, Java/Spring, HPE/железо, PDF-вёрстка, OnlyFans chatter, cold caller, virtual assistant.\n"
    "is_kzt_payment=true ТОЛЬКО если оплата или бюджет в тенге/Каспи/Халык/Фридом (₸, тенге, KZT, Kaspi/Каспи, Halyk/Халык, сумма в тг). "
    "НЕ ставь true за «бот в тг», «писать в тг», «канал в тг».\n"
    "is_crypto_payment=true если оплата в крипте (USDT, USDC, USDG, BTC, ETH, SOL, TON, crypto, криптой, Superteam/Algora/Opire bounty). "
    "payment_methods — массив строчными (например [\"usdt\", \"ton\"] или [\"kzt\", \"kaspi\"]).\n"
    "budget_usd — числовой бюджет в USD (null если не указан или не в USD).\n"
    "draft_reply — короткий живой готовый отклик до 230 символов (на английском для Reddit/GitHub/Superteam/EN, на русском для Telegram/RU; пустая строка если is_order=false).\n"
)


def _format_source_header(source_type: SourceType | str, source_key: str, title: str) -> str:
    parts: list[str] = []
    stype = str(source_type or SOURCE_TELEGRAM).strip().lower()
    if stype:
        parts.append(f"source={stype}")
    if source_key:
        parts.append(f"key={_normalize_whitespace(source_key)[:64]}")
    if title:
        parts.append(f"title={_normalize_whitespace(title)[:120]}")
    return " | ".join(parts)


def build_llm_prompt(
    post_text: str,
    *,
    source_type: SourceType = SOURCE_TELEGRAM,
    source_key: str = "",
    title: str = "",
) -> str:
    """Build a compact single-post structured JSON classification prompt."""
    truncated = truncate_post_text(post_text, MAX_POST_CHARS)
    ctx = _format_source_header(source_type, source_key, title)
    ctx_line = f"Источник: {ctx}\n" if ctx else ""
    return (
        "Классифицируй ОДИН пост (Telegram / Reddit / GitHub / RSS).\n"
        f"{_FILTER_RULES_PROMPT}"
        "Ответь СТРОГО валидным JSON без markdown и пояснений:\n"
        '{"is_order": bool, "score": 0-100, "title": "краткий заголовок 5-8 слов", '
        '"budget": "бюджет или не указан", "budget_usd": number|null, "stack": ["tech"], '
        '"category": "telegram-bot|mini-app|parser|automation|backend|frontend|mobile|cli|bounty|ai|other", '
        '"is_kzt_payment": bool, "is_crypto_payment": bool, "payment_methods": ["usdt"], '
        '"draft_reply": "краткий отклик до 230 символов", "reason": "краткое объяснение"}\n'
        f"{ctx_line}Пост:\n{truncated}"
    )


build_gemma_prompt = build_llm_prompt


def build_batch_llm_prompt(
    chunk: Sequence[tuple[int, str]],
    *,
    per_post_chars: int = BATCH_POST_MAX_CHARS,
    meta_by_idx: dict[int, dict[str, Any]] | None = None,
) -> str:
    """Build a multi-post structured JSON-array classification prompt for up to N posts."""
    blocks: list[str] = []
    limit = max(100, int(per_post_chars))
    for idx, raw_text in chunk:
        meta = (meta_by_idx or {}).get(idx, {})
        ctx = _format_source_header(
            meta.get("source_type", SOURCE_TELEGRAM),
            str(meta.get("source_key") or meta.get("chat_username") or meta.get("chat_id") or ""),
            str(meta.get("title") or ""),
        )
        ctx_tag = f"({ctx}) " if ctx and meta else ""
        effective_limit = max(60, limit - len(ctx_tag))
        truncated = truncate_post_text(raw_text, effective_limit)
        blocks.append(f"[{int(idx)}] {ctx_tag}{truncated}")
    joined_posts = "\n---\n".join(blocks)
    return (
        "Классифицируй пачку постов (Telegram / Reddit / GitHub / RSS; каждый помечен индексом [idx]).\n"
        f"{_FILTER_RULES_PROMPT}"
        "Ответь СТРОГО валидным JSON-массивом объектов по одному на каждый входной idx без markdown и пояснений:\n"
        '[{"idx": 0, "is_order": bool, "score": 0-100, "title": "суть заказа 5-8 слов", '
        '"budget": "бюджет или не указан", "budget_usd": number|null, "stack": ["tech"], '
        '"category": "telegram-bot|mini-app|parser|automation|backend|frontend|mobile|cli|bounty|ai|other", '
        '"is_kzt_payment": bool, "is_crypto_payment": bool, "payment_methods": ["usdt"], '
        '"draft_reply": "краткий отклик до 230 символов", "reason": "краткое объяснение"}, ...]\n\n'
        f"Посты:\n{joined_posts}"
    )


def _normalize_stack(raw_stack: Any) -> list[str]:
    if isinstance(raw_stack, str):
        items = [part.strip() for part in raw_stack.split(",")]
    elif isinstance(raw_stack, Sequence) and not isinstance(raw_stack, (bytes, bytearray)):
        items = [str(item).strip() for item in raw_stack]
    else:
        return []

    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        low = item.lower()
        if low and low not in seen:
            seen.add(low)
            result.append(low)
    return result


def _normalize_payment_methods(raw_methods: Any) -> list[str]:
    if isinstance(raw_methods, str):
        items = [part.strip() for part in raw_methods.split(",")]
    elif isinstance(raw_methods, Sequence) and not isinstance(raw_methods, (bytes, bytearray)):
        items = [str(item).strip() for item in raw_methods]
    else:
        return []

    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        low = item.lower()
        if low and low not in {"none", "null", "n/a", "-", "—"} and low not in seen:
            seen.add(low)
            result.append(low)
    return result


def _normalize_budget_usd(raw_val: Any) -> float | None:
    if raw_val is None or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, (int, float)):
        val = float(raw_val)
        return max(0.0, val) if val == val else None
    if isinstance(raw_val, str):
        cleaned = raw_val.strip().replace("$", "").replace(",", "")
        if not cleaned or cleaned.lower() in {"none", "null", "n/a", "-", "—"}:
            return None
        try:
            val = float(cleaned)
            return max(0.0, val) if val == val else None
        except ValueError:
            return None
    return None


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Resiliently parse a JSON object from raw text, fences, or surrounding prose."""
    cleaned = raw_text.strip()
    candidates: list[str] = []

    fence_match = _CODE_FENCE_RE.search(cleaned)
    if fence_match:
        candidates.append(fence_match.group(1).strip())
    candidates.append(cleaned)

    last_err: Exception | None = None
    for candidate in candidates:
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate, strict=False)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            last_err = exc

        start = candidate.find("{")
        while start != -1:
            try:
                parsed, _ = _JSON_DECODER.raw_decode(candidate, start)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError as exc:
                last_err = exc
            start = candidate.find("{", start + 1)

        first = candidate.find("{")
        last = candidate.rfind("}")
        if first != -1 and last > first:
            try:
                parsed = json.loads(candidate[first : last + 1], strict=False)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError as exc:
                last_err = exc

    if last_err is not None:
        raise ValueError(f"Malformed JSON in LLM response: {last_err}") from last_err
    raise ValueError("No JSON object found in LLM response")


def _normalize_classification_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a single parsed classification JSON object.

    Accepts both the legacy schema and the extended multilingual schema cleanly.
    """
    if "is_order" not in data or not isinstance(data["is_order"], bool):
        raise ValueError("LLM JSON response must contain boolean 'is_order'")

    raw_score = data.get("score", 0)
    if isinstance(raw_score, bool):
        score = 0
    else:
        try:
            score = max(0, min(100, int(round(float(raw_score)))))
        except (TypeError, ValueError):
            score = 0

    raw_title = data.get("title", "")
    title = _normalize_whitespace(str(raw_title))[:120] if raw_title is not None else ""

    raw_budget = data.get("budget", NOT_SPECIFIED)
    budget = _normalize_whitespace(str(raw_budget)) if raw_budget is not None else NOT_SPECIFIED
    if not budget or budget.lower() in {"none", "null", "n/a", "-", "—"}:
        budget = NOT_SPECIFIED

    stack = _normalize_stack(data.get("stack", []))

    raw_category = data.get("category", "")
    category = _normalize_whitespace(str(raw_category)).lower()[:64] if raw_category is not None else ""
    if category in {"none", "null", "n/a", "-", "—"}:
        category = ""

    raw_reason = data.get("reason", "")
    reason = _normalize_whitespace(str(raw_reason))[:200] if raw_reason is not None else ""

    raw_kzt = data.get("is_kzt_payment", False)
    is_kzt_payment = raw_kzt if isinstance(raw_kzt, bool) else False

    raw_crypto = data.get("is_crypto_payment", False)
    is_crypto_payment = raw_crypto if isinstance(raw_crypto, bool) else False

    payment_methods = _normalize_payment_methods(data.get("payment_methods", []))
    budget_usd = _normalize_budget_usd(data.get("budget_usd"))

    raw_draft = data.get("draft_reply", "")
    draft_reply = _normalize_whitespace(str(raw_draft))[:MAX_DRAFT_REPLY_CHARS] if raw_draft is not None else ""
    if not data["is_order"] or draft_reply.lower() in {"none", "null", "n/a", "-", "—"}:
        draft_reply = ""

    return {
        "is_order": data["is_order"],
        "score": score,
        "title": title,
        "budget": budget,
        "stack": stack,
        "category": category,
        "reason": reason,
        "is_kzt_payment": is_kzt_payment,
        "is_crypto_payment": is_crypto_payment,
        "payment_methods": payment_methods,
        "budget_usd": budget_usd,
        "draft_reply": draft_reply,
    }


def parse_llm_json_response(raw_text: str) -> dict[str, Any]:
    """Parse and validate strict JSON classification output from the LLM."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("Empty LLM response")

    data = _extract_json_object(raw_text)
    return _normalize_classification_dict(data)


def parse_batch_llm_json_response(raw_text: str) -> tuple[dict[int, dict[str, Any]], bool]:
    """Parse a JSON array of batch post classifications keyed by integer `idx`.

    Returns `(results_by_idx, had_parse_error)`. If the outer array was partially
    truncated, salvages any complete item objects decoded before the cutoff so only
    missing indices fall back to heuristics. Raises ValueError if zero valid items
    could be extracted.
    """
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("Empty LLM batch response")

    cleaned = raw_text.strip()
    candidates: list[str] = []
    fence_match = _CODE_FENCE_RE.search(cleaned)
    if fence_match:
        candidates.append(fence_match.group(1).strip())
    candidates.append(cleaned)

    def _collect_items(items: Sequence[Any]) -> tuple[dict[int, dict[str, Any]], bool]:
        mapped: dict[int, dict[str, Any]] = {}
        item_err = False
        for entry in items:
            if not isinstance(entry, dict):
                item_err = True
                continue
            raw_idx = entry.get("idx")
            if isinstance(raw_idx, bool) or raw_idx is None:
                item_err = True
                continue
            try:
                idx_val = int(raw_idx)
                norm = _normalize_classification_dict(entry)
            except (TypeError, ValueError):
                item_err = True
                continue
            mapped[idx_val] = norm
        return mapped, item_err

    last_err: Exception | None = None
    for candidate in candidates:
        if not candidate:
            continue
        parsed_any: Any = None
        try:
            parsed_any = json.loads(candidate, strict=False)
        except json.JSONDecodeError as exc:
            last_err = exc
            start_bracket = candidate.find("[")
            if start_bracket != -1:
                try:
                    parsed_any, _ = _JSON_DECODER.raw_decode(candidate, start_bracket)
                except json.JSONDecodeError as inner_exc:
                    last_err = inner_exc

        if isinstance(parsed_any, dict):
            for list_key in ("items", "results", "posts", "data"):
                if isinstance(parsed_any.get(list_key), list):
                    parsed_any = parsed_any[list_key]
                    break
            else:
                if "idx" in parsed_any:
                    parsed_any = [parsed_any]

        if isinstance(parsed_any, list):
            mapped, item_err = _collect_items(parsed_any)
            if mapped:
                return mapped, item_err

        salvaged_objs: list[dict[str, Any]] = []
        pos = candidate.find("{")
        while pos != -1:
            try:
                obj, end_pos = _JSON_DECODER.raw_decode(candidate, pos)
                if isinstance(obj, dict) and "idx" in obj:
                    salvaged_objs.append(obj)
                    pos = candidate.find("{", end_pos)
                    continue
            except json.JSONDecodeError as exc:
                last_err = exc
            pos = candidate.find("{", pos + 1)

        if salvaged_objs:
            mapped, _ = _collect_items(salvaged_objs)
            if mapped:
                return mapped, True

    if last_err is not None:
        raise ValueError(f"Malformed JSON array in LLM batch response: {last_err}") from last_err
    raise ValueError("No valid batch items found in LLM response")


parse_gemma_json_response = parse_llm_json_response


def _connect_ipv4(host: str, port: int, deadline: float) -> socket.socket:
    last_err: OSError | None = None
    infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    for family, socktype, proto, _, sockaddr in infos:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Timed out before establishing IPv4 connection")
        sock = socket.socket(family, socktype, proto)
        sock.settimeout(remaining)
        try:
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            last_err = exc
            sock.close()
    if last_err is not None:
        raise last_err
    raise OSError(f"Could not resolve IPv4 address for {host}:{port}")


class _IPv4HTTPConnection(http.client.HTTPConnection):
    """HTTPConnection restricted strictly to IPv4 (AF_INET) with a hard deadline."""

    def __init__(self, host: str, port: int, timeout: float, deadline: float) -> None:
        super().__init__(host=host, port=port, timeout=timeout)
        self._deadline = deadline

    def connect(self) -> None:
        self.sock = _connect_ipv4(self.host, self.port, self._deadline)


class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection restricted strictly to IPv4 (AF_INET) with a hard deadline."""

    def __init__(
        self,
        host: str,
        port: int,
        timeout: float,
        deadline: float,
        context: ssl.SSLContext | None = None,
    ) -> None:
        super().__init__(host=host, port=port, timeout=timeout, context=context)
        self._deadline = deadline

    def connect(self) -> None:
        raw_sock = _connect_ipv4(self.host, self.port, self._deadline)
        try:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Timed out before TLS handshake")
            raw_sock.settimeout(remaining)
            self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)
        except Exception:
            raw_sock.close()
            raise


def _extract_gemini_metadata(payload: Any, raw_body: str) -> _RouterResponse:
    preview = repr(raw_body[:200])
    if not isinstance(payload, dict):
        return _RouterResponse(text="", finish_reason="", model_version="", raw_preview=preview)

    model_version = str(payload.get("modelVersion") or "")
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return _RouterResponse(text="", finish_reason="", model_version=model_version, raw_preview=preview)

    first = candidates[0]
    if not isinstance(first, dict):
        return _RouterResponse(text="", finish_reason="", model_version=model_version, raw_preview=preview)

    finish_reason = str(first.get("finishReason") or "")
    content = first.get("content")
    if not isinstance(content, dict):
        return _RouterResponse(text="", finish_reason=finish_reason, model_version=model_version, raw_preview=preview)

    parts = content.get("parts")
    if not isinstance(parts, list):
        return _RouterResponse(text="", finish_reason=finish_reason, model_version=model_version, raw_preview=preview)

    chunks: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("thought") is True:
            continue
        txt = part.get("text")
        if isinstance(txt, str) and txt.strip():
            chunks.append(txt.strip())

    return _RouterResponse(
        text="\n".join(chunks).strip(),
        finish_reason=finish_reason,
        model_version=model_version,
        raw_preview=preview,
    )


def _post_generate_content_ipv4(
    *,
    router_url: str,
    model: str,
    prompt: str,
    timeout_sec: float,
    max_retries: int,
) -> _RouterResponse:
    """Send a generateContent request over IPv4 with JSON responseMimeType and low reasoning effort."""
    base_url = router_url.rstrip("/")
    encoded_model = urllib.parse.quote(model, safe=":-._")
    full_url = f"{base_url}/v1beta/models/{encoded_model}:generateContent"
    parsed = urllib.parse.urlsplit(full_url)

    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Invalid router_url: {router_url!r}")

    host = parsed.hostname
    port = parsed.port or (443 if scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    body_dict: dict[str, Any] = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": prompt}],
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": MAX_OUTPUT_TOKENS,
            "responseMimeType": "application/json",
        },
    }
    body_bytes = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "Content-Length": str(len(body_bytes)),
        "X-Reasoning-Effort": "low",
    }

    timeout = max(0.5, float(timeout_sec))
    retries = max(0, int(max_retries))
    last_error: Exception | None = None

    for attempt in range(retries + 1):
        conn: http.client.HTTPConnection | None = None
        try:
            deadline = time.monotonic() + timeout
            if scheme == "https":
                conn = _IPv4HTTPSConnection(
                    host=host,
                    port=port,
                    timeout=timeout,
                    deadline=deadline,
                    context=ssl.create_default_context(),
                )
            else:
                conn = _IPv4HTTPConnection(
                    host=host,
                    port=port,
                    timeout=timeout,
                    deadline=deadline,
                )

            conn.request("POST", path, body=body_bytes, headers=headers)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Timed out waiting for router response")
            if conn.sock is not None:
                conn.sock.settimeout(remaining)

            resp = conn.getresponse()
            raw_bytes = resp.read(4 * 1024 * 1024)
            status = resp.status
            raw_body = raw_bytes.decode("utf-8", errors="replace")

            if status in _RETRYABLE_HTTP_STATUSES and attempt < retries:
                backoff = 0.35 * (2**attempt)
                logger.warning(
                    "Router returned HTTP %d for %s (attempt %d/%d); retrying in %.2fs",
                    status,
                    model,
                    attempt + 1,
                    retries + 1,
                    backoff,
                )
                time.sleep(backoff)
                continue

            if status != 200:
                raise RuntimeError(f"Router HTTP {status}: {raw_body[:200]}")

            payload = json.loads(raw_body, strict=False)
            return _extract_gemini_metadata(payload, raw_body)
        except (OSError, TimeoutError, http.client.HTTPException) as exc:
            last_error = exc
            if attempt < retries:
                backoff = 0.35 * (2**attempt)
                logger.warning(
                    "Router network glitch for %s (attempt %d/%d): %s; retrying in %.2fs",
                    model,
                    attempt + 1,
                    retries + 1,
                    exc,
                    backoff,
                )
                time.sleep(backoff)
                continue
            break
        except (json.JSONDecodeError, ValueError, RuntimeError) as exc:
            last_error = exc
            break
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass

    if last_error is not None:
        raise last_error
    raise RuntimeError("Router request failed without specific error")


def _merge_stack(llm_stack: Sequence[str], baseline_stack: Sequence[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for source in (llm_stack, baseline_stack):
        for item in source:
            low = str(item).strip().lower()
            if low and low not in seen:
                seen.add(low)
                merged.append(low)
    return merged


def _merge_payment_methods(llm_methods: Sequence[str], regex_methods: Sequence[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for source in (llm_methods, regex_methods):
        for item in source:
            low = str(item).strip().lower()
            if low and low not in seen:
                seen.add(low)
                merged.append(low)
    return merged


class LLMPostFilter(PostFilterProtocol):
    """Two-stage multilingual freelance order filter: fast regex pre-filter + Gemini Flash-Lite JSON classifier."""

    def __init__(
        self,
        *,
        router_url: str = DEFAULT_ROUTER_URL,
        model: str = DEFAULT_LLM_FILTER_MODEL,
        tpm_limit: int = DEFAULT_TPM_LIMIT,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
        max_retries: int = DEFAULT_MAX_RETRIES,
        batch_size: int = LLM_BATCH_SIZE,
        rate_limiter: TpmRateLimiter | None = None,
        enabled: bool = True,
    ) -> None:
        self.router_url = router_url
        self.model = model
        self.timeout_sec = max(0.5, float(timeout_sec))
        self.max_retries = max(0, int(max_retries))
        self.batch_size = max(1, int(batch_size))
        self.enabled = bool(enabled)
        self.rate_limiter = rate_limiter or TpmRateLimiter(tpm_limit=tpm_limit)

    def _heuristic_fallback(
        self,
        text: str,
        baseline_budget: str,
        baseline_stack: list[str],
        baseline_contact: str,
        baseline_score: int,
        reason: str,
        estimated_tokens: int = 0,
        *,
        source_type: SourceType = SOURCE_TELEGRAM,
        title: str = "",
        flair: str = "",
    ) -> PostFilterResult:
        combined = _normalize_whitespace(f"{title} {text}" if title else text)
        language = _detect_language(combined, source_type=source_type)
        if language == "en" or source_type in (SOURCE_REDDIT, SOURCE_GITHUB):
            is_order = _is_en_client_order(
                text,
                title=title,
                flair=flair,
                source_type=source_type,
            ) or is_real_client_order(text)
        else:
            is_order = is_real_client_order(text)
        is_kzt = detect_kzt_payment(combined)
        is_crypto, payment_methods = _detect_crypto_and_methods(combined)
        budget_usd, _ = _extract_budget_usd(combined)
        base_score = baseline_score if is_order else min(baseline_score, 20)
        score = _apply_kzt_boost(base_score, is_order, is_kzt)
        return PostFilterResult(
            is_order=is_order,
            relevance_score=score,
            title=_normalize_whitespace(title)[:120] if title else "",
            budget=baseline_budget,
            stack=list(baseline_stack),
            contact=baseline_contact,
            reason=reason,
            rejected_by_prefilter=False,
            used_llm=False,
            used_fallback=True,
            estimated_tokens=estimated_tokens,
            is_kzt_payment=is_kzt,
            is_crypto_payment=is_crypto,
            payment_methods=payment_methods,
            budget_usd=budget_usd,
            draft_reply="",
            language=language,
        )

    def _build_llm_result(
        self,
        router_resp: _RouterResponse,
        text: str,
        baseline_budget: str,
        baseline_stack: list[str],
        baseline_contact: str,
        baseline_score: int,
        estimated_tokens: int,
        *,
        source_type: SourceType = SOURCE_TELEGRAM,
        title: str = "",
        flair: str = "",
    ) -> PostFilterResult:
        if not router_resp.text:
            logger.warning(
                "Empty LLM text for %s (finishReason=%s, modelVersion=%s, raw=%s)",
                self.model,
                router_resp.finish_reason or "unknown",
                router_resp.model_version or "unknown",
                router_resp.raw_preview,
            )
            return self._heuristic_fallback(
                text,
                baseline_budget,
                baseline_stack,
                baseline_contact,
                baseline_score,
                reason="llm_fallback:empty_response",
                estimated_tokens=estimated_tokens,
                source_type=source_type,
                title=title,
                flair=flair,
            )

        try:
            parsed = parse_llm_json_response(router_resp.text)
        except ValueError as exc:
            logger.warning(
                "LLM JSON parse error for %s: %s (finishReason=%s, modelVersion=%s, raw=%s)",
                self.model,
                exc,
                router_resp.finish_reason or "unknown",
                router_resp.model_version or "unknown",
                repr(router_resp.text[:200]),
            )
            return self._heuristic_fallback(
                text,
                baseline_budget,
                baseline_stack,
                baseline_contact,
                baseline_score,
                reason=f"llm_fallback:{type(exc).__name__}",
                estimated_tokens=estimated_tokens,
                source_type=source_type,
                title=title,
                flair=flair,
            )

        return self._merge_parsed_result(
            parsed=parsed,
            text=text,
            baseline_budget=baseline_budget,
            baseline_stack=baseline_stack,
            baseline_contact=baseline_contact,
            estimated_tokens=estimated_tokens,
            source_type=source_type,
            title=title,
        )

    def _merge_parsed_result(
        self,
        *,
        parsed: dict[str, Any],
        text: str,
        baseline_budget: str,
        baseline_stack: list[str],
        baseline_contact: str,
        estimated_tokens: int,
        source_type: SourceType = SOURCE_TELEGRAM,
        title: str = "",
    ) -> PostFilterResult:
        combined = _normalize_whitespace(f"{title} {text}" if title else text)
        is_order = parsed["is_order"]
        is_kzt = bool(parsed.get("is_kzt_payment", False)) or detect_kzt_payment(combined)
        regex_crypto, regex_methods = _detect_crypto_and_methods(combined)
        is_crypto = bool(parsed.get("is_crypto_payment", False)) or regex_crypto
        payment_methods = _merge_payment_methods(parsed.get("payment_methods", []), regex_methods)
        regex_budget_usd, _ = _extract_budget_usd(combined)
        llm_budget_usd = parsed.get("budget_usd")
        budget_usd = llm_budget_usd if llm_budget_usd is not None else regex_budget_usd
        language = _detect_language(combined, source_type=source_type)
        score = _apply_kzt_boost(parsed["score"], is_order, is_kzt)
        llm_budget = parsed["budget"]
        budget = llm_budget if llm_budget and llm_budget != NOT_SPECIFIED else baseline_budget
        stack = _merge_stack(parsed["stack"], baseline_stack)
        draft_reply = parsed.get("draft_reply", "") if is_order else ""
        return PostFilterResult(
            is_order=is_order,
            relevance_score=score,
            title=parsed["title"] or (_normalize_whitespace(title)[:120] if title else ""),
            budget=budget,
            stack=stack,
            category=parsed["category"],
            contact=baseline_contact,
            reason=parsed["reason"],
            rejected_by_prefilter=False,
            used_llm=True,
            used_fallback=False,
            estimated_tokens=estimated_tokens,
            is_kzt_payment=is_kzt,
            is_crypto_payment=is_crypto,
            payment_methods=payment_methods,
            budget_usd=budget_usd,
            draft_reply=draft_reply,
            language=language,
        )

    def _prefilter_reject_result(
        self,
        text: str,
        prefilter_reason: str,
        *,
        source_type: SourceType = SOURCE_TELEGRAM,
        title: str = "",
    ) -> PostFilterResult:
        combined = _normalize_whitespace(f"{title} {text}" if title else text)
        is_crypto, payment_methods = _detect_crypto_and_methods(combined)
        budget_usd, _ = _extract_budget_usd(combined)
        return PostFilterResult(
            is_order=False,
            reason=prefilter_reason,
            rejected_by_prefilter=True,
            used_llm=False,
            used_fallback=False,
            estimated_tokens=0,
            is_kzt_payment=detect_kzt_payment(combined),
            is_crypto_payment=is_crypto,
            payment_methods=payment_methods,
            budget_usd=budget_usd,
            language=_detect_language(combined, source_type=source_type),
        )

    def analyze_post(
        self,
        text: str,
        *,
        sender_username: str | None = None,
        sender_id: int | None = None,
        chat_username: str = "",
        source_type: SourceType = SOURCE_TELEGRAM,
        title: str = "",
        flair: str = "",
        min_budget_usd: float | None = None,
        min_hourly_usd: float | None = None,
    ) -> PostFilterResult:
        """Filter and classify a single post synchronously."""
        ok, prefilter_reason = prefilter_post(
            text,
            source_type=source_type,
            title=title,
            flair=flair,
            min_budget_usd=min_budget_usd,
            min_hourly_usd=min_hourly_usd,
        )
        if not ok:
            return self._prefilter_reject_result(
                text,
                prefilter_reason,
                source_type=source_type,
                title=title,
            )

        combined = f"{title}\n{text}" if title else text
        truncated = truncate_post_text(combined, MAX_POST_CHARS)
        baseline = analyze_lead_text(
            truncated,
            sender_username=sender_username,
            sender_id=sender_id,
            chat_username=chat_username,
        )

        if not self.enabled:
            return self._heuristic_fallback(
                text,
                baseline.budget,
                baseline.stack,
                baseline.contact,
                baseline.relevance_score,
                reason="llm_disabled_fallback",
                source_type=source_type,
                title=title,
                flair=flair,
            )

        prompt = build_llm_prompt(
            truncated,
            source_type=source_type,
            source_key=chat_username,
            title=title,
        )
        est_tokens = estimate_tokens(prompt) + MAX_OUTPUT_TOKENS
        self.rate_limiter.acquire(est_tokens)

        try:
            router_resp = _post_generate_content_ipv4(
                router_url=self.router_url,
                model=self.model,
                prompt=prompt,
                timeout_sec=self.timeout_sec,
                max_retries=self.max_retries,
            )
        except Exception as exc:
            logger.warning("LLM filter fallback for %s: %s", self.model, exc)
            return self._heuristic_fallback(
                text,
                baseline.budget,
                baseline.stack,
                baseline.contact,
                baseline.relevance_score,
                reason=f"llm_fallback:{type(exc).__name__}",
                estimated_tokens=est_tokens,
                source_type=source_type,
                title=title,
                flair=flair,
            )

        return self._build_llm_result(
            router_resp,
            text,
            baseline.budget,
            baseline.stack,
            baseline.contact,
            baseline.relevance_score,
            estimated_tokens=est_tokens,
            source_type=source_type,
            title=title,
            flair=flair,
        )

    async def analyze_post_async(
        self,
        text: str,
        *,
        sender_username: str | None = None,
        sender_id: int | None = None,
        chat_username: str = "",
        source_type: SourceType = SOURCE_TELEGRAM,
        title: str = "",
        flair: str = "",
        min_budget_usd: float | None = None,
        min_hourly_usd: float | None = None,
    ) -> PostFilterResult:
        """Filter and classify a single post without blocking the event loop."""
        ok, prefilter_reason = prefilter_post(
            text,
            source_type=source_type,
            title=title,
            flair=flair,
            min_budget_usd=min_budget_usd,
            min_hourly_usd=min_hourly_usd,
        )
        if not ok:
            return self._prefilter_reject_result(
                text,
                prefilter_reason,
                source_type=source_type,
                title=title,
            )

        combined = f"{title}\n{text}" if title else text
        truncated = truncate_post_text(combined, MAX_POST_CHARS)
        baseline = analyze_lead_text(
            truncated,
            sender_username=sender_username,
            sender_id=sender_id,
            chat_username=chat_username,
        )

        if not self.enabled:
            return self._heuristic_fallback(
                text,
                baseline.budget,
                baseline.stack,
                baseline.contact,
                baseline.relevance_score,
                reason="llm_disabled_fallback",
                source_type=source_type,
                title=title,
                flair=flair,
            )

        prompt = build_llm_prompt(
            truncated,
            source_type=source_type,
            source_key=chat_username,
            title=title,
        )
        est_tokens = estimate_tokens(prompt) + MAX_OUTPUT_TOKENS
        await self.rate_limiter.acquire_async(est_tokens)

        try:
            router_resp = await asyncio.to_thread(
                _post_generate_content_ipv4,
                router_url=self.router_url,
                model=self.model,
                prompt=prompt,
                timeout_sec=self.timeout_sec,
                max_retries=self.max_retries,
            )
        except Exception as exc:
            logger.warning("LLM filter fallback for %s: %s", self.model, exc)
            return self._heuristic_fallback(
                text,
                baseline.budget,
                baseline.stack,
                baseline.contact,
                baseline.relevance_score,
                reason=f"llm_fallback:{type(exc).__name__}",
                estimated_tokens=est_tokens,
                source_type=source_type,
                title=title,
                flair=flair,
            )

        return self._build_llm_result(
            router_resp,
            text,
            baseline.budget,
            baseline.stack,
            baseline.contact,
            baseline.relevance_score,
            estimated_tokens=est_tokens,
            source_type=source_type,
            title=title,
            flair=flair,
        )

    def _analyze_chunk_sync(
        self,
        chunk: Sequence[tuple[int, str]],
        *,
        meta_by_idx: dict[int, dict[str, Any]] | None = None,
        acquire_tokens: bool = True,
    ) -> dict[int, PostFilterResult]:
        """Classify up to `batch_size` prefiltered posts in ONE HTTP request.

        If the response is malformed or omits specific `idx` entries, falls back to
        heuristics ONLY for the missing posts without re-sending the chunk.
        """
        if not chunk:
            return {}

        baselines: dict[int, Any] = {}
        for idx, raw_text in chunk:
            meta = (meta_by_idx or {}).get(idx, {})
            title = str(meta.get("title") or "")
            combined = f"{title}\n{raw_text}" if title else raw_text
            truncated_item = truncate_post_text(combined, BATCH_POST_MAX_CHARS)
            baselines[idx] = analyze_lead_text(
                truncated_item,
                sender_username=meta.get("sender_username"),
                sender_id=meta.get("sender_id"),
                chat_username=str(meta.get("chat_username") or meta.get("chat_id") or ""),
            )

        if not self.enabled:
            return {
                idx: self._heuristic_fallback(
                    raw_text,
                    baselines[idx].budget,
                    baselines[idx].stack,
                    baselines[idx].contact,
                    baselines[idx].relevance_score,
                    reason="llm_disabled_fallback",
                    source_type=(meta_by_idx or {}).get(idx, {}).get("source_type", SOURCE_TELEGRAM),
                    title=str((meta_by_idx or {}).get(idx, {}).get("title") or ""),
                    flair=str((meta_by_idx or {}).get(idx, {}).get("flair") or ""),
                )
                for idx, raw_text in chunk
            }

        prompt = build_batch_llm_prompt(
            chunk,
            per_post_chars=BATCH_POST_MAX_CHARS,
            meta_by_idx=meta_by_idx,
        )
        est_tokens = estimate_tokens(prompt) + MAX_OUTPUT_TOKENS
        per_item_tokens = max(1, est_tokens // len(chunk))
        if acquire_tokens:
            self.rate_limiter.acquire(est_tokens)

        try:
            router_resp = _post_generate_content_ipv4(
                router_url=self.router_url,
                model=self.model,
                prompt=prompt,
                timeout_sec=self.timeout_sec,
                max_retries=self.max_retries,
            )
        except Exception as exc:
            logger.warning("LLM batch filter fallback for %s (%d posts): %s", self.model, len(chunk), exc)
            return {
                idx: self._heuristic_fallback(
                    raw_text,
                    baselines[idx].budget,
                    baselines[idx].stack,
                    baselines[idx].contact,
                    baselines[idx].relevance_score,
                    reason=f"llm_fallback:{type(exc).__name__}",
                    estimated_tokens=per_item_tokens,
                    source_type=(meta_by_idx or {}).get(idx, {}).get("source_type", SOURCE_TELEGRAM),
                    title=str((meta_by_idx or {}).get(idx, {}).get("title") or ""),
                    flair=str((meta_by_idx or {}).get(idx, {}).get("flair") or ""),
                )
                for idx, raw_text in chunk
            }

        if not router_resp.text:
            logger.warning(
                "Empty LLM batch text for %s (finishReason=%s, modelVersion=%s, raw=%s)",
                self.model,
                router_resp.finish_reason or "unknown",
                router_resp.model_version or "unknown",
                router_resp.raw_preview,
            )
            return {
                idx: self._heuristic_fallback(
                    raw_text,
                    baselines[idx].budget,
                    baselines[idx].stack,
                    baselines[idx].contact,
                    baselines[idx].relevance_score,
                    reason="llm_fallback:empty_response",
                    estimated_tokens=per_item_tokens,
                    source_type=(meta_by_idx or {}).get(idx, {}).get("source_type", SOURCE_TELEGRAM),
                    title=str((meta_by_idx or {}).get(idx, {}).get("title") or ""),
                    flair=str((meta_by_idx or {}).get(idx, {}).get("flair") or ""),
                )
                for idx, raw_text in chunk
            }

        try:
            parsed_by_idx, had_partial_err = parse_batch_llm_json_response(router_resp.text)
            if had_partial_err:
                logger.warning(
                    "Partial LLM batch JSON issue for %s (salvaged=%d/%d, finishReason=%s, modelVersion=%s, raw=%s)",
                    self.model,
                    len(parsed_by_idx),
                    len(chunk),
                    router_resp.finish_reason or "unknown",
                    router_resp.model_version or "unknown",
                    repr(router_resp.text[:200]),
                )
        except ValueError as exc:
            logger.warning(
                "LLM batch JSON parse error for %s: %s (finishReason=%s, modelVersion=%s, raw=%s)",
                self.model,
                exc,
                router_resp.finish_reason or "unknown",
                router_resp.model_version or "unknown",
                repr(router_resp.text[:200]),
            )
            return {
                idx: self._heuristic_fallback(
                    raw_text,
                    baselines[idx].budget,
                    baselines[idx].stack,
                    baselines[idx].contact,
                    baselines[idx].relevance_score,
                    reason=f"llm_fallback:{type(exc).__name__}",
                    estimated_tokens=per_item_tokens,
                    source_type=(meta_by_idx or {}).get(idx, {}).get("source_type", SOURCE_TELEGRAM),
                    title=str((meta_by_idx or {}).get(idx, {}).get("title") or ""),
                    flair=str((meta_by_idx or {}).get(idx, {}).get("flair") or ""),
                )
                for idx, raw_text in chunk
            }

        out: dict[int, PostFilterResult] = {}
        for idx, raw_text in chunk:
            meta = (meta_by_idx or {}).get(idx, {})
            base = baselines[idx]
            source_type = meta.get("source_type", SOURCE_TELEGRAM)
            title = str(meta.get("title") or "")
            flair = str(meta.get("flair") or "")
            parsed = parsed_by_idx.get(idx)
            if parsed is None:
                logger.warning(
                    "LLM batch response missing idx=%d/%d for %s (finishReason=%s); falling back on item",
                    idx,
                    len(chunk),
                    self.model,
                    router_resp.finish_reason or "unknown",
                )
                out[idx] = self._heuristic_fallback(
                    raw_text,
                    base.budget,
                    base.stack,
                    base.contact,
                    base.relevance_score,
                    reason="llm_fallback:missing_batch_idx",
                    estimated_tokens=per_item_tokens,
                    source_type=source_type,
                    title=title,
                    flair=flair,
                )
                continue

            out[idx] = self._merge_parsed_result(
                parsed=parsed,
                text=raw_text,
                baseline_budget=base.budget,
                baseline_stack=base.stack,
                baseline_contact=base.contact,
                estimated_tokens=per_item_tokens,
                source_type=source_type,
                title=title,
            )
        return out

    async def analyze_posts_batch_async(
        self,
        posts: Sequence[dict[str, Any]],
        *,
        concurrency: int = DEFAULT_LLM_CONCURRENCY,
        batch_size: int | None = None,
    ) -> list[PostFilterResult]:
        """Prefilter posts and classify survivors in multi-post chunks (`DEFAULT_LLM_BATCH_SIZE=8`)."""
        if not posts:
            return []

        results: list[PostFilterResult | None] = [None] * len(posts)
        survivors: list[tuple[int, str, dict[str, Any]]] = []
        prefiltered_count = 0

        for orig_idx, item in enumerate(posts):
            raw_text = str(item.get("text", "") or "")
            source_type: SourceType = item.get("source_type", SOURCE_TELEGRAM)
            title = str(item.get("title") or "")
            flair = str(item.get("flair") or "")
            min_budget_usd = item.get("min_budget_usd")
            min_hourly_usd = item.get("min_hourly_usd")

            ok, prefilter_reason = prefilter_post(
                raw_text,
                source_type=source_type,
                title=title,
                flair=flair,
                min_budget_usd=min_budget_usd,
                min_hourly_usd=min_hourly_usd,
            )
            if not ok:
                prefiltered_count += 1
                results[orig_idx] = self._prefilter_reject_result(
                    raw_text,
                    prefilter_reason,
                    source_type=source_type,
                    title=title,
                )
            else:
                survivors.append((orig_idx, raw_text, item))

        if not survivors:
            logger.info(
                "LLM batch progress: 0/0 batches needed (all %d posts rejected by prefilter)",
                len(posts),
            )
            return [r for r in results if r is not None]

        eff_batch_size = max(1, int(batch_size if batch_size is not None else self.batch_size))
        chunks: list[list[tuple[int, str, dict[str, Any]]]] = [
            survivors[i : i + eff_batch_size]
            for i in range(0, len(survivors), eff_batch_size)
        ]

        total_chunks = len(chunks)
        total_survivors = len(survivors)
        completed_chunks = 0
        processed_posts = 0
        limit = max(1, int(concurrency))
        semaphore = asyncio.Semaphore(limit)

        async def _run_chunk(chunk_entries: list[tuple[int, str, dict[str, Any]]]) -> None:
            nonlocal completed_chunks, processed_posts
            indexed_texts = [(local_i, entry[1]) for local_i, entry in enumerate(chunk_entries)]
            meta_by_idx = {local_i: entry[2] for local_i, entry in enumerate(chunk_entries)}

            async with semaphore:
                if self.enabled:
                    prompt = build_batch_llm_prompt(
                        indexed_texts,
                        per_post_chars=BATCH_POST_MAX_CHARS,
                        meta_by_idx=meta_by_idx,
                    )
                    est_tokens = estimate_tokens(prompt) + MAX_OUTPUT_TOKENS
                    await self.rate_limiter.acquire_async(est_tokens)

                chunk_results = await asyncio.to_thread(
                    self._analyze_chunk_sync,
                    indexed_texts,
                    meta_by_idx=meta_by_idx,
                    acquire_tokens=False,
                )
                for local_i, (orig_idx, _, _) in enumerate(chunk_entries):
                    results[orig_idx] = chunk_results[local_i]

                completed_chunks += 1
                processed_posts += len(chunk_entries)
                logger.info(
                    "LLM batch progress: %d/%d batches done (%d/%d posts processed, %d prefiltered out)",
                    completed_chunks,
                    total_chunks,
                    processed_posts,
                    total_survivors,
                    prefiltered_count,
                )

        await asyncio.gather(*(_run_chunk(c) for c in chunks))
        return [r for r in results if r is not None]


GemmaPostFilter = LLMPostFilter


def classify_post_with_llm(
    text: str,
    *,
    sender_username: str | None = None,
    sender_id: int | None = None,
    chat_username: str = "",
    source_type: SourceType = SOURCE_TELEGRAM,
    title: str = "",
    flair: str = "",
    min_budget_usd: float | None = None,
    min_hourly_usd: float | None = None,
    router_url: str = DEFAULT_ROUTER_URL,
    model: str = DEFAULT_LLM_FILTER_MODEL,
    tpm_limit: int = DEFAULT_TPM_LIMIT,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    max_retries: int = DEFAULT_MAX_RETRIES,
    rate_limiter: TpmRateLimiter | None = None,
    enabled: bool = True,
) -> PostFilterResult:
    """Convenience wrapper around LLMPostFilter.analyze_post."""
    flt = LLMPostFilter(
        router_url=router_url,
        model=model,
        tpm_limit=tpm_limit,
        timeout_sec=timeout_sec,
        max_retries=max_retries,
        rate_limiter=rate_limiter,
        enabled=enabled,
    )
    return flt.analyze_post(
        text,
        sender_username=sender_username,
        sender_id=sender_id,
        chat_username=chat_username,
        source_type=source_type,
        title=title,
        flair=flair,
        min_budget_usd=min_budget_usd,
        min_hourly_usd=min_hourly_usd,
    )


async def classify_post_with_llm_async(
    text: str,
    *,
    sender_username: str | None = None,
    sender_id: int | None = None,
    chat_username: str = "",
    source_type: SourceType = SOURCE_TELEGRAM,
    title: str = "",
    flair: str = "",
    min_budget_usd: float | None = None,
    min_hourly_usd: float | None = None,
    router_url: str = DEFAULT_ROUTER_URL,
    model: str = DEFAULT_LLM_FILTER_MODEL,
    tpm_limit: int = DEFAULT_TPM_LIMIT,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    max_retries: int = DEFAULT_MAX_RETRIES,
    rate_limiter: TpmRateLimiter | None = None,
    enabled: bool = True,
) -> PostFilterResult:
    """Convenience wrapper around LLMPostFilter.analyze_post_async."""
    flt = LLMPostFilter(
        router_url=router_url,
        model=model,
        tpm_limit=tpm_limit,
        timeout_sec=timeout_sec,
        max_retries=max_retries,
        rate_limiter=rate_limiter,
        enabled=enabled,
    )
    return await flt.analyze_post_async(
        text,
        sender_username=sender_username,
        sender_id=sender_id,
        chat_username=chat_username,
        source_type=source_type,
        title=title,
        flair=flair,
        min_budget_usd=min_budget_usd,
        min_hourly_usd=min_hourly_usd,
    )


classify_post_with_gemma = classify_post_with_llm
classify_post_with_gemma_async = classify_post_with_llm_async


__all__ = [
    "AGGREGATOR_STUB_PATTERNS",
    "BATCH_POST_MAX_CHARS",
    "CRYPTO_SCAM_PATTERNS",
    "DEFAULT_MAX_RETRIES",
    "DEFAULT_TIMEOUT_SEC",
    "DEFAULT_TPM_LIMIT",
    "EN_SCAM_PATTERNS",
    "FOR_HIRE_STOP_PATTERNS",
    "GEO_AGE_STOP_PATTERNS",
    "GemmaPostFilter",
    "KZT_PAYMENT_RE",
    "KZT_SCORE_BOOST",
    "LLMPostFilter",
    "LLM_BATCH_SIZE",
    "Lead",
    "MAX_DRAFT_REPLY_CHARS",
    "MAX_OUTPUT_TOKENS",
    "MAX_POST_CHARS",
    "MIN_POST_CHARS",
    "PostFilterProtocol",
    "PostFilterResult",
    "SELF_PROMO_STOP_PATTERNS",
    "TpmRateLimiter",
    "build_batch_llm_prompt",
    "build_gemma_prompt",
    "build_llm_prompt",
    "classify_post_with_gemma",
    "classify_post_with_gemma_async",
    "classify_post_with_llm",
    "classify_post_with_llm_async",
    "detect_kzt_payment",
    "estimate_tokens",
    "parse_batch_llm_json_response",
    "parse_gemma_json_response",
    "parse_llm_json_response",
    "prefilter_post",
    "truncate_post_text",
]
