"""AI Order Reader (v6) — full-text LLM judge for tg-scout.

Reads the COMPLETE text of each candidate order via the local gemini-router
(http://127.0.0.1:4000) and makes a strict semantic ACCEPT / SKIP decision:
- ACCEPT ONLY concrete, one-off freelance tasks/projects (easy or medium
  complexity, 0.5–3 days for 1 dev + AI agent swarm) from real clients paying
  in Western USD/EUR (Wise/Paysend/SWIFT to KZ card) OR Kazakhstan KZT
  (Kaspi/Halyk/Freedom).
- HARD SKIP:
  1. Any employment / hiring / job posting (full-time, part-time, long-term
     collaboration, Founding Technical Lead, Junior/Senior Engineer, agency role,
     W-2, salary, equity-only).
  2. Too complex / unfeasible tasks (multi-month enterprise systems, hardware/IoT,
     heavy ERP/SAP/banking compliance, vague huge projects).
  3. Self-promo ([For Hire], Available for...), beggars ([Bounty Proposal],
     README translations), Q&A / non-orders.
  4. ANY Russian / RUB payment or RF-only clients (₽, RUB, руб, Сбер, Тинькофф,
     Т-Банк, СБП, ЮMoney, ИП РФ, ООО РФ, ГПХ, самозанятый РФ).
  5. KYC exchanges (Upwork, Fiverr, Freelancer, FL.ru, Kwork), PayPal-only,
     crypto-only.
- ZERO hallucinated budgets: if no explicit price exists in the text, budget is
  strictly None ("Не указан").
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
import re
import time
from typing import Any, Literal, Sequence
import urllib.error
import urllib.request

logger = logging.getLogger(__name__)

DEFAULT_ROUTER_URL = os.getenv("ROUTER_URL", "http://127.0.0.1:4000")
DEFAULT_READER_MODEL = os.getenv("AI_READER_MODEL", "gemini-3.5-flash-lite")
DEFAULT_MAX_AGE_HOURS = 72  # Strict 3-day freshness window
MAX_POST_CHARS = 6000
MIN_ACCEPT_SCORE = 65

# Deterministic RUB / Russian payment & jurisdiction killer (zero false passes)
_RUB_RF_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("rub_currency", re.compile(r"(?:₽|\b(?:rub|rur|руб(?:\.|лей|ля|ль)?|тыс\.?\s*руб|т\.?\s*р\.?)\b)", re.IGNORECASE)),
    ("rub_short_price", re.compile(r"\b\d[\d\s.,]{1,9}\s*(?:к|k)?\s*р\.(?!\w)", re.IGNORECASE)),
    (
        "rf_banks",
        re.compile(
            r"\b(?:сбербанк|сбер|тинькофф|т-банк|тбанк|альфа-?банк|втб|райффайзен|совкомбанк|"
            r"сбп|юmoney|юмани|qiwi|киви|мир\s+карта|карта\s+мир|карта\s+рф|российск(?:ая|ой|ую)\s+карт)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "rf_legal_geo",
        re.compile(
            r"\b(?:самозаняты[йем]|ип\s+рф|ооо\s+рф|налоговый\s+резидент\s+рф|"
            r"только\s+рф|из\s+рф|гражданство\s+рф|оплата\s+в\s+рублях|в\s+рублях|"
            r"договор\s+гпх|по\s+гпх|москва\s+офис|спб\s+офис|оформление\s+по\s+тк\s+рф)\b",
            re.IGNORECASE,
        ),
    ),
)

# Deterministic beggar / proposal / translation spam killer
_BEGGAR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bounty_proposal", re.compile(r"\[?\s*bounty\s+proposal\b", re.IGNORECASE)),
    ("proposing_paid_contrib", re.compile(r"\bproposing\s+a\s+(?:paid\s+contribution|documentation\s+bounty|bounty\s+deliverable)\b", re.IGNORECASE)),
    ("readme_translation", re.compile(r"\b(?:arabic|portuguese|spanish|french|chinese|hindi|indonesian|turkish)\s+(?:\([a-z-]+\)\s+)?(?:readme|docs?|guide|roadmap|blueprints?|bounties?)\b", re.IGNORECASE)),
)

# Hard job/vacancy title signals that are NEVER one-off gigs
_JOB_TITLE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("founding_lead", re.compile(r"\b(?:founding\s+(?:engineer|technical\s+lead|developer|cto)|technical\s+lead|tech\s+lead)\b", re.IGNORECASE)),
    ("part_full_time", re.compile(r"\b(?:full[-\s]?time|part[-\s]?time)\b", re.IGNORECASE)),
    ("long_term_hire", re.compile(r"\b(?:long[-\s]?term\s+(?:collaboration|role|position|developer|engineer|partner|hire)|ongoing\s+role)\b", re.IGNORECASE)),
    ("junior_senior_role", re.compile(r"\b(?:junior|mid[-\s]?level|senior|staff|principal)\s+[a-z0-9 &/-]{0,30}\b(?:engineer|developer|specialist|architect|manager|designer)\b", re.IGNORECASE)),
    ("for_agency_hire", re.compile(r"\bfor\s+(?:a|an|our)\s+[a-z0-9 &/-]{0,35}\bagency\b", re.IGNORECASE)),
    ("ru_vacancy", re.compile(r"\b(?:вакансия|в\s+штат|ищем\s+в\s+команду|требуется\s+(?:сотрудник|разработчик\s+в\s+штат)|оклад|зп\s+от|зарплата\s+от|график\s+5/2|полная\s+занятость|частичная\s+занятость)\b", re.IGNORECASE)),
    ("for_hire_selfpromo", re.compile(r"^\s*\[?\s*for\s+hire\s*\]?|\b(?:available\s+for\s+(?:freelance|hire|work|part-time)|looking\s+for\s+(?:a\s+job|work|projects|clients)|offering\s+my\s+services|ищу\s+работу|ищу\s+заказы|выполню\s+заказы|предлагаю\s+услуги)\b", re.IGNORECASE)),
)

_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")

_AI_READER_SYSTEM_PROMPT = """You are a strict, no-nonsense freelance order filter for a solo developer in Kazakhstan who uses a 20-agent AI coding swarm.
You MUST read the ENTIRE post carefully and decide ACCEPT or SKIP.

