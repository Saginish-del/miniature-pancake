"""ReDoS-safe US USD compensation parser and normalizer.

Extracts, normalizes, and tiers remote freelance/contract rates expressed in
REAL FIAT USD while strictly rejecting non-USD dollar currencies (CAD, AUD,
NZD, SGD, HKD, MXN, etc.), stablecoins/crypto units (USDC, USDT, DAI, etc.),
and unpaid/equity-only/commission-only traps.

Zero third-party dependencies (Python stdlib only). All scans are bounded
linearly to ``6000`` characters with bounded ``\\d{1,9}`` quantifiers and no
nested quantifiers so even 100KB pathological inputs finish in < 3ms.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

__all__ = [
    "USRateInsight",
    "parse_us_rate",
    "format_us_rate_badge",
]

# ---------------------------------------------------------------------------
# 0. Bounds and constants
# ---------------------------------------------------------------------------

_MAX_SCAN_CHARS = 6000
_HOURS_PER_DAY = 8.0
_HOURS_PER_WEEK = 40.0
_HOURS_PER_MONTH = 160.0
_HOURS_PER_YEAR = 2000.0
_DAYS_PER_MONTH = 20.0

_WHITESPACE_RE = re.compile(r"[ \t\r\f\v]{2,}")
_CLAUSE_BREAK_RE = re.compile(r"[.;!?\n\r()]")

# ---------------------------------------------------------------------------
# 1. Public dataclass
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class USRateInsight:
    """Immutable normalized view of a US USD compensation snippet."""

    has_usd_rate: bool
    raw_snippet: str
    billing_type: str  # 'hourly' | 'daily' | 'fixed' | 'monthly' | 'annual' | 'unknown'
    min_usd: float | None
    max_usd: float | None
    effective_hourly_usd: float | None
    estimated_project_usd: float | None
    monthly_equivalent_usd: float | None
    rate_tier: str  # 'lowball' | 'fair' | 'strong' | 'premium' | 'unpaid_trap' | 'unknown'
    is_unpaid_or_equity_only: bool
    is_lowball: bool
    currency_warning: str


# ---------------------------------------------------------------------------
# 2. Negation & unpaid / equity-only trap detection
# ---------------------------------------------------------------------------

_NEG_BEFORE_RE = re.compile(
    r"(?<![a-z])(?:no|not|non|never|without|zero|avoid|skip|unlike)(?![a-z])",
    re.IGNORECASE,
)

_UNPAID_TRAP_RE = re.compile(
    r"\b(?:"
    r"unpaid(?:\s+internship|\s+role|\s+position|\s+trial|\s+test|\s+project|\s+work)?"
    r"|equity[\s-]only|only\s+equity|free\s+work\s+for\s+equity"
    r"|no\s+salary|share\s+of\s+future\s+revenue"
    r"|commission[\s-]only|only\s+commission"
    r"|rev(?:enue)?[\s-]share[\s-]only|only\s+rev(?:enue)?[\s-]share"
    r"|for\s+exposure|exposure\s+only"
    r"|volunteer(?:\s+role|\s+position|\s+basis|\s+work)?"
    r")\b",
    re.IGNORECASE,
)


def _detect_unpaid_trap(text: str) -> tuple[bool, str]:
    for match in _UNPAID_TRAP_RE.finditer(text):
        raw_before = text[max(0, match.start() - 28) : match.start()]
        before_clause = _CLAUSE_BREAK_RE.split(raw_before)[-1]
        if _NEG_BEFORE_RE.search(before_clause):
            continue
        return True, match.group(0).strip()
    return False, ""


# ---------------------------------------------------------------------------
# 3. Non-USD currency & crypto unit detection
# ---------------------------------------------------------------------------

_NON_USD_PREFIX_CODE_MAP: dict[str, str] = {
    "CAD": "CAD",
    "CA": "CAD",
    "C": "CAD",
    "AUD": "AUD",
    "AU": "AUD",
    "A": "AUD",
    "NZD": "NZD",
    "NZ": "NZD",
    "SGD": "SGD",
    "SG": "SGD",
    "S": "SGD",
    "HKD": "HKD",
    "HK": "HKD",
    "MXN": "MXN",
    "MX": "MXN",
    "TWD": "TWD",
    "BRL": "BRL",
    "R": "BRL",
    "ARS": "ARS",
    "CLP": "CLP",
    "COP": "COP",
    "BBD": "BBD",
    "JMD": "JMD",
    "BSD": "BSD",
}

_NON_USD_PREFIX_RE = re.compile(
    r"(?:^|[^A-Za-z])(CAD|AUD|NZD|SGD|HKD|MXN|TWD|BRL|ARS|CLP|COP|BBD|JMD|BSD|CA|AU|NZ|SG|HK|MX|[CASR])\s*$",
    re.IGNORECASE,
)

_NON_USD_SUFFIX_RE = re.compile(
    r"^\s*(CAD|AUD|NZD|SGD|HKD|MXN|TWD|BRL|ARS|CLP|COP|BBD|JMD|BSD)\b",
    re.IGNORECASE,
)

_CRYPTO_SUFFIX_RE = re.compile(
    r"^\s*(USDC|USDT|USDG|BUSD|TUSD|PYUSD|USDE|DAI|BTC|ETH|SOL|TON)\b",
    re.IGNORECASE,
)

_STANDALONE_NON_USD_RE = re.compile(
    r"\b(?:CAD|AUD|NZD|SGD|HKD|MXN|TWD)\s*\$?\s*\d{1,9}(?:,\d{3}){0,3}(?:\.\d{1,2})?"
    r"|\b\d{1,9}(?:,\d{3}){0,3}(?:\.\d{1,2})?\s*[kK]?\s*(CAD|AUD|NZD|SGD|HKD|MXN|TWD)\b",
    re.IGNORECASE,
)

_STANDALONE_CRYPTO_AMOUNT_RE = re.compile(
    r"\b\d{1,9}(?:,\d{3}){0,3}(?:\.\d{1,4})?\s*[kK]?\s*(?:USDC|USDT|USDG|BUSD|TUSD|PYUSD|USDE|DAI)\b",
    re.IGNORECASE,
)

_SCALE_LETTER_AFTER_RE = re.compile(r"^[mMbB](?![a-zA-Z])")

# ---------------------------------------------------------------------------
# 4. Bounded USD rate extraction regexes
# ---------------------------------------------------------------------------

_NUM = r"\d{1,9}(?:,\d{3}){0,3}(?:\.\d{1,2})?"
_SCALE = r"([kK]?)"
_SEP = r"\s*(?:[-–—]|to)\s*"
_UNIT_SUFFIX = (
    r"(?:\s*(?:/\s*(?:hr|hour|h|day|d|mo|month|mth|yr|year|annum|wk|week)"
    r"|per\s+(?:hour|hr|day|month|year|project|week)"
    r"|an\s+hour|a\s+(?:day|month|year|week)"
    r"|hourly|daily|monthly|annual(?:ly)?|yearly"
    r"|fixed(?:[\s-]price)?|flat(?:\s+rate)?|one[\s-]time"
    r"|p\.a\.))?"
)

# Matches:
#   $50-$85/hr, $2.5k - $4k, $4k-$6k/mo, $120k-$150k/yr, $90,000 - $130,000 USD
#   US$60/h, $400/day, $3,500 fixed
_DOLLAR_RATE_RE = re.compile(
    rf"(?<![A-Za-z0-9])(US\s*\$|\$)\s*({_NUM})\s*{_SCALE}"
    rf"(?:{_SEP}(?:US\s*\$|\$)?\s*({_NUM})\s*{_SCALE})?"
    rf"(?:\s*(USD))?"
    rf"{_UNIT_SUFFIX}",
    re.IGNORECASE,
)

# Matches:
#   USD 75 per hour, USD 2000-3500, USD 50/hr
_USD_PREFIX_RATE_RE = re.compile(
    rf"(?<![A-Za-z])USD\s+({_NUM})\s*{_SCALE}"
    rf"(?:{_SEP}(?:USD\s+|\$)?({_NUM})\s*{_SCALE})?"
    rf"{_UNIT_SUFFIX}",
    re.IGNORECASE,
)

# Matches:
#   75 USD/hr, 50-85 USD per hour, 90,000 - 130,000 USD
_USD_SUFFIX_RATE_RE = re.compile(
    rf"(?<![A-Za-z0-9$])({_NUM})\s*{_SCALE}"
    rf"(?:{_SEP}({_NUM})\s*{_SCALE})?"
    rf"\s*USD(?![A-Za-z])"
    rf"{_UNIT_SUFFIX}",
    re.IGNORECASE,
)

_BILLING_HOURLY_RE = re.compile(
    r"(?:/\s*(?:hr|hour|h)\b|\bper\s+(?:hour|hr)\b|\ban\s+hour\b|\bhourly\b)",
    re.IGNORECASE,
)
_BILLING_DAILY_RE = re.compile(
    r"(?:/\s*(?:day|d)\b|\bper\s+day\b|\ba\s+day\b|\bdaily\b)",
    re.IGNORECASE,
)
_BILLING_MONTHLY_RE = re.compile(
    r"(?:/\s*(?:mo|month|mth)\b|\bper\s+month\b|\ba\s+month\b|\bmonthly\b|\bretainer\b)",
    re.IGNORECASE,
)
_BILLING_ANNUAL_RE = re.compile(
    r"(?:/\s*(?:yr|year|annum)\b|\bper\s+year\b|\ba\s+year\b|\bannual(?:ly)?\b|\byearly\b|\bsalary\b|\bp\.a\.)",
    re.IGNORECASE,
)
_BILLING_FIXED_RE = re.compile(
    r"\b(?:fixed(?:[\s-]price)?|flat(?:\s+rate)?|one[\s-]time|per\s+project|total\s+budget|project\s+budget|bounty)\b",
    re.IGNORECASE,
)

_DURATION_RE = re.compile(
    r"\b(\d{1,3}(?:\.\d{1,2})?)\s*(hours?|hrs?|days?|weeks?|wks?|months?|mos?)\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# 5. Internal helpers
# ---------------------------------------------------------------------------


def _normalize_text(*parts: str) -> str:
    joined = "\n".join(p for p in parts if p)
    if not joined:
        return ""
    if len(joined) > _MAX_SCAN_CHARS * 2:
        joined = joined[: _MAX_SCAN_CHARS * 2]
    return _WHITESPACE_RE.sub(" ", joined)[:_MAX_SCAN_CHARS]


def _to_amount(num_str: str, scale: str) -> float:
    val = float(num_str.replace(",", ""))
    if scale and scale.lower() == "k":
        val *= 1000.0
    return val


def _infer_billing_type(
    snippet: str,
    after_context: str,
    max_usd: float,
) -> str:
    combined = f"{snippet} {after_context[:28]}"
    if _BILLING_HOURLY_RE.search(combined):
        return "hourly"
    if _BILLING_DAILY_RE.search(combined):
        return "daily"
    if _BILLING_MONTHLY_RE.search(combined):
        return "monthly"
    if _BILLING_ANNUAL_RE.search(combined):
        return "annual"
    if _BILLING_FIXED_RE.search(combined):
        return "fixed"
    if max_usd >= 35000.0:
        return "annual"
    return "fixed"


def _estimate_duration_hours(text: str) -> float | None:
    match = _DURATION_RE.search(text)
    if not match:
        return None
    qty = float(match.group(1))
    if qty <= 0:
        return None
    unit = match.group(2).lower()
    if unit.startswith("h"):
        return qty
    if unit.startswith("d"):
        return qty * _HOURS_PER_DAY
    if unit.startswith("w"):
        return qty * _HOURS_PER_WEEK
    if unit.startswith("m"):
        return qty * _HOURS_PER_MONTH
    return None


def _compute_equivalents(
    billing_type: str,
    min_usd: float,
    max_usd: float,
    full_text: str,
) -> tuple[float | None, float | None, float | None]:
    mid = (min_usd + max_usd) / 2.0
    if billing_type == "hourly":
        return (
            round(mid, 2),
            round(mid * _HOURS_PER_WEEK, 2),
            round(mid * _HOURS_PER_MONTH, 2),
        )
    if billing_type == "daily":
        eff_hr = mid / _HOURS_PER_DAY
        return (
            round(eff_hr, 2),
            round(eff_hr * _HOURS_PER_WEEK, 2),
            round(mid * _DAYS_PER_MONTH, 2),
        )
    if billing_type == "monthly":
        eff_hr = mid / _HOURS_PER_MONTH
        return (
            round(eff_hr, 2),
            round(mid, 2),
            round(mid, 2),
        )
    if billing_type == "annual":
        eff_hr = mid / _HOURS_PER_YEAR
        monthly = mid / 12.0
        return (
            round(eff_hr, 2),
            round(monthly, 2),
            round(monthly, 2),
        )
    if billing_type == "fixed":
        dur_hours = _estimate_duration_hours(full_text)
        eff_hr = round(mid / dur_hours, 2) if dur_hours else None
        return (eff_hr, round(mid, 2), None)
    return (None, None, None)


def _classify_tier(
    billing_type: str,
    min_usd: float,
    max_usd: float,
    effective_hourly_usd: float | None,
    monthly_equivalent_usd: float | None,
) -> tuple[str, bool]:
    mid = (min_usd + max_usd) / 2.0

    if billing_type == "fixed":
        if mid < 150.0:
            return "lowball", True
        if mid < 1000.0:
            return "fair", False
        if mid < 3000.0:
            return "strong", False
        return "premium", False

    if billing_type in ("monthly", "annual"):
        if monthly_equivalent_usd is not None and monthly_equivalent_usd >= 8000.0:
            return "premium", False
        if effective_hourly_usd is not None:
            if effective_hourly_usd < 20.0:
                return "lowball", True
            if effective_hourly_usd < 45.0:
                return "fair", False
            if effective_hourly_usd < 90.0:
                return "strong", False
            return "premium", False

    if billing_type in ("hourly", "daily") and effective_hourly_usd is not None:
        if effective_hourly_usd < 20.0:
            return "lowball", True
        if effective_hourly_usd < 45.0:
            return "fair", False
        if effective_hourly_usd < 90.0:
            return "strong", False
        return "premium", False

    return "unknown", False


def _scan_currency_warnings(text: str) -> str:
    if _STANDALONE_CRYPTO_AMOUNT_RE.search(text):
        return "crypto_unit_ignored"
    match = _STANDALONE_NON_USD_RE.search(text)
    if match:
        code = match.group(1)
        if not code:
            lead = re.match(r"\s*(CAD|AUD|NZD|SGD|HKD|MXN|TWD)", match.group(0), re.IGNORECASE)
            code = lead.group(1) if lead else "OTHER"
        return f"non_usd_currency:{code.upper()}"
    return ""


def _check_match_currency_block(
    text: str,
    start: int,
    end: int,
    is_dollar_sign: bool,
) -> str:
    """Return a warning string if match is non-USD currency or crypto unit."""
    suffix = text[end : min(len(text), end + 12)]
    if _CRYPTO_SUFFIX_RE.match(suffix):
        return "crypto_unit_ignored"
    non_usd_suf = _NON_USD_SUFFIX_RE.match(suffix)
    if non_usd_suf:
        return f"non_usd_currency:{non_usd_suf.group(1).upper()}"
    if is_dollar_sign:
        prefix = text[max(0, start - 8) : start]
        non_usd_pre = _NON_USD_PREFIX_RE.search(prefix)
        if non_usd_pre:
            raw_code = non_usd_pre.group(1).upper()
            canonical = _NON_USD_PREFIX_CODE_MAP.get(raw_code, raw_code)
            return f"non_usd_currency:{canonical}"
    return ""


def _extract_best_usd_match(
    text: str,
) -> tuple[tuple[str, str, float, float] | None, str]:
    """Return ``((snippet, billing_type, min_usd, max_usd), warning)``."""
    warning = ""
    candidates: list[tuple[int, int, str, str, float, float]] = []

    def _consider(
        priority: int,
        match: re.Match[str],
        min_val: float,
        max_val: float,
        is_dollar: bool,
        has_scale_or_unit_end: int,
    ) -> None:
        nonlocal warning
        after_num = text[has_scale_or_unit_end : min(len(text), has_scale_or_unit_end + 4)]
        if _SCALE_LETTER_AFTER_RE.match(after_num):
            return
        blocked = _check_match_currency_block(text, match.start(), match.end(), is_dollar)
        if blocked:
            if not warning:
                warning = blocked
            return
        # Also check directly after the last numeric token for crypto/non-USD unit
        if has_scale_or_unit_end != match.end():
            blocked_num = _check_match_currency_block(
                text, match.start(), has_scale_or_unit_end, False
            )
            if blocked_num:
                if not warning:
                    warning = blocked_num
                return
        if max_val <= 0:
            return
        if min_val > max_val:
            min_val, max_val = max_val, min_val
        snippet = match.group(0).strip()
        after_ctx = text[match.end() : min(len(text), match.end() + 32)]
        billing = _infer_billing_type(snippet, after_ctx, max_val)
        # Prefer explicit billing units over implicit 'fixed'
        score = priority + (2 if billing != "fixed" or _BILLING_FIXED_RE.search(snippet) else 0)
        candidates.append((score, -match.start(), snippet, billing, min_val, max_val))

    for m in _DOLLAR_RATE_RE.finditer(text):
        # Skip if prefix is explicitly 'US$' so non-USD check doesn't misfire on 'US'
        is_us_prefix = m.group(1).upper().startswith("US")
        val1 = _to_amount(m.group(2), m.group(3))
        has_range = m.group(4) is not None
        val2 = _to_amount(m.group(4), m.group(5)) if has_range else val1
        num_end = m.end(5) if has_range else m.end(3)
        _consider(2, m, val1, val2, not is_us_prefix, num_end)

    for m in _USD_PREFIX_RATE_RE.finditer(text):
        val1 = _to_amount(m.group(1), m.group(2))
        has_range = m.group(3) is not None
        val2 = _to_amount(m.group(3), m.group(4)) if has_range else val1
        num_end = m.end(4) if has_range else m.end(2)
        _consider(3, m, val1, val2, False, num_end)

    for m in _USD_SUFFIX_RATE_RE.finditer(text):
        val1 = _to_amount(m.group(1), m.group(2))
        has_range = m.group(3) is not None
        val2 = _to_amount(m.group(3), m.group(4)) if has_range else val1
        num_end = m.end(4) if has_range else m.end(2)
        _consider(3, m, val1, val2, False, num_end)

    if not candidates:
        if not warning:
            warning = _scan_currency_warnings(text)
        return None, warning

    # Pick highest priority, then earliest occurrence.
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    _, _, snippet, billing, min_val, max_val = candidates[0]
    return (snippet, billing, min_val, max_val), warning


# ---------------------------------------------------------------------------
# 6. Public API
# ---------------------------------------------------------------------------


def parse_us_rate(
    text: str,
    *,
    title: str = "",
    budget_hint: str = "",
) -> USRateInsight:
    """Parse and normalize a US fiat USD compensation rate from order text."""
    bounded = _normalize_text(budget_hint, title, text)
    if not bounded:
        return USRateInsight(
            has_usd_rate=False,
            raw_snippet="",
            billing_type="unknown",
            min_usd=None,
            max_usd=None,
            effective_hourly_usd=None,
            estimated_project_usd=None,
            monthly_equivalent_usd=None,
            rate_tier="unknown",
            is_unpaid_or_equity_only=False,
            is_lowball=False,
            currency_warning="",
        )

    is_unpaid, unpaid_snippet = _detect_unpaid_trap(bounded)

    # Prefer budget_hint alone first when it yields a clean USD rate.
    parsed: tuple[str, str, float, float] | None = None
    warning = ""
    if budget_hint and budget_hint.strip():
        hint_bounded = _normalize_text(budget_hint)
        parsed, warning = _extract_best_usd_match(hint_bounded)

    if parsed is None:
        parsed, full_warning = _extract_best_usd_match(bounded)
        if not warning:
            warning = full_warning

    if parsed is None:
        if is_unpaid:
            return USRateInsight(
                has_usd_rate=False,
                raw_snippet=unpaid_snippet,
                billing_type="unknown",
                min_usd=None,
                max_usd=None,
                effective_hourly_usd=None,
                estimated_project_usd=None,
                monthly_equivalent_usd=None,
                rate_tier="unpaid_trap",
                is_unpaid_or_equity_only=True,
                is_lowball=False,
                currency_warning=warning,
            )
        return USRateInsight(
            has_usd_rate=False,
            raw_snippet="",
            billing_type="unknown",
            min_usd=None,
            max_usd=None,
            effective_hourly_usd=None,
            estimated_project_usd=None,
            monthly_equivalent_usd=None,
            rate_tier="unknown",
            is_unpaid_or_equity_only=False,
            is_lowball=False,
            currency_warning=warning,
        )

    snippet, billing_type, min_usd, max_usd = parsed
    eff_hr, est_proj, monthly_eq = _compute_equivalents(
        billing_type, min_usd, max_usd, bounded
    )
    tier, is_lowball = _classify_tier(
        billing_type, min_usd, max_usd, eff_hr, monthly_eq
    )

    if is_unpaid and billing_type == "unknown":
        tier = "unpaid_trap"

    return USRateInsight(
        has_usd_rate=True,
        raw_snippet=snippet,
        billing_type=billing_type,
        min_usd=round(min_usd, 2),
        max_usd=round(max_usd, 2),
        effective_hourly_usd=eff_hr,
        estimated_project_usd=est_proj,
        monthly_equivalent_usd=monthly_eq,
        rate_tier=tier,
        is_unpaid_or_equity_only=is_unpaid,
        is_lowball=is_lowball,
        currency_warning=warning,
    )


def _format_usd_compact(value: float) -> str:
    if value >= 1000.0:
        k = value / 1000.0
        if k.is_integer():
            return f"${int(k)}k"
        return f"${k:.1f}k"
    if value.is_integer():
        return f"${int(value)}"
    return f"${value:.2f}"


def format_us_rate_badge(insight: USRateInsight) -> str:
    """Return a compact visual badge summarizing a ``USRateInsight``."""
    if insight.is_unpaid_or_equity_only and not insight.has_usd_rate:
        return "⛔ UNPAID/EQUITY"
    if not insight.has_usd_rate:
        if insight.currency_warning:
            return f"⚠️ {insight.currency_warning}"
        return "USD: —"

    unit_map = {
        "hourly": "/hr",
        "daily": "/day",
        "monthly": "/mo",
        "annual": "/yr",
        "fixed": " fixed",
        "unknown": "",
    }
    tier_icon = {
        "premium": "💎",
        "strong": "🟢",
        "fair": "🟡",
        "lowball": "🟠",
        "unpaid_trap": "⛔",
        "unknown": "💵",
    }.get(insight.rate_tier, "💵")

    if insight.min_usd is not None and insight.max_usd is not None:
        lo = _format_usd_compact(insight.min_usd)
        hi = _format_usd_compact(insight.max_usd)
        amt = lo if insight.min_usd == insight.max_usd else f"{lo}-{hi}"
    else:
        amt = insight.raw_snippet or "USD"

    suffix = unit_map.get(insight.billing_type, "")
    return f"{tier_icon} {amt}{suffix} [{insight.rate_tier}]"
