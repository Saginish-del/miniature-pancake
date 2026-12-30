"""Multi-channel VIP order alert dispatcher (Webhook, Discord, Slack, ntfy).

Uses only the Python standard library (``urllib.request``) plus local project
modules (``contracts``, ``budget_intelligence``, ``kzt_kz_sources``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

from budget_intelligence import BudgetInsight, format_budget_badge, parse_budget_insight
from contracts import Lead
from kzt_kz_sources import KZMarketSignal, detect_kz_market_signal, format_kz_badge

__all__ = [
    "AlertChannel",
    "AlertDispatchResult",
    "AlertRouter",
    "VALID_CHANNEL_KINDS",
    "build_alert_payload",
]

VALID_CHANNEL_KINDS: tuple[str, ...] = ("webhook", "discord", "slack", "ntfy")

_DISCORD_COLOR_KZT: int = 0xF5B301  # gold
_DISCORD_COLOR_CRYPTO: int = 0x8A2BE2  # purple
_DISCORD_COLOR_DEFAULT: int = 0x3498DB  # blue

AlertSender = Callable[[str, bytes, dict[str, str], float], Any]


@dataclass(slots=True)
class AlertChannel:
    """Configuration for a single outbound alert destination."""

    kind: str
    url: str
    min_score: int = 80
    crypto_or_kzt_only: bool = False
    headers: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        normalized_kind = str(self.kind or "").strip().lower()
        if normalized_kind not in VALID_CHANNEL_KINDS:
            raise ValueError(
                f"Invalid AlertChannel.kind: {self.kind!r} "
                f"(expected one of {VALID_CHANNEL_KINDS})"
            )
        self.kind = normalized_kind
        self.url = str(self.url or "").strip()
        if not self.url:
            raise ValueError("AlertChannel.url cannot be empty")
        self.min_score = max(0, min(100, int(self.min_score)))
        self.crypto_or_kzt_only = bool(self.crypto_or_kzt_only)
        if not isinstance(self.headers, dict):
            self.headers = dict(self.headers)


@dataclass(slots=True)
class AlertDispatchResult:
    """Result of attempting to dispatch a lead alert to a single channel."""

    channel_kind: str
    url: str
    sent: bool
    status_code: int
    error: str


def _lead_dedup_key(lead: Lead) -> str:
    if lead.id is not None:
        return f"id:{lead.id}"
    if lead.external_id:
        return f"{lead.source_type}:{lead.external_id}"
    return f"{lead.source_type}:{lead.chat_id}:{lead.message_id}"


def _resolve_lead_context(
    lead: Lead,
) -> tuple[str, BudgetInsight, str, KZMarketSignal, str, bool, bool]:
    title = (lead.title or "").strip()
    if not title:
        first_line = (lead.text or "").strip().splitlines()[0] if (lead.text or "").strip() else ""
        title = first_line[:96] if first_line else f"Lead #{lead.message_id}"

    budget_insight = BudgetInsight("", None, None, "", False, "unknown", True)
    if lead.budget and lead.budget.strip().lower() != "не указан":
        budget_insight = parse_budget_insight(lead.budget)
    if budget_insight.usd_estimate is None and lead.text:
        budget_insight = parse_budget_insight(lead.text)
    budget_badge = format_budget_badge(budget_insight)

    kz_signal = detect_kz_market_signal(
        f"{lead.title or ''} {lead.text or ''}",
        source_key=lead.source_key or lead.chat_id,
    )
    kz_badge = format_kz_badge(kz_signal)

    is_kzt = bool(lead.is_kzt_payment or kz_signal.is_kzt)
    is_crypto = bool(lead.is_crypto_payment)
    return title, budget_insight, budget_badge, kz_signal, kz_badge, is_kzt, is_crypto


def _payment_label(lead: Lead, is_kzt: bool, is_crypto: bool) -> str:
    tags: list[str] = []
    if is_kzt:
        tags.append("KZT")
    if is_crypto:
        tags.append("Crypto")
    if lead.payment_methods:
        extras = [m for m in lead.payment_methods if m.lower() not in {"kzt", "crypto"}]
        if extras:
            tags.append(", ".join(extras[:3]))
    return " / ".join(tags) if tags else "не указан"


def _truncate(text: str, max_len: int) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max(0, max_len - 1)].rstrip() + "…"


def _ascii_header(value: str, fallback: str = "VIP Lead Alert") -> str:
    encoded = value.encode("ascii", errors="ignore").decode("ascii").strip()
    encoded = " ".join(encoded.splitlines()).strip()
    return encoded[:200] if encoded else fallback


def build_alert_payload(lead: Lead, channel_kind: str) -> tuple[bytes, dict[str, str]]:
    """Build HTTP request body bytes and headers tailored for ``channel_kind``."""
    kind = str(channel_kind or "").strip().lower()
    if kind not in VALID_CHANNEL_KINDS:
        raise ValueError(
            f"Unsupported channel_kind: {channel_kind!r} (expected one of {VALID_CHANNEL_KINDS})"
        )

    title, budget_insight, budget_badge, kz_signal, kz_badge, is_kzt, is_crypto = (
        _resolve_lead_context(lead)
    )
    payment = _payment_label(lead, is_kzt, is_crypto)
    budget_display = lead.budget or "не указан"
    if budget_badge and budget_badge not in budget_display:
        budget_display = f"{budget_display} ({budget_badge})" if budget_display != "не указан" else budget_badge
    stack_str = ", ".join(lead.stack[:8]) if lead.stack else "не указан"
    contact_str = lead.contact or "не указан"
    source_label = f"{lead.source_type}:{lead.source_key or lead.chat_id}"
    snippet = _truncate(lead.text, 500)
    url = (lead.msg_link or "").strip()

    if kind == "webhook":
        payload: dict[str, Any] = {
            "event": "vip_lead",
            "lead_key": _lead_dedup_key(lead),
            "id": lead.id,
            "title": title,
            "score": lead.relevance_score,
            "source_type": lead.source_type,
            "source_key": lead.source_key or lead.chat_id,
            "chat_title": lead.chat_title,
            "url": url,
            "budget": lead.budget or "не указан",
            "budget_badge": budget_badge,
            "budget_usd": lead.budget_usd if lead.budget_usd is not None else budget_insight.usd_estimate,
            "is_kzt_payment": is_kzt,
            "is_crypto_payment": is_crypto,
            "payment_methods": list(lead.payment_methods),
            "is_kz_local": kz_signal.is_kz_local,
            "kz_badge": kz_badge,
            "stack": list(lead.stack),
            "contact": contact_str,
            "category": lead.category,
            "reason": lead.reason,
            "text": snippet,
            "published_at": lead.published_at,
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return body, {"Content-Type": "application/json; charset=utf-8"}

    if kind == "discord":
        if is_kzt:
            color = _DISCORD_COLOR_KZT
        elif is_crypto:
            color = _DISCORD_COLOR_CRYPTO
        else:
            color = _DISCORD_COLOR_DEFAULT

        badges = [b for b in (kz_badge, budget_badge) if b]
        content_prefix = f"[{lead.relevance_score}/100] "
        if badges:
            content_prefix += " ".join(badges) + " — "
        content = f"{content_prefix}{_truncate(title, 120)}"

        fields: list[dict[str, Any]] = [
            {"name": "Score", "value": f"{lead.relevance_score}/100", "inline": True},
            {"name": "Budget", "value": _truncate(budget_display, 120), "inline": True},
            {"name": "Payment", "value": _truncate(payment, 120), "inline": True},
            {"name": "Source", "value": _truncate(source_label, 120), "inline": True},
            {"name": "Contact", "value": _truncate(contact_str, 120), "inline": True},
            {"name": "Stack", "value": _truncate(stack_str, 180), "inline": False},
        ]
        embed: dict[str, Any] = {
            "title": _truncate(title, 250),
            "description": snippet,
            "color": color,
            "fields": fields,
        }
        if url:
            embed["url"] = url
        if lead.chat_title:
            embed["footer"] = {"text": _truncate(lead.chat_title, 100)}

        discord_payload = {
            "content": _truncate(content, 2000),
            "embeds": [embed],
        }
        body = json.dumps(discord_payload, ensure_ascii=False).encode("utf-8")
        return body, {"Content-Type": "application/json; charset=utf-8"}

    if kind == "slack":
        header_text = _truncate(f"[{lead.relevance_score}/100] {title}", 150)
        badges_line = " · ".join(b for b in (kz_badge, budget_badge) if b)
        summary_text = f"{header_text}" + (f" | {badges_line}" if badges_line else "")

        blocks: list[dict[str, Any]] = [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": header_text, "emoji": True},
            },
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*Score:*\n{lead.relevance_score}/100"},
                    {"type": "mrkdwn", "text": f"*Budget:*\n{_truncate(budget_display, 120)}"},
                    {"type": "mrkdwn", "text": f"*Payment:*\n{_truncate(payment, 120)}"},
                    {"type": "mrkdwn", "text": f"*Source:*\n{_truncate(source_label, 120)}"},
                    {"type": "mrkdwn", "text": f"*Contact:*\n{_truncate(contact_str, 120)}"},
                    {"type": "mrkdwn", "text": f"*Stack:*\n{_truncate(stack_str, 160)}"},
                ],
            },
        ]
        if snippet:
            body_mrkdwn = f"{snippet}\n<{url}|Open post>" if url else snippet
            blocks.append(
                {
                    "type": "section",
                    "text": {"type": "mrkdwn", "text": _truncate(body_mrkdwn, 2900)},
                }
            )
        elif url:
            blocks.append(
                {
                    "type": "section",
                    "text": {"type": "mrkdwn", "text": f"<{url}|Open post>"},
                }
            )

        slack_payload = {
            "text": summary_text,
            "blocks": blocks,
        }
        body = json.dumps(slack_payload, ensure_ascii=False).encode("utf-8")
        return body, {"Content-Type": "application/json; charset=utf-8"}

    # ntfy plain-text push notification
    priority = "urgent" if lead.relevance_score >= 92 else ("high" if lead.relevance_score >= 82 else "default")
    tags: list[str] = ["rocket"]
    if is_kzt or kz_signal.is_kz_local:
        tags.append("kz")
    if is_crypto:
        tags.append("coin")
    if budget_insight.tier == "high_value":
        tags.append("moneybag")

    lines = [
        title,
        f"Score: {lead.relevance_score}/100 | Source: {source_label}",
        f"Budget: {budget_display} | Payment: {payment}",
        f"Stack: {stack_str}",
        f"Contact: {contact_str}",
    ]
    if kz_badge:
        lines.append(kz_badge)
    if snippet:
        lines.append("")
        lines.append(snippet)
    if url:
        lines.append("")
        lines.append(url)

    ntfy_body = "\n".join(lines).encode("utf-8")
    ntfy_headers = {
        "Content-Type": "text/plain; charset=utf-8",
        "Title": _ascii_header(f"[{lead.relevance_score}/100] {title}"),
        "Priority": priority,
        "Tags": ",".join(tags),
    }
    return ntfy_body, ntfy_headers


def _default_http_sender(
    url: str,
    body: bytes,
    headers: dict[str, str],
    timeout_sec: float,
) -> tuple[int, str]:
    parsed = urllib.parse.urlsplit((url or "").strip())
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return 0, f"Unsupported alert URL scheme: {parsed.scheme!r}"
    req = urllib.request.Request(url=url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            code = int(getattr(resp, "status", resp.getcode()))
            resp.read(1024 * 1024)
            return code, ""
    except urllib.error.HTTPError as exc:
        return int(exc.code), str(exc.reason or exc)
    except Exception as exc:
        return 0, str(exc)


class AlertRouter:
    """Dispatches qualifying leads to configured outbound alert channels with dedup."""

    def __init__(self, channels: list[AlertChannel] | None = None) -> None:
        self.channels: list[AlertChannel] = list(channels) if channels else []
        self._sent_keys: set[tuple[str, str]] = set()

    def should_alert(self, lead: Lead, channel: AlertChannel) -> bool:
        """Return True if ``lead`` passes score, payment, and dedup gates for ``channel``."""
        if lead.relevance_score < channel.min_score:
            return False
        if channel.crypto_or_kzt_only:
            is_kzt = bool(lead.is_kzt_payment)
            if not is_kzt:
                kz_signal = detect_kz_market_signal(
                    f"{lead.title or ''} {lead.text or ''}",
                    source_key=lead.source_key or lead.chat_id,
                )
                is_kzt = kz_signal.is_kzt
            if not (lead.is_crypto_payment or is_kzt):
                return False
        dedup_key = (channel.url, _lead_dedup_key(lead))
        return dedup_key not in self._sent_keys

    def dispatch_lead(
        self,
        lead: Lead,
        *,
        timeout_sec: float = 10.0,
        sender: AlertSender | None = None,
    ) -> list[AlertDispatchResult]:
        """Send ``lead`` to every eligible channel and return per-channel results."""
        active_sender: AlertSender = sender if sender is not None else _default_http_sender
        lead_key = _lead_dedup_key(lead)
        results: list[AlertDispatchResult] = []

        for channel in self.channels:
            if not self.should_alert(lead, channel):
                continue

            body, payload_headers = build_alert_payload(lead, channel.kind)
            merged_headers = dict(payload_headers)
            merged_headers.update(channel.headers)

            try:
                outcome = active_sender(channel.url, body, merged_headers, timeout_sec)
                if isinstance(outcome, AlertDispatchResult):
                    result = outcome
                elif isinstance(outcome, tuple) and len(outcome) == 2:
                    status_code = int(outcome[0])
                    error = str(outcome[1] or "")
                    sent = (200 <= status_code < 300) and not error
                    result = AlertDispatchResult(
                        channel_kind=channel.kind,
                        url=channel.url,
                        sent=sent,
                        status_code=status_code,
                        error=error,
                    )
                elif isinstance(outcome, int):
                    status_code = int(outcome)
                    sent = 200 <= status_code < 300
                    result = AlertDispatchResult(
                        channel_kind=channel.kind,
                        url=channel.url,
                        sent=sent,
                        status_code=status_code,
                        error="" if sent else f"HTTP {status_code}",
                    )
                else:
                    result = AlertDispatchResult(
                        channel_kind=channel.kind,
                        url=channel.url,
                        sent=bool(outcome),
                        status_code=200 if outcome else 0,
                        error="" if outcome else "sender returned falsy result",
                    )
            except Exception as exc:
                result = AlertDispatchResult(
                    channel_kind=channel.kind,
                    url=channel.url,
                    sent=False,
                    status_code=0,
                    error=str(exc),
                )

            if result.sent:
                self._sent_keys.add((channel.url, lead_key))
            results.append(result)

        return results
