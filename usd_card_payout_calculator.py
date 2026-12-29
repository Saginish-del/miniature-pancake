"""USD-to-Card payout, fee, FX, and net take-home calculator for Kazakhstan freelancers.

Pure-stdlib calculator for receiving fiat USD from US/international clients onto
Kazakhstani Visa/Mastercard USD or KZT bank cards (Freedom Bank, Halyk Bank,
Kaspi Gold, ForteBank, Jusan/Alatau, BCC).
"""

from __future__ import annotations

from dataclasses import dataclass
import html
import math
from typing import Any, Sequence

DEFAULT_USD_KZT_RATE: float = 505.0

VALID_TARGET_CURRENCIES: frozenset[str] = frozenset({"USD_CARD", "KZT_CARD"})
VALID_DOCS_FRICTION: frozenset[str] = frozenset({"minimal", "light", "medium"})

_FRICTION_RANK: dict[str, int] = {
    "minimal": 1,
    "light": 2,
    "medium": 3,
}


@dataclass(slots=True, frozen=True)
class _RailSpec:
    rail_id: str
    display_name: str
    sender_fee_usd: float
    percent_fee_usd_card: float
    percent_fee_kzt_card: float
    fx_spread_kzt_card: float
    eta_label: str
    eta_rank: int
    docs_friction: str
    supports_kz_usd_card: bool
    recommended_kz_banks: tuple[str, ...]
    notes: str


_RAIL_SPECS: dict[str, _RailSpec] = {
    "paysend": _RailSpec(
        rail_id="paysend",
        display_name="Paysend (Card-to-Card)",
        sender_fee_usd=1.99,
        percent_fee_usd_card=0.005,
        percent_fee_kzt_card=0.0,
        fx_spread_kzt_card=0.015,
        eta_label="Minutes - 1h",
        eta_rank=1,
        docs_friction="minimal",
        supports_kz_usd_card=True,
        recommended_kz_banks=("Freedom Bank", "Halyk Bank", "Kaspi Gold", "ForteBank", "BCC"),
        notes="Direct card-to-card transfer; optimal for $50-$2,000 payouts (per-transfer limits may apply above $2,000).",
    ),
    "wise": _RailSpec(
        rail_id="wise",
        display_name="Wise (Card / IBAN)",
        sender_fee_usd=4.14,
        percent_fee_usd_card=0.0065,
        percent_fee_kzt_card=0.0065,
        fx_spread_kzt_card=0.004,
        eta_label="1 - 24h",
        eta_rank=5,
        docs_friction="light",
        supports_kz_usd_card=True,
        recommended_kz_banks=("Freedom Bank", "Halyk Bank", "ForteBank", "BCC"),
        notes="Mid-market FX rate with transparent fee; strong choice for $300-$10,000 client payouts.",
    ),
    "visa_direct": _RailSpec(
        rail_id="visa_direct",
        display_name="Visa Direct (Card)",
        sender_fee_usd=3.00,
        percent_fee_usd_card=0.010,
        percent_fee_kzt_card=0.010,
        fx_spread_kzt_card=0.012,
        eta_label="Minutes - 1h",
        eta_rank=2,
        docs_friction="minimal",
        supports_kz_usd_card=True,
        recommended_kz_banks=("Freedom Bank", "Halyk Bank", "Kaspi Gold", "ForteBank"),
        notes="Fast push-to-Visa USD card rail supported by major KZ banks.",
    ),
    "remitly": _RailSpec(
        rail_id="remitly",
        display_name="Remitly (Card Delivery)",
        sender_fee_usd=3.99,
        percent_fee_usd_card=0.008,
        percent_fee_kzt_card=0.008,
        fx_spread_kzt_card=0.014,
        eta_label="Minutes - 2h",
        eta_rank=3,
        docs_friction="minimal",
        supports_kz_usd_card=True,
        recommended_kz_banks=("Halyk Bank", "Kaspi Gold", "Freedom Bank", "ForteBank"),
        notes="Express US-to-KZ card delivery with minimal sender setup.",
    ),
    "revolut": _RailSpec(
        rail_id="revolut",
        display_name="Revolut (Card Transfer)",
        sender_fee_usd=3.00,
        percent_fee_usd_card=0.008,
        percent_fee_kzt_card=0.008,
        fx_spread_kzt_card=0.005,
        eta_label="1 - 6h",
        eta_rank=4,
        docs_friction="light",
        supports_kz_usd_card=True,
        recommended_kz_banks=("Freedom Bank", "Halyk Bank", "ForteBank"),
        notes="Fast card transfer if the client already uses Revolut.",
    ),
    "payoneer": _RailSpec(
        rail_id="payoneer",
        display_name="Payoneer (US ACH -> KZ Card)",
        sender_fee_usd=0.00,
        percent_fee_usd_card=0.025,
        percent_fee_kzt_card=0.025,
        fx_spread_kzt_card=0.020,
        eta_label="1 - 2 business days",
        eta_rank=6,
        docs_friction="light",
        supports_kz_usd_card=True,
        recommended_kz_banks=("Halyk Bank", "ForteBank", "Freedom Bank", "BCC"),
        notes="Client pays via US ACH (0-1% receiving) + ~2% withdrawal to KZ bank/card.",
    ),
    "swift_wire": _RailSpec(
        rail_id="swift_wire",
        display_name="SWIFT Wire (USD Account / Card)",
        sender_fee_usd=30.00,
        percent_fee_usd_card=0.0,
        percent_fee_kzt_card=0.0,
        fx_spread_kzt_card=0.008,
        eta_label="2 - 4 business days",
        eta_rank=7,
        docs_friction="medium",
        supports_kz_usd_card=True,
        recommended_kz_banks=("Freedom Bank", "Halyk Bank", "ForteBank", "BCC"),
        notes="Fixed ~$30 wire/intermediary fee; cost-effective only for payouts >= $1,500.",
    ),
    "paypal_to_card": _RailSpec(
        rail_id="paypal_to_card",
        display_name="PayPal -> Card (Limited in KZ)",
        sender_fee_usd=0.30,
        percent_fee_usd_card=0.054,
        percent_fee_kzt_card=0.044,
        fx_spread_kzt_card=0.030,
        eta_label="1 - 3 business days",
        eta_rank=6,
        docs_friction="medium",
        supports_kz_usd_card=False,
        recommended_kz_banks=("Freedom Bank", "Halyk Bank"),
        notes="High cross-border fees (4.4% + $0.30 + withdrawal spread) and KZ receiving/withdrawal limits.",
    ),
}


