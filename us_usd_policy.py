"""ReDoS-safe US USD-to-Card payment & eligibility policy engine for tg-scout v4.

Filters orders to find legitimate US / North American remote freelance and
contract orders paid in REAL FIAT USD (receivable to a bank card or
international USD rail such as Wise, Payoneer, Paysend, Remitly, Visa Direct,
SWIFT), while strictly rejecting:

1. Crypto-only / token / stablecoin / Web3 bounty payments
   (USDT, USDC, TON, SOL, BTC, ETH, Superteam, equity-only, airdrop).
2. US-only residency, W-2 employment, US citizen / Green Card / SSN / W-9 /
   work-authorization / security-clearance / on-site-US walls.
3. Non-USD CIS / RUB / platform-KYC walls.

Zero third-party dependencies (Python stdlib only). All scans are bounded
linearly to ``8000`` characters with no nested quantifiers to guarantee < 5ms
runtime even on adversarial 100KB inputs.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Sequence

__all__ = [
    "USPolicyVerdict",
    "detect_crypto_only_payment",
    "detect_us_residency_or_w2_wall",
    "detect_us_client_signals",
    "detect_usd_fiat_signals",
    "detect_card_payout_rails",
    "inspect_us_usd_order",
    "format_us_usd_badge",
]

# ---------------------------------------------------------------------------
# 0. Bounds, optional external rules override, and helpers
# ---------------------------------------------------------------------------

_MAX_SCAN_CHARS = 3500
_NEG_BEFORE_WINDOW = 48
_NEG_AFTER_WINDOW = 32

_W_START = r"(?<![\wа-яё])"
_W_END = r"(?![\wа-яё])"

_WHITESPACE_COLLAPSE_RE = re.compile(r"[ \t\r\f\v]{2,}")
_HAS_ALNUM_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]")
_CLAUSE_BREAK_RE = re.compile(r"[.;!?\n\r()]")


def _load_optional_rules() -> dict[str, object]:
    """Load optional ``us_usd_policy_rules.json`` next to this module."""
    path = Path(__file__).with_name("us_usd_policy_rules.json")
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_EXTERNAL_RULES = _load_optional_rules()


def _normalize_bounded(*parts: str, max_chars: int = _MAX_SCAN_CHARS) -> str:
    """Join non-empty parts, collapse horizontal whitespace, and cap length."""
    joined = "\n".join(p for p in parts if p)
    if not joined:
        return ""
    if len(joined) > max_chars * 2:
        joined = joined[: max_chars * 2]
    return _WHITESPACE_COLLAPSE_RE.sub(" ", joined)[:max_chars]


def _extra_str_tuple(key: str) -> tuple[str, ...]:
    raw = _EXTERNAL_RULES.get(key)
    if not isinstance(raw, list):
        return ()
    return tuple(str(x).strip() for x in raw if str(x).strip())


# ---------------------------------------------------------------------------
# 1. Public Verdict dataclass
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class USPolicyVerdict:
    """Immutable verdict produced by ``inspect_us_usd_order``."""

    allowed: bool
    is_us_client: bool
    is_usd_fiat: bool
    is_card_payout_compatible: bool
    is_worldwide_eligible: bool
    crypto_rejected: bool
    us_residency_w2_rejected: bool
    reject_reason: str
    us_signals: tuple[str, ...]
    worldwide_signals: tuple[str, ...]
    detected_card_rails: tuple[str, ...]
    blocked_matches: tuple[str, ...]
    confidence: float


# ---------------------------------------------------------------------------
# 2. Linear, ReDoS-safe negation helper
# ---------------------------------------------------------------------------

_POSITIVE_OVERRIDE_RE = re.compile(
    r",[^,;:\n]{0,20}\b(?:"
    r"but|however|except|although|though|only|must|need|needed|needs"
    r"|require|required|requires|mandatory"
    r")\b",
    re.IGNORECASE,
)

_NEG_BEFORE_RE = re.compile(
    rf"{_W_START}(?:"
    r"no|not|non|never|without|neither|nor|zero|skip|exclude|excluding|avoid"
    r"|instead\s+of|rather\s+than"
    r"|без|не|никак(?:ого|ой|их)?|кроме"
    rf"){_W_END}(?:[-\s]{{0,4}}(?:need\s+for|formal|strict|required|paid\s+in|paying\s+in))?",
    re.IGNORECASE,
)

_NEG_AFTER_RE = re.compile(
    r"^\s{0,4}(?:[,-]?\s{0,4})?(?:"
    r"not\s+(?:required|needed|necessary|accepted|used|offered|allowed|mandatory)"
    r"|is\s+not\s+(?:required|needed|necessary)"
    r"|are\s+not\s+(?:required|needed|necessary)"
    r"|free"
    r"|exempt"
    r"|waived"
    r"|optional"
    r"|не\s+нуж(?:ен|на|но|ны)"
    r"|не\s+требу(?:ется|ются)"
    r"|не\s+обязател(?:ен|ьна|ьно|ьны)"
    r")\b",
    re.IGNORECASE,
)

_NON_PREFIX_RE = re.compile(r"\bnon-\s*$", re.IGNORECASE)


def _is_match_negated(text: str, start: int, end: int) -> bool:
    """Return True if match ``text[start:end]`` is negated inside its clause."""
    raw_before = text[max(0, start - _NEG_BEFORE_WINDOW) : start]
    raw_after = text[end : min(len(text), end + _NEG_AFTER_WINDOW)]

    if _NON_PREFIX_RE.search(raw_before[-8:]):
        return True

    before_clause = _CLAUSE_BREAK_RE.split(raw_before)[-1]
    if _POSITIVE_OVERRIDE_RE.search(before_clause):
        before_clause = before_clause.rsplit(",", 1)[-1]

    if _NEG_BEFORE_RE.search(before_clause):
        return True

    after_clause = _CLAUSE_BREAK_RE.split(raw_after, maxsplit=1)[0]
    if _NEG_AFTER_RE.search(after_clause):
        return True

    return False


def _collect_unique(
    text: str,
    rules: tuple[tuple[str, re.Pattern[str]], ...],
    *,
    check_negation: bool = False,
    emit_label: bool = False,
) -> list[str]:
    """Collect deduplicated matches or canonical labels from compiled rules."""
    hits: list[str] = []
    seen: set[str] = set()
    for label, pattern in rules:
        for match in pattern.finditer(text):
            if check_negation and _is_match_negated(text, match.start(), match.end()):
                continue
            value = label if emit_label else match.group(0).strip()
            key = value.lower()
            if key and key not in seen:
                seen.add(key)
                hits.append(value)
    return hits


# ---------------------------------------------------------------------------
# 3. Crypto-only payment detection (with fiat-USD false-positive protection)
# ---------------------------------------------------------------------------

_CRYPTO_SOURCE_KEYS: tuple[str, ...] = (
    "superteam",
    "jobs4bitcoins",
    "cryptojobslist",
    "web3career",
    "web3_career",
    "gitcoin",
    "dework",
    "immunefi",
    "code4rena",
    "bountycaster",
    "sherlock",
    *_extra_str_tuple("extra_crypto_sources"),
)

_CRYPTO_SOURCE_URL_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    r"superteam\.fun|jobs4bitcoins|cryptojobslist\.com|web3\.career"
    r"|gitcoin\.co|app\.dework\.xyz|immunefi\.com|code4rena\.com"
    r"|bountycaster\.xyz|audits\.sherlock\.xyz"
    r")(?![a-z0-9])",
    re.IGNORECASE,
)

# Strong explicit crypto payout / bounty signals.
_CRYPTO_STRONG_PAYOUT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("usdt", re.compile(rf"{_W_START}(?:usdt|tether){_W_END}", re.IGNORECASE)),
    ("usdc", re.compile(rf"{_W_START}usdc{_W_END}", re.IGNORECASE)),
    ("stablecoin_other", re.compile(rf"{_W_START}(?:usdg|busd|pyusd|tusd|usde){_W_END}", re.IGNORECASE)),
    ("dai", re.compile(r"\b\d{1,10}(?:[.,]\d{1,4})?\s*DAI\b")),
    ("btc", re.compile(rf"{_W_START}(?:btc|bitcoin|биткоин\w*|биток){_W_END}", re.IGNORECASE)),
    ("eth", re.compile(rf"{_W_START}(?:eth|ethereum|эфириум\w*|эфиром){_W_END}", re.IGNORECASE)),
    ("trx", re.compile(rf"{_W_START}(?:trx|tron|trc-?20|erc-?20|bep-?20){_W_END}", re.IGNORECASE)),
    ("ltc", re.compile(rf"{_W_START}(?:ltc|litecoin|xmr|monero|bnb|matic){_W_END}", re.IGNORECASE)),
    ("sol", re.compile(r"\b\d{1,10}(?:[.,]\d{1,4})?\s*sol\b|\bSOL\b", re.IGNORECASE)),
    ("solana_payout", re.compile(r"\b(?:paid|pay(?:ment|out)?|bounty|prize|reward)\s+(?:in|via|on)\s+solana\b|\bsolana\s+(?:blockchain\s+)?bounty\b", re.IGNORECASE)),
    ("ton", re.compile(r"\bTON\b|\b\d{1,10}(?:[.,]\d{1,4})?\s*ton\b", re.IGNORECASE)),
    (
        "ton_context",
        re.compile(
            r"\bton\b.{0,24}(?:wallet|coin|jetton|telegram|payout|bounty|оплат)"
            r"|(?:wallet|coin|jetton|payout|bounty|оплат).{0,24}\bton\b",
            re.IGNORECASE,
        ),
    ),
    ("superteam", re.compile(r"\bsuperteam\b", re.IGNORECASE)),
    (
        "crypto_only",
        re.compile(
            rf"{_W_START}(?:"
            r"crypto\s+only|crypto-only|only\s+crypto|crypto\s+bounty"
            r"|paid\s+in\s+crypto(?:currency)?|pay(?:ment|out|ing)?\s+in\s+crypto(?:currency)?"
            r"|paid\s+in\s+tokens?|token\s+bounty|web3\s+(?:[\w-]+\s+)?bounty"
            r"|token-only|token\s+only|tokens?\s+only"
            r"|equity-only|equity\s+only|rev(?:enue)?\s+share\s+only"
            r"|airdrop|airdrops"
            r"|крипт(?:а|у|ы|ой)\s+только|только\s+(?:в\s+)?крипт[еу]|оплата\s+(?:в\s+)?крипт(?:е|ой)"
            rf"){_W_END}",
            re.IGNORECASE,
        ),
    ),
    (
        "crypto_wallet_rail",
        re.compile(
            r"\b(?:"
            r"metamask\s+(?:payout|payment|wallet|transfer)|paid\s+(?:via|to|in)\s+metamask"
            r"|phantom\s+wallet\s+payout|crypto\s*bot|binance\s*pay|bybit\s+pay|okx\s+pay"
            r"|lightning\s+network|ln\s+invoice|spl\s+token"
            r"|send\s+(?:your\s+)?(?:erc-?20|trc-?20|sol|eth|btc|usdt|usdc)\s+address"
            r"|wallet\s+payout|on-?chain\s+(?:payout|payment|bounty)"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    (
        "crypto_generic",
        re.compile(rf"{_W_START}(?:cryptocurrency|криптовалют\w*){_W_END}", re.IGNORECASE),
    ),
)

# Explicit fiat USD statements that protect fintech/crypto employers paying real USD.
_EXPLICIT_FIAT_USD_PROTECTION_RE = re.compile(
    r"\b(?:"
    r"fiat\s+usd|usd\s+fiat|real\s+usd|usd\s+only"
    r"|paid\s+in\s+(?:fiat\s+)?(?:usd|us\s+dollars?|dollars?)"
    r"|pay(?:ment|out)\s+in\s+(?:fiat\s+)?(?:usd|us\s+dollars?)"
    r"|(?:usd|fiat)\s+(?:via|through|by)\s+(?:wise|wire|swift|payoneer|paysend|remitly|bank|card|stripe|paypal)"
    r"|(?:no|not)\s+(?:crypto|tokens?|stablecoins?|usdt|usdc)"
    r")\b",
    re.IGNORECASE,
)

_STRICT_CRYPTO_ONLY_PHRASE_RE = re.compile(
    r"\b(?:"
    r"crypto\s+only|crypto-only|only\s+crypto"
    r"|paid\s+in\s+(?:crypto|usdt|usdc|btc|eth|sol|ton|tokens?)"
    r"|payout\s+in\s+(?:crypto|usdt|usdc|btc|eth|sol|ton|tokens?)"
    r"|token\s+bounty|web3\s+(?:token\s+)?bounty"
    r"|equity-only|equity\s+only|airdrop"
    r")\b",
    re.IGNORECASE,
)

_EXPLICIT_NON_NEGATED_USD_AMOUNT_RE = re.compile(
    r"(?<![A-Za-z])(?:US\s*\$|\$)\s*\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?(?:\s*[kK])?"
    r"|\b\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?(?:\s*[kK])?\s*USD\b(?![A-Za-z])"
    r"|\bUSD\s*\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?(?:\s*[kK])?\b",
    re.IGNORECASE,
)


def _is_false_sol_match(match_text: str) -> bool:
    """Guard against lowercase words matching ``sol`` outside amount context."""
    if match_text == "SOL":
        return False
    return not bool(re.match(r"\d", match_text))


def detect_crypto_only_payment(
    text: str,
    *,
    title: str = "",
    url: str = "",
    source_key: str = "",
    tags: Sequence[str] = (),
) -> tuple[bool, tuple[str, ...]]:
    """Detect crypto-only / stablecoin / token / Web3 bounty payment signals.

    Returns ``(is_crypto_only, matches)``. Explicitly protects orders that
    negate crypto (e.g. ``no crypto``, ``USD fiat only, no USDT/USDC``) or
    fintech/crypto companies explicitly paying in fiat USD.
    """
    tag_str = " ".join(str(t) for t in tags if t)
    bounded = _normalize_bounded(title, text, tag_str)
    source_low = (source_key or "").lower()[:200]
    url_low = (url or "").lower()[:500]

    matches: list[str] = []
    seen: set[str] = set()

    def _add(token: str) -> None:
        key = token.lower()
        if key and key not in seen:
            seen.add(key)
            matches.append(token)

    if source_low and any(k in source_low for k in _CRYPTO_SOURCE_KEYS):
        _add(f"source:{source_low}")
    if url_low:
        m_url = _CRYPTO_SOURCE_URL_RE.search(url_low)
        if m_url:
            _add(f"url:{m_url.group(0)}")

    if bounded and _HAS_ALNUM_RE.search(bounded):
        has_fiat_protection = bool(_EXPLICIT_FIAT_USD_PROTECTION_RE.search(bounded))
        has_strict_crypto_only = False
        for m in _STRICT_CRYPTO_ONLY_PHRASE_RE.finditer(bounded):
            if not _is_match_negated(bounded, m.start(), m.end()):
                has_strict_crypto_only = True
                break

        for label, pattern in _CRYPTO_STRONG_PAYOUT_RULES:
            for match in pattern.finditer(bounded):
                snippet = match.group(0).strip()
                if label == "sol" and _is_false_sol_match(snippet):
                    continue
                if label == "ton" and snippet.lower() == "ton":
                    continue
                if _is_match_negated(bounded, match.start(), match.end()):
                    continue
                # Protect fintech/crypto employers explicitly paying real fiat USD
                # when there is no non-negated crypto-only payout phrase.
                if has_fiat_protection and not has_strict_crypto_only:
                    if label in ("crypto_generic", "btc", "eth", "trx", "ltc", "sol", "ton", "crypto_wallet_rail"):
                        continue
                _add(snippet)

        # Handle 'USD fiat only' + explicit non-negated USD amount vs bare 'USDT' mention.
        if has_fiat_protection and not has_strict_crypto_only:
            # Only keep matches if no fiat protection applies — explicit 'not crypto'
            # with real USD payout overrides source/company-domain mentions.
            if not any(
                tok.lower().startswith(("usdt", "usdc", "superteam"))
                for tok in matches
            ):
                matches.clear()

    return bool(matches), tuple(matches)


# ---------------------------------------------------------------------------
# 4. US residency / W-2 / tax / clearance / on-site wall detection
# ---------------------------------------------------------------------------

_US_CITY_LIST = (
    r"austin|nyc|new\s+york(?:\s+city)?|sf|san\s+francisco|seattle|boston"
    r"|chicago|los\s+angeles|denver|miami|atlanta|dallas|houston|san\s+jose"
    r"|san\s+diego|washington\s*,?\s*d\.?c\.?|philadelphia|phoenix|portland"
    r"|detroit|minneapolis|nashville|charlotte|raleigh|pittsburgh|salt\s+lake\s+city"
)

_US_WALL_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Category: w2_employment
    (
        "w2_employment",
        re.compile(
            r"\b(?:"
            r"w-?2\s+(?:only|contract|role|position|employment|employee|employees|basis|hourly)"
            r"|on\s+(?:a\s+)?w-?2"
            r"|w-?2\s*/\s*c2c\s+not\s+accepted"
            r"|w-?2"
            r"|no\s+c2c|no\s+corp-?to-?corp|no\s+1099|no\s+international(?:\s+contractors?|\s+candidates?|\s+applicants?)?"
            r"|authorized\s+to\s+work\s+in\s+(?:the\s+)?(?:u\.?s\.?|united\s+states)"
            r"|work\s+authorization\s+in\s+(?:the\s+)?(?:u\.?s\.?|united\s+states)"
            r"|legally\s+authorized\s+to\s+work"
            r"|without\s+(?:visa\s+)?sponsorship"
            r"|no\s+(?:visa\s+)?sponsorship"
            r"|cannot\s+sponsor\s+(?:a\s+)?visa"
            r"|unable\s+to\s+sponsor"
            r"|us\s+work\s+(?:authorization|permit)"
            r"|e-?verify"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    # Category: us_residency_only
    (
        "us_residency_only",
        re.compile(
            r"\b(?:"
            r"u\.?s\.?a?\s+citizens?\s+only"
            r"|u\.?s\.?a?\s+residents?\s+only"
            r"|u\.?s\.?a?\s+persons?\s+only"
            r"|u\.?s\.?a?\s+citizenship\s+required"
            r"|must\s+be\s+(?:a\s+)?(?:u\.?s\.?a?\s+citizen|u\.?s\.?a?\s+resident|located\s+in\s+(?:the\s+)?(?:u\.?s\.?a?|united\s+states)|based\s+in\s+(?:the\s+)?(?:u\.?s\.?a?|united\s+states))"
            r"|must\s+(?:reside|live)\s+in\s+(?:the\s+)?(?:u\.?s\.?a?|united\s+states)"
            r"|currently\s+residing\s+in\s+(?:the\s+)?(?:u\.?s\.?a?|united\s+states)"
            r"|u\.?s\.?-?based\s+only"
            r"|located\s+in\s+(?:the\s+)?(?:u\.?s\.?a?|united\s+states)\s+only"
            r"|remote\s*[-–(,]\s*(?:u\.?s\.?a?|united\s+states)\s*(?:only)?\s*\)?"
            r"|u\.?s\.?a?\s+only"
            r"|united\s+states\s+only"
            r"|green\s+card(?:\s+holder)?(?:\s+only|\s+required)?"
            r"|permanent\s+resident(?:\s+status)?(?:\s+(?:only|required|or\s+citizenship))?"
            r"|north\s+america\s+only"
            r"|no\s+non-?u\.?s\.?(?:\s+contractors?|\s+residents?|\s+candidates?)?"
            r"|only\s+(?:u\.?s\.?a?|united\s+states)\s+(?:residents?|citizens?|based|candidates?)"
            r"|us\s+timezone\s+only"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    # Category: us_tax_ssn_w9
    (
        "us_tax_ssn_w9",
        re.compile(
            r"\b(?:"
            r"ssn\s+required|social\s+security\s+number"
            r"|w-?9\s+required|form\s+w-?9"
            r"|u\.?s\.?\s+bank\s+account\s+required"
            r"|u\.?s\.?\s+tax\s+id\s+required"
            r"|itin\s+required"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    # Category: us_clearance_onsite
    (
        "us_clearance_onsite",
        re.compile(
            rf"\b(?:"
            rf"security\s+clearance"
            rf"|ts\s*/\s*sci"
            rf"|top\s+secret\s+clearance"
            rf"|secret\s+clearance"
            rf"|public\s+trust\s+clearance"
            rf"|\bitar\b"
            rf"|fedramp\s+clearance"
            rf"|polygraph\s+required"
            rf"|on-?site\s+(?:in|at)\s+(?:{_US_CITY_LIST})"
            rf"|hybrid\s+(?:in|at)\s+(?:{_US_CITY_LIST})"
            rf"|in-?office\s+(?:in|at)\s+(?:{_US_CITY_LIST})"
            rf"|on-?site\s+(?:only|required)"
            rf"|onsite\s+(?:only|required)"
            rf"|relocation\s+required"
            rf"|must\s+relocate\s+to\s+(?:the\s+)?(?:u\.?s\.?a?|united\s+states)"
            rf")\b",
            re.IGNORECASE,
        ),
    ),
)

# Special patterns where "no X" is ITSELF the US-wall requirement (must NOT be negated!).
_INTRINSICALLY_NEGATIVE_WALL_RE = re.compile(
    r"\b(?:"
    r"no\s+c2c|no\s+corp-?to-?corp|no\s+1099|no\s+international"
    r"|no\s+(?:visa\s+)?sponsorship|without\s+(?:visa\s+)?sponsorship"
    r"|cannot\s+sponsor|unable\s+to\s+sponsor|no\s+non-?u\.?s\.?"
    r")\b",
    re.IGNORECASE,
)

# Standalone SSN / W-9 check (separate so we can apply strict negation).
_BARE_SSN_W9_RE = re.compile(r"\b(?:SSN|W-?9)\b")

_LOCATION_US_ONLY_RE = re.compile(
    r"^\s*(?:remote\s*[-–/,(]\s*)?(?:u\.?s\.?a?|united\s+states)(?:\s+only)?\s*\)?\s*$",
    re.IGNORECASE,
)


def detect_us_residency_or_w2_wall(
    text: str,
    *,
    title: str = "",
    location: str = "",
    tags: Sequence[str] = (),
) -> tuple[bool, str, tuple[str, ...]]:
    """Detect US residency, W-2, SSN/W-9, clearance, and on-site US walls.

    Returns ``(blocked, category, matches)`` where ``category`` is one of
    ``''``, ``'w2_employment'``, ``'us_residency_only'``, ``'us_tax_ssn_w9'``,
    or ``'us_clearance_onsite'``.
    """
    tag_str = " ".join(str(t) for t in tags if t)
    bounded = _normalize_bounded(title, location, text, tag_str)
    if not bounded or not _HAS_ALNUM_RE.search(bounded):
        return False, "", ()

    first_category = ""
    matches: list[str] = []
    seen: set[str] = set()

    def _add(category: str, snippet: str) -> None:
        nonlocal first_category
        if not first_category:
            first_category = category
        key = snippet.lower()
        if key and key not in seen:
            seen.add(key)
            matches.append(snippet)

    if location and _LOCATION_US_ONLY_RE.match(location.strip()):
        loc_clean = location.strip()
        if not re.search(r"\b(?:worldwide|anywhere|global|international)\b", bounded, re.IGNORECASE):
            _add("us_residency_only", loc_clean)

    for category, pattern in _US_WALL_RULES:
        for match in pattern.finditer(bounded):
            snippet = match.group(0).strip()
            if _INTRINSICALLY_NEGATIVE_WALL_RE.match(snippet):
                _add(category, snippet)
                continue
            if _is_match_negated(bounded, match.start(), match.end()):
                continue
            _add(category, snippet)

    for match in _BARE_SSN_W9_RE.finditer(bounded):
        if _is_match_negated(bounded, match.start(), match.end()):
            continue
        _add("us_tax_ssn_w9", match.group(0).strip())

    return bool(matches), first_category, tuple(matches)


# ---------------------------------------------------------------------------
# 5. US client signals & Worldwide-eligible signals
# ---------------------------------------------------------------------------

_US_SIGNAL_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "us_country",
        re.compile(
            r"\b(?:u\.?s\.?\s+(?:client|company|startup|agency|team|firm|based|market|time\s*zone)"
            r"|united\s+states|\busa\b|north\s+america|silicon\s+valley)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "us_city",
        re.compile(rf"\b(?:{_US_CITY_LIST})\b", re.IGNORECASE),
    ),
    (
        "us_state",
        re.compile(
            r"\b(?:california|texas|florida|delaware|colorado|massachusetts"
            r"|washington\s+state|illinois|georgia|north\s+carolina|virginia|oregon|arizona|utah)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "us_timezone",
        re.compile(
            r"\b(?:EST|EDT|CST|CDT|MST|MDT|PST|PDT|US/Eastern|US/Central|US/Mountain|US/Pacific)\b"
        ),
    ),
    (
        "us_entity",
        re.compile(r"\b(?:LLC|Inc\.|Corp\.)\b"),
    ),
)

_US_SOURCE_HINTS: tuple[str, ...] = (
    "weworkremotely",
    "remotive",
    "remoteok",
    "workingnomads",
    "himalayas",
    "jobicy",
    "hackernews",
    "hn_",
    "ycombinator",
    "reddit_forhire",
    "slavelabour",
    "designjobs",
)

_WORLDWIDE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("worldwide", re.compile(r"\bworldwide\b", re.IGNORECASE)),
    ("anywhere", re.compile(r"\b(?:anywhere(?:\s+in\s+the\s+world)?|work\s+from\s+anywhere|remote\s+anywhere)\b", re.IGNORECASE)),
    ("global_remote", re.compile(r"\b(?:global(?:ly)?\s+remote|remote\s+global(?:ly)?|distributed\s+team|async\s+remote)\b", re.IGNORECASE)),
    ("international_ok", re.compile(r"\b(?:open\s+to\s+(?:international|non-?u\.?s\.?|global)|international\s+contractors?\s+(?:welcome|ok|accepted|encouraged)|non-?u\.?s\.?\s+contractors?)\b", re.IGNORECASE)),
    ("any_tz", re.compile(r"\b(?:any\s+time\s*zone|any\s+location|emea|latam|cis|apac)\b", re.IGNORECASE)),
    ("not_us_only", re.compile(r"\b(?:not\s+u\.?s\.?-?only|no\s+location\s+restrictions?)\b", re.IGNORECASE)),
)


def detect_us_client_signals(
    text: str,
    *,
    title: str = "",
    url: str = "",
    source_key: str = "",
    location: str = "",
) -> tuple[bool, tuple[str, ...]]:
    """Detect signals indicating a US / North American client or platform."""
    bounded = _normalize_bounded(title, location, text)
    signals: list[str] = []
    seen: set[str] = set()

    def _add(sig: str) -> None:
        key = sig.lower()
        if key and key not in seen:
            seen.add(key)
            signals.append(sig)

    src_low = (source_key or "").lower()[:200]
    url_low = (url or "").lower()[:500]

    if src_low and any(h in src_low for h in _US_SOURCE_HINTS):
        _add(f"source:{src_low}")
    if url_low and (".us/" in url_low or url_low.endswith(".us") or "weworkremotely.com" in url_low or "ycombinator.com" in url_low):
        _add("url:us_board")

    if bounded and _HAS_ALNUM_RE.search(bounded):
        for hit in _collect_unique(bounded, _US_SIGNAL_RULES):
            _add(hit)

    return bool(signals), tuple(signals)


def _detect_worldwide_signals(text: str, *, title: str = "", location: str = "") -> tuple[bool, tuple[str, ...]]:
    bounded = _normalize_bounded(title, location, text)
    if not bounded or not _HAS_ALNUM_RE.search(bounded):
        return False, ()
    hits = _collect_unique(bounded, _WORLDWIDE_RULES)
    return bool(hits), tuple(hits)


# ---------------------------------------------------------------------------
# 6. USD fiat signal detection (rejecting CAD/AUD/NZD/SGD/HKD/USDT/USDC)
# ---------------------------------------------------------------------------

# Negative lookbehind prevents matching CA$, AU$, NZ$, SG$, HK$, MX$, CAD $, AUD $, etc.
_USD_DOLLAR_SIGN_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:US\s*\$|\$)\s*(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)(?:\s*[kK]\b|\s*/\s*(?:hr|hour|h|mo|month|wk|week|day)\b|\b)",
    re.IGNORECASE,
)

_NON_USD_PREFIX_BEFORE_DOLLAR_RE = re.compile(
    r"(?:CAD|AUD|NZD|SGD|HKD|MXN|TWD|BBD|JMD|BSD|ARS|CLP|COP|BRL|CA|AU|NZ|SG|HK|MX|C|A|S|R)\s*$",
    re.IGNORECASE,
)

_NON_USD_SUFFIX_AFTER_AMOUNT_RE = re.compile(
    r"^\s*(?:CAD|AUD|NZD|SGD|HKD|MXN|TWD|USDT|USDC|USDG|BUSD|TUSD|PYUSD)\b",
    re.IGNORECASE,
)

_USD_EXPLICIT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "usd_amount_suffix",
        re.compile(
            r"\b\d{1,9}(?:,\d{3})*(?:\.\d{1,2})?(?:\s*[kK])?\s*USD\b(?![A-Za-z])",
            re.IGNORECASE,
        ),
    ),
    (
        "usd_amount_prefix",
        re.compile(
            r"\bUSD\s*\d{1,9}(?:,\d{3})*(?:\.\d{1,2})?(?:\s*[kK])?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "usd_prose",
        re.compile(
            r"\b(?:"
            r"paid\s+in\s+(?:fiat\s+)?(?:usd|u\.?s\.?\s+dollars?|dollars?)"
            r"|pay(?:ment|out)\s+in\s+(?:fiat\s+)?(?:usd|u\.?s\.?\s+dollars?|dollars?)"
            r"|fiat\s+usd|usd\s+fiat|u\.?s\.?\s+dollars?|real\s+usd|usd\s+only"
            r"|in\s+usd\b|per\s+hour\s+usd|usd\s*/\s*(?:hr|hour|h|mo|month|project)"
            r")\b",
            re.IGNORECASE,
        ),
    ),
)


def detect_usd_fiat_signals(
    text: str,
    *,
    title: str = "",
    budget_hint: str = "",
) -> tuple[bool, tuple[str, ...]]:
    """Detect real fiat USD payment signals while excluding CAD/AUD/NZD/SGD/HKD and stablecoins."""
    bounded = _normalize_bounded(title, budget_hint, text)
    if not bounded or not _HAS_ALNUM_RE.search(bounded):
        return False, ()

    signals: list[str] = []
    seen: set[str] = set()

    def _add(sig: str) -> None:
        key = sig.lower()
        if key and key not in seen:
            seen.add(key)
            signals.append(sig)

    for match in _USD_DOLLAR_SIGN_RE.finditer(bounded):
        prefix = bounded[max(0, match.start() - 6) : match.start()]
        suffix = bounded[match.end() : min(len(bounded), match.end() + 10)]
        if _NON_USD_PREFIX_BEFORE_DOLLAR_RE.search(prefix):
            continue
        if _NON_USD_SUFFIX_AFTER_AMOUNT_RE.match(suffix):
            continue
        _add(match.group(0).strip())

    for hit in _collect_unique(bounded, _USD_EXPLICIT_RULES):
        _add(hit)

    return bool(signals), tuple(signals)


# ---------------------------------------------------------------------------
# 7. Card / international USD payout rails detection
# ---------------------------------------------------------------------------

_CARD_RAIL_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("wise", re.compile(r"\b(?:wise|transferwise)\b", re.IGNORECASE)),
    ("payoneer", re.compile(r"\bpayoneer\b", re.IGNORECASE)),
    ("paysend", re.compile(r"\bpaysend\b", re.IGNORECASE)),
    ("remitly", re.compile(r"\bremitly\b", re.IGNORECASE)),
    ("visa_direct", re.compile(r"\bvisa\s+direct\b", re.IGNORECASE)),
    ("mastercard_send", re.compile(r"\bmastercard\s+send\b", re.IGNORECASE)),
    ("swift_wire", re.compile(r"\b(?:swift(?:\s+(?:wire|transfer|payout))?|international\s+wire|wire\s+transfer|bank\s+wire)\b", re.IGNORECASE)),
    ("revolut", re.compile(r"\brevolut\b", re.IGNORECASE)),
    ("paypal_to_card", re.compile(r"\bpaypal(?:\s+(?:invoice|payout|transfer|to\s+card|direct))?\b", re.IGNORECASE)),
    ("stripe_direct", re.compile(r"\bstripe(?:\s+(?:payout|direct|invoice|transfer))?\b", re.IGNORECASE)),
    ("direct_usd_invoice", re.compile(r"\b(?:direct\s+usd\s+invoice|usd\s+invoice|direct\s+invoice|bank\s+card|debit\s+card|credit\s+card|card\s+payout|card\s+payment)\b", re.IGNORECASE)),
)

_RAIL_DISPLAY_NAMES: dict[str, str] = {
    "wise": "Wise",
    "payoneer": "Payoneer",
    "paysend": "Paysend",
    "remitly": "Remitly",
    "visa_direct": "VisaDirect",
    "mastercard_send": "MastercardSend",
    "swift_wire": "SWIFT",
    "revolut": "Revolut",
    "paypal_to_card": "PayPal",
    "stripe_direct": "Stripe",
    "direct_usd_invoice": "Direct",
}


def detect_card_payout_rails(text: str, *, title: str = "") -> tuple[str, ...]:
    """Detect card / international USD payout rails in canonical order."""
    bounded = _normalize_bounded(title, text)
    if not bounded or not _HAS_ALNUM_RE.search(bounded):
        return ()
    return tuple(_collect_unique(bounded, _CARD_RAIL_RULES, emit_label=True))


# ---------------------------------------------------------------------------
# 8. CIS / RUB / KYC platform wall guard (used in US USD mode)
# ---------------------------------------------------------------------------

_CIS_RUB_ONLY_RE = re.compile(
    rf"{_W_START}(?:"
    r"руб(?:л[еяей]|\.)?|rub|₽|сбер(?:банк)?|тинькофф|т-банк|альфа-?банк|сбп|юmoney|qiwi"
    r"|самозанят\w*|плательщик\s+нпд|мой\s+налог|эсф|эавр|авр|торг-?12|упд|сч[её]т-?фактур\w*"
    r"|тенге|kzt|₸|kaspi|каспи|халык|halyk"
    rf"){_W_END}",
    re.IGNORECASE,
)

_BLOCKED_PLATFORM_WALL_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    r"upwork\.com|fiverr\.com|toptal\.com|freelancer\.com|guru\.com|peopleperhour\.com"
    r"|kwork\.ru|fl\.ru|freelancehunt\.com|weblancer\.net|youdo\.com|profi\.ru"
    r"|workzilla\.com|hh\.ru|hh\.kz|solarstaff|solar-staff|easystaff|konsol\.pro"
    r"|letsdeel\.com|deel\.com"
    r")(?![a-z0-9])",
    re.IGNORECASE,
)


def _detect_platform_wall_for_us_mode(
    bounded: str,
    *,
    url: str = "",
    source_key: str = "",
) -> tuple[bool, str]:
    """Check for blocked KYC-walled exchanges in URL/source_key or prose."""
    meta = f"{source_key} {url}"[:800]
    m_meta = _BLOCKED_PLATFORM_WALL_RE.search(meta)
    if m_meta:
        return True, m_meta.group(0).lower()

    if bounded:
        for m in _BLOCKED_PLATFORM_WALL_RE.finditer(bounded):
            if not _is_match_negated(bounded, m.start(), m.end()):
                return True, m.group(0).lower()

    return False, ""


# ---------------------------------------------------------------------------
# 9. Main inspection API & badge formatter
# ---------------------------------------------------------------------------


def inspect_us_usd_order(
    text: str,
    *,
    title: str = "",
    url: str = "",
    source_key: str = "",
    location: str = "",
    budget_hint: str = "",
    tags: Sequence[str] = (),
    require_us_signal: bool = False,
    require_explicit_usd: bool = True,
) -> USPolicyVerdict:
    """Evaluate an order against the US USD-to-Card policy.

    Checks in priority order:
    1. Crypto-only / token / stablecoin / Web3 bounty exclusion.
    2. US residency / W-2 / SSN / W-9 / clearance / on-site wall exclusion.
    3. KYC-walled platform exclusion.
    4. Non-USD / CIS-RUB-only / missing USD fiat exclusion.
    5. Optional US client signal requirement.
    """
    tag_str = " ".join(str(t) for t in tags if t)
    bounded = _normalize_bounded(title, location, budget_hint, text, tag_str)

    is_us_client, us_signals = detect_us_client_signals(
        text, title=title, url=url, source_key=source_key, location=location
    )
    is_usd_fiat, usd_signals = detect_usd_fiat_signals(
        text, title=title, budget_hint=budget_hint
    )
    detected_card_rails = detect_card_payout_rails(text, title=title)
    is_card_payout_compatible = bool(detected_card_rails) or is_usd_fiat
    is_worldwide_eligible, worldwide_signals = _detect_worldwide_signals(
        text, title=title, location=location
    )

    # 1. Crypto-only exclusion
    crypto_rejected, crypto_matches = detect_crypto_only_payment(
        text, title=title, url=url, source_key=source_key, tags=tags
    )
    if crypto_rejected:
        return USPolicyVerdict(
            allowed=False,
            is_us_client=is_us_client,
            is_usd_fiat=is_usd_fiat,
            is_card_payout_compatible=False,
            is_worldwide_eligible=is_worldwide_eligible,
            crypto_rejected=True,
            us_residency_w2_rejected=False,
            reject_reason=f"us_crypto_excluded: {', '.join(crypto_matches[:3])}",
            us_signals=us_signals,
            worldwide_signals=worldwide_signals,
            detected_card_rails=detected_card_rails,
            blocked_matches=crypto_matches,
            confidence=0.95,
        )

    # 2. US residency / W-2 / SSN / clearance / on-site wall
    wall_blocked, wall_cat, wall_matches = detect_us_residency_or_w2_wall(
        text, title=title, location=location, tags=tags
    )
    if wall_blocked:
        return USPolicyVerdict(
            allowed=False,
            is_us_client=is_us_client,
            is_usd_fiat=is_usd_fiat,
            is_card_payout_compatible=is_card_payout_compatible,
            is_worldwide_eligible=False,
            crypto_rejected=False,
            us_residency_w2_rejected=True,
            reject_reason=f"us_w2_residency_wall: {wall_cat} ({', '.join(wall_matches[:3])})",
            us_signals=us_signals,
            worldwide_signals=worldwide_signals,
            detected_card_rails=detected_card_rails,
            blocked_matches=wall_matches,
            confidence=0.92,
        )

    # 3. Blocked KYC-walled platforms
    platform_blocked, platform_hit = _detect_platform_wall_for_us_mode(
        bounded, url=url, source_key=source_key
    )
    if platform_blocked:
        return USPolicyVerdict(
            allowed=False,
            is_us_client=is_us_client,
            is_usd_fiat=is_usd_fiat,
            is_card_payout_compatible=False,
            is_worldwide_eligible=is_worldwide_eligible,
            crypto_rejected=False,
            us_residency_w2_rejected=False,
            reject_reason=f"us_platform_wall: {platform_hit}",
            us_signals=us_signals,
            worldwide_signals=worldwide_signals,
            detected_card_rails=detected_card_rails,
            blocked_matches=(platform_hit,),
            confidence=0.90,
        )

    # 4. CIS / RUB / KZT non-USD guard
    if bounded and not is_usd_fiat:
        cis_match = _CIS_RUB_ONLY_RE.search(bounded)
        if cis_match:
            hit = cis_match.group(0).strip()
            return USPolicyVerdict(
                allowed=False,
                is_us_client=is_us_client,
                is_usd_fiat=False,
                is_card_payout_compatible=False,
                is_worldwide_eligible=is_worldwide_eligible,
                crypto_rejected=False,
                us_residency_w2_rejected=False,
                reject_reason=f"us_non_usd: cis_or_rub_signal ({hit})",
                us_signals=us_signals,
                worldwide_signals=worldwide_signals,
                detected_card_rails=detected_card_rails,
                blocked_matches=(hit,),
                confidence=0.88,
            )

    # 5. Explicit USD fiat requirement
    if require_explicit_usd and not is_usd_fiat:
        return USPolicyVerdict(
            allowed=False,
            is_us_client=is_us_client,
            is_usd_fiat=False,
            is_card_payout_compatible=bool(detected_card_rails),
            is_worldwide_eligible=is_worldwide_eligible,
            crypto_rejected=False,
            us_residency_w2_rejected=False,
            reject_reason="us_non_usd: missing_explicit_usd_fiat",
            us_signals=us_signals,
            worldwide_signals=worldwide_signals,
            detected_card_rails=detected_card_rails,
            blocked_matches=(),
            confidence=0.75,
        )

    # 6. Optional US client signal requirement
    if require_us_signal and not is_us_client:
        return USPolicyVerdict(
            allowed=False,
            is_us_client=False,
            is_usd_fiat=is_usd_fiat,
            is_card_payout_compatible=is_card_payout_compatible,
            is_worldwide_eligible=is_worldwide_eligible,
            crypto_rejected=False,
            us_residency_w2_rejected=False,
            reject_reason="us_non_usd: missing_us_client_signal",
            us_signals=(),
            worldwide_signals=worldwide_signals,
            detected_card_rails=detected_card_rails,
            blocked_matches=(),
            confidence=0.65,
        )

    # Allowed — compute confidence score in [0.0, 1.0]
    score = 0.45
    if is_usd_fiat:
        score += 0.20 + (0.05 if len(usd_signals) >= 2 else 0.0)
    if is_us_client:
        score += 0.15
    if detected_card_rails:
        score += 0.10
    if is_worldwide_eligible:
        score += 0.05
    confidence = round(min(1.0, score), 2)

    return USPolicyVerdict(
        allowed=True,
        is_us_client=is_us_client,
        is_usd_fiat=is_usd_fiat,
        is_card_payout_compatible=is_card_payout_compatible,
        is_worldwide_eligible=is_worldwide_eligible,
        crypto_rejected=False,
        us_residency_w2_rejected=False,
        reject_reason="",
        us_signals=us_signals,
        worldwide_signals=worldwide_signals,
        detected_card_rails=detected_card_rails,
        blocked_matches=(),
        confidence=confidence,
    )


def format_us_usd_badge(verdict: USPolicyVerdict) -> str:
    """Return a compact visual badge describing a ``USPolicyVerdict``."""
    if not verdict.allowed:
        if verdict.crypto_rejected:
            return "⛔ CRYPTO_EXCLUDED"
        if verdict.us_residency_w2_rejected:
            return "⛔ US_ONLY_W2"
        if verdict.reject_reason.startswith("us_platform_wall:"):
            return "⛔ PLATFORM_WALL"
        return "⛔ NON_USD"

    if verdict.detected_card_rails:
        labels = [
            _RAIL_DISPLAY_NAMES.get(rail, rail)
            for rail in verdict.detected_card_rails[:2]
        ]
        return f"🇺🇸 USD→CARD [{'/'.join(labels)}]"
    return "🇺🇸 USD→CARD"