=== HARD SKIP RULES (return verdict="SKIP" if ANY apply) ===
1. JOB / HIRING / VACANCY (skip_reason="fulltime_hiring"):
   - Full-time, part-time, ongoing employment, salaried job, W-2, 5/2 schedule, "join our team", "long-term collaboration", "Founding Technical Lead", "Junior/Senior Engineer", "AI Implementation Specialist", "hiring developer for our agency".
   - Even if it says "remote" or "freelance", if the client is hiring a person for an ongoing role instead of a concrete scoped deliverable, SKIP IT!
2. TOO COMPLEX / UNFEASIBLE (skip_reason="too_complex"):
   - Multi-month enterprise builds, large team projects, SAP/ERP/Oracle/legacy bank systems, physical hardware/embedded/firmware/PCB, heavy ML model pretraining, complex DevOps/K8s production migrations, security-critical fintech/medical compliance, or huge vague "build me the next Uber/Instagram/SaaS platform" with no clear small scope.
   - Only accept tasks a strong dev + AI coding swarm can realistically finish in 0.5 to 4 days (complexity="easy" or "medium").
3. RUSSIA / RUBLES (skip_reason="rub_or_rf"):
   - ANY mention of payment in Russian Rubles (RUB, ₽, руб, тыс. руб), Russian banks (Sber, Tinkoff/T-Bank, Alfa RF, VTB, SBP, YooMoney, Mir card), or Russian-only legal/tax requirements (ИП РФ, ООО РФ, самозанятый РФ, ГПХ РФ).
   - Kazakhstan (KZT, tenge, ₸, Kaspi, Halyk, Freedom, Almaty, Astana) IS ALLOWED and GOOD!
   - Western / International USD or EUR (Wise, Paysend, SWIFT, Payoneer, direct bank/card) IS ALLOWED and GOOD!
