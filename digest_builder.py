"""Grouped multi-section radar digest builder for Telegram HTML and Markdown.

Partitions deduplicated leads into priority buckets (Kazakhstan/KZT, Crypto
no-KYC bounties, RU/CIS direct dev, Global remote dev) and formats compact,
HTML-escaped digests strictly bounded to Telegram's message length limit.
"""

from __future__ import annotations

from dataclasses import dataclass
import html
import re
from typing import Sequence

from budget_intelligence import BudgetInsight, format_budget_badge, parse_budget_insight
from contracts import (
    Lead,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TELEGRAM,
    SOURCE_TG_WEB,
    compute_canonical_text_hash,
    compute_content_hash,
)
from kzt_kz_sources import KZMarketSignal, detect_kz_market_signal, format_kz_badge
from order_heuristics import OrderInsight, analyze_order_heuristics

__all__ = [
    "DigestBuckets",
    "partition_leads_for_digest",
    "build_digest_html",
    "build_digest_markdown",
]

SECTION_KZT = "🔥 Казахстан / KZT"
SECTION_CRYPTO = "🪙 Крипто-баунти (No KYC)"
SECTION_CIS = "💻 Прямые IT-заказы СНГ"
SECTION_GLOBAL = "🌍 Global Dev"

_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_WS_RE = re.compile(r"\s+")

_CRYPTO_METHODS: frozenset[str] = frozenset(
    {"crypto", "usdt", "usdc", "usdg", "btc", "eth", "sol", "ton", "trx", "ltc", "web3"}
)
_CIS_LANGS: frozenset[str] = frozenset({"ru", "kk", "kz", "uk", "be"})
_CIS_SOURCE_HINTS: tuple[str, ...] = ("freelancehunt", "fl.ru", "habr", "kwork")


@dataclass(slots=True)
class DigestBuckets:
    """Deduplicated and sorted leads partitioned into digest priority buckets."""

    kzt_leads: list[Lead]
    crypto_leads: list[Lead]
    cis_dev_leads: list[Lead]
    global_dev_leads: list[Lead]

    @property
    def total(self) -> int:
        return (
            len(self.kzt_leads)
            + len(self.crypto_leads)
            + len(self.cis_dev_leads)
            + len(self.global_dev_leads)
        )


def _sort_key(lead: Lead) -> tuple[int, float]:
    score = int(lead.relevance_score or 0)
    budget = float(lead.budget_usd) if lead.budget_usd is not None else -1.0
    return (score, budget)


def _lead_text(lead: Lead) -> str:
    title = (lead.title or "").strip()
    body = (lead.text or "").strip()
    if title and body and title.lower() not in body.lower()[: len(title) + 20]:
        return f"{title}\n{body}"
    return body or title


def _lead_source_label(lead: Lead) -> str:
    if lead.source_type == SOURCE_REDDIT:
        key = (lead.source_key or lead.chat_id or "").strip()
        return f"r/{key}" if key and not key.startswith("r/") else (key or "Reddit")
    if lead.source_type == SOURCE_GITHUB:
        return "GitHub"
    if lead.source_type == SOURCE_SUPERTEAM:
        return "Superteam"
    if lead.source_type == SOURCE_RSS:
        return (lead.chat_title or lead.source_key or "RSS").strip()
    if lead.source_type in (SOURCE_TELEGRAM, SOURCE_TG_WEB):
        handle = (lead.source_key or lead.chat_id or "").strip().lstrip("@")
        return f"@{handle}" if handle else (lead.chat_title or "Telegram")
    return (lead.chat_title or lead.source_key or lead.source_type).strip()


def _safe_url(url: str) -> str:
    cleaned = (url or "").strip()
    if cleaned.lower().startswith(("https://", "http://")):
        return cleaned
    return ""


def _short_title(lead: Lead, *, max_len: int = 92) -> str:
    raw = (lead.title or "").strip()
    if not raw:
        raw = (lead.text or "").strip().split("\n", 1)[0]
    raw = _WS_RE.sub(" ", raw).strip()
    if not raw:
        return "Без названия"
    if len(raw) <= max_len:
        return raw
    cut = raw[: max_len - 1].rsplit(" ", 1)[0].strip()
    if len(cut) < max_len // 2:
        cut = raw[: max_len - 1].strip()
    return f"{cut}…"


def _is_dedup_seen(
    lead: Lead,
    seen_ids: set[tuple[str, str]],
    seen_msgs: set[tuple[str, int]],
    seen_hashes: set[str],
) -> bool:
    ext_id = (lead.external_id or "").strip()
    if ext_id:
        key = (lead.source_type, ext_id)
        if key in seen_ids:
            return True
        seen_ids.add(key)

    if lead.chat_id and lead.message_id:
        msg_key = (lead.chat_id, int(lead.message_id))
        if msg_key in seen_msgs:
            return True
        seen_msgs.add(msg_key)

    raw_text = _lead_text(lead)
    if len(raw_text) >= 24:
        ch = compute_canonical_text_hash(raw_text) or compute_content_hash(raw_text)
        if ch:
            if ch in seen_hashes:
                return True
            seen_hashes.add(ch)

    return False


