"""Strict 5-category Anti-Documents, Anti-KYC & Anti-Platform-Wall engine (v3).

Designed so freelancers in Kazakhstan / CIS ONLY see orders requiring:
- ZERO legal entities (ИП/ТОО/ООО/ФОП/ФЛП) or self-employment (СЗ/НПД)
- ZERO tax / accounting paperwork (ЭСФ/АВР/СНТ/УПД/счёт-фактура/W-9/1099/VAT)
- ZERO formal contracts or HR checks (ГПХ/ТК РФ/ТК РК/паспорт/проверка СБ)
- ZERO KYC/KYB/AML/ID verification
- ZERO KYC-walled freelance exchanges, EORs, or job boards

Zero third-party dependencies (stdlib only). All scans are bounded to avoid ReDoS.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Sequence

__all__ = [
    "BLOCKED_KYC_PLATFORMS",
    "DocsShieldVerdict",
    "inspect_docs_and_kyc",
    "format_docs_shield_badge",
]

_MAX_SCAN_CHARS = 6000
_MAX_RAW_JOIN_CHARS = 12000
_NEG_BEFORE_WINDOW = 48
_NEG_AFTER_WINDOW = 30

_W_START = r"(?<![\wа-яё])"
_W_END = r"(?![\wа-яё])"

# ---------------------------------------------------------------------------
# 1. Verdict dataclass & blocked KYC-walled platforms
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class DocsShieldVerdict:
    """Result of inspecting an order for documents, KYC, or platform walls."""

    blocked: bool
    category: str
    reason: str
    matched_signals: list[str] = field(default_factory=list)
    docs_free_score: int = 85
    is_verified_no_docs: bool = False


BLOCKED_KYC_PLATFORMS: tuple[str, ...] = (
    "fl.ru",
    "kwork.ru",
    "freelancehunt.com",
    "freelance.ru",
    "freelance.habr.com",
    "weblancer.net",
    "youdo.com",
    "profi.ru",
    "workzilla.com",
    "work-zilla.com",
    "pchel.net",
    "advego.com",
    "etxt.ru",
    "moguza.ru",
    "intwork.top",
    "finder.work",
    "jobss.ru",
    "leadradar",
    "tg_lead0",
    "upwork.com",
    "fiverr.com",
    "toptal.com",
    "freelancer.com",
    "guru.com",
    "peopleperhour.com",
    "contra.com",
    "deel.com",
    "letsdeel.com",
    "remote.com",
    "rippling.com",
    "oysterhr.com",
    "papayaglobal",
    "solarstaff",
    "solar-staff",
    "easystaff",
    "lava.top",
    "jump.finance",
    "konsol.pro",
    "qugo.ru",
    "hh.ru",
    "hh.kz",
    "headhunter",
    "superjob.ru",
    "rabota.kz",
    "enbek.kz",
    "career.habr.com",
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "myworkdayjobs.com",
    "smartrecruiters.com",
    "bamboohr.com",
    "wellfound.com",
    "linkedin.com/jobs",
)

_BLOCKED_PLATFORM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (
        token,
        re.compile(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", re.IGNORECASE),
    )
    for token in BLOCKED_KYC_PLATFORMS
)

_BLOCKED_PLATFORM_COMBINED_RE = re.compile(
    rf"(?<![a-z0-9])(?:{'|'.join(re.escape(t) for t in sorted(BLOCKED_KYC_PLATFORMS, key=len, reverse=True))})(?![a-z0-9])",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# 2. Negation / verified no-docs detection (linear, zero ReDoS)
# ---------------------------------------------------------------------------

_CLAUSE_SPLIT_BEFORE_RE = re.compile(r"[.;!?\n\r()]")
_CLAUSE_SPLIT_AFTER_RE = re.compile(r"[.;!?\n\r()]")
_POSITIVE_OVERRIDE_AFTER_COMMA_RE = re.compile(
    rf",[^,;:\n]{{0,18}}{_W_START}(?:"
    r"нуж(?:ен|на|но|ны)|требу(?:ется|ются)|обязател(?:ен|ьна|ьно|ьны)"
    r"|только|оформлени[ея]|подписани[ея]|заключени[ея]|предостав(?:ить|ление)"
    r"|через|понадобит(?:ся|ся)|need(?:ed|s)?|require(?:d|s)?|must|via|through"
    rf"){_W_END}",
    re.IGNORECASE,
)

_NEG_BEFORE_SIMPLE_RE = re.compile(
    rf"{_W_START}(?:"
    r"без"
    r"|не\s+через"
    r"|не\s+на"
    r"|не(?=\s*$)"
    r"|мимо"
    r"|кроме"
    r"|не\s+нуж(?:ен|на|но|ны)"
    r"|не\s+требу(?:ется|ются)"
    r"|не\s+обязател(?:ен|ьна|ьно|ьны)"
    r"|without"
    r"|no\s+need\s+for"
    r"|no\s+formal"
    r"|no"
    r"|not\s+(?:via|through|on)"
    rf"){_W_END}",
    re.IGNORECASE,
)

_NEG_AFTER_SIMPLE_RE = re.compile(
    r"^\s{0,3}(?:[,-]?\s{0,3})?(?:"
    r"не\s+нуж(?:ен|на|но|ны)"
    r"|не\s+требу(?:ется|ются)"
    r"|не\s+обязател(?:ен|ьна|ьно|ьны)"
    r"|не\s+использу(?:ем|ется)"
    r"|not\s+(?:required|needed|necessary)"
    rf"){_W_END}",
    re.IGNORECASE,
)

_EXPLICIT_NO_DOCS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "без ИП/ТОО/ООО",
        re.compile(rf"{_W_START}без\s+(?:ип|тоо|ооо|фоп|флп){_W_END}", re.IGNORECASE),
    ),
    (
        "без СЗ/самозанятости",
        re.compile(
            rf"{_W_START}без\s+(?:сз|самозанятост[ие]|оформления\s+сз){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "без договора",
        re.compile(rf"{_W_START}без\s+договор(?:а|ов)?{_W_END}", re.IGNORECASE),
    ),
    (
        "без документов",
        re.compile(rf"{_W_START}без\s+(?:документов|доков|бумажек|бюрократии){_W_END}", re.IGNORECASE),
    ),
    (
        "без оформления",
        re.compile(rf"{_W_START}без\s+оформлени[яе]{_W_END}", re.IGNORECASE),
    ),
    (
        "без ЭСФ/АВР",
        re.compile(rf"{_W_START}без\s+(?:эсф|авр|эавр|актов){_W_END}", re.IGNORECASE),
    ),
    (
        "ИП не нужен/не требуется",
        re.compile(rf"{_W_START}ип\s+не\s+(?:нужен|требуется|обязателен){_W_END}", re.IGNORECASE),
    ),
    (
        "документы не нужны",
        re.compile(
            rf"{_W_START}(?:документы|доки|договор)\s+не\s+(?:нужн[ыо]|нужен|требу(?:ется|ются)){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "без KYC",
        re.compile(rf"{_W_START}(?:без|no|without)\s+kyc{_W_END}", re.IGNORECASE),
    ),
    (
        "no docs/paperwork/contract",
        re.compile(
            r"\b(?:no|without)\s+(?:formal\s+)?(?:docs|documents|paperwork|contract|contracts|legal\s+entity|tax\s+forms?|verification|id\s+verification)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "без СБР/бирж",
        re.compile(
            rf"{_W_START}(?:без\s+(?:сбр|сейф[ае]?|бирж[ие]?)|не\s+через\s+(?:kwork|кворк|fl\.ru|фл\.ру|freelancehunt|upwork|бирж[уие])){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "напрямую на Kaspi",
        re.compile(rf"{_W_START}напрямую\s+на\s+(?:kaspi|каспи){_W_END}", re.IGNORECASE),
    ),
    (
        "direct crypto",
        re.compile(r"\bdirect\s+crypto(?:\s+pay(?:ment|out)?)?\b", re.IGNORECASE),
    ),
)

# ---------------------------------------------------------------------------
# 3. Rule tables for the 4 blocked categories
# ---------------------------------------------------------------------------

_PLATFORM_PROSE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "безопасная сделка",
        re.compile(rf"{_W_START}безопасн(?:ая|ой|ую)\s+сделк[аиуе]{_W_END}", re.IGNORECASE),
    ),
    (
        "через СБР",
        re.compile(rf"{_W_START}(?:через\s+)?сбр{_W_END}", re.IGNORECASE),
    ),
    (
        "через сейф",
        re.compile(rf"{_W_START}через\s+сейф{_W_END}", re.IGNORECASE),
    ),
    (
        "через kwork",
        re.compile(rf"{_W_START}(?:через|на)\s+(?:кворк[аеу]?|kwork(?:\.ru)?){_W_END}", re.IGNORECASE),
    ),
    (
        "через fl.ru",
        re.compile(rf"{_W_START}(?:через|на)\s+fl\.ru{_W_END}", re.IGNORECASE),
    ),
    (
        "через upwork",
        re.compile(rf"{_W_START}(?:через|на|via)\s+upwork(?:\.com)?{_W_END}", re.IGNORECASE),
    ),
    (
        "через solar staff",
        re.compile(rf"{_W_START}(?:через|via)\s+solar\s*-?\s*staff{_W_END}", re.IGNORECASE),
    ),
    (
        "через deel",
        re.compile(rf"{_W_START}(?:через|via)\s+deel(?:\.com)?{_W_END}", re.IGNORECASE),
    ),
    (
        "через консоль",
        re.compile(rf"{_W_START}через\s+консол[ьи](?:\.pro)?{_W_END}", re.IGNORECASE),
    ),
    (
        "через easystaff",
        re.compile(rf"{_W_START}(?:через|via)\s+easystaff{_W_END}", re.IGNORECASE),
    ),
    (
        "мой налог",
        re.compile(rf"{_W_START}мой\s+налог{_W_END}", re.IGNORECASE),
    ),
    (
        "самозанятые.рф",
        re.compile(rf"{_W_START}самозанятые\.рф{_W_END}", re.IGNORECASE),
    ),
    (
        "вебмани аттестат",
        re.compile(rf"{_W_START}(?:вебмани|webmoney)\s+аттестат{_W_END}", re.IGNORECASE),
    ),
)

_LEGAL_ENTITY_TAX_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "legal_entity_ru",
        re.compile(
            rf"{_W_START}(?:"
            r"ип|тоо|ооо|оао|зао|пао|фоп|флп"
            r"|юр\.?\s*лиц[оауе]?|юридическ(?:ое|ого|ому|им|ом)\s+лиц[оауе]?"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "ao_company",
        re.compile(
            rf"{_W_START}АО\s+(?:[«\"][^»\"]{{2,40}}[»\"]|банк|компани|фирм|обществ|холдинг)",
        ),
    ),
    (
        "self_employed",
        re.compile(
            rf"{_W_START}(?:"
            r"самозанят(?:ый|ая|ое|ые|ого|ой|ому|ым|ых|ость|ости|остью)"
            r"|статус\s+сз|оформлени[ея]\s+сз|нужн[ао]\s+сз|по\s+сз"
            r"|сз|нпд|плательщик\s+нпд|по\s+нпд"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "tax_regime_kz_ru",
        re.compile(
            rf"{_W_START}(?:"
            r"патент(?:ом|а|у)?|усн|осно|енпф|осмс|ипн|кпн|ндс"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "accounting_docs",
        re.compile(
            rf"{_W_START}(?:"
            r"эсф|авр|эавр|снт|упд|торг-?12|эдо"
            r"|акт(?:ы|ов)?\s+выполненных\s+работ"
            r"|закрывающ(?:ие|их|ими)\s+документ(?:ы|ов|ами)"
            r"|закрывашк(?:и|ах|ами|ек)"
            r"|сч[её]т-?фактур[ауые]?"
            r"|выставить\s+сч[её]т"
            r"|инвойс(?:ы|а|ом|е)?"
            r"|диадок|сбис|контур\.диадок"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "tax_ids_bank_requisites",
        re.compile(
            rf"{_W_START}(?:"
            r"бин|инн|кпп|огрн|огрнип|оквэд|бик|иик"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "iin_contract_context",
        re.compile(
            rf"{_W_START}иин{_W_END}.{{0,28}}(?:договор|оплат|выплат|реквизит|счет|счёт|гпх|подряд|паспорт)"
            rf"|(?:договор|оплат|выплат|реквизит|счет|счёт|гпх|подряд|паспорт).{{0,28}}{_W_START}иин{_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "gov_procurement",
        re.compile(
            rf"{_W_START}(?:"
            r"esf\.gov\.kz|goszakup\.gov\.kz|госзакупк[иа]|самрук-?казын[аы]|44-?фз|223-?фз"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "bank_transfer_invoice",
        re.compile(
            rf"{_W_START}(?:"
            r"безнал(?:ом|а|у|е|ичн(?:ый|ого|ому|ым|ом)\s+расч[её]т)?"
            r"|на\s+р\s*/\s*с"
            r"|на\s+расч[её]тн(?:ый|ого|ому)\s+сч[её]т[ауе]?"
            r"|оплата\s+по\s+сч[её]т[уа]"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
)

_CONTRACT_HR_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "contract_gph_services",
        re.compile(
            rf"{_W_START}(?:"
            r"договор[ауом]?\s+гпх|по\s+гпх|гпх"
            r"|договор[ауом]?\s+подряда"
            r"|договор[ауом]?\s+оказания\s+услуг"
            r"|агентск(?:ий|ого|ому|им)\s+договор[ауе]?"
            r"|официальн(?:ый|ого|ому|ым)\s+договор[ауе]?"
            r"|подписани[ея]\s+договора"
            r"|заключени[ея]\s+договора"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "employment_tk",
        re.compile(
            rf"{_W_START}(?:"
            r"трудов(?:ой|ого|ому|ым)\s+договор[ауе]?"
            r"|тк\s+рф|тк\s+рк"
            r"|официальн(?:ое|ого)\s+трудоустройств[оа]"
            r"|трудов(?:ая|ую|ой)\s+книжк[ауе]"
            r"|оформлени[ея]\s+по\s+тк"
            r"|в\s+штат"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "hr_security_docs",
        re.compile(
            rf"{_W_START}(?:"
            r"справк[аиу]\s+о\s+несудимости"
            r"|проверк[аиу]\s+сб|служб[аыуе]\s+безопасности"
            r"|паспортн(?:ые|ых)\s+данн(?:ые|ых)"
            r"|скан\s+паспорта|фото\s+паспорта"
            r"|удостоверени[ея]\s+личности"
            r"|свидетельство\s+ип"
            r"|выписк[аиу]\s+егрип"
            r"|полный\s+пакет\s+документов"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
)

_GLOBAL_KYC_TAX_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "kyc_kyb_aml",
        re.compile(
            r"\b(?:"
            r"kyc|kyb|aml\s+verification"
            r"|id\s+verification|identity\s+verification"
            r"|passport\s+required|government\s+id"
            r"|selfie\s+verification|proof\s+of\s+address"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    (
        "us_global_tax_forms",
        re.compile(
            r"\b(?:"
            r"w-?2|w-?9|w-?8ben|1099|tin|ssn|ein"
            r"|vat\s+invoice|vat\s+number|tax\s+invoice|tax\s+residency"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    (
        "corporate_b2b_hr",
        re.compile(
            r"\b(?:"
            r"registered\s+company|llc\s+required|ltd\s+required"
            r"|b2b\s+contract|b2b\s+invoice"
            r"|stripe\s+connect|payoneer\s+kyc"
            r"|background\s+check|work\s+authorization|security\s+clearance"
            r")\b",
            re.IGNORECASE,
        ),
    ),
)


def _collapse_whitespace(text: str, *, max_raw: int = _MAX_RAW_JOIN_CHARS, max_out: int = _MAX_SCAN_CHARS) -> str:
    """Collapse repeated whitespace in linear time while preserving line boundaries."""
    bounded = text[:max_raw]
    if "\n" not in bounded and "\r" not in bounded:
        return " ".join(bounded.split())[:max_out]
    lines = [" ".join(line.split()) for line in bounded.splitlines()]
    return "\n".join(line for line in lines if line)[:max_out]


def _is_negated(text: str, start: int, end: int) -> bool:
    """Return True if match text[start:end] is negated inside its local clause."""
    raw_before = text[max(0, start - _NEG_BEFORE_WINDOW) : start]
    raw_after = text[end : min(len(text), end + _NEG_AFTER_WINDOW)]

    before_parts = _CLAUSE_SPLIT_BEFORE_RE.split(raw_before)
    before_clause = before_parts[-1] if before_parts else raw_before

    # If a comma separates a negation from a positive requirement (e.g. 'без договора, нужен паспорт'),
    # do not let the earlier negation suppress the later requirement.
    if _POSITIVE_OVERRIDE_AFTER_COMMA_RE.search(before_clause):
        before_clause = before_clause.rsplit(",", 1)[-1]

    if _NEG_BEFORE_SIMPLE_RE.search(before_clause):
        return True

    after_parts = _CLAUSE_SPLIT_AFTER_RE.split(raw_after, maxsplit=1)
    after_clause = after_parts[0] if after_parts else raw_after
    if _NEG_AFTER_SIMPLE_RE.search(after_clause):
        return True

    return False


def _collect_matches(
    text: str,
    rules: tuple[tuple[str, re.Pattern[str]], ...],
    *,
    allow_negation: bool = True,
) -> list[str]:
    """Return deduplicated matched signal snippets for non-negated rule hits."""
    hits: list[str] = []
    seen: set[str] = set()
    for _label, pattern in rules:
        for match in pattern.finditer(text):
            snippet = match.group(0).strip()
            key = snippet.lower()
            if not key or key in seen:
                continue
            if allow_negation and _is_negated(text, match.start(), match.end()):
                continue
            seen.add(key)
            hits.append(snippet)
    return hits


def _collect_single_pattern_matches(
    text: str,
    pattern: re.Pattern[str],
    *,
    allow_negation: bool = True,
) -> list[str]:
    """Return deduplicated matched signal snippets for a single compiled pattern."""
    hits: list[str] = []
    seen: set[str] = set()
    for match in pattern.finditer(text):
        snippet = match.group(0).strip()
        key = snippet.lower()
        if not key or key in seen:
            continue
        if allow_negation and _is_negated(text, match.start(), match.end()):
            continue
        seen.add(key)
        hits.append(snippet)
    return hits


_BARE_META_TOKENS: tuple[str, ...] = (
    "kwork",
    "freelancehunt",
    "intwork",
    "upwork",
    "fiverr",
    "toptal",
    "youdo",
    "workzilla",
    "weblancer",
    "fl_ru",
)

_BARE_META_PLATFORM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (
        token,
        re.compile(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", re.IGNORECASE),
    )
    for token in _BARE_META_TOKENS
)

_BARE_META_PLATFORM_COMBINED_RE = re.compile(
    rf"(?<![a-z0-9])(?:{'|'.join(re.escape(t) for t in _BARE_META_TOKENS)})(?![a-z0-9])",
    re.IGNORECASE,
)


def _find_blocked_platform_in_meta(
    *,
    url: str,
    outbound_urls: Sequence[str],
    contact: str,
    source_key: str,
) -> list[str]:
    """Check structured URLs, contacts, and source keys for blocked KYC platforms."""
    hits: list[str] = []
    seen: set[str] = set()
    fields: list[str] = [url, contact, source_key, *outbound_urls]
    unique_bounded: list[str] = []
    seen_fields: set[str] = set()
    for raw in fields:
        if not raw:
            continue
        bounded = str(raw)[:_MAX_SCAN_CHARS]
        if bounded not in seen_fields:
            seen_fields.add(bounded)
            unique_bounded.append(bounded)
    if not unique_bounded:
        return hits
    joined = "\n".join(unique_bounded)
    for pattern in (_BLOCKED_PLATFORM_COMBINED_RE, _BARE_META_PLATFORM_COMBINED_RE):
        for match in pattern.finditer(joined):
            token = match.group(0).lower()
            if token not in seen:
                seen.add(token)
                hits.append(token)
    return hits


def _find_explicit_no_docs(text: str) -> list[str]:
    """Return explicit no-docs / direct-pay verification signals."""
    hits: list[str] = []
    for label, pattern in _EXPLICIT_NO_DOCS_PATTERNS:
        if pattern.search(text):
            hits.append(label)
    return hits


# ---------------------------------------------------------------------------
# 4. Public API
# ---------------------------------------------------------------------------


def inspect_docs_and_kyc(
    text: str,
    *,
    title: str = "",
    url: str = "",
    contact: str = "",
    outbound_urls: Sequence[str] = (),
    source_key: str = "",
    strict_platform_wall: bool = True,
) -> DocsShieldVerdict:
    """Inspect an order for documents, legal entities, KYC, and platform walls.

    Scans at most ``6000`` characters of combined text with bounded regexes.
    Explicit negations (e.g. ``без ИП``, ``no KYC``, ``не через kwork``) are
    never blocked and set ``is_verified_no_docs=True`` when no other blocking
    signal exists.
    """
    parts = [p for p in (title, text) if p]
    raw_joined = "\n".join(parts)
    bounded_text = _collapse_whitespace(raw_joined)
    has_alnum = bool(re.search(r"[A-Za-zА-Яа-яЁё0-9]", bounded_text))

    blocked_category = ""
    blocked_reason = ""
    all_signals: list[str] = []
    seen_signals: set[str] = set()

    def _add_signals(items: list[str]) -> None:
        for item in items:
            key = item.lower()
            if key not in seen_signals:
                seen_signals.add(key)
                all_signals.append(item)

    # 1. Platform KYC wall (metadata + embedded URLs + prose)
    if strict_platform_wall:
        embedded_urls = (
            re.findall(r"https?://[^\s<>\"']+", bounded_text, re.IGNORECASE)
            if has_alnum and "http" in bounded_text.lower()
            else []
        )
        meta_hits = _find_blocked_platform_in_meta(
            url=url,
            outbound_urls=(*outbound_urls, *embedded_urls),
            contact=contact,
            source_key=source_key,
        )
        prose_platform_hits = (
            _collect_matches(bounded_text, _PLATFORM_PROSE_RULES, allow_negation=True)
            + _collect_single_pattern_matches(
                bounded_text, _BLOCKED_PLATFORM_COMBINED_RE, allow_negation=True
            )
            if has_alnum
            else []
        )
        if meta_hits or prose_platform_hits:
            _add_signals(meta_hits)
            _add_signals(prose_platform_hits)
            if not blocked_category:
                blocked_category = "platform_kyc_wall"
                preview = ", ".join((meta_hits or prose_platform_hits)[:3])
                blocked_reason = f"Площадка / KYC-стена: {preview}"

    if not has_alnum and not blocked_category:
        return DocsShieldVerdict(
            blocked=False,
            category="clean",
            reason="Без признаков доков и KYC",
            matched_signals=[],
            docs_free_score=85,
            is_verified_no_docs=False,
        )

    # 2. Legal entity or tax docs
    legal_hits = _collect_matches(bounded_text, _LEGAL_ENTITY_TAX_RULES, allow_negation=True)
    if legal_hits:
        _add_signals(legal_hits)
        if not blocked_category:
            blocked_category = "legal_entity_or_tax_docs"
            blocked_reason = f"Юрлицо / налоги / бухдоки: {', '.join(legal_hits[:3])}"

    # 3. Contract or HR docs
    contract_hits = _collect_matches(bounded_text, _CONTRACT_HR_RULES, allow_negation=True)
    if contract_hits:
        _add_signals(contract_hits)
        if not blocked_category:
            blocked_category = "contract_or_hr_docs"
            blocked_reason = f"Договор / HR-доки: {', '.join(contract_hits[:3])}"

    # 4. Global KYC / tax docs
    kyc_hits = _collect_matches(bounded_text, _GLOBAL_KYC_TAX_RULES, allow_negation=True)
    if kyc_hits:
        _add_signals(kyc_hits)
        if not blocked_category:
            blocked_category = "global_kyc_tax_docs"
            blocked_reason = f"Глобальный KYC / налоги: {', '.join(kyc_hits[:3])}"

    if blocked_category:
        return DocsShieldVerdict(
            blocked=True,
            category=blocked_category,
            reason=blocked_reason,
            matched_signals=all_signals,
            docs_free_score=0,
            is_verified_no_docs=False,
        )

    no_docs_signals = _find_explicit_no_docs(bounded_text)
    if no_docs_signals:
        return DocsShieldVerdict(
            blocked=False,
            category="verified_no_docs",
            reason=f"Подтверждено без доков: {', '.join(no_docs_signals[:3])}",
            matched_signals=no_docs_signals,
            docs_free_score=100,
            is_verified_no_docs=True,
        )

    return DocsShieldVerdict(
        blocked=False,
        category="clean",
        reason="Без признаков доков и KYC",
        matched_signals=[],
        docs_free_score=85,
        is_verified_no_docs=False,
    )


def format_docs_shield_badge(verdict: DocsShieldVerdict) -> str:
    """Format a short UI badge string for a ``DocsShieldVerdict``."""
    if verdict.blocked:
        return f"🚫 {verdict.reason}"
    if verdict.is_verified_no_docs:
        return "🛡️ Без доков (подтверждено)"
    return "✅ Без доков"
