from __future__ import annotations
from dataclasses import dataclass
import html
from pathlib import Path
from typing import Any, Sequence
import us_usd_policy as policy
import us_rate_normalizer as rate_parser
import usd_card_payout_calculator as calculator

__all__ = [
    "USOrderCard",
    "build_us_order_cards",
    "render_us_digest_telegram_html",
    "render_us_digest_markdown",
    "render_us_digest_html_page",
    "export_us_digest_html",
]


@dataclass(slots=True, frozen=True)
class USOrderCard:
    title: str
    company: str
    source_key: str
    url: str
    contact: str
    rate_badge: str
    estimated_usd: float | None
    best_rail: str
    net_usd_on_card: float | None
    net_kzt_on_card: float | None
    tz_badge: str
    policy_badge: str
    trust_score: int
    relevance_score: int
    stack: tuple[str, ...]
    pitch_preview: str


def _extract_field(obj: Any, field: str, default: str = "") -> str:
    if isinstance(obj, dict):
        val = obj.get(field, default)
    else:
        val = getattr(obj, field, default)
    return default if val is None else str(val)


def _extract_stack(obj: Any) -> tuple[str, ...]:
    raw = obj.get("stack") if isinstance(obj, dict) else getattr(obj, "stack", None)
    if raw is None:
        return ()
    if isinstance(raw, (list, tuple, set)):
        return tuple(str(item).strip() for item in raw if str(item).strip())
    if isinstance(raw, str):
        return tuple(item.strip() for item in raw.split(",") if item.strip())
    s = str(raw).strip()
    return (s,) if s else ()


def _is_safe_http_url(url: str) -> bool:
    lowered = (url or "").strip().lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


def _format_net_usd(value: float | None) -> str:
    if value is None:
        return "N/A"
    return f"${value:,.2f}"


def _normalize_cards(cards: Sequence[USOrderCard] | Any) -> Sequence[USOrderCard]:
    if hasattr(cards, "matched"):
        return build_us_order_cards([m.lead for m in cards.matched])
    return cards


def build_us_order_cards(leads: Sequence[Any], *, usd_kzt_rate: float = 505.0, max_cards: int = 25) -> list[USOrderCard]:
    cards = []
    for lead in leads:
        title = _extract_field(lead, "title")
        text = _extract_field(lead, "text")
        url = _extract_field(lead, "url").strip() or _extract_field(lead, "msg_link").strip()
        source = _extract_field(lead, "source_key")
        loc = _extract_field(lead, "location")
        budget = _extract_field(lead, "budget_hint")
        contact = _extract_field(lead, "contact", "N/A")
        stack = _extract_stack(lead)

        verdict = policy.inspect_us_usd_order(text, title=title, url=url, source_key=source, location=loc, budget_hint=budget)
        if not verdict.allowed:
            continue

        insight = rate_parser.parse_us_rate(text, title=title, budget_hint=budget)
        gross = (insight.min_usd + insight.max_usd) / 2.0 if insight.min_usd and insight.max_usd else 1000.0

        payout = calculator.calculate_rail_payout(gross, verdict.detected_card_rails[0] if verdict.detected_card_rails else "paysend", usd_kzt_rate=usd_kzt_rate)

        score = int(verdict.confidence * 100)
        cards.append(USOrderCard(
            title=title, company="US Tech Firm", source_key=source, url=url, contact=contact,
            rate_badge=rate_parser.format_us_rate_badge(insight), estimated_usd=gross,
            best_rail=payout.display_name, net_usd_on_card=payout.net_usd, net_kzt_on_card=payout.net_kzt,
            tz_badge="🇺🇸 US Timezone" if any(s.startswith("us_") for s in verdict.us_signals) else "🌐 Global",
            policy_badge=policy.format_us_usd_badge(verdict), trust_score=score,
            relevance_score=score, stack=stack, pitch_preview=text[:100] + "..."
        ))
        if len(cards) >= max_cards:
            break
    return cards


def render_us_digest_telegram_html(cards: Sequence[USOrderCard] | Any, *, stats: dict[str, Any] | None = None, title: str = '🇺🇸 US USD → Card Radar Digest') -> str:
    card_list = _normalize_cards(cards)
    lines = [f"<b>{html.escape(title)}</b>", ""]
    for c in card_list:
        esc_title = html.escape(c.title)
        esc_policy = html.escape(c.policy_badge)
        esc_tz = html.escape(c.tz_badge)
        esc_rate = html.escape(c.rate_badge)
        esc_rail = html.escape(c.best_rail)
        esc_net = html.escape(_format_net_usd(c.net_usd_on_card))
        lines.append(f"<b>{esc_title}</b> | {esc_policy} {esc_tz}")
        lines.append(f"Rate: {esc_rate} | Net: <code>{esc_net}</code> via {esc_rail}")
        if _is_safe_http_url(c.url):
            lines.append(f'<a href="{html.escape(c.url)}">View Order</a>')
        lines.append("")
    return "\n".join(lines)


def render_us_digest_markdown(cards: Sequence[USOrderCard] | Any, *, stats: dict[str, Any] | None = None) -> str:
    card_list = _normalize_cards(cards)
    lines = ["# 🇺🇸 US USD → Card Radar", ""]
    for c in card_list:
        lines.append(f"### {c.title}")
        lines.append(f"- {c.policy_badge} {c.tz_badge}")
        lines.append(f"- Rate: {c.rate_badge} | Payout: {_format_net_usd(c.net_usd_on_card)} via {c.best_rail}")
        if _is_safe_http_url(c.url):
            lines.append(f"[Link]({c.url}) - Contact: {c.contact}")
        else:
            lines.append(f"Contact: {c.contact}")
        lines.append("")
    return "\n".join(lines)


def render_us_digest_html_page(cards: Sequence[USOrderCard] | Any, *, stats: dict[str, Any] | None = None, title: str = 'US USD → Card Radar Report') -> str:
    card_list = _normalize_cards(cards)
    parts = []
    for c in card_list:
        esc_title = html.escape(c.title)
        esc_policy = html.escape(c.policy_badge)
        esc_tz = html.escape(c.tz_badge)
        esc_rate = html.escape(c.rate_badge)
        esc_rail = html.escape(c.best_rail)
        esc_contact = html.escape(c.contact)
        esc_net = html.escape(_format_net_usd(c.net_usd_on_card))
        link_html = f"<a href='{html.escape(c.url)}'>Details</a>" if _is_safe_http_url(c.url) else ""
        parts.append(
            f"<div class='card'><h2>{esc_title}</h2>"
            f"<p>{esc_policy} {esc_tz} | Rate: {esc_rate} | <b>Net: {esc_net}</b> via {esc_rail} | Contact: {esc_contact}</p>"
            f"{link_html}</div>"
        )
    html_cards = "".join(parts)
    return f"<html><body style='background:#121212;color:#eee;font-family:sans-serif;'><h1>{html.escape(title)}</h1>{html_cards}</body></html>"


def export_us_digest_html(path: str | Path, cards: Sequence[USOrderCard] | Any, *, stats: dict[str, Any] | None = None) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_us_digest_html_page(cards, stats=stats), encoding="utf-8")
    return p
