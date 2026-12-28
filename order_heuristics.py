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
        re.compile(rf"{_W_START}испытательн(?:ый|ого|ом|ому)\s+срок[ае]?{_W_END}", re.IGNORECASE),
    ),
    (
        "hybrid_or_office",
        re.compile(
            rf"{_W_START}(?:"
            r"гибридн(?:ый|ого|ом)\s+формат"
            r"|офис\s+в\s+(?:алматы|астане|москве|спб|питере|казани|минске|ташкенте|новосибирске|екатеринбурге)"
            r"|работа\s+в\s+офисе|офисный\s+формат|hybrid\s+(?:role|position|schedule|work)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "benefits_dms",
        re.compile(
            rf"{_W_START}(?:дмс|дмс\s+со\s+стоматологией|корпоративн(?:ый|ое)\s+(?:дмс|обучение)|"
            r"оплата\s+спортзала|benefits\s+package|401\(?k\)?|paid\s+time\s+off|dental\s+and\s+vision)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "resume_or_cv",
        re.compile(
            rf"{_W_START}(?:"
            r"(?:отправ(?:ьте|ляйте|ить)|прис(?:ылайте|лать)|скиньте|жду|прикреп(?:ите|ляйте))\s+(?:сво[её]\s+)?(?:резюме|cv)"
            r"|откликнуться\s+с\s+резюме|резюме\s+(?:присылайте|отправляйте|на\s+почту)"
            r"|send\s+(?:your\s+)?(?:resume|cv)|submit\s+(?:your\s+)?(?:resume|cv)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "staff_or_permanent",
        re.compile(
            rf"{_W_START}(?:"
            r"ищем\s+в\s+штат|в\s+штат\s+компании|оформление\s+в\s+штат"
            r"|ищем\s+в\s+(?:нашу\s+)?команду\s+на\s+постоян(?:ку|ную)"
            r"|на\s+постоянную\s+работу|на\s+постоянку\s+в\s+команду"
            r"|full[-\s]?time\s+permanent|permanent\s+(?:full[-\s]?time\s+)?(?:role|position)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "outstaff_trap",
        re.compile(
            rf"{_W_START}(?:аутстафф(?:инг)?\s+на\s+проект|формат\s+аутстафф(?:а|инга)?|"
            r"по\s+модели\s+аутстафф(?:а|инга)?|аутстафф|outstaff(?:ing)?)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "salary_band",
        re.compile(
            rf"{_W_START}(?:зарплатн(?:ая|ой|ую)\s+вилк[аиу]|вилк[аи]\s+(?:от|по\s+зп|зарплаты)|"
            r"з/?п\s+от\s+\d{2,3}\s*(?:к|k|тыс|000)|salary\s+range)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "grade_requirement",
        re.compile(
            rf"{_W_START}(?:грейд\s+(?:junior|middle|senior|lead|мидл|сеньор|джуниор)|"
            r"уровень\s+(?:junior|middle|senior)(?:\s*/\s*(?:middle|senior|lead))?|"
            r"позиция\s+(?:junior|middle|senior)|role:\s*(?:senior|staff|principal))"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "equity_only",
        re.compile(
            r"\b(?:stock\s+options\s+only|equity[-\s]only|unpaid\s+internship|rev[-\s]?share\s+only)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "relocation",
        re.compile(
            rf"{_W_START}(?:релокац(?:ия|ию|ией|ии)|relocation\s+(?:assistance|package|required|to))"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
)


def detect_disguised_hr(text: str) -> tuple[bool, str]:
    """Return ``(True, reason_code)`` if text looks like an HR vacancy or outstaff trap."""
    if not text:
        return False, ""
    for reason, pattern in _HR_RULES:
        if pattern.search(text):
            return True, reason
    return False, ""


# ---------------------------------------------------------------------------
# 2. Niche classification (ordered most-specific -> general)
# ---------------------------------------------------------------------------

_NICHE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "appsec_audit",
        re.compile(
            rf"{_W_START}(?:appsec|pentest|пентест|аудит\s+безопасности|security\s+audit|"
            r"smart\s+contract\s+audit|bug\s*bounty|уязвимост\w*|owasp|vulnerability|"
            r"security\s+review|sec(?:urity)?ops)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "mini_app",
        re.compile(
            rf"{_W_START}(?:mini[-\s]?app|tma|telegram\s+web\s*app|tg\s+web\s*app|"
            r"мини[-\s]?апп|мини[-\s]?приложени\w*|веб[-\s]?апп\s+(?:в\s+)?(?:тг|telegram|телеграм))"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "ai_agent",
        re.compile(
            rf"{_W_START}(?:ai[-\s]?agent|ии[-\s]?агент\w*|llm|langchain|langgraph|rag|"
            r"openai|gpt[-\s]?[345o]?|claude|gemini|whisper|chatgpt\s+bot|нейросет\w*|"
            r"ai[-\s]?ассистент\w*|ai[-\s]?automation|agentic)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "automation_n8n",
        re.compile(
            rf"{_W_START}(?:n8n|make\.com|integromat|zapier|автоматизац\w*|crm[-\s]?интеграц\w*|"
            r"amocrm|bitrix24|битрикс24|no[-\s]?code\s+automation|workflow\s+automation|rpa)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "telegram_bot",
        re.compile(
            rf"{_W_START}(?:aiogram|pyrogram|telethon|kurigram|python[-\s]?telegram[-\s]?bot|"
            r"tg[-\s]?бот\w*|тг[-\s]?бот\w*|телеграм[-\s]?бот\w*|telegram[-\s]?bot|"
            r"чат[-\s]?бот\w*|юзербот\w*|userbot|бот[ауеом]?\s+(?:в|для)\s+(?:тг|telegram|телеграм))"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "parser_scraper",
        re.compile(
            rf"{_W_START}(?:парсер\w*|парсинг\w*|скрапер\w*|скрапинг\w*|scraper?|scraping|"
            r"crawler|crawling|selenium|playwright|puppeteer|beautifulsoup|scrapy|"
            r"сбор\s+данных|data\s+extraction|web\s+scraping)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "android_mobile",
        re.compile(
            rf"{_W_START}(?:android|андроид|kotlin|jetpack\s+compose|flutter|react\s+native|"
            r"ios|swift|swiftui|apk|мобильн(?:ое|ого|ую)\s+приложени\w*|mobile\s+app)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "web3_crypto",
        re.compile(
            rf"{_W_START}(?:web3|solidity|smart\s+contract|смарт[-\s]?контракт\w*|defi|nft|"
            r"solana|anchor|rust\s+solana|evm|ethereum|metamask|ton\s+connect|tonconnect|"
            r"tact|func|ethers\.js|web3\.py|wagmi|dex|swap\s+bot|trading\s+bot|sniper\s+bot)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "cli_tool",
        re.compile(
            rf"{_W_START}(?:cli(?:[-\s]?tool|[-\s]?app)?|утилит\w*|консольн(?:ый|ое|ая|ую)\s+(?:скрипт|утилит\w*|программ\w*)|"
            r"command[-\s]?line|terminal\s+tool|bash\s+script|powershell|go\s+cli)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "backend_api",
        re.compile(
            rf"{_W_START}(?:fastapi|django|flask|backend|бэкенд|бэкэнд|rest\s*api|graphql|grpc|"
            r"webhook|вебхук\w*|microservice|микросервис\w*|postgres(?:ql)?|golang|go\s+api|"
            r"node\.js|nestjs|express\.js|интеграц\w*\s+(?:по\s+)?api|api\s+integration|серверн\w*\s+част\w*)"
            rf"{_W_END}",
            re.IGNORECASE,
        ),
    ),
)


def classify_order_niche(text: str, stack: Sequence[str] = ()) -> str:
    """Classify an order into one of the target freelance niches or ``general_dev``."""
    combined = f"{text or ''} {' '.join(str(s) for s in stack)}".strip()
    if not combined:
        return "general_dev"
    for niche, pattern in _NICHE_RULES:
        if pattern.search(combined):
            return niche
    return "general_dev"


# ---------------------------------------------------------------------------
# 3. Complexity, urgency, and quality bonus
# ---------------------------------------------------------------------------

_URGENT_RE = re.compile(
    rf"{_W_START}(?:срочно|очень\s+срочно|горит|нужно\s+(?:вчера|сегодня|сейчас)|"
    r"прямо\s+сейчас|в\s+течение\s+(?:дня|пары\s+часов|суток)|asap|urgent(?:ly)?|today|deadline\s+today)"
    rf"{_W_END}",
    re.IGNORECASE,
)

_BOUNTY_RE = re.compile(
    rf"{_W_START}(?:bounty|баунти|algora|opire|superteam|pull\s+request|open\s+issue|is:issue|github\s+issue)"
    rf"{_W_END}",
    re.IGNORECASE,
)

_QUICK_WIN_RE = re.compile(
    rf"{_W_START}(?:скрипт|фикс|пофиксить|поправить|доработка|доработать|баг|небольш\w+\s+задач\w*|"
    r"разов(?:ая|ый|ую)\s+(?:задач\w*|скрипт)|мелочь|quick\s+(?:fix|task|script|win)|"
    r"small\s+(?:script|task|fix|tweak)|bug\s*fix|minor\s+(?:fix|change)|one[-\s]?off\s+script)"
    rf"{_W_END}",
    re.IGNORECASE,
)

_MID_PROJECT_RE = re.compile(
    rf"{_W_START}(?:mvp|под\s+ключ|с\s+нуля|полноценн\w+\s+(?:проект|сервис|платформ\w*|приложени\w*|систем\w*)|"
    r"админ[-\s]?панель|личн(?:ый|ого)\s+кабинет|turnkey|from\s+scratch|full[-\s]?stack\s+(?:app|build|project)|"
    r"end[-\s]?to[-\s]?end|platform|architecture|web\s+application)"
    rf"{_W_END}",
    re.IGNORECASE,
)

_SPEC_SIGNAL_RE = re.compile(
    rf"{_W_START}(?:тз|тех\.?\s*задани\w*|техническ(?:ое|ого|ому)\s+задани\w*|"
    r"spec(?:ification)?s?|requirements?|deliverables?|acceptance\s+criteria|"
    r"endpoint|сценари\w*|функционал|этап[аы]?\s+работ|scope\s+of\s+work)"
    rf"{_W_END}",
    re.IGNORECASE,
)

_VAGUE_RE = re.compile(
    rf"{_W_START}(?:подробности\s+в\s+л[сs]|детали\s+в\s+л[сs]|расскажу\s+в\s+л[сs]|"
    r"dm\s+for\s+details|pm\s+for\s+details|more\s+info\s+in\s+dm)"
    rf"{_W_END}",
    re.IGNORECASE,
)

_BULLET_LINE_RE = re.compile(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+\S")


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
    raw = (text or "").strip()
    niche = classify_order_niche(raw, stack=stack)
    is_hr, hr_reason = detect_disguised_hr(raw)
    is_urgent = bool(_URGENT_RE.search(raw))
    complexity = _detect_complexity(raw, budget_usd)

    bonus = 0

    if is_hr:
        bonus -= 30
    else:
        if niche != "general_dev":
            bonus += 6
        if _SPEC_SIGNAL_RE.search(raw):
            bonus += 6
        if len(_BULLET_LINE_RE.findall(raw)) >= 2:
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

    if len(raw) < 70:
        bonus -= 10
    elif len(raw) < 120 and not stack:
        bonus -= 5

    if _VAGUE_RE.search(raw) and not _SPEC_SIGNAL_RE.search(raw):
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
