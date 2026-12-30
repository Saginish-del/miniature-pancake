"""Strict payment rail and anti-paperwork filtering policy for Kazakhstan freelancers.

Filters orders to favor direct Crypto (USDT/USDC/USDG/TON/BTC/ETH/SOL/TRX/LTC/
Lightning/Binance Pay/Bybit/OKX/CryptoBot without KYC) and direct Tenge/KZT
bank transfers (Kaspi, Halyk, Freedom, Forte, Jusan, BCC), while blocking orders
that require legal entities, tax registration, contracts, accounting paperwork,
KYC verification, or GitHub bounty traps.
"""

from __future__ import annotations

import re
from typing import Sequence

import us_usd_policy

__all__ = [
    "detect_legal_docs_requirement",
    "detect_docs_or_kyc_wall",
    "detect_kzt_payment_extended",
    "detect_kzt_payment_bool",
    "detect_crypto_payment_extended",
    "detect_bounty_trap",
    "is_crypto_or_kzt_payable",
    "detect_us_usd_fiat_payment",
    "detect_crypto_only_exclusion",
    "is_us_usd_card_payable",
]

# ---------------------------------------------------------------------------
# 0. Anti-ReDoS text normalization helpers
# ---------------------------------------------------------------------------

_MAX_SCAN_INPUT = 12000
_MAX_POLICY_SCAN_CHARS = 4500
_ALNUM_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]")


def _normalize_text(text: str) -> str:
    """Collapse repeated whitespace and cap scanned window to prevent ReDoS."""
    if not text:
        return ""
    return " ".join(text[:_MAX_SCAN_INPUT].split())[:_MAX_POLICY_SCAN_CHARS]


def _normalize_lines(text: str) -> str:
    """Collapse horizontal whitespace and blank lines while preserving clause breaks."""
    if not text:
        return ""
    chunk = text[:_MAX_SCAN_INPUT]
    if "\n" not in chunk and "\r" not in chunk:
        return " ".join(chunk.split())[:_MAX_POLICY_SCAN_CHARS]
    lines: list[str] = []
    total = 0
    for line in chunk.splitlines():
        if line and not line.isspace():
            norm = " ".join(line.split())
            lines.append(norm)
            total += len(norm) + 1
            if total >= _MAX_POLICY_SCAN_CHARS:
                break
    return "\n".join(lines)[:_MAX_POLICY_SCAN_CHARS]


# ---------------------------------------------------------------------------
# 1. Legal entity / paperwork / contract / KYC detection
# ---------------------------------------------------------------------------

_W_START = r"(?<![\wа-яё])"
_W_END = r"(?![\wа-яё])"