4. SELF-PROMO / BEGGAR / NON-CODING / NOT AN ORDER (skip_reason="self_promo_or_beggar" or "not_an_order"):
   - Freelancer advertising themselves ("[For Hire]", "Available for work", "I build...", "Ищу заказы").
   - Someone asking repo maintainers for money ("[Bounty Proposal]", "proposing a paid contribution", doc translations).
   - Non-coding / offline / media tasks: shooting reels/TikToks, video editing, photo retouching, graphic design/creatives, typing text in Word, CAD/Kompas blueprints, paid user-research studies, surveys, sales reps, SMM, in-person/onsite help.
   - General discussion, question, tutorial, holiday greeting, or equity-only / unpaid / revenue-share / commission-only offer.
5. BLOCKED PLATFORMS / PAYMENT (skip_reason="exchange_or_paypal_only"):
   - Requires Upwork, Fiverr, Freelancer.com, FL.ru, Kwork, Freelancehunt, Toptal.
   - Explicitly "PayPal only" with no other option, or crypto-only with no fiat option.

=== ACCEPT RULES (return verdict="ACCEPT" ONLY if ALL apply) ===
- Real client needing a SPECIFIC one-off software/coding/automation deliverable that a solo dev + 20 AI coding agents can ship fast (0.5 to 4 days):
  TOP PRIORITY (score 80–100):
  * Telegram bots, WhatsApp/Discord bots, AI chatbots
  * Web scrapers, parsers, data collection scripts (Python/Playwright/BeautifulSoup)
  * Python / Node.js / JS automation scripts, API & webhook integrations, Chrome extensions, CLI tools
  * Focused websites, landing pages, Shopify/WordPress/React/Next.js builds or fixes, small SaaS MVPs, AI agent workflows (n8n/Make/Python)
- Clear enough scope to deliver in <= 4 days (complexity="easy" or "medium").
- Direct client (Western USD/EUR OR Kazakhstan KZT / Freelance.kz).

=== CRITICAL ANTI-HALLUCINATION RULE FOR BUDGET ===
- Extract `budget_amount` ONLY if an explicit number/range is written in the post!
- Copy the exact substring from the post into `budget_quote` (e.g. "$200-$300" or "150 000 тг").
- If NO budget is written in the post, you MUST return `budget_amount: null`, `budget_currency: ""`, `budget_quote: ""`. NEVER invent or guess a budget!