@dataclass(slots=True, frozen=True)
class CardPayoutOption:
    """Calculated fee, FX spread, and net take-home payout for a single rail."""

    rail_id: str
    display_name: str
    gross_usd: float
    sender_fee_usd: float
    percent_fee_usd: float
    fx_spread_usd: float
    total_fee_usd: float
    effective_fee_pct: float
    net_usd: float
    net_kzt: float
    eta_label: str
    docs_friction: str
    supports_kz_usd_card: bool
    recommended_kz_banks: tuple[str, ...]
    notes: str


@dataclass(slots=True, frozen=True)
class PayoutComparisonReport:
    """Full comparison of card payout rails for a given gross USD amount."""

    gross_usd: float
    target_currency: str
    usd_kzt_rate: float
    best_option: CardPayoutOption
    fastest_option: CardPayoutOption
    lowest_friction_option: CardPayoutOption
    options: tuple[CardPayoutOption, ...]
    milestone_50_50_net_usd: float
    warnings: tuple[str, ...]


def _validate_positive_finite(value: float, name: str) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite positive number, got {value!r}") from exc
    if not math.isfinite(num) or num <= 0.0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    return num


def _normalize_target_currency(target_currency: str) -> str:
    norm = str(target_currency or "").strip().upper()
    if norm not in VALID_TARGET_CURRENCIES:
        raise ValueError(
            f"Invalid target_currency {target_currency!r}; expected one of {sorted(VALID_TARGET_CURRENCIES)}"
        )
    return norm


def _normalize_rail_id(rail_id: str) -> str:
    norm = str(rail_id or "").strip().lower()
    aliases = {
        "swift": "swift_wire",
        "wire": "swift_wire",
        "paypal": "paypal_to_card",
        "visa": "visa_direct",
        "mastercard": "visa_direct",
        "mastercard_send": "visa_direct",
        "card": "paysend",
        "stripe_direct": "wise",
        "stripe": "wise",
        "direct_usd_invoice": "wise",
    }
    norm = aliases.get(norm, norm)
    if norm not in _RAIL_SPECS:
        raise ValueError(
            f"Unknown rail_id {rail_id!r}; supported rails: {sorted(_RAIL_SPECS)}"
        )
    return norm