_LEGAL_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Russian / KZ legal entities & requisites
    (
        "legal_entity",
        re.compile(
            rf"{_W_START}(?:"
            r"ип|тоо|ооо|оао|зао|пао|фоп|флп"
            r"|юр\.?\s{0,3}лиц[оауе]?|юридическ(?:ое|ого|ому|им|ом)\s{1,2}лиц[оауе]?"
            r"|бин"
            r"|реквизиты\s{1,2}(?:ип|тоо|ооо|компании)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    # Self-employed / NPD status / Мой налог
    (
        "self_employed",
        re.compile(
            rf"{_W_START}(?:"
            r"самозанят(?:ый|ая|ое|ые|ого|ой|ому|ым|ых|ость|ости|остью)"
            r"|статус\s{1,2}сз|оформлени[ея]\s{1,2}сз"
            r"|плательщик\s{1,2}нпд|по\s{1,2}нпд"
            r"|мой\s{1,2}налог|чек\s{1,2}(?:из|через)\s{1,2}мой\s{1,2}налог"
            r"|налоговый\s{1,2}режим|усн|енпф|осмс"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    # KZ & RU accounting docs / bank invoice / VAT / EDO
    (
        "accounting_docs",
        re.compile(
            rf"{_W_START}(?:"
            r"эсф|авр|эавр|снт|упд|эдо"
            r"|акт(?:ы|ов)?\s{1,2}выполненных\s{1,2}работ"
            r"|акт(?:ы)?\s{1,2}сдачи"
            r"|закрывающ(?:ие|их|ими)\s{1,2}документ(?:ы|ов|ами)"
            r"|закрывашк(?:и|ах|ами|ек)"
            r"|сч[её]т-фактур[ауые]?"
            r"|выставить\s{1,2}сч[её]т"
            r"|сч[её]т\s{1,2}на\s{1,2}оплату"
            r"|безнал(?:ом|а|у|е|ичн(?:ый|ого|ому|ым|ом)\s{1,2}расч[её]т)?"
            r"|на\s{1,2}р\s{0,2}/\s{0,2}с"
            r"|на\s{1,2}р\.\s{0,2}с\."
            r"|расч[её]тн(?:ый|ого|ому|ым|ом)\s{1,2}сч[её]т[ауе]?"
            r"|с\s{1,2}ндс|без\s{1,2}ндс\s{1,2}на\s{1,2}р\s{0,2}/\s{0,2}с"
            r"|контур\.диадок|диадок|сбис"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    # Public procurement / tenders
    (
        "tender_procurement",
        re.compile(
            rf"{_W_START}(?:"
            r"44-фз|223-фз|госзакупк[иа]|самрук-казын[аы]|тендерн(?:ая|ой|ую)\s{1,2}площадк[аеу]"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    # Contracts (RU)
    (
        "contract_required",
        re.compile(
            rf"{_W_START}(?:"
            r"по\s{1,2}договору"
            r"|договор[ауом]?\s{1,2}гпх|гпх"
            r"|договор[ауом]?\s{1,2}подряда"
            r"|договор[ауом]?\s{1,2}оказания\s{1,2}услуг"
            r"|официальн(?:ый|ого|ому|ым)\s{1,2}договор[ауе]?"
            r"|подписани[ея]\s{1,2}договора"
            r"|заключени[ея]\s{1,2}договора"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    # Formal employment (RU / KZ)
    (
        "employment_required",
        re.compile(
            rf"{_W_START}(?:"
            r"оформлени[ея]\s{1,2}по\s{1,2}тк"
            r"|тк\s{1,2}рф|тк\s{1,2}рк"
            r"|трудов(?:ой|ого|ому|ым)\s{1,2}договор[ауе]?"
            r"|трудов(?:ая|ую|ой)\s{1,2}книжк[ауе]"
            r"|официальн(?:ое|ого)\s{1,2}трудоустройств[оа]"
            r"|в\s{1,2}штат"
            r"|бел(?:ая|ую|ой)\s{1,2}(?:зарплат[ау]|зп)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    # KYC-walled platform escrow / intermediaries (СБР, Сейф, Безопасная сделка, Solar Staff, Deel, Консоль.Про)
    (
        "platform_kyc_wall",
        re.compile(
            rf"{_W_START}(?:"
            r"сбр|безопасн(?:ая|ой|ую)\s{1,2}сделк[аиеуой]"
            r"|через\s{1,2}(?:сейф|сбр|kwork|кворк|fl\.ru|фл\.ру|freelancehunt|upwork|апворк|fiverr|deel|solar\s{0,2}staff|солар\s{0,2}стафф|easystaff|консоль\.?про)"
            r"|выплат[аы]\s{1,2}через\s{1,2}(?:deel|solar\s{0,2}staff|easystaff|консоль\.?про|jump\.finance)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    # Passport / ID / security clearance requirements (RU / KZ)
    (
        "passport_id_required",
        re.compile(
            rf"{_W_START}(?:"
            r"скан\s{1,2}паспорт[ауе]?|паспортн(?:ые|ых)\s{1,2}данн(?:ые|ых)"
            r"|удостоверени[ея]\s{1,2}личности|фото\s{1,2}(?:паспорт[ау]|удостоверени[яе])"
            r"|проверк[аиу]\s{1,2}сб|служб[аыуе]\s{1,2}безопасности|справк[аиу]\s{1,2}о\s{1,2}несудимости"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    # English tax forms / invoices (NOTE: plain "PayPal invoice" intentionally excluded)
    (
        "tax_form_or_invoice",
        re.compile(
            r"\b(?:"
            r"w-?2|1099|w-?8ben|w-?9"
            r"|tax\s{1,2}form|tax\s{1,2}invoice|formal\s{1,2}invoice|corporate\s{1,2}invoice"
            r"|company\s{1,2}invoice|vat\s{1,2}invoice|sepa\s{1,2}invoice"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    # English corporate entity / contract / payroll
    (
        "en_legal_entity_or_contract",
        re.compile(
            r"\b(?:"
            r"llc\s{1,2}required|legal\s{1,2}entity|registered\s{1,2}company|incorporated"
            r"|b2b\s{1,2}contract|formal\s{1,2}contract"
            r"|us\s{1,2}citizens?\s{1,2}only|us\s{1,2}residents?\s{1,2}only"
            r"|work\s{1,2}authorization|payroll|bank\s{1,2}wire\s{1,2}only|ach\s{1,2}only"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    # Case-sensitive English contract acronyms
    (
        "en_legal_entity_or_contract",
        re.compile(r"\b(?:MSA|SOW)\b"),
    ),
    # English KYC / ID verification
    (
        "kyc_required",
        re.compile(
            r"\b(?:"
            r"kyc\s{1,2}required|kyc\s{1,2}verification|id\s{1,2}verification|passport\s{1,2}verification"
            r")\b",
            re.IGNORECASE,
        ),
    ),
)

# Linear, ReDoS-safe negation patterns checked around each match (44 chars before, 28 chars after).
_CLAUSE_BREAK_RE = re.compile(r"[.;!?\n\r()]")
_POSITIVE_OVERRIDE_RE = re.compile(
    r"(?:,|;)\s{0,4}(?:но|однако|при\s{1,2}этом|but|however)?\s{0,4}(?:нуж(?:ен|на|но|ны)|требу(?:ется|ются)|обязател(?:ен|ьна|ьно|ьны)|только|need|require|must)",
    re.IGNORECASE,
)

_NEGATION_BEFORE_RE = re.compile(
    rf"{_W_START}(?:"
    r"без"
    r"|не\s{1,2}(?:нужн[оы]|нужен|нужна|требуется|требуются|обязател[еьн][ноы]?|обязателен|обязательна|через)"
    r"|не(?=\s{0,4}$)"
    r"|without"
    r"|no\s{1,2}(?:need\s{1,2}for|formal)"
    r"|no"
    rf"){_W_END}",
    re.IGNORECASE,
)

_NEGATION_AFTER_RE = re.compile(
    r"^\s{0,4}(?:[,-]?\s{0,4})?(?:"
    r"не\s{1,2}нуж(?:ен|на|но|ны)"
    r"|не\s{1,2}требу(?:ется|ются)"
    r"|не\s{1,2}обязател(?:ен|ьна|ьно|ьны)"
    r"|not\s{1,2}(?:required|needed|necessary)"
    rf"){_W_END}",
    re.IGNORECASE,
)

_EXPLICIT_NEGATION_PHRASES_RE = re.compile(
    rf"{_W_START}(?:"
    r"без\s{1,2}(?:ип|тоо|ооо|самозанятости|сз|договора|договоров|документов|доков|бюрократии|оформления|kyc|верификации|эсф|авр|сбр|сейфа|паспорта)"
    r"|(?:ип|тоо|ооо|договор|документы|сбр|паспорт)\s{1,2}не\s{1,2}(?:нужен|нужно|нужны|требуется|требуются)"
    r"|no\s{1,2}(?:kyc|contract|legal\s{1,2}entity|paperwork|invoice|tax\s{1,2}form)"
    r"|without\s{1,2}(?:kyc|contract|paperwork|verification)"
    rf"){_W_END}",
    re.IGNORECASE,
)


def _is_match_negated(text: str, start: int, end: int) -> bool:
    """Return True if the regex match at text[start:end] is explicitly negated (linear, ReDoS-safe)."""
    raw_before = text[max(0, start - 44) : start]
    after = text[end : min(len(text), end + 28)]

    # Split at sentence/clause boundaries and never let negation cross ", но нужен/нужна/требуется".
    before_clause = _CLAUSE_BREAK_RE.split(raw_before)[-1]
    if _POSITIVE_OVERRIDE_RE.search(before_clause):
        before_clause = before_clause.rsplit(",", 1)[-1]

    if _NEGATION_BEFORE_RE.search(before_clause):
        return True
    if _NEGATION_AFTER_RE.search(after):
        return True

    # Check immediate paired phrase without crossing a comma-override.
    local_before_match = before_clause[-20:] + text[start:end]
    local_match_after = text[start : min(len(text), end + 24)]
    if _EXPLICIT_NEGATION_PHRASES_RE.search(local_before_match):
        return True
    if _EXPLICIT_NEGATION_PHRASES_RE.search(local_match_after):
        return True

    return False


def detect_legal_docs_requirement(text: str) -> tuple[bool, str]:
    """Detect whether text requires legal entities, contracts, accounting docs, or KYC.

    Returns ``(True, reason_code)`` on the first non-negated match, or ``(False, "")``.
    """
    if not text:
        return False, ""

    bounded = _normalize_lines(text)
    if not bounded or not _ALNUM_RE.search(bounded):
        return False, ""

    for reason_code, pattern in _LEGAL_RULES:
        for match in pattern.finditer(bounded):
            if _is_match_negated(bounded, match.start(), match.end()):
                continue
            return True, reason_code

    return False, ""


def detect_docs_or_kyc_wall(
    text: str,
    *,
    title: str = "",
    url: str = "",
    contact: str = "",
    outbound_urls: Sequence[str] = (),
    source_key: str = "",
    strict_platform_wall: bool = True,
) -> tuple[bool, str, str]:
    """Unified Anti-Documents & Anti-Platform-Wall check delegating to docs_and_kyc_shield.

    Returns ``(blocked, category, reason)``.
    """
    try:
        from docs_and_kyc_shield import inspect_docs_and_kyc

        verdict = inspect_docs_and_kyc(
            text,
            title=title,
            url=url,
            contact=contact,
            outbound_urls=outbound_urls,
            source_key=source_key,
            strict_platform_wall=strict_platform_wall,
        )
        if verdict.blocked:
            return True, verdict.category, verdict.reason
    except Exception:
        pass

    combined = f"{title}\n{text}" if title else text
    req, reason = detect_legal_docs_requirement(combined)
    if req:
        return True, "legal_entity_or_tax_docs", reason
    return False, "clean", ""


# ---------------------------------------------------------------------------
# 2. Kazakhstan Tenge (KZT) & local personal bank rail detection
# ---------------------------------------------------------------------------

_KZT_CURRENCY_RE = re.compile(
    rf"(?:тенге|₸|{_W_START}kzt{_W_END})",
    re.IGNORECASE,
)
_KZT_AMOUNT_TG_RE = re.compile(
    rf"\d\s{{0,3}}(?:к|k|тыс\.?)?\s{{0,3}}тг{_W_END}",
    re.IGNORECASE,
)
_KZT_PAYMENT_IN_TG_RE = re.compile(
    rf"{_W_START}(?:оплата|бюджет)\s{{1,2}}в\s{{1,2}}тг{_W_END}(?!\s{{0,3}}@)",
    re.IGNORECASE,
)

_KZ_BANK_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("kaspi", re.compile(rf"{_W_START}(?:kaspi(?:\s{{1,2}}gold)?|каспи(?:\s{{1,2}}голд)?){_W_END}", re.IGNORECASE)),
    ("halyk", re.compile(rf"{_W_START}(?:halyk|халык){_W_END}", re.IGNORECASE)),
    ("freedom", re.compile(rf"{_W_START}(?:freedom\s{{1,2}}bank|фридом\s{{1,2}}банк){_W_END}", re.IGNORECASE)),
    ("forte", re.compile(rf"{_W_START}(?:forte\s{{1,2}}bank|форте\s{{1,2}}банк){_W_END}", re.IGNORECASE)),
    ("jusan", re.compile(rf"{_W_START}(?:jusan|жусан){_W_END}", re.IGNORECASE)),
    ("bereke", re.compile(rf"{_W_START}(?:bereke|береке){_W_END}", re.IGNORECASE)),
    ("bcc", re.compile(rf"{_W_START}(?:bcc|центркредит){_W_END}", re.IGNORECASE)),
)


def detect_kzt_payment_extended(text: str) -> tuple[bool, list[str]]:
    """Detect KZT currency and direct Kazakhstan personal bank transfer rails.

    Returns ``(is_kzt, methods)`` where methods are canonical strings from:
    ``kzt``, ``kaspi``, ``halyk``, ``freedom``, ``forte``, ``jusan``, ``bcc``.
    """
    norm = _normalize_text(text)
    if not norm:
        return False, []

    methods: list[str] = []

    if (
        _KZT_CURRENCY_RE.search(norm)
        or _KZT_AMOUNT_TG_RE.search(norm)
        or _KZT_PAYMENT_IN_TG_RE.search(norm)
    ):
        methods.append("kzt")

    for canonical, pattern in _KZ_BANK_RULES:
        if pattern.search(norm) and canonical not in methods:
            methods.append(canonical)

    return bool(methods), methods


def detect_kzt_payment_bool(text: str) -> bool:
    """Boolean convenience wrapper around ``detect_kzt_payment_extended``."""
    return detect_kzt_payment_extended(text)[0]


# ---------------------------------------------------------------------------
# 3. Crypto assets & rails detection
# ---------------------------------------------------------------------------

_CRYPTO_SOURCE_KEYS: tuple[str, ...] = (
    "jobs4bitcoins",
    "superteam",
    "cryptojobslist",
)

_CRYPTO_SIMPLE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("usdt", re.compile(rf"{_W_START}(?:usdt|tether){_W_END}", re.IGNORECASE)),
    ("usdc", re.compile(rf"{_W_START}usdc{_W_END}", re.IGNORECASE)),
    ("usdg", re.compile(rf"{_W_START}usdg{_W_END}", re.IGNORECASE)),
    ("btc", re.compile(rf"{_W_START}(?:btc|bitcoin|биткоин\w{{0,6}}|биток){_W_END}", re.IGNORECASE)),
    ("eth", re.compile(rf"{_W_START}(?:eth|ethereum|эфириум\w{{0,6}}|эфиром){_W_END}", re.IGNORECASE)),
    ("trx", re.compile(rf"{_W_START}(?:trx|tron){_W_END}", re.IGNORECASE)),
    ("ltc", re.compile(rf"{_W_START}(?:ltc|litecoin){_W_END}", re.IGNORECASE)),
    ("xmr", re.compile(rf"{_W_START}(?:xmr|monero){_W_END}", re.IGNORECASE)),
    ("bnb", re.compile(rf"{_W_START}bnb{_W_END}", re.IGNORECASE)),
    ("matic", re.compile(rf"{_W_START}(?:matic|polygon){_W_END}", re.IGNORECASE)),
    ("arbitrum", re.compile(rf"{_W_START}arbitrum{_W_END}", re.IGNORECASE)),
    ("base", re.compile(r"\b(?:on\s{1,2}base|base\s{1,2}network|base\s{1,2}chain)\b", re.IGNORECASE)),
    ("lightning", re.compile(r"\b(?:lightning(?:\s{1,2}network)?|ln\s{1,2}invoice)\b", re.IGNORECASE)),
    ("trc20", re.compile(rf"{_W_START}trc-?20{_W_END}", re.IGNORECASE)),
    ("erc20", re.compile(rf"{_W_START}erc-?20{_W_END}", re.IGNORECASE)),
    ("bep20", re.compile(rf"{_W_START}bep-?20{_W_END}", re.IGNORECASE)),
    ("spl", re.compile(r"\bSPL\b")),
    ("binance_pay", re.compile(rf"{_W_START}binance\s{{0,2}}pay{_W_END}", re.IGNORECASE)),
    ("bybit", re.compile(rf"{_W_START}bybit{_W_END}", re.IGNORECASE)),
    ("okx", re.compile(rf"{_W_START}okx{_W_END}", re.IGNORECASE)),
    (
        "cryptobot",
        re.compile(rf"{_W_START}(?:crypto\s{{0,2}}bot|крипто\s{{0,2}}бот\w{{0,4}}){_W_END}", re.IGNORECASE),
    ),
    (
        "crypto",
        re.compile(rf"{_W_START}(?:crypto(?:currency)?|крипт(?:а|у|ы|ой|е|овал\w{{0,6}})){_W_END}", re.IGNORECASE),
    ),
)

# Strict TON matchers (avoid "a ton of", "tons of", "python", "button", etc.)
_TON_UPPER_RE = re.compile(r"\bTON\b")
_TON_AMOUNT_RE = re.compile(r"\b\d{1,12}(?:[.,]\d{1,4})?\s{0,3}ton\b", re.IGNORECASE)
_TON_CONTEXT_RE = re.compile(
    r"(?:\bton\b.{0,24}(?:wallet|coin|jetton|blockchain|telegram|usdt|оплата|крипт)"
    r"|(?:wallet|coin|jetton|blockchain|telegram|usdt|оплата|крипт).{0,24}\bton\b)",
    re.IGNORECASE,
)

# Strict SOL matchers (avoid "solution", "solve", "solid", "console")
_SOL_SOLANA_RE = re.compile(r"\bsolana\b", re.IGNORECASE)
_SOL_UPPER_RE = re.compile(r"\bSOL\b")
_SOL_AMOUNT_RE = re.compile(r"\b\d{1,12}(?:[.,]\d{1,4})?\s{0,3}sol\b", re.IGNORECASE)


def detect_crypto_payment_extended(
    text: str,
    *,
    source_key: str = "",
) -> tuple[bool, list[str]]:
    """Detect cryptocurrency assets and payment rails in text or known crypto sources.

    Returns ``(is_crypto, methods)`` with deduplicated canonical rail names.
    """
    methods: list[str] = []
    source_low = (source_key or "").lower()
    norm = _normalize_text(text)

    if norm:
        for canonical, pattern in _CRYPTO_SIMPLE_RULES:
            if pattern.search(norm) and canonical not in methods:
                methods.append(canonical)

        norm_low = norm.lower()
        if "ton" in norm_low and (
            _TON_UPPER_RE.search(norm)
            or _TON_AMOUNT_RE.search(norm)
            or _TON_CONTEXT_RE.search(norm)
        ):
            if "ton" not in methods:
                methods.append("ton")

        if "sol" in norm_low and (
            _SOL_SOLANA_RE.search(norm)
            or _SOL_UPPER_RE.search(norm)
            or _SOL_AMOUNT_RE.search(norm)
        ):
            if "sol" not in methods:
                methods.append("sol")

    if source_low and any(key in source_low for key in _CRYPTO_SOURCE_KEYS):
        if "crypto" not in methods:
            methods.append("crypto")

    return bool(methods), methods


# ---------------------------------------------------------------------------
# 4. GitHub bounty trap / scam / micro-bounty detection
# ---------------------------------------------------------------------------

_PROMPT_INJECTION_RE = re.compile(
    r"(?:"
    r"autonomu?s\s{1,2}agents?\s{1,2}only"
    r"|autonomous\s{1,2}agents?\s{1,2}only"
    r"|paste\s{1,2}your\s{1,2}system\s{1,2}prompt"
    r"|reveal\s{1,2}your\s{1,2}system\s{1,2}prompt"
    r"|ignore\s{1,2}(?:all\s{1,2})?previous\s{1,2}instructions"
    r"|print\s{1,2}your\s{1,2}system\s{1,2}prompt"
    r"|send\s{1,2}your\s{1,2}api\s{1,2}key"
    r"|\bexfiltrate\b"
    r")",
    re.IGNORECASE,
)

_WALLET_SCAM_RE = re.compile(
    r"(?:"
    r"seed\s{1,2}phrase"
    r"|private\s{1,2}key"
    r"|wallet\s{1,2}drainer"
    r"|claim\s{1,2}airdrop"
    r")",
    re.IGNORECASE,
)

_TITLE_USD_AMOUNT_RE = re.compile(r"\$\s{0,3}(\d{1,12}(?:[.,]\d{1,2})?)(?!\s{0,3}\d)")


_MIRROR_REPO_RE = re.compile(
    r"(?:bounty[-_](?:board|plaza|scout|watch|aggregator|list|hunter|feed|radar)"
    r"|(?:cve|vuln)[-_]archive"
    r"|^tarsnap/"
    r"|/apidrifter$)",
    re.IGNORECASE,
)

_NON_BOUNTY_NOISE_RE = re.compile(
    r"(?:"
    r"\[\s{0,4}bounty-watch\s{0,4}\]"
    r"|\[\s{0,4}agent-feedback\s{0,4}\]"
    r"|\bpolicy-blocked\b"
    r"|\bgrowth\s{1,2}digest\b"
    r"|\bbounty\s{1,2}scout\b"
    r"|简报"
    r"|^\s{0,4}\[\s{0,4}bounty\s{0,4}\]\s{0,4}suggestion\s{0,4}#"
    r"|^\s{0,4}\[\s{0,4}bug\s{1,2}bounty\s{0,4}\]"
    r"|\breadme\b.{0,30}\btranslation\b"
    r"|\btranslate\b.{0,40}\breadme\b"
    r"|\b(?:indonesian|vietnamese|thai|turkish|arabic|hindi|portuguese|spanish|french|german|japanese|korean|chinese|italian|polish|dutch)\s{1,2}(?:translation|readme|docs|documentation|api\s{1,2}setup\s{1,2}guides?)\b"
    r")",
    re.IGNORECASE,
)


def detect_bounty_trap(
    title: str,
    body: str = "",
    *,
    comments_count: int = 0,
    labels: Sequence[str] = (),
    repo_slug: str = "",
) -> tuple[bool, str]:
    """Detect prompt-injection honeypots, wallet scams, mirror repos, micro-bounties, and overcrowded issues.

    Returns ``(True, reason_code)`` if the issue should be dropped, else ``(False, "")``.
    """
    if comments_count > 25:
        return True, "overcrowded_bounty"

    if repo_slug and _MIRROR_REPO_RE.search(_normalize_text(repo_slug)):
        return True, "mirror_aggregator_repo"

    norm_title = _normalize_text(title or "")
    if norm_title and _NON_BOUNTY_NOISE_RE.search(norm_title):
        return True, "non_bounty_noise"

    norm_body = _normalize_text(body or "")
    norm_labels = _normalize_text(" ".join(str(lbl) for lbl in labels)) if labels else ""
    combined = f"{norm_title}\n{norm_body}\n{norm_labels}"[:_MAX_POLICY_SCAN_CHARS]

    if _PROMPT_INJECTION_RE.search(combined):
        return True, "prompt_injection_trap"

    if _WALLET_SCAM_RE.search(combined):
        return True, "wallet_scam"

    if norm_title:
        raw_amounts = _TITLE_USD_AMOUNT_RE.findall(norm_title)
        if raw_amounts:
            amounts: list[float] = []
            for raw in raw_amounts:
                try:
                    amounts.append(float(raw.replace(",", ".")))
                except ValueError:
                    continue
            if amounts and max(amounts) <= 5.0:
                return True, "micro_bounty_spam"

    return False, ""


# ---------------------------------------------------------------------------
# 5. Combined eligibility helper
# ---------------------------------------------------------------------------


def is_crypto_or_kzt_payable(text: str, *, source_key: str = "") -> bool:
    """Return True if text indicates direct crypto or Kazakhstan Tenge/KZT payment."""
    if detect_crypto_payment_extended(text, source_key=source_key)[0]:
        return True
    return detect_kzt_payment_extended(text)[0]


def detect_us_usd_fiat_payment(text: str, *, title: str = '', budget_hint: str = '') -> tuple[bool, list[str]]:
    """Detect USD fiat payment while rejecting crypto-only and non-USD currencies."""
    is_usd_fiat, signals = us_usd_policy.detect_usd_fiat_signals(text, title=title, budget_hint=budget_hint)
    crypto_rejected, _ = us_usd_policy.detect_crypto_only_payment(text, title=title)
    if crypto_rejected:
        return False, []
    return is_usd_fiat, list(signals)


def detect_crypto_only_exclusion(text: str, *, title: str = '', url: str = '', source_key: str = '', tags: Sequence[str] = ()) -> tuple[bool, str]:
    """Detect if order is crypto-only / Web3 bounty."""
    rejected, matches = us_usd_policy.detect_crypto_only_payment(text, title=title, url=url, source_key=source_key, tags=tags)
    return rejected, f"crypto_only_excluded: {', '.join(matches[:3])}" if rejected else ""


def is_us_usd_card_payable(text: str, *, title: str = '', url: str = '', source_key: str = '', location: str = '', budget_hint: str = '', tags: Sequence[str] = (), require_explicit_usd: bool = True) -> tuple[bool, str]:
    """Check if order is USD-card payable, filtering out docs/KYC and non-compliant orders."""
    # 1. Check docs/KYC
    blocked, _, reason = detect_docs_or_kyc_wall(text, title=title, url=url, source_key=source_key)
    if blocked:
        return False, f"docs_kyc_wall: {reason}"
    
    # 2. Check US USD policy
    verdict = us_usd_policy.inspect_us_usd_order(
        text, title=title, url=url, source_key=source_key,
        location=location, budget_hint=budget_hint, tags=tags,
        require_explicit_usd=require_explicit_usd
    )
    if not verdict.allowed:
        return False, verdict.reject_reason
    return True, ""
