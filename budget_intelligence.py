"""Multi-currency Kazakhstan/CIS/Global freelance budget parsing and value tiering."""

from __future__ import annotations

from dataclasses import dataclass
import re

KZT_PER_USD: float = 500.0
RUB_PER_USD: float = 90.0

_USD_RATES: dict[str, float] = {
    "USD": 1.0,
    "USDT": 1.0,
    "USDC": 1.0,
    "USDG": 1.0,
    "EUR": 1.08,
    "KZT": 1.0 / KZT_PER_USD,
    "RUB": 1.0 / RUB_PER_USD,
    "TON": 5.5,
    "SOL": 150.0,
    "BTC": 65000.0,
    "ETH": 3000.0,
}

_CURRENCY_ALIASES: dict[str, str] = {
    "$": "USD",
    "usd": "USD",
    "€": "EUR",
    "eur": "EUR",
    "₽": "RUB",
    "rub": "RUB",
    "руб": "RUB",
    "рубля": "RUB",
    "рублей": "RUB",
    "₸": "KZT",
    "kzt": "KZT",
    "тг": "KZT",
    "тенге": "KZT",
    "tenge": "KZT",
    "usdt": "USDT",
    "usdc": "USDC",
    "usdg": "USDG",
    "ton": "TON",
    "sol": "SOL",
    "btc": "BTC",
    "eth": "ETH",
}

_PREFIX_RE = re.compile(
    r"(?:^|[\s(\[—:-])(?P<cur>[$€₸₽]|kzt)\s*"
    r"(?P<n1>\d{1,12}(?:[ \u00a0,]\d{3}){0,4}(?:[.,]\d{1,4})?)\s*(?P<m1>[kк]|тыс\.?)?"
    r"(?:\s*(?:[-–—]|до|to)\s*(?:[$€₸₽]\s*)?(?P<n2>\d{1,12}(?:[ \u00a0,]\d{3}){0,4}(?:[.,]\d{1,4})?)\s*(?P<m2>[kк]|тыс\.?)?)?"
    r"(?P<hourly>\s*(?:/\s*(?:hr|hour|h|час)|per\s+hour|an\s+hour|в\s+час))?",
    re.IGNORECASE,
)

_SUFFIX_RE = re.compile(
    r"(?:от\s+)?(?P<n1>\d{1,12}(?:[ \u00a0,]\d{3}){0,4}(?:[.,]\d{1,4})?)\s*(?P<m1>[kк]|тыс\.?)?"
    r"(?:\s*(?:[-–—]|до|to)\s*(?P<n2>\d{1,12}(?:[ \u00a0,]\d{3}){0,4}(?:[.,]\d{1,4})?)\s*(?P<m2>[kк]|тыс\.?)?)?"
    r"\s*(?P<cur>usdt|usdc|usdg|usd|eur|kzt|rub|ton|sol|btc|eth|тенге|tenge|тг|рублей|рубля|руб|[₽₸$€])"
    r"(?![a-zа-яё0-9])"
    r"(?P<hourly>\s*(?:/\s*(?:hr|hour|h|час)|per\s+hour|an\s+hour|в\s+час))?",
    re.IGNORECASE,
)


@dataclass(slots=True)
class BudgetInsight:
    """Parsed budget estimate, currency normalization, and value tier."""

    raw_display: str
    usd_estimate: float | None
    kzt_estimate: int | None
    currency: str
    is_hourly: bool
    tier: str
    meets_threshold: bool


def _parse_number(raw: str | None) -> float | None:
    if not raw:
        return None
    cleaned = raw.replace("\u00a0", "").replace(" ", "")
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts) > 1 and all(len(p) == 3 for p in parts[1:]):
            cleaned = "".join(parts)
        else:
            cleaned = cleaned.replace(",", ".")
    try:
        val = float(cleaned)
        return val if val > 0 else None
    except ValueError:
        return None


def _mult(token: str | None) -> float:
    return 1000.0 if token else 1.0


