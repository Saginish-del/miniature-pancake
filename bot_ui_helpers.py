"""Interactive UI helpers and formatting utilities for the Telegram operator bot."""

from __future__ import annotations

import html

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from contracts import Lead

_VALID_FILTER_OPS: dict[str, frozenset[str]] = {
    "nodocs": frozenset({"toggle"}),
    "crypto": frozenset({"toggle"}),
    "score": frozenset({"-5", "+5"}),
    "budget": frozenset({"-10", "+10"}),
}


def format_filters_message(
    *,
    min_score: int,
    min_budget_usd: float,
    min_hourly_usd: float,
    crypto_only_external: bool,
    no_legal_docs_only: bool,
    auto_draft_enabled: bool,
) -> str:
    """Format an HTML summary of all active radar filters and priority rules."""
    nodocs_state = "ВКЛ ✅" if no_legal_docs_only else "ВЫКЛ ❌"
    crypto_state = "ВКЛ ✅" if crypto_only_external else "ВЫКЛ ❌"
    draft_state = "ВКЛ ✅" if auto_draft_enabled else "ВЫКЛ ❌"

    lines = [
        "⚙️ <b>Настройки фильтров радара</b>",
        "",
        "🎯 <b>Приоритет выдачи:</b> 🔥 KZT + 🪙 Crypto",
        f"🚫 <b>Без ИП/ТОО/документов:</b> <code>{nodocs_state}</code>",
        f"🪙 <b>Только Крипта (внешние):</b> <code>{crypto_state}</code>",
        f"📊 <b>Мин. Score:</b> <code>{int(min_score)}/100</code>",
        f"💵 <b>Мин. бюджет (фикс):</b> <code>${float(min_budget_usd):.0f}</code>",
        f"⏱ <b>Мин. ставка (час):</b> <code>${float(min_hourly_usd):.0f}/ч</code>",
        f"✍️ <b>Авто-черновик отклика:</b> <code>{draft_state}</code>",
    ]
    return "\n".join(lines)


def build_filters_keyboard(
    *,
    min_score: int,
    min_budget_usd: float,
    crypto_only_external: bool,
    no_legal_docs_only: bool,
) -> InlineKeyboardMarkup:
    """Build interactive inline keyboard for adjusting radar filters."""
    nodocs_label = "ВКЛ" if no_legal_docs_only else "ВЫКЛ"
    crypto_label = "ВКЛ" if crypto_only_external else "ВЫКЛ"

    rows = [
        [
            InlineKeyboardButton(
                text=f"🚫 Без ИП/Доков: {nodocs_label}",
                callback_data="flt:nodocs:toggle",
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"🪙 Только Крипта (внешние): {crypto_label}",
                callback_data="flt:crypto:toggle",
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"Score -5 ({int(min_score)})",
                callback_data="flt:score:-5",
            ),
            InlineKeyboardButton(
                text=f"Score +5 ({int(min_score)})",
                callback_data="flt:score:+5",
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"Budget -$10 (${float(min_budget_usd):.0f})",
                callback_data="flt:budget:-10",
            ),
            InlineKeyboardButton(
                text=f"Budget +$10 (${float(min_budget_usd):.0f})",
                callback_data="flt:budget:+10",
            ),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def parse_filter_callback(data: str | None) -> tuple[str, str] | None:
    """Safely parse a filter callback payload of the form ``flt:<field>:<op>``."""
    if not data or not isinstance(data, str):
        return None
    parts = data.strip().split(":")
    if len(parts) != 3 or parts[0] != "flt":
        return None
    field, op = parts[1].strip(), parts[2].strip()
    allowed_ops = _VALID_FILTER_OPS.get(field)
    if not allowed_ops or op not in allowed_ops:
        return None
    return field, op


def format_payment_badges(lead: Lead) -> list[str]:
    """Return priority payment badge lines for a lead.

    Invariant:
    - ``🔥 ПРИОРИТЕТ | #оплата_тг`` is emitted FIRST if and only if ``lead.is_kzt_payment`` is True.
    - ``🪙 CRYPTO (...) | #crypto_nokyc`` is emitted when ``lead.is_crypto_payment`` is True.
    """
    badges: list[str] = []
    if lead.is_kzt_payment:
        badges.append("🔥 ПРИОРИТЕТ | #оплата_тг")
    if lead.is_crypto_payment:
        methods = [html.escape(str(m).strip()) for m in lead.payment_methods if str(m).strip()]
        methods_text = ", ".join(methods[:4]) if methods else "Crypto"
        badges.append(f"🪙 CRYPTO ({methods_text}) | #crypto_nokyc")
    return badges
