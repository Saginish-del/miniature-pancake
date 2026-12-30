"""Deep RU/KZ/EN freelance order heuristics and disguised-HR rejection.

Zero-external-dependency classifier that identifies target freelance niches,
complexity tiers, urgency, subtle HR/outstaff traps, and a bounded quality
score adjustment for order ranking.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal, Sequence

__all__ = [
    "OrderInsight",
    "detect_disguised_hr",
    "classify_order_niche",
    "analyze_order_heuristics",
]

Complexity = Literal["quick_win", "mid_project", "bounty_sprint", "unknown"]

_W_START = r"(?<![\wа-яё])"
_W_END = r"(?![\wа-яё])"

_MAX_SCAN_LEN = 4500
_MAX_STACK_ITEMS = 64
_HSPACE_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


def _normalize_window(text: str) -> str:
    """Collapse repeated whitespace while preserving newlines and cap scan length."""
    if not text:
        return ""
    normalized = _HSPACE_RE.sub(" ", text)
    if "\n\n\n" in normalized:
        normalized = _MULTI_NEWLINE_RE.sub("\n\n", normalized)
    return normalized[:_MAX_SCAN_LEN].strip()


@dataclass(slots=True)
class OrderInsight:
    """Heuristic classification and quality adjustment for a freelance order."""

    niche: str
    complexity: Complexity
    is_urgent: bool
    is_disguised_hr: bool
    hr_reason: str
    quality_bonus: int  # clamped to [-30, +20]


# ---------------------------------------------------------------------------
# 1. Disguised HR / outstaff / permanent vacancy detection
# ---------------------------------------------------------------------------

_HR_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "probation_period",
        re.compile(
            rf"{_W_START}испытательн(?:ый|ого|ом|ому)\s{{1,4}}срок[ае]?{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "hybrid_or_office",
        re.compile(
            rf"{_W_START}(?:"
            r"гибридн(?:ый|ого|ом)\s{1,4}формат"
            r"|офис\s{1,4}в\s{1,4}(?:алматы|астане|москве|спб|питере|казани|минске|ташкенте|новосибирске|екатеринбурге)"
            r"|работа\s{1,4}в\s{1,4}офисе|офисный\s{1,4}формат|hybrid\s{1,4}(?:role|position|schedule|work)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "benefits_dms",
        re.compile(
            rf"{_W_START}(?:дмс|дмс\s{{1,4}}со\s{{1,4}}стоматологией|корпоративн(?:ый|ое)\s{{1,4}}(?:дмс|обучение)|"
            r"оплата\s{1,4}спортзала|benefits\s{1,4}package|401\(?k\)?|paid\s{1,4}time\s{1,4}off|dental\s{1,4}and\s{1,4}vision)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "resume_or_cv",
        re.compile(
            rf"{_W_START}(?:"
            r"(?:отправ(?:ьте|ляйте|ить)|прис(?:ылайте|лать)|скиньте|жду|прикреп(?:ите|ляйте))\s{1,4}(?:сво[её]\s{1,4})?(?:резюме|cv)"
            r"|откликнуться\s{1,4}с\s{1,4}резюме|резюме\s{1,4}(?:присылайте|отправляйте|на\s{1,4}почту)"
            r"|send\s{1,4}(?:your\s{1,4})?(?:resume|cv)|submit\s{1,4}(?:your\s{1,4})?(?:resume|cv)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "staff_or_permanent",
        re.compile(
            rf"{_W_START}(?:"
            r"ищем\s{1,4}в\s{1,4}штат|в\s{1,4}штат\s{1,4}компании|оформление\s{1,4}в\s{1,4}штат"
            r"|ищем\s{1,4}в\s{1,4}(?:нашу\s{1,4})?команду\s{1,4}на\s{1,4}постоян(?:ку|ную)"
            r"|на\s{1,4}постоянную\s{1,4}работу|на\s{1,4}постоянку\s{1,4}в\s{1,4}команду"
            r"|full[-\s]?time\s{1,4}permanent|permanent\s{1,4}(?:full[-\s]?time\s{1,4})?(?:role|position)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "outstaff_trap",
        re.compile(
            rf"{_W_START}(?:аутстафф(?:инг)?\s{{1,4}}на\s{{1,4}}проект|формат\s{{1,4}}аутстафф(?:а|инга)?|"
            r"по\s{1,4}модели\s{1,4}аутстафф(?:а|инга)?|аутстафф|outstaff(?:ing)?)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "salary_band",
        re.compile(
            rf"{_W_START}(?:зарплатн(?:ая|ой|ую)\s{{1,4}}вилк[аиу]|вилк[аи]\s{{1,4}}(?:от|по\s{{1,4}}зп|зарплаты)|"
            r"з/?п\s{1,4}от\s{1,4}\d{2,3}\s{0,3}(?:к|k|тыс|000)|salary\s{1,4}range)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "grade_requirement",
        re.compile(
            rf"{_W_START}(?:грейд\s{{1,4}}(?:junior|middle|senior|lead|мидл|сеньор|джуниор)|"
            r"уровень\s{1,4}(?:junior|middle|senior)(?:\s{0,3}/\s{0,3}(?:middle|senior|lead))?|"
            r"позиция\s{1,4}(?:junior|middle|senior)|role:\s{0,3}(?:senior|staff|principal))"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "equity_only",
        re.compile(
            r"\b(?:stock\s{1,4}options\s{1,4}only|equity[-\s]only|unpaid\s{1,4}internship|rev[-\s]?share\s{1,4}only)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "relocation",
        re.compile(
            rf"{_W_START}(?:релокац(?:ия|ию|ией|ии)|relocation\s{{1,4}}(?:assistance|package|required|to))"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
)


def _detect_disguised_hr_normalized(text: str) -> tuple[bool, str]:
    if not text:
        return False, ""
    for reason, pattern in _HR_RULES:
        if pattern.search(text):
            return True, reason
    return False, ""


def detect_disguised_hr(text: str) -> tuple[bool, str]:
    """Return ``(True, reason_code)`` if text looks like an HR vacancy or outstaff trap."""
    if not text:
        return False, ""
    return _detect_disguised_hr_normalized(_normalize_window(text))


# ---------------------------------------------------------------------------
# 2. Niche classification (ordered most-specific -> general)
# ---------------------------------------------------------------------------

_NICHE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "appsec_audit",
        re.compile(
            rf"{_W_START}(?:appsec|pentest|пентест|аудит\s{{1,4}}безопасности|security\s{{1,4}}audit|"
            r"smart\s{1,4}contract\s{1,4}audit|bug\s{0,3}bounty|уязвимост\w{0,24}|owasp|vulnerability|"
            r"security\s{1,4}review|sec(?:urity)?ops)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "mini_app",
        re.compile(
            rf"{_W_START}(?:mini[-\s]?app|tma|telegram\s{{1,4}}web\s{{0,3}}app|tg\s{{1,4}}web\s{{0,3}}app|"
            r"мини[-\s]?апп|мини[-\s]?приложени\w{0,24}|веб[-\s]?апп\s{1,4}(?:в\s{1,4})?(?:тг|telegram|телеграм))"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "ai_agent",
        re.compile(
            rf"{_W_START}(?:ai[-\s]?agent|ии[-\s]?агент\w{{0,24}}|llm|langchain|langgraph|rag|"
            r"openai|gpt[-\s]?[345o]?|claude|gemini|whisper|chatgpt\s{1,4}bot|нейросет\w{0,24}|"
            r"ai[-\s]?ассистент\w{0,24}|ai[-\s]?automation|agentic)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "automation_n8n",
        re.compile(
            rf"{_W_START}(?:n8n|make\.com|integromat|zapier|автоматизац\w{{0,24}}|crm[-\s]?интеграц\w{{0,24}}|"
            r"amocrm|bitrix24|битрикс24|no[-\s]?code\s{1,4}automation|workflow\s{1,4}automation|rpa)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "telegram_bot",
        re.compile(
            rf"{_W_START}(?:aiogram|pyrogram|telethon|kurigram|python[-\s]?telegram[-\s]?bot|"
            r"tg[-\s]?бот\w{0,24}|тг[-\s]?бот\w{0,24}|телеграм[-\s]?бот\w{0,24}|telegram[-\s]?bot|"
            r"чат[-\s]?бот\w{0,24}|юзербот\w{0,24}|userbot|бот[ауеом]?\s{1,4}(?:в|для)\s{1,4}(?:тг|telegram|телеграм))"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "parser_scraper",
        re.compile(
            rf"{_W_START}(?:парсер\w{{0,24}}|парсинг\w{{0,24}}|скрапер\w{{0,24}}|скрапинг\w{{0,24}}|scraper?|scraping|"
            r"crawler|crawling|selenium|playwright|puppeteer|beautifulsoup|scrapy|"
            r"сбор\s{1,4}данных|data\s{1,4}extraction|web\s{1,4}scraping)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "android_mobile",
        re.compile(
            rf"{_W_START}(?:android|андроид|kotlin|jetpack\s{{1,4}}compose|flutter|react\s{{1,4}}native|"
            r"ios|swift|swiftui|apk|мобильн(?:ое|ого|ую)\s{1,4}приложени\w{0,24}|mobile\s{1,4}app)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "web3_crypto",
        re.compile(
            rf"{_W_START}(?:web3|solidity|smart\s{{1,4}}contract|смарт[-\s]?контракт\w{{0,24}}|defi|nft|"
            r"solana|anchor|rust\s{1,4}solana|evm|ethereum|metamask|ton\s{1,4}connect|tonconnect|"
            r"tact|func|ethers\.js|web3\.py|wagmi|dex|swap\s{1,4}bot|trading\s{1,4}bot|sniper\s{1,4}bot)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "cli_tool",
        re.compile(
            rf"{_W_START}(?:cli(?:[-\s]?tool|[-\s]?app)?|утилит\w{{0,24}}|консольн(?:ый|ое|ая|ую)\s{{1,4}}(?:скрипт|утилит\w{{0,24}}|программ\w{{0,24}})|"
            r"command[-\s]?line|terminal\s{1,4}tool|bash\s{1,4}script|powershell|go\s{1,4}cli)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "backend_api",
        re.compile(
            rf"{_W_START}(?:fastapi|django|flask|backend|бэкенд|бэкэнд|rest\s{{0,3}}api|graphql|grpc|"
            r"webhook|вебхук\w{0,24}|microservice|микросервис\w{0,24}|postgres(?:ql)?|golang|go\s{1,4}api|"
            r"node\.js|nestjs|express\.js|интеграц\w{0,24}\s{1,4}(?:по\s{1,4})?api|api\s{1,4}integration|серверн\w{0,24}\s{1,4}част\w{0,24})"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
)


def _classify_order_niche_normalized(norm_text: str, stack: Sequence[str] = ()) -> str:
    norm_stack = (
        _normalize_window(" ".join(str(s) for s in stack[:_MAX_STACK_ITEMS]))
        if stack
        else ""
    )
    combined = f"{norm_text} {norm_stack}".strip()
    if not combined:
        return "general_dev"
    for niche, pattern in _NICHE_RULES:
        if pattern.search(combined):
            return niche
    return "general_dev"


def classify_order_niche(text: str, stack: Sequence[str] = ()) -> str:
    """Classify an order into one of the target freelance niches or ``general_dev``."""
    return _classify_order_niche_normalized(_normalize_window(text), stack=stack)


# ---------------------------------------------------------------------------
# 3. Complexity, urgency, and quality bonus
# ---------------------------------------------------------------------------

_URGENT_RE = re.compile(
    rf"{_W_START}(?:срочно|очень\s{{1,4}}срочно|горит|нужно\s{{1,4}}(?:вчера|сегодня|сейчас)|"
    r"прямо\s{1,4}сейчас|в\s{1,4}течение\s{1,4}(?:дня|пары\s{1,4}часов|суток)|asap|urgent(?:ly)?|today|deadline\s{1,4}today)"
    rf"{_W_END}",
    re.IGNORECASE,
)

_BOUNTY_RE = re.compile(
    rf"{_W_START}(?:bounty|баунти|algora|opire|superteam|pull\s{{1,4}}request|open\s{{1,4}}issue|is:issue|github\s{{1,4}}issue)"
    rf"{_W_END}",
    re.IGNORECASE,
)

_QUICK_WIN_RE = re.compile(
    rf"{_W_START}(?:скрипт|фикс|пофиксить|поправить|доработка|доработать|баг|небольш\w{{1,24}}\s{{1,4}}задач\w{{0,24}}|"
    r"разов(?:ая|ый|ую)\s{1,4}(?:задач\w{0,24}|скрипт)|мелочь|quick\s{1,4}(?:fix|task|script|win)|"
    r"small\s{1,4}(?:script|task|fix|tweak)|bug\s{0,3}fix|minor\s{1,4}(?:fix|change)|one[-\s]?off\s{1,4}script)"
    rf"{_W_END}",
    re.IGNORECASE,
)

_MID_PROJECT_RE = re.compile(
    rf"{_W_START}(?:mvp|под\s{{1,4}}ключ|с\s{{1,4}}нуля|полноценн\w{{1,24}}\s{{1,4}}(?:проект|сервис|платформ\w{{0,24}}|приложени\w{{0,24}}|систем\w{{0,24}})|"
    r"админ[-\s]?панель|личн(?:ый|ого)\s{1,4}кабинет|turnkey|from\s{1,4}scratch|full[-\s]?stack\s{1,4}(?:app|build|project)|"
    r"end[-\s]?to[-\s]?end|platform|architecture|web\s{1,4}application)"
    rf"{_W_END}",
    re.IGNORECASE,
)

_SPEC_SIGNAL_RE = re.compile(
    rf"{_W_START}(?:тз|тех\.?\s{{0,3}}задани\w{{0,24}}|техническ(?:ое|ого|ому)\s{{1,4}}задани\w{{0,24}}|"
    r"spec(?:ification)?s?|requirements?|deliverables?|acceptance\s{1,4}criteria|"
    r"endpoint|сценари\w{0,24}|функционал|этап[аы]?\s{1,4}работ|scope\s{1,4}of\s{1,4}work)"
    rf"{_W_END}",
    re.IGNORECASE,
)

_VAGUE_RE = re.compile(
    rf"{_W_START}(?:подробности\s{{1,4}}в\s{{1,4}}л[сs]|детали\s{{1,4}}в\s{{1,4}}л[сs]|расскажу\s{{1,4}}в\s{{1,4}}л[сs]|"
    r"dm\s{1,4}for\s{1,4}details|pm\s{1,4}for\s{1,4}details|more\s{1,4}info\s{1,4}in\s{1,4}dm)"
    rf"{_W_END}",
    re.IGNORECASE,
)

_BULLET_LINE_RE = re.compile(r"(?m)^[ \t]{0,16}(?:[-*•]|\d{1,4}[.)])[ \t]{1,8}\S")


def _detect_complexity(text: str, budget_usd: float | None) -> Complexity:
    if _BOUNTY_RE.search(text):
        return "bounty_sprint"
    if _MID_PROJECT_RE.search(text):
        return "mid_project"
    if _QUICK_WIN_RE.search(text):
        return "quick_win"
    if budget_usd is not None and budget_usd > 0:
        if budget_usd <= 150:
            return "quick_win"
        if budget_usd >= 300:
            return "mid_project"
    return "unknown"


def analyze_order_heuristics(
    text: str,
    *,
    stack: Sequence[str] = (),
    budget_usd: float | None = None,
) -> OrderInsight:
    """Analyze freelance order text for niche, complexity, urgency, HR traps, and quality bonus."""
    raw_stripped = (text or "").strip()
    raw_len = len(raw_stripped)
    scanned = _normalize_window(raw_stripped)
    niche = _classify_order_niche_normalized(scanned, stack=stack)
    is_hr, hr_reason = _detect_disguised_hr_normalized(scanned)
    is_urgent = bool(_URGENT_RE.search(scanned))
    complexity = _detect_complexity(scanned, budget_usd)

    bonus = 0

    if is_hr:
        bonus -= 30
    else:
        if niche != "general_dev":
            bonus += 6
        if _SPEC_SIGNAL_RE.search(scanned):
            bonus += 6
        if len(_BULLET_LINE_RE.findall(scanned)) >= 2:
            bonus += 4
        if budget_usd is not None and budget_usd > 0:
            if budget_usd >= 500:
                bonus += 6
            elif budget_usd >= 200:
                bonus += 4
            elif budget_usd >= 80:
                bonus += 2
        if is_urgent:
            bonus += 2

    if raw_len < 70:
        bonus -= 10
    elif raw_len < 120 and not stack:
        bonus -= 5

    if _VAGUE_RE.search(scanned) and not _SPEC_SIGNAL_RE.search(scanned):
        bonus -= 8

    bonus = max(-30, min(20, bonus))

    return OrderInsight(
        niche=niche,
        complexity=complexity,
        is_urgent=is_urgent,
        is_disguised_hr=is_hr,
        hr_reason=hr_reason,
        quality_bonus=bonus,
    )