def _extract_candidate(match: re.Match[str]) -> tuple[str, float, str, bool] | None:
    cur_raw = (match.group("cur") or "").strip().lower()
    currency = _CURRENCY_ALIASES.get(cur_raw)
    if not currency:
        return None

    n1 = _parse_number(match.group("n1"))
    if n1 is None:
        return None
    m1 = _mult(match.group("m1"))

    n2 = _parse_number(match.group("n2"))
    m2 = _mult(match.group("m2"))

    if n2 is not None:
        if m1 == 1.0 and m2 == 1000.0 and n1 < 1000.0:
            m1 = 1000.0
        amount = ((n1 * m1) + (n2 * m2)) / 2.0
    else:
        amount = n1 * m1

    rate = _USD_RATES.get(currency)
    if rate is None:
        return None

    usd_val = round(amount * rate, 2)
    is_hourly = bool(match.group("hourly"))
    raw_display = match.group(0).strip(" \t\r\n([:—-")
    return raw_display, usd_val, currency, is_hourly


def _classify_tier(
    usd_estimate: float,
    kzt_estimate: int | None,
    is_hourly: bool,
    min_budget_usd: float,
    min_hourly_usd: float,
) -> tuple[str, bool]:
    if is_hourly:
        meets = usd_estimate >= min_hourly_usd
        if usd_estimate < 10.0:
            return "micro", meets
        if usd_estimate < min_hourly_usd:
            return "low", meets
        if usd_estimate >= 40.0:
            return "high_value", meets
        return "standard", meets

    meets = usd_estimate >= min_budget_usd
    if usd_estimate < 20.0:
        return "micro", meets
    if usd_estimate < min_budget_usd:
        return "low", meets
    if usd_estimate >= 250.0 or (kzt_estimate is not None and kzt_estimate >= 125_000):
        return "high_value", meets
    return "standard", meets


def parse_budget_insight(
    text: str,
    *,
    min_budget_usd: float = 30.0,
    min_hourly_usd: float = 15.0,
) -> BudgetInsight:
    """Parse budget mentions from text into normalized USD/KZT estimates and value tier."""
    if not text or not text.strip():
        return BudgetInsight("", None, None, "", False, "unknown", True)

    sample = text[:6000]
    best: tuple[str, float, str, bool] | None = None
    for pattern in (_PREFIX_RE, _SUFFIX_RE):
        for match in pattern.finditer(sample):
            cand = _extract_candidate(match)
            if cand is None:
                continue
            if best is None or cand[1] > best[1]:
                best = cand

    if best is None:
        return BudgetInsight("", None, None, "", False, "unknown", True)

    raw_display, usd_estimate, currency, is_hourly = best
    kzt_estimate = int(round(usd_estimate * KZT_PER_USD))
    tier, meets = _classify_tier(
        usd_estimate,
        kzt_estimate,
        is_hourly,
        min_budget_usd,
        min_hourly_usd,
    )
    return BudgetInsight(
        raw_display=raw_display,
        usd_estimate=usd_estimate,
        kzt_estimate=kzt_estimate,
        currency=currency,
        is_hourly=is_hourly,
        tier=tier,
        meets_threshold=meets,
    )


def format_budget_badge(insight: BudgetInsight) -> str:
    """Format a compact human-readable budget badge for Telegram notifications."""
    if insight.usd_estimate is None or insight.tier == "unknown":
        return ""

    if insight.usd_estimate >= 10.0:
        usd_str = f"${insight.usd_estimate:,.0f}"
    else:
        usd_str = f"${insight.usd_estimate:.2f}".rstrip("0").rstrip(".")
    if insight.is_hourly:
        usd_str = f"{usd_str}/hr"

    if insight.tier == "high_value":
        return f"💰 HIGH VALUE (~{usd_str})"

    if insight.kzt_estimate is not None:
        kzt_str = (
            f"{round(insight.kzt_estimate / 1000)}k ₸"
            if insight.kzt_estimate >= 1000
            else f"{insight.kzt_estimate} ₸"
        )
        return f"~{usd_str} ({kzt_str})"

    return f"~{usd_str}"