def _is_crypto_lead(lead: Lead) -> bool:
    if lead.is_crypto_payment:
        return True
    if lead.source_type in (SOURCE_SUPERTEAM, SOURCE_GITHUB):
        return True
    methods = {str(m).strip().lower() for m in (lead.payment_methods or [])}
    return bool(methods & _CRYPTO_METHODS)


def _is_cis_lead(lead: Lead, combined_text: str) -> bool:
    lang = (lead.language or "").strip().lower()
    if lang in _CIS_LANGS or lang.startswith(("ru-", "kk-", "uk-")):
        return True
    source_meta = f"{lead.source_key} {lead.chat_id} {lead.chat_title}".lower()
    if any(hint in source_meta for hint in _CIS_SOURCE_HINTS):
        return True
    if _CYRILLIC_RE.search(combined_text):
        return True
    return False


def _analyze_lead_signals(
    lead: Lead,
) -> tuple[BudgetInsight, KZMarketSignal, OrderInsight]:
    combined = _lead_text(lead)
    budget_text = f"{lead.budget} {combined}" if lead.budget and lead.budget != "не указан" else combined
    budget_insight = parse_budget_insight(budget_text)
    source_key = f"{lead.source_key} {lead.chat_id} {lead.chat_title}".strip()
    kz_signal = detect_kz_market_signal(combined, source_key=source_key)
    order_insight = analyze_order_heuristics(
        combined,
        stack=lead.stack,
        budget_usd=lead.budget_usd if lead.budget_usd is not None else budget_insight.usd_estimate,
    )
    return budget_insight, kz_signal, order_insight


def _build_meta_parts(
    lead: Lead,
    budget_insight: BudgetInsight,
    kz_signal: KZMarketSignal,
    order_insight: OrderInsight,
) -> list[str]:
    parts: list[str] = []

    b_badge = format_budget_badge(budget_insight)
    if b_badge:
        parts.append(b_badge)
    elif lead.budget and lead.budget != "не указан":
        parts.append(lead.budget)

    kz_badge = format_kz_badge(kz_signal)
    if kz_badge:
        parts.append(kz_badge)

    if order_insight.is_urgent:
        parts.append("⚡ срочно")

    if order_insight.niche and order_insight.niche != "general_dev":
        parts.append(order_insight.niche.replace("_", " "))

    source_label = _lead_source_label(lead)
    if source_label:
        parts.append(source_label)

    return parts


def partition_leads_for_digest(
    leads: Sequence[Lead],
    *,
    max_per_bucket: int = 8,
) -> DigestBuckets:
    """Deduplicate, sort, and partition leads into priority digest buckets.

    Priority order (each lead is placed into exactly one bucket):
        1. KZT / KZ-local (``kzt_leads``)
        2. Crypto no-KYC / bounties (``crypto_leads``)
        3. RU / CIS direct dev (``cis_dev_leads``)
        4. Global remote dev (``global_dev_leads``)

    Each bucket is sorted by ``relevance_score`` descending, then
    ``budget_usd`` descending.
    """
    limit = max(0, int(max_per_bucket))
    ordered = sorted(leads, key=_sort_key, reverse=True)

    kzt_leads: list[Lead] = []
    crypto_leads: list[Lead] = []
    cis_dev_leads: list[Lead] = []
    global_dev_leads: list[Lead] = []

    seen_ids: set[tuple[str, str]] = set()
    seen_msgs: set[tuple[str, int]] = set()
    seen_hashes: set[str] = set()

    for lead in ordered:
        if _is_dedup_seen(lead, seen_ids, seen_msgs, seen_hashes):
            continue

        combined = _lead_text(lead)
        source_key = f"{lead.source_key} {lead.chat_id} {lead.chat_title}".strip()
        kz_signal = detect_kz_market_signal(combined, source_key=source_key)

        if lead.is_kzt_payment or kz_signal.is_kz_local:
            if len(kzt_leads) < limit:
                kzt_leads.append(lead)
        elif _is_crypto_lead(lead):
            if len(crypto_leads) < limit:
                crypto_leads.append(lead)
        elif _is_cis_lead(lead, combined):
            if len(cis_dev_leads) < limit:
                cis_dev_leads.append(lead)
        else:
            if len(global_dev_leads) < limit:
                global_dev_leads.append(lead)

    return DigestBuckets(
        kzt_leads=kzt_leads,
        crypto_leads=crypto_leads,
        cis_dev_leads=cis_dev_leads,
        global_dev_leads=global_dev_leads,
    )


def _format_html_item(lead: Lead) -> str:
    title_text = html.escape(_short_title(lead), quote=False)
    url = _safe_url(lead.msg_link)
    if url:
        href = html.escape(url, quote=True)
        headline = f'• <a href="{href}"><b>{title_text}</b></a>'
    else:
        headline = f"• <b>{title_text}</b>"

    score = int(lead.relevance_score or 0)
    line1 = f"{headline} <code>[{score}]</code>"

    budget_insight, kz_signal, order_insight = _analyze_lead_signals(lead)
    meta_parts = _build_meta_parts(lead, budget_insight, kz_signal, order_insight)
    if meta_parts:
        meta_escaped = " · ".join(html.escape(p, quote=False) for p in meta_parts)
        return f"{line1}\n  <i>{meta_escaped}</i>"
    return line1