Return ONLY valid JSON (no markdown, no extra text):
{
  "verdict": "ACCEPT" | "SKIP",
  "skip_reason": "" | "fulltime_hiring" | "too_complex" | "rub_or_rf" | "self_promo_or_beggar" | "exchange_or_paypal_only" | "not_an_order",
  "is_one_off_gig": true | false,
  "complexity": "easy" | "medium" | "too_complex",
  "estimated_days": 1.5,
  "region": "US_USD" | "KZ_KZT" | "OTHER",
  "budget_amount": 250.0 | null,
  "budget_currency": "USD" | "KZT" | "EUR" | "",
  "budget_quote": "$200-$300" | "",
  "summary_ru": "2-3 понятных предложения на русском: что конкретно нужно сделать заказчику.",
  "why_verdict": "1 короткое предложение на русском: почему ACCEPT или почему SKIP.",
  "direct_contact": "email / @telegram / URL из текста (или пусто)",
  "score": 0..100
}"""


@dataclass(slots=True, frozen=True)
class AIOrderVerdict:
    """Structured verdict produced by the v6 full-text AI Order Reader."""

    verdict: Literal["ACCEPT", "SKIP"]
    skip_reason: str
    is_one_off_gig: bool
    complexity: Literal["easy", "medium", "too_complex"]
    estimated_days: float | None
    region: str  # "US_USD" | "KZ_KZT" | "OTHER"
    budget_amount: float | None
    budget_currency: str  # "USD" | "KZT" | "EUR" | ""
    budget_label: str  # "$200–$300", "150,000 ₸", or "Не указан"
    summary_ru: str
    why_verdict: str
    direct_contact: str
    score: int
    checked_by_llm: bool = True


def check_rub_or_rf(title: str, text: str) -> tuple[bool, str]:
    """Deterministically reject any Russian Ruble or RF-only payment/legal signals."""
    combined = f"{title or ''}\n{text or ''}"[:MAX_POST_CHARS]
    for code, pat in _RUB_RF_PATTERNS:
        m = pat.search(combined)
        if m:
            return True, f"rub_or_rf:{code}:{m.group(0).strip()[:30]}"
    return False, ""


def check_fast_reject(title: str, text: str, *, published_at: str = "", max_age_hours: int = DEFAULT_MAX_AGE_HOURS) -> tuple[bool, str]:
    """Fast deterministic pre-check before spending an LLM call."""
    # 1. Age check (strict <= max_age_hours, default 72h = 3 days)
    if published_at and max_age_hours > 0:
        age_h = compute_age_hours(published_at)
        if age_h is not None and age_h > float(max_age_hours):
            return True, f"too_old:{age_h:.1f}h>{max_age_hours}h"

    # 2. Strict RUB / RF killer
    is_rf, rf_reason = check_rub_or_rf(title, text)
    if is_rf:
        return True, rf_reason

    # 3. Beggar / [Bounty Proposal] / README translation spam
    combined = f"{title or ''}\n{text or ''}"[:MAX_POST_CHARS]
    for code, pat in _BEGGAR_PATTERNS:
        if pat.search(combined):
            return True, f"self_promo_or_beggar:{code}"

    # 4. Obvious job/vacancy or self-promo titles
    title_clean = (title or "").strip()
    for code, pat in _JOB_TITLE_PATTERNS:
        if pat.search(title_clean):
            return True, f"fulltime_hiring:{code}"

    return False, ""


def compute_age_hours(published_at: str, *, now: datetime | None = None) -> float | None:
    """Compute post age in hours from an ISO-8601 UTC timestamp string."""
    raw = (published_at or "").strip()
    if not raw:
        return None
    norm = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    ref = now or datetime.now(timezone.utc)
    return max(0.0, (ref - dt.astimezone(timezone.utc)).total_seconds() / 3600.0)


def format_post_age_ru(published_at: str, *, now: datetime | None = None) -> str:
    """Format post age into a crisp Russian badge like '⚡ 4ч назад' or '🕒 2д назад'."""
    age_h = compute_age_hours(published_at, now=now)
    if age_h is None:
        return "дата неизвестна"
    if age_h < 1.0:
        mins = max(1, int(age_h * 60))
        return f"⚡ {mins} мин назад"
    if age_h < 24.0:
        return f"⚡ {int(age_h)} ч назад"
    days = age_h / 24.0
    if days < 2.0:
        return f"🕒 {int(age_h)} ч назад"
    return f"🕒 {days:.1f} дн назад"


def _verify_budget_grounded(
    raw_text: str,
    amount: float | None,
    currency: str,
    quote: str,
) -> tuple[float | None, str, str]:
    """Verify LLM-extracted budget actually appears in the source text (anti-hallucination)."""
    if amount is None or amount <= 0:
        return None, "", "Не указан"

    haystack = (raw_text or "").replace(",", "").replace(" ", "").lower()
    # Check if quote or digits from amount actually exist in the post text
    grounded = False
    if quote:
        q_nums = _NUMBER_RE.findall(quote.replace(",", "").replace(" ", ""))
        if q_nums and any(num in haystack for num in q_nums):
            grounded = True
    if not grounded:
        int_str = str(int(round(amount)))
        k_str = f"{int(round(amount / 1000))}k" if amount >= 1000 and amount % 1000 == 0 else ""
        if int_str in haystack or (k_str and k_str in haystack):
            grounded = True

    if not grounded:
        return None, "", "Не указан"

    cur = currency.strip().upper()
    if cur not in ("USD", "KZT", "EUR"):
        cur = "KZT" if ("₸" in quote or "тг" in quote.lower() or "kzt" in quote.lower() or "тенге" in quote.lower()) else "USD"

    if quote and len(quote.strip()) <= 36:
        label = quote.strip()
    elif cur == "KZT":
        label = f"{amount:,.0f} ₸"
    elif cur == "EUR":
        label = f"€{amount:,.0f}"
    else:
        label = f"${amount:,.0f}"
    return float(amount), cur, label


def _parse_llm_json(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    return None


def parse_ai_order_verdict(raw_json_text: str, *, full_source_text: str, default_region: str = "US_USD") -> AIOrderVerdict:
    """Parse and enforce hard invariants on the LLM reader's JSON response."""
    data = _parse_llm_json(raw_json_text)
    if data is None:
        return AIOrderVerdict(
            verdict="SKIP",
            skip_reason="llm_parse_error",
            is_one_off_gig=False,
            complexity="too_complex",
            estimated_days=None,
            region=default_region,
            budget_amount=None,
            budget_currency="",
            budget_label="Не указан",
            summary_ru="",
            why_verdict="Ошибка разбора ответа ИИ (fail-closed).",
            direct_contact="",
            score=0,
            checked_by_llm=False,
        )

    raw_verdict = str(data.get("verdict") or "SKIP").strip().upper()
    is_gig = bool(data.get("is_one_off_gig", False))
    raw_complexity = str(data.get("complexity") or "too_complex").strip().lower()
    if raw_complexity not in ("easy", "medium", "too_complex"):
        raw_complexity = "too_complex"
    complexity: Literal["easy", "medium", "too_complex"] = raw_complexity  # type: ignore[assignment]

    skip_reason = str(data.get("skip_reason") or "").strip()
    try:
        score = max(0, min(100, int(round(float(data.get("score") or 0)))))
    except (TypeError, ValueError):
        score = 0

    raw_days = data.get("estimated_days")
    est_days: float | None = None
    if raw_days is not None:
        try:
            d_val = float(raw_days)
            if 0 < d_val <= 30:
                est_days = round(d_val, 1)
        except (TypeError, ValueError):
            est_days = None

    region = str(data.get("region") or default_region).strip().upper()
    if region not in ("US_USD", "KZ_KZT", "OTHER"):
        region = default_region

    raw_budget = data.get("budget_amount")
    budget_num: float | None = None
    if raw_budget is not None and raw_budget != "":
        try:
            budget_num = float(raw_budget)
        except (TypeError, ValueError):
            budget_num = None
    budget_cur = str(data.get("budget_currency") or "").strip().upper()
    budget_quote = str(data.get("budget_quote") or "").strip()

    # Anti-hallucination verification against actual source text
    verified_amount, verified_cur, budget_label = _verify_budget_grounded(
        full_source_text, budget_num, budget_cur, budget_quote
    )

    # Hard RUB guard even if LLM accidentally tried to accept
    if budget_cur in ("RUB", "RUR") or "₽" in budget_quote or "руб" in budget_quote.lower():
        raw_verdict = "SKIP"
        skip_reason = "rub_or_rf"

    # Enforce hard ACCEPT invariants
    final_verdict: Literal["ACCEPT", "SKIP"] = "ACCEPT" if raw_verdict == "ACCEPT" else "SKIP"
    if final_verdict == "ACCEPT":
        if not is_gig:
            final_verdict = "SKIP"
            skip_reason = skip_reason or "fulltime_hiring"
        elif complexity == "too_complex":
            final_verdict = "SKIP"
            skip_reason = skip_reason or "too_complex"
        elif est_days is not None and est_days > 5.0:
            final_verdict = "SKIP"
            skip_reason = skip_reason or "too_complex"
        elif score < MIN_ACCEPT_SCORE:
            final_verdict = "SKIP"
            skip_reason = skip_reason or "low_score"

    return AIOrderVerdict(
        verdict=final_verdict,
        skip_reason="" if final_verdict == "ACCEPT" else (skip_reason or "rejected_by_ai"),
        is_one_off_gig=is_gig,
        complexity=complexity,
        estimated_days=est_days,
        region=region,
        budget_amount=verified_amount,
        budget_currency=verified_cur,
        budget_label=budget_label,
        summary_ru=str(data.get("summary_ru") or "").strip()[:500],
        why_verdict=str(data.get("why_verdict") or "").strip()[:240],
        direct_contact=str(data.get("direct_contact") or "").strip()[:200],
        score=score,
        checked_by_llm=True,
    )