def calculate_rail_payout(
    gross_usd: float,
    rail_id: str,
    *,
    target_currency: str = "USD_CARD",
    usd_kzt_rate: float = DEFAULT_USD_KZT_RATE,
) -> CardPayoutOption:
    """Calculate exact fees, FX spread, and net USD/KZT payout for a specific rail."""
    gross = _validate_positive_finite(gross_usd, "gross_usd")
    rate = _validate_positive_finite(usd_kzt_rate, "usd_kzt_rate")
    target = _normalize_target_currency(target_currency)
    norm_rail = _normalize_rail_id(rail_id)
    spec = _RAIL_SPECS[norm_rail]

    sender_fee = round(spec.sender_fee_usd, 2)
    if target == "USD_CARD":
        percent_fee = round(gross * spec.percent_fee_usd_card, 2)
        fx_spread = 0.0
    else:
        percent_fee = round(gross * spec.percent_fee_kzt_card, 2)
        fx_spread = round(gross * spec.fx_spread_kzt_card, 2)

    total_fee = round(sender_fee + percent_fee + fx_spread, 2)
    net_usd = max(0.0, round(gross - total_fee, 2))
    net_kzt = max(0.0, round(net_usd * rate, 2))
    effective_fee_pct = round((total_fee / gross) * 100.0, 2)

    return CardPayoutOption(
        rail_id=spec.rail_id,
        display_name=spec.display_name,
        gross_usd=round(gross, 2),
        sender_fee_usd=sender_fee,
        percent_fee_usd=percent_fee,
        fx_spread_usd=fx_spread,
        total_fee_usd=total_fee,
        effective_fee_pct=effective_fee_pct,
        net_usd=net_usd,
        net_kzt=net_kzt,
        eta_label=spec.eta_label,
        docs_friction=spec.docs_friction,
        supports_kz_usd_card=spec.supports_kz_usd_card,
        recommended_kz_banks=spec.recommended_kz_banks,
        notes=spec.notes,
    )


def _build_warnings(
    gross: float,
    target: str,
    options: Sequence[CardPayoutOption],
    kz_card_only: bool,
) -> tuple[str, ...]:
    warnings: list[str] = []
    rail_ids = {opt.rail_id for opt in options}

    if "swift_wire" in rail_ids and gross < 300.0:
        warnings.append(
            "SWIFT fixed wire fee (~$30) consumes >10% of payouts under $300; use Paysend, Visa Direct, or Wise instead."
        )
    elif "swift_wire" in rail_ids and gross < 1500.0:
        warnings.append(
            "SWIFT wire (~$30 fixed fee) is generally only cost-effective for payouts >= $1,500."
        )

    if "paysend" in rail_ids and gross > 2000.0:
        warnings.append(
            "Paysend per-transfer card limits (~$2,000-$2,500) may require splitting into multiple transfers or using Wise/SWIFT."
        )

    if "paypal_to_card" in rail_ids:
        warnings.append(
            "PayPal has strict receiving/withdrawal limitations on Kazakhstan cards and high cross-border + FX fees (~5.4%+)."
        )
    elif kz_card_only:
        warnings.append(
            "PayPal excluded from KZ card list due to local withdrawal restrictions and high cross-border fees."
        )

    if target == "KZT_CARD":
        warnings.append(
            "Settling directly to a KZT card incurs FX conversion spread; a KZ USD card avoids sender-side FX spread."
        )

    return tuple(warnings)