def _format_markdown_item(lead: Lead) -> str:
    title_text = _short_title(lead).replace("[", "(").replace("]", ")")
    url = _safe_url(lead.msg_link)
    if url:
        headline = f"- **[{title_text}]({url})**"
    else:
        headline = f"- **{title_text}**"

    score = int(lead.relevance_score or 0)
    budget_insight, kz_signal, order_insight = _analyze_lead_signals(lead)
    meta_parts = _build_meta_parts(lead, budget_insight, kz_signal, order_insight)
    if meta_parts:
        return f"{headline} — `[{score}]` | {' · '.join(meta_parts)}"
    return f"{headline} — `[{score}]`"


def build_digest_html(
    leads: Sequence[Lead],
    *,
    title: str = "Дайджест заказов",
    max_per_bucket: int = 6,
    max_chars: int = 3900,
) -> str:
    """Render a grouped, HTML-escaped Telegram digest bounded to ``max_chars``."""
    cap = max(1, int(max_chars))
    buckets = partition_leads_for_digest(leads, max_per_bucket=max_per_bucket)

    safe_title = html.escape((title or "Дайджест заказов").strip(), quote=False)
    header = f"<b>{safe_title}</b>"

    if buckets.total == 0:
        text = f"{header}\n\n<i>Новых заказов пока нет.</i>"
        return text if len(text) <= cap else text[:cap]

    summary = (
        f"<i>Найдено: {buckets.total} "
        f"(KZ: {len(buckets.kzt_leads)} · Crypto: {len(buckets.crypto_leads)} · "
        f"СНГ: {len(buckets.cis_dev_leads)} · Global: {len(buckets.global_dev_leads)})</i>"
    )
    parts: list[str] = [header, summary]
    current_len = len(header) + 1 + len(summary)
    if current_len > cap:
        return header[:cap]

    sections: tuple[tuple[str, list[Lead]], ...] = (
        (SECTION_KZT, buckets.kzt_leads),
        (SECTION_CRYPTO, buckets.crypto_leads),
        (SECTION_CIS, buckets.cis_dev_leads),
        (SECTION_GLOBAL, buckets.global_dev_leads),
    )

    remaining_total = 0
    truncated = False

    for sec_title, sec_leads in sections:
        if not sec_leads:
            continue
        if truncated:
            remaining_total += len(sec_leads)
            continue

        sec_header = f"\n<b>{html.escape(sec_title, quote=False)} ({len(sec_leads)})</b>"
        first_item = _format_html_item(sec_leads[0])
        # Reserve minimal room for a potential truncation footer if needed.
        reserve = 28
        if current_len + 1 + len(sec_header) + 1 + len(first_item) + reserve > cap:
            truncated = True
            remaining_total += len(sec_leads)
            continue

        parts.append(sec_header)
        current_len += 1 + len(sec_header)

        for idx, lead in enumerate(sec_leads):
            item_block = first_item if idx == 0 else _format_html_item(lead)
            addition = 1 + len(item_block)
            if current_len + addition + reserve > cap:
                truncated = True
                remaining_total += len(sec_leads) - idx
                break
            parts.append(item_block)
            current_len += addition

    if truncated and remaining_total > 0:
        footer = f"\n<i>… и ещё {remaining_total} заказ(ов)</i>"
        if current_len + 1 + len(footer) <= cap:
            parts.append(footer)

    result = "\n".join(parts)
    if len(result) > cap:
        result = result[:cap]
    return result


def build_digest_markdown(
    leads: Sequence[Lead],
    *,
    title: str = "TG-Scout Digest",
    max_per_bucket: int = 10,
) -> str:
    """Render a grouped Markdown digest of prioritized leads."""
    buckets = partition_leads_for_digest(leads, max_per_bucket=max_per_bucket)
    clean_title = (title or "TG-Scout Digest").strip()
    lines: list[str] = [f"# {clean_title}", ""]

    if buckets.total == 0:
        lines.append("_Новых заказов пока нет._")
        return "\n".join(lines)

    lines.append(
        f"_Всего: {buckets.total} "
        f"(KZ: {len(buckets.kzt_leads)} · Crypto: {len(buckets.crypto_leads)} · "
        f"СНГ: {len(buckets.cis_dev_leads)} · Global: {len(buckets.global_dev_leads)})_"
    )

    sections: tuple[tuple[str, list[Lead]], ...] = (
        (SECTION_KZT, buckets.kzt_leads),
        (SECTION_CRYPTO, buckets.crypto_leads),
        (SECTION_CIS, buckets.cis_dev_leads),
        (SECTION_GLOBAL, buckets.global_dev_leads),
    )

    for sec_title, sec_leads in sections:
        if not sec_leads:
            continue
        lines.append("")
        lines.append(f"## {sec_title} ({len(sec_leads)})")
        lines.append("")
        for lead in sec_leads:
            lines.append(_format_markdown_item(lead))

    return "\n".join(lines)
