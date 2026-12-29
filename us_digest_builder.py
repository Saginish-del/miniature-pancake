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
        return str(obj.get(field, default))
    return str(getattr(obj, field, default))

def build_us_order_cards(leads: Sequence[Any], *, usd_kzt_rate: float = 505.0, max_cards: int = 25) -> list[USOrderCard]:
    cards = []
    for lead in leads:
        title = _extract_field(lead, "title")
        text = _extract_field(lead, "text")
        url = _extract_field(lead, "url")
        source = _extract_field(lead, "source_key")
        loc = _extract_field(lead, "location")
        budget = _extract_field(lead, "budget_hint")
        contact = _extract_field(lead, "contact", "N/A")
        stack = tuple(_extract_field(lead, "stack").split(",")) if hasattr(lead, "stack") or isinstance(lead, dict) else ()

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
        if len(cards) >= max_cards: break
    return cards

def render_us_digest_telegram_html(cards: Sequence[USOrderCard], *, stats: dict[str, Any] | None = None, title: str = '🇺🇸 US USD → Card Radar Digest') -> str:
    lines = [f"<b>{html.escape(title)}</b>", ""]
    for c in cards:
        lines.append(f"<b>{html.escape(c.title)}</b> | {c.policy_badge} {c.tz_badge}")
        lines.append(f"Rate: {c.rate_badge} | Net: <code>${c.net_usd_on_card:,.2f}</code> via {c.best_rail}")
        lines.append(f"<a href=\"{c.url}\">View Order</a>")
        lines.append("")
    return "\n".join(lines)

def render_us_digest_markdown(cards: Sequence[USOrderCard], *, stats: dict[str, Any] | None = None) -> str:
    lines = ["# 🇺🇸 US USD → Card Radar", ""]
    for c in cards:
        lines.append(f"### {c.title}")
        lines.append(f"- {c.policy_badge} {c.tz_badge}")
        lines.append(f"- Rate: {c.rate_badge} | Payout: ${c.net_usd_on_card:,.2f} via {c.best_rail}")
        lines.append(f"[Link]({c.url}) - Contact: {c.contact}")
        lines.append("")
    return "\n".join(lines)

def render_us_digest_html_page(cards: Sequence[USOrderCard], *, stats: dict[str, Any] | None = None, title: str = 'US USD → Card Radar Report') -> str:
    html_cards = "".join(f"<div class='card'><h2>{html.escape(c.title)}</h2><p>{c.policy_badge} {c.tz_badge} | <b>Net: ${c.net_usd_on_card:,.2f}</b></p><a href='{c.url}'>Details</a></div>" for c in cards)
    return f"<html><body style='background:#121212;color:#eee;font-family:sans-serif;'><h1>{html.escape(title)}</h1>{html_cards}</body></html>"

def export_us_digest_html(path: str | Path, cards: Sequence[USOrderCard], *, stats: dict[str, Any] | None = None) -> Path:
    p = Path(path)
    p.write_text(render_us_digest_html_page(cards), encoding="utf-8")
    return p