def compare_usd_card_payouts(
    gross_usd: float,
    *,
    target_currency: str = "USD_CARD",
    usd_kzt_rate: float = DEFAULT_USD_KZT_RATE,
    kz_card_only: bool = True,
    preferred_rails: Sequence[str] = (),
) -> PayoutComparisonReport:
    """Compare all eligible USD-to-card payout rails and return a ranked report."""
    gross = _validate_positive_finite(gross_usd, "gross_usd")
    rate = _validate_positive_finite(usd_kzt_rate, "usd_kzt_rate")
    target = _normalize_target_currency(target_currency)

    if preferred_rails:
        selected_ids: list[str] = []
        seen: set[str] = set()
        for raw_rail in preferred_rails:
            norm = _normalize_rail_id(raw_rail)
            if norm not in seen:
                seen.add(norm)
                selected_ids.append(norm)
    else:
        selected_ids = list(_RAIL_SPECS.keys())

    if kz_card_only:
        filtered_ids = [rid for rid in selected_ids if _RAIL_SPECS[rid].supports_kz_usd_card]
        if filtered_ids:
            selected_ids = filtered_ids

    if not selected_ids:
        raise ValueError("No payout rails available for the given filters.")

    calculated = [
        calculate_rail_payout(
            gross,
            rid,
            target_currency=target,
            usd_kzt_rate=rate,
        )
        for rid in selected_ids
    ]

    sorted_options = tuple(
        sorted(
            calculated,
            key=lambda opt: (
                -opt.net_usd,
                _RAIL_SPECS[opt.rail_id].eta_rank,
                _FRICTION_RANK[opt.docs_friction],
                opt.rail_id,
            ),
        )
    )

    best_option = sorted_options[0]
    fastest_option = min(
        sorted_options,
        key=lambda opt: (
            _RAIL_SPECS[opt.rail_id].eta_rank,
            -opt.net_usd,
            _FRICTION_RANK[opt.docs_friction],
        ),
    )
    lowest_friction_option = min(
        sorted_options,
        key=lambda opt: (
            _FRICTION_RANK[opt.docs_friction],
            -opt.net_usd,
            _RAIL_SPECS[opt.rail_id].eta_rank,
        ),
    )

    first_half = round(gross / 2.0, 2)
    second_half = round(gross - first_half, 2)
    half1 = (
        calculate_rail_payout(first_half, best_option.rail_id, target_currency=target, usd_kzt_rate=rate)
        if first_half > 0
        else None
    )
    half2 = (
        calculate_rail_payout(second_half, best_option.rail_id, target_currency=target, usd_kzt_rate=rate)
        if second_half > 0
        else None
    )
    milestone_net = round((half1.net_usd if half1 else 0.0) + (half2.net_usd if half2 else 0.0), 2)

    warnings = _build_warnings(gross, target, sorted_options, kz_card_only)

    return PayoutComparisonReport(
        gross_usd=round(gross, 2),
        target_currency=target,
        usd_kzt_rate=round(rate, 2),
        best_option=best_option,
        fastest_option=fastest_option,
        lowest_friction_option=lowest_friction_option,
        options=sorted_options,
        milestone_50_50_net_usd=milestone_net,
        warnings=warnings,
    )


def recommend_best_rail_for_amount(
    gross_usd: float,
    *,
    preferred_rails: Sequence[str] = (),
    target_currency: str = "USD_CARD",
    usd_kzt_rate: float = DEFAULT_USD_KZT_RATE,
) -> CardPayoutOption:
    """Return the single highest-net payout option for a given USD amount."""
    report = compare_usd_card_payouts(
        gross_usd,
        target_currency=target_currency,
        usd_kzt_rate=usd_kzt_rate,
        preferred_rails=preferred_rails,
    )
    return report.best_option


def format_payout_summary_text(report: PayoutComparisonReport, *, lang: str = "ru") -> str:
    """Format a human-readable plain-text payout summary in Russian or English."""
    is_ru = str(lang or "ru").strip().lower().startswith("ru")
    best = report.best_option
    fast = report.fastest_option
    low_f = report.lowest_friction_option

    if is_ru:
        lines = [
            f"Расчёт вывода ${report.gross_usd:,.2f} -> {report.target_currency} (курс {report.usd_kzt_rate:,.2f} KZT/USD)",
            f"Лучший чистый доход: {best.display_name} -> ${best.net_usd:,.2f} ({best.net_kzt:,.2f} KZT), комиссия ${best.total_fee_usd:,.2f} ({best.effective_fee_pct:.2f}%)",
            f"Самый быстрый: {fast.display_name} ({fast.eta_label}, чистыми ${fast.net_usd:,.2f})",
            f"Минимум документов: {low_f.display_name} ({low_f.docs_friction}, чистыми ${low_f.net_usd:,.2f})",
            f"50/50 вехами ({best.rail_id}): чистыми ${report.milestone_50_50_net_usd:,.2f}",
            "",
            "Варианты по чистому доходу:",
        ]
        for idx, opt in enumerate(report.options, start=1):
            banks = ", ".join(opt.recommended_kz_banks[:3])
            lines.append(
                f"{idx}. {opt.display_name}: ${opt.net_usd:,.2f} ({opt.net_kzt:,.2f} KZT) | "
                f"комиссия ${opt.total_fee_usd:,.2f} ({opt.effective_fee_pct:.2f}%) | {opt.eta_label} | {banks}"
            )
        if report.warnings:
            lines.append("")
            lines.append("Предупреждения:")
            for warn in report.warnings:
                lines.append(f"- {warn}")
        return "\n".join(lines)

    lines = [
        f"Payout estimate for ${report.gross_usd:,.2f} -> {report.target_currency} (rate {report.usd_kzt_rate:,.2f} KZT/USD)",
        f"Best net take-home: {best.display_name} -> ${best.net_usd:,.2f} ({best.net_kzt:,.2f} KZT), fee ${best.total_fee_usd:,.2f} ({best.effective_fee_pct:.2f}%)",
        f"Fastest rail: {fast.display_name} ({fast.eta_label}, net ${fast.net_usd:,.2f})",
        f"Lowest friction: {low_f.display_name} ({low_f.docs_friction}, net ${low_f.net_usd:,.2f})",
        f"50/50 milestones ({best.rail_id}): net ${report.milestone_50_50_net_usd:,.2f}",
        "",
        "Ranked options:",
    ]
    for idx, opt in enumerate(report.options, start=1):
        banks = ", ".join(opt.recommended_kz_banks[:3])
        lines.append(
            f"{idx}. {opt.display_name}: ${opt.net_usd:,.2f} ({opt.net_kzt:,.2f} KZT) | "
            f"fee ${opt.total_fee_usd:,.2f} ({opt.effective_fee_pct:.2f}%) | {opt.eta_label} | {banks}"
        )
    if report.warnings:
        lines.append("")
        lines.append("Warnings:")
        for warn in report.warnings:
            lines.append(f"- {warn}")
    return "\n".join(lines)