def _evaluate_one_sync(
    *,
    title: str,
    text: str,
    source_key: str,
    url: str,
    published_at: str,
    router_url: str,
    model: str,
    max_age_hours: int,
    timeout: float,
) -> AIOrderVerdict:
    default_region = "KZ_KZT" if ("kz" in source_key.lower() or "kzt" in source_key.lower()) else "US_USD"

    rejected, reason = check_fast_reject(title, text, published_at=published_at, max_age_hours=max_age_hours)
    if rejected:
        return AIOrderVerdict(
            verdict="SKIP",
            skip_reason=reason,
            is_one_off_gig=False,
            complexity="too_complex" if "too_complex" in reason else "medium",
            estimated_days=None,
            region=default_region,
            budget_amount=None,
            budget_currency="",
            budget_label="Не указан",
            summary_ru="",
            why_verdict=f"Отсечено до ИИ: {reason}",
            direct_contact="",
            score=0,
            checked_by_llm=False,
        )

    body_clipped = (text or "").strip()[:MAX_POST_CHARS]
    full_source = f"{title or ''}\n{body_clipped}"
    user_msg = (
        f"SOURCE: {source_key}\n"
        f"URL: {url}\n"
        f"PUBLISHED_AT: {published_at or 'unknown'}\n"
        f"TITLE: {(title or '').strip()[:300]}\n\n"
        f"FULL POST TEXT:\n{body_clipped}\n"
    )

    endpoint = router_url.rstrip("/") + "/v1/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": _AI_READER_SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
    }
    data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    last_err = ""
    for attempt in range(5):
        req = urllib.request.Request(
            endpoint,
            data=data_bytes,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp_obj = json.loads(resp.read().decode("utf-8"))
            choices = resp_obj.get("choices") or []
            if choices:
                content = choices[0].get("message", {}).get("content", "")
                if content:
                    return parse_ai_order_verdict(
                        content,
                        full_source_text=full_source,
                        default_region=default_region,
                    )
            last_err = "empty_response"
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            time.sleep(0.4 * (attempt + 1))

    logger.warning("AI Order Reader failed for %s: %s", url or title[:50], last_err)
    return AIOrderVerdict(
        verdict="SKIP",
        skip_reason=f"llm_error:{last_err[:60]}",
        is_one_off_gig=False,
        complexity="too_complex",
        estimated_days=None,
        region=default_region,
        budget_amount=None,
        budget_currency="",
        budget_label="Не указан",
        summary_ru="",
        why_verdict="Ошибка связи с ИИ-роутером (fail-closed).",
        direct_contact="",
        score=0,
        checked_by_llm=False,
    )


async def evaluate_orders_batch(
    items: Sequence[Any],
    *,
    router_url: str = DEFAULT_ROUTER_URL,
    model: str = DEFAULT_READER_MODEL,
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
    max_concurrency: int = 8,
    timeout: float = 60.0,
) -> list[AIOrderVerdict]:
    """Evaluate a sequence of ExternalItem / dict objects concurrently via AI Order Reader."""
    if not items:
        return []
    sem = asyncio.Semaphore(max(1, max_concurrency))

    async def _eval_item(item: Any) -> AIOrderVerdict:
        if isinstance(item, dict):
            title = str(item.get("title") or "")
            text = str(item.get("text") or "")
            source_key = str(item.get("source_key") or item.get("source") or "")
            url = str(item.get("url") or item.get("msg_link") or "")
            published_at = str(item.get("published_at") or "")
        else:
            title = str(getattr(item, "title", "") or "")
            text = str(getattr(item, "text", "") or "")
            source_key = str(getattr(item, "source_key", "") or "")
            url = str(getattr(item, "url", "") or getattr(item, "msg_link", "") or "")
            published_at = str(getattr(item, "published_at", "") or "")

        async with sem:
            return await asyncio.to_thread(
                _evaluate_one_sync,
                title=title,
                text=text,
                source_key=source_key,
                url=url,
                published_at=published_at,
                router_url=router_url,
                model=model,
                max_age_hours=max_age_hours,
                timeout=timeout,
            )

    return list(await asyncio.gather(*(_eval_item(it) for it in items)))
