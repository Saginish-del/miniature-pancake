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
            r"|юр\.?\s*лиц[оауе]?|юридическ(?:ое|ого|ому|им|ом)\s+лиц[оауе]?"
            r"|бин"
            r"|реквизиты\s+(?:ип|тоо|ооо|компании)"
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
            r"|статус\s+сз|оформлени[ея]\s+сз"
            r"|плательщик\s+нпд|по\s+нпд"
            r"|мой\s+налог|чек\s+(?:из|через)\s+мой\s+налог"
            r"|налоговый\s+режим|усн|енпф|осмс"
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
            r"|акт(?:ы|ов)?\s+выполненных\s+работ"
            r"|акт(?:ы)?\s+сдачи"
            r"|закрывающ(?:ие|их|ими)\s+документ(?:ы|ов|ами)"
            r"|закрывашк(?:и|ах|ами|ек)"
            r"|сч[её]т-фактур[ауые]?"
            r"|выставить\s+сч[её]т"
            r"|сч[её]т\s+на\s+оплату"
            r"|безнал(?:ом|а|у|е|ичн(?:ый|ого|ому|ым|ом)\s+расч[её]т)?"
            r"|на\s+р\s*/\s*с"
            r"|на\s+р\.\s*с\."
            r"|расч[её]тн(?:ый|ого|ому|ым|ом)\s+сч[её]т[ауе]?"
            r"|с\s+ндс|без\s+ндс\s+на\s+р\s*/\s*с"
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
            r"44-фз|223-фз|госзакупк[иа]|самрук-казын[аы]|тендерн(?:ая|ой|ую)\s+площадк[аеу]"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    # Contracts (RU)
    (
        "contract_required",
        re.compile(
            rf"{_W_START}(?:"
            r"по\s+договору"
            r"|договор[ауом]?\s+гпх|гпх"
            r"|договор[ауом]?\s+подряда"
            r"|договор[ауом]?\s+оказания\s+услуг"
            r"|официальн(?:ый|ого|ому|ым)\s+договор[ауе]?"
            r"|подписани[ея]\s+договора"
            r"|заключени[ея]\s+договора"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    # Formal employment (RU / KZ)
    (
        "employment_required",
        re.compile(
            rf"{_W_START}(?:"
            r"оформлени[ея]\s+по\s+тк"
            r"|тк\s+рф|тк\s+рк"
            r"|трудов(?:ой|ого|ому|ым)\s+договор[ауе]?"
            r"|трудов(?:ая|ую|ой)\s+книжк[ауе]"
            r"|официальн(?:ое|ого)\s+трудоустройств[оа]"
            r"|в\s+штат"
            r"|бел(?:ая|ую|ой)\s+(?:зарплат[ау]|зп)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    # KYC-walled platform escrow / intermediaries (СБР, Сейф, Безопасная сделка, Solar Staff, Deel, Консоль.Про)
    (
        "platform_kyc_wall",
        re.compile(
            rf"{_W_START}(?:"
            r"сбр|безопасн(?:ая|ой|ую)\s+сделк[аиеуой]"
            r"|через\s+(?:сейф|сбр|kwork|кворк|fl\.ru|фл\.ру|freelancehunt|upwork|апворк|fiverr|deel|solar\s*staff|солар\s*стафф|easystaff|консоль\.?про)"
            r"|выплат[аы]\s+через\s+(?:deel|solar\s*staff|easystaff|консоль\.?про|jump\.finance)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    # Passport / ID / security clearance requirements (RU / KZ)
    (
        "passport_id_required",
        re.compile(
            rf"{_W_START}(?:"
            r"скан\s+паспорт[ауе]?|паспортн(?:ые|ых)\s+данн(?:ые|ых)"
            r"|удостоверени[ея]\s+личности|фото\s+(?:паспорт[ау]|удостоверени[яе])"
            r"|проверк[аиу]\s+сб|служб[аыуе]\s+безопасности|справк[аиу]\s+о\s+несудимости"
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
            r"|tax\s+form|tax\s+invoice|formal\s+invoice|corporate\s+invoice"
            r"|company\s+invoice|vat\s+invoice|sepa\s+invoice"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    # English corporate entity / contract / payroll
    (
        "en_legal_entity_or_contract",
        re.compile(
            r"\b(?:"
            r"llc\s+required|legal\s+entity|registered\s+company|incorporated"
            r"|b2b\s+contract|formal\s+contract"
            r"|us\s+citizens?\s+only|us\s+residents?\s+only"
            r"|work\s+authorization|payroll|bank\s+wire\s+only|ach\s+only"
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
            r"kyc\s+required|kyc\s+verification|id\s+verification|passport\s+verification"
            r")\b",
            re.IGNORECASE,
        ),
    ),
)

# Linear, ReDoS-safe negation patterns checked around each match (44 chars before, 28 chars after).
_CLAUSE_BREAK_RE = re.compile(r"[.;!?\n\r()]")
_POSITIVE_OVERRIDE_RE = re.compile(
    rf"(?:,|;)\s*(?:но|однако|при\s+этом|but|however)?\s*(?:нуж(?:ен|на|но|ны)|требу(?:ется|ются)|обязател(?:ен|ьна|ьно|ьны)|только|need|require|must)",
    re.IGNORECASE,
)

_NEGATION_BEFORE_RE = re.compile(
    rf"{_W_START}(?:"
    r"без"
    r"|не\s+(?:нужн[оы]|нужен|нужна|требуется|требуются|обязател[еьн][ноы]?|обязателен|обязательна|через)"
    r"|не(?=\s*$)"
    r"|without"
    r"|no\s+(?:need\s+for|formal)"
    r"|no"
    rf"){_W_END}",
    re.IGNORECASE,
)

_NEGATION_AFTER_RE = re.compile(
    r"^\s{0,4}(?:[,-]?\s{0,4})?(?:"
    r"не\s+нуж(?:ен|на|но|ны)"
    r"|не\s+требу(?:ется|ются)"
    r"|не\s+обязател(?:ен|ьна|ьно|ьны)"
    r"|not\s+(?:required|needed|necessary)"
    rf"){_W_END}",
    re.IGNORECASE,
)

_EXPLICIT_NEGATION_PHRASES_RE = re.compile(
    rf"{_W_START}(?:"
    r"без\s+(?:ип|тоо|ооо|самозанятости|сз|договора|договоров|документов|доков|бюрократии|оформления|kyc|верификации|эсф|авр|сбр|сейфа|паспорта)"
    r"|(?:ип|тоо|ооо|договор|документы|сбр|паспорт)\s+не\s+(?:нужен|нужно|нужны|требуется|требуются)"
    r"|no\s+(?:kyc|contract|legal\s+entity|paperwork|invoice|tax\s+form)"
    r"|without\s+(?:kyc|contract|paperwork|verification)"
    rf"){_W_END}",
    re.IGNORECASE,
)

_MAX_POLICY_SCAN_CHARS = 6000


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

    bounded = re.sub(r"[ \t\r\f\v]{2,}", " ", text[: _MAX_POLICY_SCAN_CHARS * 2])[:_MAX_POLICY_SCAN_CHARS]
    if not re.search(r"[A-Za-zА-Яа-яЁё0-9]", bounded):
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
    rf"\d\s*(?:к|k|тыс\.?)?\s*тг{_W_END}",
    re.IGNORECASE,
)
_KZT_PAYMENT_IN_TG_RE = re.compile(
    rf"{_W_START}(?:оплата|бюджет)\s+в\s+тг{_W_END}(?!\s*@)",
    re.IGNORECASE,
)

_KZ_BANK_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("kaspi", re.compile(rf"{_W_START}(?:kaspi(?:\s+gold)?|каспи(?:\s+голд)?){_W_END}", re.IGNORECASE)),
    ("halyk", re.compile(rf"{_W_START}(?:halyk|халык){_W_END}", re.IGNORECASE)),
    ("freedom", re.compile(rf"{_W_START}(?:freedom\s+bank|фридом\s+банк){_W_END}", re.IGNORECASE)),
    ("forte", re.compile(rf"{_W_START}(?:forte\s+bank|форте\s+банк){_W_END}", re.IGNORECASE)),
    ("jusan", re.compile(rf"{_W_START}(?:jusan|жусан){_W_END}", re.IGNORECASE)),
    ("bereke", re.compile(rf"{_W_START}(?:bereke|береке){_W_END}", re.IGNORECASE)),
    ("bcc", re.compile(rf"{_W_START}(?:bcc|центркредит){_W_END}", re.IGNORECASE)),
)


def detect_kzt_payment_extended(text: str) -> tuple[bool, list[str]]:
    """Detect KZT currency and direct Kazakhstan personal bank transfer rails.

    Returns ``(is_kzt, methods)`` where methods are canonical strings from:
    ``kzt``, ``kaspi``, ``halyk``, ``freedom``, ``forte``, ``jusan``, ``bcc``.
    """
    if not text:
        return False, []

    methods: list[str] = []

    if (
        _KZT_CURRENCY_RE.search(text)
        or _KZT_AMOUNT_TG_RE.search(text)
        or _KZT_PAYMENT_IN_TG_RE.search(text)
    ):
        methods.append("kzt")

    for canonical, pattern in _KZ_BANK_RULES:
        if pattern.search(text) and canonical not in methods:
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
    ("btc", re.compile(rf"{_W_START}(?:btc|bitcoin|биткоин\w*|биток){_W_END}", re.IGNORECASE)),
    ("eth", re.compile(rf"{_W_START}(?:eth|ethereum|эфириум\w*|эфиром){_W_END}", re.IGNORECASE)),
    ("trx", re.compile(rf"{_W_START}(?:trx|tron){_W_END}", re.IGNORECASE)),
    ("ltc", re.compile(rf"{_W_START}(?:ltc|litecoin){_W_END}", re.IGNORECASE)),
    ("xmr", re.compile(rf"{_W_START}(?:xmr|monero){_W_END}", re.IGNORECASE)),
    ("bnb", re.compile(rf"{_W_START}bnb{_W_END}", re.IGNORECASE)),
    ("matic", re.compile(rf"{_W_START}(?:matic|polygon){_W_END}", re.IGNORECASE)),
    ("arbitrum", re.compile(rf"{_W_START}arbitrum{_W_END}", re.IGNORECASE)),
    ("base", re.compile(r"\b(?:on\s+base|base\s+network|base\s+chain)\b", re.IGNORECASE)),
    ("lightning", re.compile(r"\b(?:lightning(?:\s+network)?|ln\s+invoice)\b", re.IGNORECASE)),
    ("trc20", re.compile(rf"{_W_START}trc-?20{_W_END}", re.IGNORECASE)),
    ("erc20", re.compile(rf"{_W_START}erc-?20{_W_END}", re.IGNORECASE)),
    ("bep20", re.compile(rf"{_W_START}bep-?20{_W_END}", re.IGNORECASE)),
    ("spl", re.compile(r"\bSPL\b")),
    ("binance_pay", re.compile(rf"{_W_START}binance\s*pay{_W_END}", re.IGNORECASE)),
    ("bybit", re.compile(rf"{_W_START}bybit{_W_END}", re.IGNORECASE)),
    ("okx", re.compile(rf"{_W_START}okx{_W_END}", re.IGNORECASE)),
    (
        "cryptobot",
        re.compile(rf"{_W_START}(?:crypto\s*bot|крипто\s*бот\w*){_W_END}", re.IGNORECASE),
    ),
    (
        "crypto",
        re.compile(rf"{_W_START}(?:crypto(?:currency)?|крипт(?:а|у|ы|ой|е|овал\w*)){_W_END}", re.IGNORECASE),
    ),
)

# Strict TON matchers (avoid "a ton of", "tons of", "python", "button", etc.)
_TON_UPPER_RE = re.compile(r"\bTON\b")
_TON_AMOUNT_RE = re.compile(r"\b\d{1,12}(?:[.,]\d{1,4})?\s*ton\b", re.IGNORECASE)
_TON_CONTEXT_RE = re.compile(
    r"(?:\bton\b.{0,24}(?:wallet|coin|jetton|blockchain|telegram|usdt|оплата|крипт)"
    r"|(?:wallet|coin|jetton|blockchain|telegram|usdt|оплата|крипт).{0,24}\bton\b)",
    re.IGNORECASE,
)

# Strict SOL matchers (avoid "solution", "solve", "solid", "console")
_SOL_SOLANA_RE = re.compile(r"\bsolana\b", re.IGNORECASE)
_SOL_UPPER_RE = re.compile(r"\bSOL\b")
_SOL_AMOUNT_RE = re.compile(r"\b\d{1,12}(?:[.,]\d{1,4})?\s*sol\b", re.IGNORECASE)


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
    text_str = text or ""

    if text_str:
        for canonical, pattern in _CRYPTO_SIMPLE_RULES:
            if pattern.search(text_str) and canonical not in methods:
                methods.append(canonical)

        if (
            _TON_UPPER_RE.search(text_str)
            or _TON_AMOUNT_RE.search(text_str)
            or _TON_CONTEXT_RE.search(text_str)
        ):
            if "ton" not in methods:
                methods.append("ton")

        if (
            _SOL_SOLANA_RE.search(text_str)
            or _SOL_UPPER_RE.search(text_str)
            or _SOL_AMOUNT_RE.search(text_str)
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
    r"autonomu?s\s+agents?\s+only"
    r"|autonomous\s+agents?\s+only"
    r"|paste\s+your\s+system\s+prompt"
    r"|reveal\s+your\s+system\s+prompt"
    r"|ignore\s+(?:all\s+)?previous\s+instructions"
    r"|print\s+your\s+system\s+prompt"
    r"|send\s+your\s+api\s+key"
    r"|\bexfiltrate\b"
    r")",
    re.IGNORECASE,
)

_WALLET_SCAM_RE = re.compile(
    r"(?:"
    r"seed\s+phrase"
    r"|private\s+key"
    r"|wallet\s+drainer"
    r"|claim\s+airdrop"
    r")",
    re.IGNORECASE,
)

_TITLE_USD_AMOUNT_RE = re.compile(r"\$\s*(\d+(?:[.,]\d{1,2})?)(?!\s*\d)")


_MIRROR_REPO_RE = re.compile(
    r"(?:bounty[-_](?:board|plaza|scout|watch|aggregator|list|hunter|feed|radar)"
    r"|(?:cve|vuln)[-_]archive"
    r"|^tarsnap/"
    r"|/apidrifter$)",
    re.IGNORECASE,
)

_NON_BOUNTY_NOISE_RE = re.compile(
    r"(?:"
    r"\[\s*bounty-watch\s*\]"
    r"|\[\s*agent-feedback\s*\]"
    r"|\bpolicy-blocked\b"
    r"|\bgrowth\s+digest\b"
    r"|\bbounty\s+scout\b"
    r"|简报"
    r"|^\s*\[\s*bounty\s*\]\s*suggestion\s*#"
    r"|^\s*\[\s*bug\s+bounty\s*\]"
    r"|\breadme\b.{0,30}\btranslation\b"
    r"|\btranslate\b.{0,40}\breadme\b"
    r"|\b(?:indonesian|vietnamese|thai|turkish|arabic|hindi|portuguese|spanish|french|german|japanese|korean|chinese|italian|polish|dutch)\s+(?:translation|readme|docs|documentation|api\s+setup\s+guides?)\b"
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

    if repo_slug and _MIRROR_REPO_RE.search(repo_slug.strip()):
        return True, "mirror_aggregator_repo"

    title_str = title or ""
    if title_str and _NON_BOUNTY_NOISE_RE.search(title_str):
        return True, "non_bounty_noise"

    combined = f"{title_str}\n{body or ''}\n{' '.join(str(lbl) for lbl in labels)}"

    if _PROMPT_INJECTION_RE.search(combined):
        return True, "prompt_injection_trap"

    if _WALLET_SCAM_RE.search(combined):
        return True, "wallet_scam"

    if title_str:
        raw_amounts = _TITLE_USD_AMOUNT_RE.findall(title_str)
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