def format_payout_summary_html(report: PayoutComparisonReport) -> str:
    """Format a Telegram-safe HTML summary of the payout comparison report."""
    esc = html.escape
    best = report.best_option
    fast = report.fastest_option
    low_f = report.lowest_friction_option

    lines = [
        f"<b>USD -&gt; KZ Card Payout</b> (<code>${report.gross_usd:,.2f}</code> | "
        f"<code>{esc(report.target_currency)}</code> | <code>{report.usd_kzt_rate:,.2f} KZT/$</code>)",
        f"<b>Best net:</b> {esc(best.display_name)} — <b>${best.net_usd:,.2f}</b> "
        f"(<code>{best.net_kzt:,.2f} KZT</code>, fee <code>${best.total_fee_usd:,.2f}</code> / <code>{best.effective_fee_pct:.2f}%</code>)",
        f"<b>Fastest:</b> {esc(fast.display_name)} (<i>{esc(fast.eta_label)}</i>, <code>${fast.net_usd:,.2f}</code>)",
        f"<b>Lowest friction:</b> {esc(low_f.display_name)} (<i>{esc(low_f.docs_friction)}</i>, <code>${low_f.net_usd:,.2f}</code>)",
        f"<b>50/50 milestones ({esc(best.rail_id)}):</b> <code>${report.milestone_50_50_net_usd:,.2f}</code>",
        "",
        "<b>Options:</b>",
    ]
    for idx, opt in enumerate(report.options, start=1):
        banks = esc(", ".join(opt.recommended_kz_banks[:3]))
        lines.append(
            f"{idx}. <b>{esc(opt.display_name)}</b>: <code>${opt.net_usd:,.2f}</code> "
            f"(<code>{opt.net_kzt:,.2f} KZT</code>) | fee <code>${opt.total_fee_usd:,.2f}</code> "
            f"(<code>{opt.effective_fee_pct:.2f}%</code>) | <i>{esc(opt.eta_label)}</i> | {banks}"
        )

    if report.warnings:
        lines.append("")
        lines.append("<b>Warnings:</b>")
        for warn in report.warnings:
            lines.append(f"• {esc(warn)}")

    return "\n".join(lines)


def _option_to_dict(opt: CardPayoutOption) -> dict[str, Any]:
    return {
        "rail_id": opt.rail_id,
        "display_name": opt.display_name,
        "gross_usd": opt.gross_usd,
        "sender_fee_usd": opt.sender_fee_usd,
        "percent_fee_usd": opt.percent_fee_usd,
        "fx_spread_usd": opt.fx_spread_usd,
        "total_fee_usd": opt.total_fee_usd,
        "effective_fee_pct": opt.effective_fee_pct,
        "net_usd": opt.net_usd,
        "net_kzt": opt.net_kzt,
        "eta_label": opt.eta_label,
        "docs_friction": opt.docs_friction,
        "supports_kz_usd_card": opt.supports_kz_usd_card,
        "recommended_kz_banks": list(opt.recommended_kz_banks),
        "notes": opt.notes,
    }


def payout_report_to_dict(report: PayoutComparisonReport) -> dict[str, Any]:
    """Convert a PayoutComparisonReport into a JSON-serializable dictionary."""
    return {
        "gross_usd": report.gross_usd,
        "target_currency": report.target_currency,
        "usd_kzt_rate": report.usd_kzt_rate,
        "best_option": _option_to_dict(report.best_option),
        "fastest_option": _option_to_dict(report.fastest_option),
        "lowest_friction_option": _option_to_dict(report.lowest_friction_option),
        "options": [_option_to_dict(opt) for opt in report.options],
        "milestone_50_50_net_usd": report.milestone_50_50_net_usd,
        "warnings": list(report.warnings),
    }
