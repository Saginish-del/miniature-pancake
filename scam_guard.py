"""Freelance client risk and scam analyzer (stdlib-only, O(1) bounded regexes).

Detects unpaid test-task exploitation, pay-after-launch traps, upfront fee scams,
wallet drainer phishing, illegal/carding requests, suspicious URL-shortener-only
posts, and unrealistic micro-budget mega-scope orders.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "ScamAssessment",
    "assess_order_risk",
    "format_risk_badge",
]

_MAX_TEXT_LEN = 5000

_W_START = r"(?<![\wа-яё])"
_W_END = r"(?![\wа-яё])"


@dataclass(slots=True)
class ScamAssessment:
    """Result of client risk and scam evaluation for a freelance order."""

    risk_level: str
    risk_score: int
    flags: list[str]
    should_block: bool


_UNPAID_TEST_RE = re.compile(
    rf"{_W_START}(?:"
    r"бесплатн(?:ое|ый|ого)\s+тестов(?:ое|ый|ым)\s+(?:задани[ея]|проект|прототип|бот|сайт|лендинг|mvp)"
    r"|сдела(?:ть|йте)\s+(?:рабочий\s+)?(?:прототип|проект|mvp|бот|сайт)\s+бесплатно(?:\s+(?:до|перед)\s+оплат[ойы])?"
    r"|тестов(?:ое|ого)\s+бесплатно.{0,40}(?:прод|production|полн(?:ый|ого)|готов(?:ый|ого)|перед\s+оплат)"
    r"|unpaid\s+(?:trial|test)\s+(?:project|task|deliverable|prototype)"
    r"|free\s+(?:working\s+)?prototype\s+before\s+pay(?:ment|ing)"
    rf"){_W_END}",
    re.IGNORECASE,
)

_PAY_AFTER_LAUNCH_RE = re.compile(
    rf"{_W_START}(?:"
    r"оплата\s+(?:с|от)\s+перв(?:ой|ых)\s+(?:прибыл[иь]|продаж)"
    r"|оплата\s+после\s+(?:продаж|запуска|прибыли|раунд[а]?|инвестиций)"
    r"|процент\s+от\s+(?:будущ(?:ей|их)\s+)?(?:прибыл[иь]|выручк[и]|продаж)"
    r"|за\s+процент\s+от\s+(?:проекта|прибыли|выручки)"
    r"|paid\s+after\s+(?:funding|revenue|launch|sales)"
    r"|deferred\s+payment\s+upon\s+launch"
    r"|revenue\s+share\s+only"
    rf"){_W_END}",
    re.IGNORECASE,
)

_UPFRONT_FEE_RE = re.compile(
    rf"{_W_START}(?:"
    r"страхов(?:ой|ого)\s+взнос[а]?"
    r"|залог\s+за\s+(?:получение|начало|старт)\s+(?:заказа|работ[ы]?)"
    r"|оплат(?:ите|ить)\s+комисси[юя]\s+за\s+(?:верификаци[юи]|доступ|вывод|регистраци[юи])"
    r"|внести\s+(?:предоплат[у]|депозит|залог)\s+(?:за\s+заказ|для\s+получения\s+заказа)"
    r"|security\s+deposit\s+required\s+to\s+start"
    r"|pay\s+(?:a\s+)?(?:registration|verification|access)\s+fee"
    rf"){_W_END}",
    re.IGNORECASE,
)

_WALLET_DRAINER_RE = re.compile(
    rf"{_W_START}(?:"
    r"connect\s+(?:your\s+)?wallet\s+to\s+claim"
    r"|verify\s+(?:your\s+)?wallet\s+with\s+(?:seed|phrase|private\s+key)"
    r"|import\s+(?:your\s+)?(?:private\s+key|seed\s+phrase)"
    r"|airdrop\s+claim|claim\s+(?:your\s+)?airdrop"
    r"|подключи(?:те|ть)\s+кошел[её]к\s+(?:для|к)\s+(?:верификаци[и]|получени[я]|клейм)"
    r"|введ(?:ите|и)\s+(?:сид|seed)[\s-]фраз[уы]"
    rf"){_W_END}",
    re.IGNORECASE,
)

_ILLEGAL_CARDING_RE = re.compile(
    rf"{_W_START}(?:"
    r"обнал(?:ич[а-я]*)?"
    r"|дроп(?:ы|ов|ам|ами)?"
    r"|кардинг[а-я]*"
    r"|взлом(?:а|ать|ывать)?\s+(?:аккаунт[а-я]*|почт[а-я]*|телеграм[а-я]*|сайт[а-я]*)"
    r"|пробив[ауе]?\s+по\s+баз(?:е|ам|ах)"
    r"|ddos[\s-]?атак[ауи]"
    r"|стиллер[а-я]*"
    r"|крипто[\s-]?дрейнер[а-я]*"
    rf"){_W_END}",
    re.IGNORECASE,
)

_SHORTENER_URL_RE = re.compile(
    r"(?:https?://)?(?:bit\.ly|tinyurl\.com|clck\.ru|cutt\.ly)/[A-Za-z0-9_-]{2,32}",
    re.IGNORECASE,
)

_NON_SHORTENER_LINK_OR_HANDLE_RE = re.compile(
    r"(?:https?://(?!(?:bit\.ly|tinyurl\.com|clck\.ru|cutt\.ly)/)[A-Za-z0-9.-]+\.[A-Za-z]{2,}|@[A-Za-z0-9_]{4,32})",
    re.IGNORECASE,
)

_TECH_DETAILS_RE = re.compile(
    rf"{_W_START}(?:"
    r"python|javascript|typescript|react|vue|next\.?js|node\.?js|php|laravel|django|fastapi|flask"
    r"|golang|rust|java|kotlin|swift|flutter|c\+\+|c#|\.net|sql|postgres|mysql|mongodb|redis"
    r"|docker|kubernetes|api|rest|graphql|bot|бот|парсер|скрипт|сайт|лендинг|приложени[ея]"
    r"|figma|дизайн|верстк[аи]|wordpress|1с|битрикс|тильда|tilda"
    rf"){_W_END}",
    re.IGNORECASE,
)

_HUGE_SCOPE_RE = re.compile(
    rf"{_W_START}(?:"
    r"(?:клон|аналог)\s+(?:avito|авито|uber|убер|wildberries|ozon|озон|youtube|instagram|криптобирж[и]|binance|airbnb|booking)"
    r"|(?:криптобирж[ау]|маркетплейс|социальн(?:ая|ую)\s+сеть|банковск(?:ое|ого)\s+приложени[ея])\s+под\s+ключ"
    r"|(?:avito|uber|crypto\s*exchange|marketplace)\s+clone\s+(?:from\s+scratch|turnkey)"
    rf"){_W_END}",
    re.IGNORECASE,
)

_FLAG_RULES: tuple[tuple[str, int, re.Pattern[str]], ...] = (
    ("unpaid_test_exploitation", 40, _UNPAID_TEST_RE),
    ("pay_after_launch_trap", 45, _PAY_AFTER_LAUNCH_RE),
    ("upfront_fee_scam", 75, _UPFRONT_FEE_RE),
    ("wallet_drainer_phish", 85, _WALLET_DRAINER_RE),
    ("fake_carding_illegal", 85, _ILLEGAL_CARDING_RE),
)

_FLAG_LABELS: dict[str, str] = {
    "unpaid_test_exploitation": "бесплатный прототип/тестовое под видом прода",
    "pay_after_launch_trap": "оплата после запуска/из будущей прибыли",
    "upfront_fee_scam": "требование залога/комиссии/взноса",
    "wallet_drainer_phish": "фишинг кошелька/seed-фразы",
    "fake_carding_illegal": "нелегальная тематика (обнал/кардинг/взлом)",
    "suspicious_shortener_only": "только сокращённая ссылка без деталей",
    "unrealistic_micro_scope": "огромный объём при мизерном бюджете",
}


def assess_order_risk(
    text: str,
    *,
    title: str = "",
    budget_usd: float | None = None,
    url: str = "",
) -> ScamAssessment:
    """Analyze freelance order text and metadata for scam and exploitation signals."""
    bounded_title = (title or "")[:500]
    bounded_text = (text or "")[:_MAX_TEXT_LEN]
    bounded_url = (url or "")[:500]
    combined = f"{bounded_title}\n{bounded_text}\n{bounded_url}"[:_MAX_TEXT_LEN]

    score = 0
    flags: list[str] = []

    for flag_name, weight, pattern in _FLAG_RULES:
        if pattern.search(combined):
            flags.append(flag_name)
            score += weight

    post_body = f"{bounded_title} {bounded_text}".strip()
    link_surface = f"{post_body} {bounded_url}".strip()
    if (
        0 < len(post_body) < 120
        and _SHORTENER_URL_RE.search(link_surface)
        and not _NON_SHORTENER_LINK_OR_HANDLE_RE.search(link_surface)
        and not _TECH_DETAILS_RE.search(post_body)
    ):
        flags.append("suspicious_shortener_only")
        score += 20

    if budget_usd is not None and budget_usd < 80 and _HUGE_SCOPE_RE.search(combined):
        flags.append("unrealistic_micro_scope")
        score += 25

    risk_score = min(100, score)
    if risk_score >= 65:
        risk_level = "high"
    elif risk_score >= 20:
        risk_level = "medium"
    else:
        risk_level = "low"

    return ScamAssessment(
        risk_level=risk_level,
        risk_score=risk_score,
        flags=flags,
        should_block=risk_score >= 65,
    )


def format_risk_badge(assessment: ScamAssessment) -> str:
    """Format a human-readable risk badge for UI/notification display."""
    if assessment.risk_level == "low" or not assessment.flags:
        return ""

    reasons = ", ".join(_FLAG_LABELS.get(flag, flag) for flag in assessment.flags)
    if assessment.risk_level == "high":
        return f"🚨 Высокий риск: {reasons}"
    return f"⚠️ Риск (medium): {reasons}"
