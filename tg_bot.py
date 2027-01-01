"""Telegram bot interface (aiogram 3.x) for multi-source freelance & crypto-bounty radar."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import datetime, timezone
import html
import logging
from pathlib import Path
import time
import urllib.parse

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from channel_discovery import normalize_channel_link
from contracts import (
    BotConfig,
    DEFAULT_POLL_INTERVAL_SEC,
    DiscoveredChannel,
    EXTERNAL_SOURCE_TYPES,
    ExternalSource,
    Lead,
    LeadStorageProtocol,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TELEGRAM,
    SOURCE_TG_WEB,
    STATUS_APPLIED,
    STATUS_NEW,
    STATUS_SKIPPED,
    ScoutServiceProtocol,
    SourceType,
    StorageStats,
    VALID_SOURCES,
    normalize_author,
    normalize_chat_id,
    normalize_source_target,
)
from scoring import generate_draft_reply_async

logger = logging.getLogger(__name__)

_MAX_TEXT_LENGTH = 400
_MAX_COPY_TEXT_LENGTH = 256
_SEND_INTERVAL_SEC = 0.25
_VALID_LEAD_ACTIONS = frozenset({"draft", "redraft", "apply", "skip", "mute", "ipdocs"})
_STATUS_LABELS = {
    STATUS_NEW: "🆕 Новый",
    STATUS_APPLIED: "✅ В работе",
    STATUS_SKIPPED: "⏭ Скип",
}
_SOURCE_LABELS = {
    SOURCE_TELEGRAM: "Telegram",
    SOURCE_TG_WEB: "TG Web",
    SOURCE_REDDIT: "Reddit",
    SOURCE_GITHUB: "GitHub",
    SOURCE_SUPERTEAM: "Superteam",
    SOURCE_RSS: "RSS",
}
_SOURCE_ALIASES: dict[str, SourceType] = {
    "tg": SOURCE_TELEGRAM,
    "telegram": SOURCE_TELEGRAM,
    "tgweb": SOURCE_TG_WEB,
    "tg_web": SOURCE_TG_WEB,
    "reddit": SOURCE_REDDIT,
    "github": SOURCE_GITHUB,
    "gh": SOURCE_GITHUB,
    "superteam": SOURCE_SUPERTEAM,
    "st": SOURCE_SUPERTEAM,
    "rss": SOURCE_RSS,
}


def _truncate_snippet(text: str, max_len: int = _MAX_TEXT_LENGTH) -> str:
    """Truncate text cleanly to at most `max_len` characters on a word boundary."""
    cleaned = (text or "").strip()
    if len(cleaned) <= max_len:
        return cleaned
    cutoff = max(1, max_len - 3)
    snippet = cleaned[:cutoff]
    last_space = snippet.rfind(" ")
    if last_space > cutoff // 2:
        snippet = snippet[:last_space]
    return snippet.rstrip(" ,.;:-\n\t") + "..."


def _extract_command_arg(text: str | None) -> str:
    """Extract the argument string after a /command token."""
    if not text:
        return ""
    parts = text.strip().split(maxsplit=1)
    if len(parts) < 2:
        return ""
    return parts[1].strip()


def _parse_iso_utc(raw: str) -> datetime | None:
    if not raw:
        return None
    normalized = raw.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_relative_freshness(published_at: str) -> str:
    dt = _parse_iso_utc(published_at)
    if dt is None:
        return ""
    delta_sec = max(0, int((datetime.now(timezone.utc) - dt).total_seconds()))
    if delta_sec < 60:
        return "⚡ только что"
    mins = delta_sec // 60
    if mins < 60:
        return f"⚡ {mins} мин назад"
    hours = mins // 60
    if hours < 24:
        return f"🕒 {hours} ч назад"
    days = hours // 24
    return f"📅 {days} дн назад"


def _format_channel_list(channels: Sequence[str]) -> str:
    if not channels:
        return "не заданы"
    return ", ".join(f"@{html.escape(str(ch).lstrip('@'))}" for ch in channels)


def _clean_reddit_author(author: str) -> str:
    raw = (author or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("reddit:"):
        raw = raw[7:]
    if raw.lower().startswith("/u/"):
        raw = raw[3:]
    elif raw.lower().startswith("u/"):
        raw = raw[2:]
    raw = raw.lstrip("@").strip().strip("/")
    if raw.lower() in {"[deleted]", "[removed]", "deleted", "removed", "automoderator"}:
        return ""
    return raw


def _format_source_header(lead: Lead) -> str:
    stype = str(lead.source_type or SOURCE_TELEGRAM).strip().lower()
    if stype == SOURCE_REDDIT:
        sub = (lead.source_key or lead.chat_id or "").strip()
        if sub.lower().startswith("reddit:"):
            sub = sub[7:]
        if sub.lower().startswith("r/"):
            sub = sub[2:]
        sub = sub.strip("/")
        return f"🟠 Reddit · r/{html.escape(sub or 'reddit')}"
    if stype == SOURCE_GITHUB:
        repo = (lead.chat_title or lead.source_key or lead.chat_id or "").strip()
        if repo.lower().startswith("github:"):
            repo = repo[7:]
        return f"🐙 GitHub Bounty · {html.escape(repo or 'github')}"
    if stype == SOURCE_SUPERTEAM:
        title = (lead.chat_title or lead.source_key or "Superteam Earn").strip()
        return f"⚡ Superteam Earn · {html.escape(title)}"
    if stype == SOURCE_TG_WEB:
        ch = (lead.source_key or lead.chat_id or "").strip()
        if ch.lower().startswith("tg_web:"):
            ch = ch[7:]
        ch = ch.lstrip("@")
        if lead.chat_title and lead.chat_title.lstrip("@").lower() != ch.lower():
            return f"📨 TG Web · {html.escape(lead.chat_title)} (@{html.escape(ch)})"
        return f"📨 TG Web · @{html.escape(ch or 'channel')}"
    if stype == SOURCE_RSS:
        title = (lead.chat_title or lead.source_key or lead.chat_id or "").strip()
        if title.lower().startswith("rss:"):
            title = title[4:]
        return f"📡 RSS · {html.escape(title or 'feed')}"

    chat_handle = f"@{html.escape(lead.chat_id)}"
    if lead.chat_title:
        return f"{html.escape(lead.chat_title)} ({chat_handle})"
    return chat_handle


def format_channels_message(
    active_channels: Sequence[str],
    stored_channels: Sequence[DiscoveredChannel],
) -> str:
    """Format active and stored discovered channels list as an HTML message."""
    active_text = _format_channel_list(active_channels)
    lines = [
        "<b>📦 Управление каналами</b>",
        f"<b>Активные каналы ({len(active_channels)}):</b> {active_text}",
        "",
        f"<b>База каналов ({len(stored_channels)}):</b>",
    ]
    if not stored_channels:
        lines.append("<i>Нет сохраненных каналов в базе.</i>")
    else:
        for ch in stored_channels:
            username = html.escape(ch.username)
            title = html.escape(ch.title or ch.username)
            status_icon = "🟢" if ch.is_active else "🔴"
            validated_icon = " ✓" if ch.is_validated else ""
            subscribers = int(ch.subscribers or 0)
            sub_text = f" ({subscribers} подписчиков)" if subscribers > 0 else ""
            source = html.escape(ch.source or "manual")
            lines.append(
                f"{status_icon} <b>@{username}</b> — {title}{sub_text} [{source}]{validated_icon}"
            )
    lines.extend(
        [
            "",
            "<i>Добавить: /addchannel @username | Удалить: /delchannel @username</i>",
        ]
    )
    return "\n".join(lines)


def format_sources_message(sources: Sequence[ExternalSource]) -> str:
    """Format external sources (Reddit/GitHub/RSS) with status and last errors."""
    lines = [f"<b>🌐 Внешние источники ({len(sources)})</b>"]
    if not sources:
        lines.append("<i>Нет сохранённых внешних источников в базе.</i>")
    else:
        for src in sources:
            icon = "🟢" if src.is_active else "🔴"
            type_label = _SOURCE_LABELS.get(src.source_type, src.source_type)
            label = html.escape(src.label or src.target)
            target = html.escape(src.target)
            sid = src.id if src.id is not None else "?"
            line = f"{icon} <b>#{sid}</b> [{html.escape(type_label)}] <b>{label}</b>"
            if src.label and src.label != src.target:
                line += f" (<code>{target}</code>)"
            if src.last_error:
                line += f"\n   ⚠️ <i>{html.escape(_truncate_snippet(src.last_error, 120))}</i>"
            lines.append(line)
    lines.extend(
        [
            "",
            "<i>Добавить: /addsource &lt;reddit|github|rss&gt; &lt;target&gt; [label]</i>",
            "<i>Удалить: /delsource &lt;id|target&gt; | Вкл/выкл: /toggle &lt;tg|reddit|github|rss|id&gt;</i>",
        ]
    )
    return "\n".join(lines)


def build_sources_keyboard(sources: Sequence[ExternalSource]) -> InlineKeyboardMarkup | None:
    """Build inline toggle buttons for external sources."""
    buttons: list[InlineKeyboardButton] = []
    for src in sources:
        if src.id is None:
            continue
        icon = "🟢" if src.is_active else "🔴"
        short_label = (src.label or src.target)[:22]
        buttons.append(
            InlineKeyboardButton(
                text=f"{icon} #{src.id} {short_label}",
                callback_data=f"src:toggle:{src.id}",
            )
        )
    if not buttons:
        return None
    rows: list[list[InlineKeyboardButton]] = []
    for idx in range(0, len(buttons), 2):
        rows.append(buttons[idx : idx + 2])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def format_lead_message(lead: Lead) -> str:
    """Format a Lead into an HTML Telegram card with full escaping and priority badges."""
    lines: list[str] = []

    # Invariant: KZT priority badge MUST be the very first line when is_kzt_payment is True
    if lead.is_kzt_payment:
        lines.append("🔥 ПРИОРИТЕТ | #оплата_тг")

    if lead.is_crypto_payment:
        if lead.payment_methods:
            methods = "/".join(html.escape(str(m).upper()) for m in lead.payment_methods[:4])
            lines.append(f"🪙 CRYPTO ({methods}) | #crypto_nokyc")
        else:
            lines.append("🪙 CRYPTO | #crypto_nokyc")

    source_header = _format_source_header(lead)
    status_label = _STATUS_LABELS.get(lead.status, html.escape(str(lead.status)))
    budget = html.escape(lead.budget or "не указан")
    stack = html.escape(", ".join(str(item) for item in lead.stack)) if lead.stack else "не определён"
    contact = html.escape(lead.contact or "не указан")

    snippet = _truncate_snippet(lead.text or "", _MAX_TEXT_LENGTH)
    escaped_text = html.escape(snippet)

    if lead.title and lead.title.strip():
        lines.append(f"<b>📌 {html.escape(lead.title.strip())}</b>")
        field_label = "Канал" if lead.source_type == SOURCE_TELEGRAM else "Источник"
        lines.append(f"<b>{field_label}:</b> {source_header}")
    else:
        lines.append(f"<b>{source_header}</b>")

    lines.append(f"<b>Статус:</b> {status_label}")
    lines.append(f"<b>Релевантность:</b> {int(lead.relevance_score)}/100")

    if lead.category and lead.category.strip():
        lines.append(f"<b>Категория:</b> {html.escape(lead.category.strip())}")

    lines.extend(
        [
            f"<b>Бюджет:</b> {budget}",
            f"<b>Стек:</b> {stack}",
            f"<b>Контакт:</b> {contact}",
        ]
    )

    if lead.published_at:
        formatted_date = html.escape(lead.published_at[:16].replace("T", " "))
        freshness = _format_relative_freshness(lead.published_at)
        if freshness:
            lines.append(f"<b>Дата:</b> {freshness} ({formatted_date})")
        else:
            lines.append(f"<b>Дата:</b> {formatted_date}")

    if lead.msg_link:
        escaped_link = html.escape(lead.msg_link, quote=True)
        lines.append(f'<b>Ссылка:</b> <a href="{escaped_link}">Открыть сообщение</a>')

    if escaped_text:
        lines.append("")
        lines.append(escaped_text)

    if lead.draft_reply and lead.draft_reply.strip():
        lang_code = (lead.language or ("en" if lead.source_type in (SOURCE_REDDIT, SOURCE_GITHUB) else "ru")).upper()
        lines.append("")
        lines.append(f"<b>💬 Готовый отклик ({html.escape(lang_code)}):</b>")
        lines.append(f"<pre>{html.escape(lead.draft_reply.strip())}</pre>")

    return "\n".join(lines)


def format_stats_message(
    stats: StorageStats,
    *,
    paused: bool = False,
    channels: Sequence[str] = (),
    poll_interval_sec: int = DEFAULT_POLL_INTERVAL_SEC,
    discovered_channels_count: int | None = None,
    total_channels_count: int | None = None,
    filter_model: str | None = None,
    active_sources_count: int | None = None,
    total_sources_count: int | None = None,
    muted_authors_count: int | None = None,
    min_score: int | None = None,
    min_budget_usd: float | None = None,
    crypto_only_external: bool | None = None,
    external_poll_interval_sec: int | None = None,
) -> str:
    """Format storage and multi-source radar statistics as an HTML Telegram message."""
    poll_status = "⏸ На паузе" if paused else "▶️ Активен"
    channels_text = _format_channel_list(channels)
    lines = [
        "<b>📊 Статистика радара</b>",
        f"<b>Всего лидов:</b> {int(stats.total)}",
        f"<b>Новых:</b> {int(stats.new)}",
        f"<b>В работе:</b> {int(stats.applied)}",
        f"<b>Пропущено:</b> {int(stats.skipped)}",
        f"<b>Крипто-лидов:</b> {int(stats.crypto_leads)} | <b>KZT:</b> {int(stats.kzt_leads)}",
    ]
    if stats.by_source:
        breakdown = ", ".join(
            f"{_SOURCE_LABELS.get(src, html.escape(src))}: {int(cnt)}"
            for src, cnt in sorted(stats.by_source.items())
        )
        lines.append(f"<b>По источникам:</b> {breakdown}")

    if discovered_channels_count is not None:
        if total_channels_count is not None:
            lines.append(
                f"<b>TG каналов в базе:</b> {int(discovered_channels_count)} активных / {int(total_channels_count)} всего"
            )
        else:
            lines.append(f"<b>Активных TG каналов:</b> {int(discovered_channels_count)}")
    elif total_channels_count is not None:
        lines.append(f"<b>Всего TG каналов в базе:</b> {int(total_channels_count)}")

    if active_sources_count is not None:
        if total_sources_count is not None:
            lines.append(
                f"<b>Внешних источников:</b> {int(active_sources_count)} активных / {int(total_sources_count)} всего"
            )
        else:
            lines.append(f"<b>Активных внешних источников:</b> {int(active_sources_count)}")

    if muted_authors_count is not None:
        lines.append(f"<b>Замучено авторов:</b> {int(muted_authors_count)}")

    if filter_model:
        lines.append(f"<b>Фильтр LLM:</b> {html.escape(filter_model)}")

    if min_score is not None or min_budget_usd is not None:
        filter_parts: list[str] = []
        if min_score is not None:
            filter_parts.append(f"score≥{int(min_score)}")
        if min_budget_usd is not None:
            filter_parts.append(f"budget≥${float(min_budget_usd):.0f}")
        if crypto_only_external is not None:
            filter_parts.append(f"crypto_only={'on' if crypto_only_external else 'off'}")
        lines.append(f"<b>Фильтры:</b> {', '.join(filter_parts)}")

    interval_line = f"<b>Интервал TG:</b> {int(poll_interval_sec)} сек."
    if external_poll_interval_sec is not None:
        interval_line += f" | <b>Внешние:</b> {int(external_poll_interval_sec)} сек."

    lines.extend(
        [
            "",
            f"<b>Автоопрос:</b> {poll_status}",
            interval_line,
            f"<b>TG каналы:</b> {channels_text}",
        ]
    )
    return "\n".join(lines)


def build_lead_keyboard(lead_id: int, lead: Lead | None = None) -> InlineKeyboardMarkup:
    """Build inline action buttons for a lead card with optional 1-tap CopyTextButton."""
    normalized_id = int(lead_id)
    if lead is None:
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="📝 Черновик отклика",
                        callback_data=f"lead:draft:{normalized_id}",
                    ),
                ],
                [
                    InlineKeyboardButton(
                        text="✅ В работу",
                        callback_data=f"lead:apply:{normalized_id}",
                    ),
                    InlineKeyboardButton(
                        text="⏭ Скип",
                        callback_data=f"lead:skip:{normalized_id}",
                    ),
                ],
            ]
        )

    rows: list[list[InlineKeyboardButton]] = []

    # Row 1: 1-tap CopyTextButton + Redraft (or Draft if empty)
    if lead.draft_reply and lead.draft_reply.strip():
        rows.append(
            [
                InlineKeyboardButton(
                    text="📋 Скопировать отклик",
                    copy_text=CopyTextButton(text=lead.draft_reply.strip()[:_MAX_COPY_TEXT_LENGTH]),
                ),
                InlineKeyboardButton(
                    text="🔄 Новый черновик",
                    callback_data=f"lead:redraft:{normalized_id}",
                ),
            ]
        )
    else:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📝 Черновик отклика",
                    callback_data=f"lead:draft:{normalized_id}",
                ),
            ]
        )

    # Row 2: Direct URL actions
    url_row: list[InlineKeyboardButton] = []
    if lead.msg_link and lead.msg_link.startswith(("http://", "https://")):
        url_row.append(InlineKeyboardButton(text="🔗 Открыть", url=lead.msg_link))

    if lead.source_type == SOURCE_REDDIT and lead.author:
        clean_author = _clean_reddit_author(lead.author)
        if clean_author:
            subject = urllib.parse.quote(lead.title or "Re: your post", safe="")
            dm_url = (
                f"https://www.reddit.com/message/compose/"
                f"?to={urllib.parse.quote(clean_author, safe='')}&subject={subject}"
            )
            url_row.append(InlineKeyboardButton(text="✉️ DM автору", url=dm_url))
    elif lead.source_type == SOURCE_TELEGRAM and lead.contact and lead.contact.startswith("@"):
        username = lead.contact.lstrip("@").strip()
        if username and " " not in username:
            url_row.append(InlineKeyboardButton(text="✉️ Написать", url=f"https://t.me/{username}"))

    if url_row:
        rows.append(url_row)

    # Row 3: Status & Mute
    status_row: list[InlineKeyboardButton] = [
        InlineKeyboardButton(text="✅ В работу", callback_data=f"lead:apply:{normalized_id}"),
        InlineKeyboardButton(text="⏭ Скип", callback_data=f"lead:skip:{normalized_id}"),
    ]
    if lead.author or lead.sender_username:
        status_row.append(
            InlineKeyboardButton(text="🔇 Игнор автора", callback_data=f"lead:mute:{normalized_id}")
        )
    status_row.append(
        InlineKeyboardButton(text="🚫 ИП/Доки", callback_data=f"lead:ipdocs:{normalized_id}")
    )
    rows.append(status_row)

    return InlineKeyboardMarkup(inline_keyboard=rows)


def parse_lead_callback(data: str | None) -> tuple[str, int] | None:
    """Parse callback payload of shape 'lead:<action>:<lead_id>'."""
    if not data or not isinstance(data, str):
        return None
    parts = data.split(":")
    if len(parts) != 3 or parts[0] != "lead":
        return None
    action = parts[1]
    if action not in _VALID_LEAD_ACTIONS:
        return None
    try:
        lead_id = int(parts[2])
    except ValueError:
        return None
    return action, lead_id


class ScoutBot:
    """Aiogram 3 bot wrapper with multi-source radar polling and admin-only controls."""

    def __init__(
        self,
        config: BotConfig,
        storage: LeadStorageProtocol,
        scout_service: ScoutServiceProtocol,
    ) -> None:
        self.config = config
        self.storage = storage
        self.scout_service = scout_service
        self.paused: bool = False
        self.last_tg_scan_ts: float = 0.0
        self.last_external_scan_ts: float = 0.0
        self.last_discovery_ts: float = 0.0
        self._stop_event = asyncio.Event()
        self._poll_task: asyncio.Task[None] | None = None
        self.router = Router(name="scout_bot")
        self._register_handlers()

    def _is_admin_message(self, message: Message) -> bool:
        admin_id = self.config.admin_chat_id
        if message.chat.id == admin_id:
            return True
        return message.from_user is not None and message.from_user.id == admin_id

    def _is_admin_callback(self, callback: CallbackQuery) -> bool:
        admin_id = self.config.admin_chat_id
        if callback.from_user is not None and callback.from_user.id == admin_id:
            return True
        if isinstance(callback.message, Message) and callback.message.chat.id == admin_id:
            return True
        return False

    def _get_active_channels(self) -> list[str]:
        if hasattr(self.scout_service, "get_active_channels") and callable(self.scout_service.get_active_channels):
            try:
                ch = self.scout_service.get_active_channels()
                if ch:
                    return list(ch)
            except Exception:
                logger.exception("Failed to retrieve active channels from scout service")
        return list(self.config.channels)

    def _is_source_type_enabled(self, source_type: SourceType) -> bool:
        if hasattr(self.scout_service, "is_source_type_enabled") and callable(
            self.scout_service.is_source_type_enabled
        ):
            try:
                return bool(self.scout_service.is_source_type_enabled(source_type))
            except Exception:
                logger.exception("Failed to check source_type=%s enabled state", source_type)
        stored = self.storage.get_setting(f"source_enabled:{source_type}")
        if stored is not None:
            return stored.strip().lower() not in {"0", "false", "no", "off"}
        return bool(
            {
                SOURCE_TELEGRAM: self.config.telegram_enabled,
                SOURCE_REDDIT: self.config.reddit_enabled,
                SOURCE_GITHUB: self.config.github_enabled,
                SOURCE_RSS: self.config.rss_enabled,
            }.get(source_type, True)
        )

    def _get_effective_min_score(self) -> int:
        if hasattr(self.scout_service, "get_effective_min_score"):
            try:
                return int(self.scout_service.get_effective_min_score())
            except Exception:
                pass
        raw = self.storage.get_setting("min_score")
        if raw is not None:
            try:
                return max(0, min(100, int(raw)))
            except ValueError:
                pass
        return int(self.config.min_score)

    def _get_effective_min_budget_usd(self) -> float:
        if hasattr(self.scout_service, "get_effective_min_budget_usd"):
            try:
                return float(self.scout_service.get_effective_min_budget_usd())
            except Exception:
                pass
        raw = self.storage.get_setting("min_budget_usd")
        if raw is not None:
            try:
                return max(0.0, float(raw))
            except ValueError:
                pass
        return float(self.config.min_budget_usd)

    def _is_crypto_only_external(self) -> bool:
        if hasattr(self.scout_service, "is_crypto_only_external"):
            try:
                return bool(self.scout_service.is_crypto_only_external())
            except Exception:
                pass
        raw = self.storage.get_setting("crypto_only_external")
        if raw is not None:
            return raw.strip().lower() in {"1", "true", "yes", "on"}
        return bool(self.config.crypto_only_external)

    def _is_no_legal_docs_only(self) -> bool:
        if hasattr(self.scout_service, "is_no_legal_docs_only"):
            try:
                return bool(self.scout_service.is_no_legal_docs_only())
            except Exception:
                pass
        raw = self.storage.get_setting("no_legal_docs_only")
        if raw is not None:
            return raw.strip().lower() not in {"0", "false", "no", "off"}
        return bool(getattr(self.config, "no_legal_docs_only", True))

    def _is_strict_platform_wall(self) -> bool:
        raw = self.storage.get_setting("strict_platform_wall")
        if raw is not None and raw.strip() != "":
            return raw.strip().lower() not in {"0", "false", "no", "off"}
        return bool(getattr(self.config, "strict_platform_wall", True))

    def _register_handlers(self) -> None:
        self.router.message.register(self._handle_start, Command("start"))
        self.router.message.register(self._handle_scan, Command("scan"))
        self.router.message.register(self._handle_stats, Command("stats"))
        self.router.message.register(self._handle_health, Command("health"))
        self.router.message.register(self._handle_digest, Command("digest"))
        self.router.message.register(self._handle_search, Command("search"))
        self.router.message.register(self._handle_nodocs, Command("nodocs"))
        self.router.message.register(self._handle_strictdocs, Command("strictdocs"))
        self.router.message.register(self._handle_usmode, Command("usmode"))
        self.router.message.register(self._handle_usscan, Command("usscan"))
        self.router.message.register(self._handle_uscalc, Command("uscalc"))
        self.router.message.register(self._handle_uspayouts, Command("uspayouts"))
        self.router.message.register(self._handle_uspitch, Command("uspitch"))
        self.router.message.register(self._handle_swarmscan, Command("swarmscan"))
        self.router.message.register(self._handle_blueprint, Command("blueprint"))
        self.router.message.register(self._handle_crm, Command("crm"))
        self.router.message.register(self._handle_bounties, Command("bounties"))
        self.router.message.register(self._handle_export, Command("export"))
        self.router.message.register(self._handle_pitch, Command("pitch"))
        self.router.message.register(self._handle_watch, Command("watch"))
        self.router.message.register(self._handle_watchlist, Command("watchlist"))
        self.router.message.register(self._handle_unwatch, Command("unwatch"))
        self.router.message.register(self._handle_analytics, Command("analytics"))
        self.router.message.register(self._handle_presets, Command("presets"))
        self.router.message.register(self._handle_discover, Command("discover"))
        self.router.message.register(self._handle_channels, Command("channels"))
        self.router.message.register(self._handle_addchannel, Command("addchannel"))
        self.router.message.register(self._handle_delchannel, Command("delchannel"))
        self.router.message.register(self._handle_sources, Command("sources"))
        self.router.message.register(self._handle_addsource, Command("addsource"))
        self.router.message.register(self._handle_delsource, Command("delsource"))
        self.router.message.register(self._handle_toggle, Command("toggle"))
        self.router.message.register(self._handle_filters, Command("filters"))
        self.router.message.register(self._handle_minbudget, Command("minbudget"))
        self.router.message.register(self._handle_minscore, Command("minscore"))
        self.router.message.register(self._handle_crypto, Command("crypto"))
        self.router.message.register(self._handle_leads, Command("leads"))
        self.router.message.register(self._handle_mute, Command("mute"))
        self.router.message.register(self._handle_unmute, Command("unmute"))
        self.router.message.register(self._handle_muted, Command("muted"))
        self.router.message.register(self._handle_pause, Command("pause"))
        self.router.message.register(self._handle_resume, Command("resume"))
        self.router.callback_query.register(self._handle_lead_callback, F.data.startswith("lead:"))
        self.router.callback_query.register(self._handle_source_callback, F.data.startswith("src:"))
        self.router.callback_query.register(self._handle_filter_callback, F.data.startswith("flt:"))

    async def _handle_start(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        poll_status = "⏸ На паузе" if self.paused else "▶️ Активен"
        active_ch = self._get_active_channels()
        source_badges = []
        for stype in (SOURCE_TELEGRAM, SOURCE_TG_WEB, SOURCE_SUPERTEAM, SOURCE_GITHUB, SOURCE_RSS, SOURCE_REDDIT):
            icon = "🟢" if self._is_source_type_enabled(stype) else "🔴"
            source_badges.append(f"{icon} {_SOURCE_LABELS[stype]}")
        min_score = self._get_effective_min_score()
        min_budget = self._get_effective_min_budget_usd()
        crypto_only = "on" if self._is_crypto_only_external() else "off"
        no_docs = "on" if self._is_no_legal_docs_only() else "off"
        strict_wall = "on" if self._is_strict_platform_wall() else "off"
        auto_draft = "on" if self.config.auto_draft_enabled else "off"

        if self._is_us_usd_card_mode():
            text = "\n".join(
                [
                    "<b>🤖 AI-Reader Radar v6 готов к работе</b>",
                    "<b>Режим:</b> US USD (Wise/Paysend → карта KZ) + KZ KZT (Kaspi/Halyk) | <b>≤3 дня</b> | <b>0 RUB/РФ</b> | <b>0 вакансий</b>",
                    f"<b>Автоопрос:</b> {poll_status} (каждые {int(self.config.external_poll_interval_sec)}с)",
                    f"<b>Роутер ИИ:</b> <code>{html.escape(self.config.router_url)}</code> ({html.escape(self.config.router_model)})",
                    "",
                    "<b>Основные команды:</b>",
                    "/scan или /swarmscan [лимит] — живой v6 скан (ИИ читает полный текст каждого заказа)",
                    "/blueprint &lt;id&gt; — план выполнения заказа роем агентов + питч",
                    "/uspitch &lt;id&gt; | /uscalc &lt;usd&gt; — питч и расчёт чистых USD/KZT на карту",
                    "/leads [new|applied] — сохранённые заказы в базе",
                    "/health | /stats | /pause | /resume",
                ]
            )
        else:
            text = "\n".join(
                [
                    "<b>📡 TG &amp; Bounty Radar готов к работе</b>",
                    f"<b>Источники:</b> {' | '.join(source_badges)}",
                    f"<b>TG каналы ({len(active_ch)}):</b> {_format_channel_list(active_ch[:10])}",
                    f"<b>Фильтры:</b> score≥{min_score}, budget≥${min_budget:.0f}, crypto_only={crypto_only}, no_ip_docs={no_docs}, strict_kyc_wall={strict_wall}, auto_draft={auto_draft}",
                    f"<b>Интервалы:</b> TG {int(self.config.poll_interval_sec)}с / Внешние {int(self.config.external_poll_interval_sec)}с",
                    f"<b>Автоопрос:</b> {poll_status}",
                    "",
                    "<b>Команды:</b>",
                    "/scan [all|tg|tgweb|superteam|github|rss|reddit] — запустить сканирование",
                    "/swarmscan — v6 AI-Reader скан (US USD + KZ KZT, ≤3 дня)",
                    "/leads [new|applied|crypto|tg|tgweb|superteam|github|rss|reddit] — последние 5 лидов",
                    "/digest [часы] — топ лидов (KZT/Крипта первыми)",
                    "/pitch &lt;id&gt; | /crm | /bounties | /analytics | /presets",
                    "/watch &lt;правило&gt; | /watchlist | /unwatch &lt;id&gt;",
                    "/search &lt;запрос&gt; — поиск по базе лидов",
                    "/health — статус источников и роутера",
                    "/sources | /addsource | /delsource | /toggle",
                    "/filters | /nodocs [on|off] | /strictdocs [on|off] | /minbudget &lt;usd&gt; | /minscore &lt;0-100&gt; | /crypto [on|off]",
                    "/mute &lt;author&gt; | /unmute &lt;author&gt; | /muted",
                    "/channels | /addchannel | /delchannel | /discover",
                    "/stats | /pause | /resume",
                ]
            )
        await message.answer(text, disable_web_page_preview=True)

    def _get_watchlist_store(self) -> Any:
        from watchlist_matcher import WatchlistStore

        store = getattr(self, "_watchlist_store", None)
        if store is None:
            conn = getattr(self.storage, "_conn", None)
            store = WatchlistStore(conn if conn is not None else ":memory:")
            self._watchlist_store = store
        return store

    async def _handle_pitch(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text)
        if not raw_arg or not raw_arg.split()[0].isdigit():
            await message.answer("Использование: <code>/pitch &lt;lead_id&gt;</code>")
            return
        lead_id = int(raw_arg.split()[0])
        lead = self.storage.get_lead(lead_id)
        if lead is None:
            await message.answer(f"ℹ️ Лид #{lead_id} не найден.")
            return
        from proposal_generator import format_proposal_pack_html, generate_proposal_pack

        pack = generate_proposal_pack(lead)
        await message.answer(format_proposal_pack_html(pack), disable_web_page_preview=True)

    async def _handle_watch(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        expr = _extract_command_arg(message.text)
        if not expr:
            await message.answer(
                "Использование: <code>/watch python+kaspi min:100 -wordpress</code> или <code>/watch appsec+usdc</code>"
            )
            return
        from watchlist_matcher import parse_watch_expression

        try:
            rule = parse_watch_expression(expr)
            saved = self._get_watchlist_store().add_rule(rule)
        except Exception as exc:
            await message.answer(f"⚠️ Не удалось добавить правило: {html.escape(str(exc))}")
            return
        await message.answer(f"✅ Правило мониторинга <b>{html.escape(saved.name)}</b> (#{saved.id}) добавлено.")

    async def _handle_watchlist(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        from watchlist_matcher import format_watchlist_html

        rules = self._get_watchlist_store().list_rules(active_only=False)
        await message.answer(format_watchlist_html(rules), disable_web_page_preview=True)

    async def _handle_unwatch(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        target = _extract_command_arg(message.text)
        if not target:
            await message.answer("Использование: <code>/unwatch &lt;id|имя&gt;</code>")
            return
        key: int | str = int(target) if target.isdigit() else target
        removed = self._get_watchlist_store().remove_rule(key)
        if removed:
            await message.answer(f"🗑 Правило <code>{html.escape(target)}</code> удалено.")
        else:
            await message.answer(f"ℹ️ Правило <code>{html.escape(target)}</code> не найдено.")

    async def _handle_analytics(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        from analytics_engine import compute_snapshot_from_storage, format_analytics_html

        snapshot = compute_snapshot_from_storage(self.storage, limit=500)
        await message.answer(format_analytics_html(snapshot), disable_web_page_preview=True)

    async def _handle_presets(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        from source_presets import format_presets_html

        await message.answer(format_presets_html(), disable_web_page_preview=True)

    async def _handle_nodocs(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text).lower()
        if not raw_arg:
            new_state = not self._is_no_legal_docs_only()
        elif raw_arg in ("on", "1", "true", "yes", "вкл"):
            new_state = True
        elif raw_arg in ("off", "0", "false", "no", "выкл"):
            new_state = False
        else:
            await message.answer("Используйте: <code>/nodocs [on|off]</code>")
            return
        self.storage.set_setting("no_legal_docs_only", "1" if new_state else "0")
        state_text = "🚫 Включён (жёсткий бан ИП/ТОО/ООО/самозанятых/договоров/ЭСФ/АВР/KYC)" if new_state else "⚠️ Выключен"
        await message.answer(f"Фильтр без ИП и документов: <b>{state_text}</b>")

    async def _handle_strictdocs(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text).lower()
        if not raw_arg:
            new_state = not self._is_strict_platform_wall()
        elif raw_arg in ("on", "1", "true", "yes", "вкл"):
            new_state = True
        elif raw_arg in ("off", "0", "false", "no", "выкл"):
            new_state = False
        else:
            await message.answer("Используйте: <code>/strictdocs [on|off]</code>")
            return
        self.storage.set_setting("strict_platform_wall", "1" if new_state else "0")
        state_text = (
            "🛡️ Включён (бан FL.ru, Kwork, Freelancehunt, Upwork, HH, Deel, Solar Staff, СБР, Сейф)"
            if new_state
            else "⚠️ Выключен (допускает биржи с KYC)"
        )
        await message.answer(f"Щит от KYC-бирж и платформ: <b>{state_text}</b>")

    def _is_us_usd_card_mode(self) -> bool:
        raw = self.storage.get_setting("us_usd_card_mode")
        if raw is not None and str(raw).strip() != "":
            low = str(raw).strip().lower()
            if low in ("1", "true", "yes", "on"):
                return True
            if low in ("0", "false", "no", "off"):
                return False
        return bool(getattr(self.config, "us_usd_card_mode", False))

    def _get_us_payout_store(self) -> Any:
        from us_payout_tracker import USPayoutStore

        store = getattr(self, "_us_payout_store", None)
        if store is None:
            db_path = getattr(self.storage, "db_path", None)
            if db_path and str(db_path) != ":memory:":
                store = USPayoutStore(Path(str(db_path)).with_name("us_payouts.db"))
            else:
                store = USPayoutStore(":memory:")
            self._us_payout_store = store
        return store

    async def _handle_usmode(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        from us_bot_commands import handle_usmode_command

        raw_arg = _extract_command_arg(message.text)
        new_state, reply = handle_usmode_command(raw_arg, current_enabled=self._is_us_usd_card_mode())
        self.storage.set_setting("us_usd_card_mode", "1" if new_state else "0")
        await message.answer(reply)

    async def _handle_uscalc(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        from us_bot_commands import handle_uscalc_command

        raw_arg = _extract_command_arg(message.text)
        await message.answer(handle_uscalc_command(raw_arg))

    async def _handle_uspayouts(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        from us_bot_commands import handle_uspayouts_command

        raw_arg = _extract_command_arg(message.text)
        await message.answer(handle_uspayouts_command(raw_arg, store=self._get_us_payout_store()))

    async def _handle_uspitch(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        from us_bot_commands import handle_uspitch_command

        raw_arg = _extract_command_arg(message.text)
        if not raw_arg.isdigit():
            await message.answer("Используйте: <code>/uspitch &lt;lead_id&gt;</code>")
            return
        lead = self.storage.get_lead(int(raw_arg))
        if lead is None:
            await message.answer(f"Лид #{raw_arg} не найден.")
            return
        await message.answer(handle_uspitch_command(lead))

    async def _handle_usscan(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        from us_bot_commands import handle_usscan_command

        raw_arg = _extract_command_arg(message.text)
        await message.answer("🇺🇸 Запускаю живой скан US USD → Card (без крипты и W-2)...")
        reply = await handle_usscan_command(raw_arg, limit=8)
        await message.answer(reply)

    async def _run_v6_manual_scan(self, message: Message, *, limit: int = 8, max_age_hours: int = 72) -> None:
        from v6_ai_radar import format_v6_scan_summary_html, run_v6_ai_radar_scan

        days_label = max(1, round(max_age_hours / 24))
        await message.answer(
            f"🤖 Запускаю <b>AI-Reader v6</b> скан (US USD + KZ KZT • ≤{days_label} дн • 0 RUB/РФ • ИИ читает каждый заказ)..."
        )
        try:
            report = await run_v6_ai_radar_scan(
                storage=self.storage,
                max_age_hours=max_age_hours,
                limit=limit,
                router_url=self.config.router_url,
                model=self.config.router_model,
                usd_kzt_rate=float(getattr(self.config, "usd_kzt_rate", 505.0) or 505.0),
                include_browser_boards=True,
                skip_already_in_db=False,
                github_token=str(getattr(self.config, "github_token", "") or ""),
            )
            reply = format_v6_scan_summary_html(report, max_cards=limit)
            # Chunk cleanly under Telegram's 4096-character limit
            if len(reply) <= 3900:
                await message.answer(reply, disable_web_page_preview=True)
            else:
                chunks = reply.split("\n\n")
                buf = ""
                for ch in chunks:
                    if buf and len(buf) + len(ch) + 2 > 3900:
                        await message.answer(buf, disable_web_page_preview=True)
                        buf = ch
                    else:
                        buf = f"{buf}\n\n{ch}" if buf else ch
                if buf:
                    await message.answer(buf, disable_web_page_preview=True)
        except Exception as exc:
            logger.exception("v6 AI-Reader scan failed")
            await message.answer(f"Ошибка v6 скана: <code>{html.escape(str(exc))}</code>")

    async def _handle_swarmscan(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text)
        limit = 8
        max_age_hours = 72
        for tok in (raw_arg or "").split():
            low = tok.lower()
            if low.endswith("d") and low[:-1].isdigit():
                max_age_hours = max(24, min(336, int(low[:-1]) * 24))
            elif low.isdigit():
                limit = max(1, min(15, int(low)))
        await self._run_v6_manual_scan(message, limit=limit, max_age_hours=max_age_hours)

    async def _handle_blueprint(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        from us_bot_commands import handle_blueprint_command

        raw_arg = _extract_command_arg(message.text)
        if not raw_arg.isdigit():
            await message.answer("Используйте: <code>/blueprint &lt;lead_id&gt;</code>")
            return
        lead = self.storage.get_lead(int(raw_arg))
        if lead is None:
            await message.answer(f"Лид #{raw_arg} не найден.")
            return
        await message.answer(handle_blueprint_command(lead))

    def _get_crm_store(self) -> Any:
        from lead_crm import LeadCRMStore

        store = getattr(self, "_crm_store", None)
        if store is None:
            conn = getattr(self.storage, "_conn", None)
            store = LeadCRMStore(conn if conn is not None else ":memory:")
            self._crm_store = store
        return store

    def _get_bounty_store(self) -> Any:
        from bounty_claim_tracker import BountyClaimStore

        store = getattr(self, "_bounty_store", None)
        if store is None:
            db_path = getattr(self.storage, "db_path", None)
            if db_path and str(db_path) != ":memory:":
                store = BountyClaimStore(Path(str(db_path)).with_name("bounty_claims.db"))
            else:
                store = BountyClaimStore(":memory:")
            self._bounty_store = store
        return store

    async def _handle_crm(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        from lead_crm import LeadCRMStore

        summary = self._get_crm_store().get_pipeline_summary()
        await message.answer(LeadCRMStore.format_pipeline_html(summary), disable_web_page_preview=True)

    async def _handle_bounties(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        from bounty_claim_tracker import BountyClaimStore

        store = self._get_bounty_store()
        claims = store.list_claims(limit=20)
        summary = store.get_earnings_summary()
        header = (
            f"<b>🪙 Баунти-трекер (No-KYC)</b>\n"
            f"Активных: <b>{summary.get('active_count', 0)}</b> | "
            f"Выплачено: <b>${summary.get('paid_usd', 0.0):,.0f}</b>\n\n"
        )
        await message.answer(
            header + BountyClaimStore.format_claims_html(claims),
            disable_web_page_preview=True,
        )

    async def _handle_search(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        query = _extract_command_arg(message.text)
        if not query:
            await message.answer("Укажите поисковый запрос: <code>/search fastapi</code> или <code>/search kaspi</code>")
            return
        search_fn = getattr(self.storage, "search_leads", None)
        if not callable(search_fn):
            await message.answer("⚠️ Поиск не поддерживается текущим хранилищем.")
            return
        found = search_fn(query, limit=5)
        if not found:
            await message.answer(f"ℹ️ По запросу <code>{html.escape(query)}</code> лидов не найдено.")
            return
        await message.answer(f"🔎 Найдено лидов по запросу <b>{html.escape(query)}</b>: {len(found)}")
        if message.bot is not None:
            await self.send_new_leads(message.bot, found)

    async def _handle_digest(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text)
        hours = 24
        if raw_arg and raw_arg.split()[0].isdigit():
            hours = max(1, min(168, int(raw_arg.split()[0])))
        digest_fn = getattr(self.storage, "list_recent_top_leads", None)
        if not callable(digest_fn):
            leads = self.storage.list_leads(limit=5)
        else:
            leads = digest_fn(hours=hours, limit=8)
        if not leads:
            await message.answer(f"ℹ️ За последние {hours} ч. свежих лидов нет.")
            return
        lines = [f"<b>🔥 Топ заказов за {hours} ч. ({len(leads)}):</b>"]
        for idx, ld in enumerate(leads, 1):
            badge = "🔥KZT " if ld.is_kzt_payment else ("🪙CRYPTO " if ld.is_crypto_payment else "")
            title = html.escape((ld.title or _truncate_snippet(ld.text, 60)).strip())
            budget = html.escape(ld.budget or "—")
            src = _SOURCE_LABELS.get(ld.source_type, ld.source_type)
            link_part = f' — <a href="{html.escape(ld.msg_link, quote=True)}">открыть</a>' if ld.msg_link else ""
            lines.append(f"{idx}. {badge}<b>[{int(ld.relevance_score)}]</b> [{src}] {title} ({budget}){link_part}")
        await message.answer("\n".join(lines), disable_web_page_preview=True)

    async def _handle_health(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        stats = self.storage.get_stats()
        sources = self.storage.list_sources(active_only=False, limit=100)
        errored = [s for s in sources if (s.last_error or "").strip()]
        enabled_types = [
            f"{'🟢' if self._is_source_type_enabled(st) else '🔴'} {_SOURCE_LABELS[st]}"
            for st in (SOURCE_TELEGRAM, SOURCE_TG_WEB, SOURCE_SUPERTEAM, SOURCE_GITHUB, SOURCE_RSS, SOURCE_REDDIT)
        ]
        lines = [
            "<b>🩺 Healthcheck радара</b>",
            f"<b>Режим:</b> {'⏸ На паузе' if self.paused else '▶️ Активен'}",
            f"<b>Модули:</b> {' | '.join(enabled_types)}",
            f"<b>БД лидов:</b> {stats.total} (🔥KZT: {stats.kzt_leads}, 🪙Crypto: {stats.crypto_leads})",
            f"<b>Роутер LLM:</b> <code>{html.escape(self.config.router_url)}</code> ({html.escape(self.config.filter_model)})",
            f"<b>Ошибок источников:</b> {len(errored)}",
        ]
        for s in errored[:5]:
            lines.append(f"• {html.escape(s.label or s.target)}: <i>{html.escape(_truncate_snippet(s.last_error, 80))}</i>")
        tracker = getattr(self.scout_service, "health_tracker", None)
        if tracker is not None and hasattr(tracker, "list_all"):
            try:
                metrics = tracker.list_all(limit=10)
                if metrics:
                    lines.append("")
                    lines.append("<b>📈 Здоровье источников (топ):</b>")
                    for m in metrics[:5]:
                        badge = "🟢" if m.health_score >= 60 else ("🟡" if m.health_score > 25 else "🔴")
                        lines.append(
                            f"{badge} <code>{html.escape(m.source_type)}:{html.escape(m.target[:32])}</code> "
                            f"— <b>{m.health_score}/100</b> (leads {m.leads_yielded}/{m.fetched_total})"
                        )
            except Exception:
                logger.debug("Failed to read source health metrics for /health")
        await message.answer("\n".join(lines), disable_web_page_preview=True)

    async def _handle_scan(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        arg = _extract_command_arg(message.text).lower()
        target = arg.split()[0] if arg else "all"

        if target in ("all", "v6", "swarm") and self._is_us_usd_card_mode():
            await self._run_v6_manual_scan(message, limit=8)
            return

        await message.answer(f"Запускаю сканирование ({html.escape(target)})...")
        try:
            if target in ("tg", "telegram"):
                report = await self.scout_service.scan_once()
            elif target in ("reddit", "github", "gh", "rss", "superteam", "st", "tgweb", "tg_web"):
                stype = _SOURCE_ALIASES[target]
                if hasattr(self.scout_service, "scan_external_once"):
                    report = await self.scout_service.scan_external_once(source_types=[stype])
                else:
                    report = await self.scout_service.scan_once()
            elif target == "all" and hasattr(self.scout_service, "scan_all"):
                report = await self.scout_service.scan_all()
            else:
                if target != "all":
                    await message.answer(
                        "Неизвестный режим. Используйте: <code>/scan [all|tg|tgweb|superteam|github|rss|reddit]</code>"
                    )
                    return
                report = await self.scout_service.scan_once()

            sent = 0
            if report.new_leads and message.bot is not None:
                sent = await self.send_new_leads(message.bot, report.new_leads)

            lines = [
                "<b>✅ Сканирование завершено</b>",
                f"<b>Проверено TG чатов:</b> {int(report.scanned_chats)} (сообщений: {int(report.fetched_messages)})",
                f"<b>Внешних источников:</b> {int(report.scanned_sources)} (элементов: {int(report.fetched_items)})",
                f"<b>Дубликатов по контенту:</b> {int(report.content_deduped)}",
                f"<b>Отсеяно по бюджету:</b> {int(report.budget_rejected)}",
                f"<b>Отсеяно префильтром:</b> {int(report.prefiltered_out)}",
                f"<b>Проверено LLM:</b> {int(report.llm_checked)} (отклонено: {int(report.llm_rejected)})",
                f"<b>Найдено заказов:</b> {int(report.matched_orders)}",
                f"<b>Новых отправлено:</b> {int(sent)}",
            ]
            if report.source_breakdown:
                parts = [
                    f"{_SOURCE_LABELS.get(k, html.escape(k))}: {int(v)}"
                    for k, v in sorted(report.source_breakdown.items())
                ]
                lines.append(f"<b>По источникам:</b> {', '.join(parts)}")
            if report.errors:
                escaped_errors = "\n".join(f"• {html.escape(str(err))}" for err in report.errors[:10])
                lines.append("")
                lines.append(f"<b>Ошибки:</b>\n{escaped_errors}")
            await message.answer("\n".join(lines), disable_web_page_preview=True)
        except Exception as exc:
            logger.exception("Manual scan failed")
            await message.answer(f"Ошибка при сканировании: <code>{html.escape(str(exc))}</code>")

    async def _handle_discover(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        await message.answer("Запускаю поиск и валидацию новых каналов...")
        try:
            report = await self.scout_service.discover_channels()
            if report.saved_channels:
                saved_list = ", ".join(f"@{html.escape(ch.username)}" for ch in report.saved_channels)
            else:
                saved_list = "нет"

            lines = [
                "<b>🔎 Результаты поиска каналов</b>",
                f"<b>Кандидатов найдено:</b> {int(report.candidates_found)}",
                f"<b>Валидировано:</b> {int(report.validated_count)}",
                f"<b>Сохранено новых:</b> {len(report.saved_channels)} ({saved_list})",
                f"<b>Пропущено дубликатов:</b> {int(report.skipped_duplicates)}",
                f"<b>Отклонено:</b> {int(report.rejected_count)}",
            ]
            if report.errors:
                escaped_errs = "\n".join(f"• {html.escape(str(e))}" for e in report.errors)
                lines.append("")
                lines.append(f"<b>Ошибки:</b>\n{escaped_errs}")
            await message.answer("\n".join(lines), disable_web_page_preview=True)
        except Exception as exc:
            logger.exception("Manual channel discovery failed")
            await message.answer(f"Ошибка при поиске каналов: <code>{html.escape(str(exc))}</code>")

    async def _handle_channels(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        active_ch = self._get_active_channels()
        stored_ch = self.storage.list_channels(active_only=False, limit=50)
        text = format_channels_message(active_ch, stored_ch)
        await message.answer(text, disable_web_page_preview=True)

    async def _handle_addchannel(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text)
        if not raw_arg:
            await message.answer(
                "Укажите username или ссылку на канал.\n"
                "Пример: <code>/addchannel @python_zakazy</code>"
            )
            return

        token = raw_arg.split()[0]
        normalized = normalize_channel_link(token)
        if normalized is None:
            await message.answer(
                f"❌ Канал <code>{html.escape(token)}</code> отклонён: "
                "некорректная ссылка/username, бот, инвайт-ссылка или подозрительный (крипто/спам) хендл."
            )
            return

        username, url = normalized
        escaped_user = html.escape(username)
        existing = self.storage.get_channel(username)
        if existing is not None:
            if existing.is_active:
                await message.answer(f"ℹ️ Канал <b>@{escaped_user}</b> уже есть в базе и активен.")
                return
            self.storage.set_channel_active(username, True)
            await message.answer(f"✅ Канал <b>@{escaped_user}</b> снова активирован в базе.")
            return

        channel = DiscoveredChannel(
            username=username,
            url=url,
            title=username,
            source="manual",
            is_active=True,
            is_validated=False,
        )
        saved, is_new = self.storage.save_channel(channel)
        if is_new:
            await message.answer(
                f"✅ Канал <b>@{html.escape(saved.username)}</b> добавлен в базу и активирован."
            )
        else:
            self.storage.set_channel_active(saved.username, True)
            await message.answer(f"✅ Канал <b>@{html.escape(saved.username)}</b> активирован в базе.")

    async def _handle_delchannel(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text)
        if not raw_arg:
            await message.answer(
                "Укажите username или ссылку на канал для удаления.\n"
                "Пример: <code>/delchannel @python_zakazy</code>"
            )
            return

        token = raw_arg.split()[0]
        username = normalize_chat_id(token)
        if not username:
            await message.answer(
                f"❌ Не удалось распознать username канала: <code>{html.escape(token)}</code>"
            )
            return

        escaped_user = html.escape(username)
        deleted = self.storage.delete_channel(username)
        config_channels = {normalize_chat_id(ch) for ch in self.config.channels}
        in_config = username in config_channels

        lines: list[str] = []
        if deleted:
            lines.append(f"🗑 Канал <b>@{escaped_user}</b> удалён из базы.")
        else:
            lines.append(f"ℹ️ Канал <b>@{escaped_user}</b> не найден в базе.")

        if in_config:
            lines.append(
                "⚠️ Этот канал указан в <code>SCOUT_CHANNELS</code> (.env), "
                "поэтому он продолжит сканироваться до удаления из конфигурации."
            )

        await message.answer("\n".join(lines), disable_web_page_preview=True)

    async def _handle_sources(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        sources = self.storage.list_sources(active_only=False, limit=100)
        text = format_sources_message(sources)
        markup = build_sources_keyboard(sources)
        await message.answer(text, reply_markup=markup, disable_web_page_preview=True)

    async def _handle_addsource(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text)
        parts = raw_arg.split(maxsplit=2) if raw_arg else []
        if len(parts) < 2:
            await message.answer(
                "Формат: <code>/addsource &lt;reddit|github|rss&gt; &lt;target&gt; [label]</code>\n"
                "Примеры:\n"
                "• <code>/addsource reddit r/forhire</code>\n"
                "• <code>/addsource github owner/repo</code>\n"
                "• <code>/addsource rss https://example.com/feed.xml MyFeed</code>"
            )
            return

        raw_type = parts[0].strip().lower()
        stype = _SOURCE_ALIASES.get(raw_type)
        if stype not in EXTERNAL_SOURCE_TYPES:
            await message.answer("❌ Тип должен быть <code>reddit</code>, <code>github</code> или <code>rss</code>.")
            return

        raw_target = parts[1].strip()
        label = parts[2].strip() if len(parts) > 2 else ""
        norm_target = normalize_source_target(stype, raw_target)
        if not norm_target:
            await message.answer(
                f"❌ Некорректный target для {html.escape(stype)}: <code>{html.escape(raw_target)}</code>"
            )
            return

        existing = self.storage.get_source(stype, norm_target)
        if existing is not None and existing.id is not None:
            self.storage.set_source_active(existing.id, True)
            await message.answer(
                f"✅ Источник <b>#{existing.id}</b> [{html.escape(stype)}] "
                f"<code>{html.escape(norm_target)}</code> активирован."
            )
            return

        src = ExternalSource(
            source_type=stype,
            target=norm_target,
            label=label,
            is_active=True,
        )
        saved, _ = self.storage.save_source(src)
        await message.answer(
            f"✅ Добавлен источник <b>#{saved.id}</b> [{html.escape(stype)}] "
            f"<b>{html.escape(saved.label or saved.target)}</b>."
        )

    async def _handle_delsource(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text)
        if not raw_arg:
            await message.answer("Укажите ID или target источника: <code>/delsource &lt;id|target&gt;</code>")
            return

        token = raw_arg.strip()
        if token.isdigit():
            sid = int(token)
            if self.storage.delete_source(sid):
                await message.answer(f"🗑 Источник <b>#{sid}</b> удалён из базы.")
            else:
                await message.answer(f"ℹ️ Источник <b>#{sid}</b> не найден.")
            return

        low = token.lower()
        matched: ExternalSource | None = None
        for src in self.storage.list_sources(active_only=False, limit=500):
            norm_cand = normalize_source_target(src.source_type, token)
            if (
                src.target.lower() == low
                or (norm_cand and src.target.lower() == norm_cand.lower())
                or src.label.lower() == low
            ):
                matched = src
                break

        if matched is not None and matched.id is not None:
            self.storage.delete_source(matched.id)
            await message.answer(
                f"🗑 Источник <b>#{matched.id}</b> ({html.escape(matched.label or matched.target)}) удалён."
            )
            return

        await message.answer(f"ℹ️ Источник <code>{html.escape(token)}</code> не найден в базе.")

    async def _handle_toggle(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text)
        if not raw_arg:
            await message.answer(
                "Укажите тип источника или ID: <code>/toggle &lt;tg|reddit|github|rss|id&gt;</code>"
            )
            return

        token = raw_arg.split()[0].strip().lower()
        if token in _SOURCE_ALIASES:
            stype = _SOURCE_ALIASES[token]
            new_state = not self._is_source_type_enabled(stype)
            self.storage.set_setting(f"source_enabled:{stype}", "1" if new_state else "0")
            icon = "🟢 Включён" if new_state else "🔴 Выключен"
            await message.answer(f"{icon} источник: <b>{_SOURCE_LABELS[stype]}</b>")
            return

        if token.isdigit():
            sid = int(token)
            src = self.storage.get_source_by_id(sid)
            if src is None:
                await message.answer(f"ℹ️ Источник <b>#{sid}</b> не найден.")
                return
            new_state = not src.is_active
            self.storage.set_source_active(sid, new_state)
            icon = "🟢 Включён" if new_state else "🔴 Выключен"
            await message.answer(
                f"{icon} источник <b>#{sid}</b> ({html.escape(src.label or src.target)})"
            )
            return

        await message.answer(
            "❌ Некорректный аргумент. Используйте: <code>/toggle &lt;tg|reddit|github|rss|id&gt;</code>"
        )

    async def _handle_filters(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        min_score = self._get_effective_min_score()
        min_budget = self._get_effective_min_budget_usd()
        crypto_only = self._is_crypto_only_external()
        no_docs = self._is_no_legal_docs_only()
        try:
            from bot_ui_helpers import build_filters_keyboard, format_filters_message

            text = format_filters_message(
                min_score=min_score,
                min_budget_usd=min_budget,
                min_hourly_usd=float(self.config.min_hourly_usd),
                crypto_only_external=crypto_only,
                no_legal_docs_only=no_docs,
                auto_draft_enabled=self.config.auto_draft_enabled,
            )
            kb = build_filters_keyboard(
                min_score=min_score,
                min_budget_usd=min_budget,
                crypto_only_external=crypto_only,
                no_legal_docs_only=no_docs,
            )
            await message.answer(text, reply_markup=kb, disable_web_page_preview=True)
            return
        except Exception:
            pass
        crypto_label = "🟢 Вкл" if crypto_only else "⚪️ Выкл"
        auto_draft = "🟢 Вкл" if self.config.auto_draft_enabled else "⚪️ Выкл"
        lines = [
            "<b>🎛 Текущие фильтры радара</b>",
            f"<b>Мин. релевантность (/minscore):</b> {min_score}/100",
            f"<b>Мин. бюджет (/minbudget):</b> ${min_budget:.0f} (почасовой: ${float(self.config.min_hourly_usd):.0f}/hr)",
            f"<b>Только крипто на внешних (/crypto):</b> {crypto_label}",
            f"<b>Автогенерация отклика:</b> {auto_draft}",
        ]
        await message.answer("\n".join(lines), disable_web_page_preview=True)

    async def _handle_filter_callback(self, callback: CallbackQuery) -> None:
        if not self._is_admin_callback(callback):
            return
        try:
            from bot_ui_helpers import (
                build_filters_keyboard,
                format_filters_message,
                parse_filter_callback,
            )
        except Exception:
            await callback.answer("Модуль фильтров недоступен.")
            return

        parsed = parse_filter_callback(callback.data)
        if parsed is None:
            await callback.answer("Некорректное действие фильтра.")
            return

        field, op = parsed
        if field == "nodocs" and op == "toggle":
            new_val = not self._is_no_legal_docs_only()
            self.storage.set_setting("no_legal_docs_only", "1" if new_val else "0")
            await callback.answer("🚫 Без ИП/Доков: ВКЛ" if new_val else "⚠️ Без ИП/Доков: ВЫКЛ")
        elif field == "crypto" and op == "toggle":
            new_val = not self._is_crypto_only_external()
            self.storage.set_setting("crypto_only_external", "1" if new_val else "0")
            await callback.answer("🪙 Только Крипта: ВКЛ" if new_val else "🌐 Все оплаты: ВКЛ")
        elif field == "score":
            delta = 5 if op == "+5" else -5
            new_score = max(0, min(100, self._get_effective_min_score() + delta))
            self.storage.set_setting("min_score", str(new_score))
            await callback.answer(f"Score ≥ {new_score}")
        elif field == "budget":
            delta = 10.0 if op == "+10" else -10.0
            new_budget = max(0.0, self._get_effective_min_budget_usd() + delta)
            self.storage.set_setting("min_budget_usd", str(new_budget))
            await callback.answer(f"Budget ≥ ${new_budget:.0f}")
        else:
            await callback.answer("Неизвестная опция.")
            return

        if isinstance(callback.message, Message):
            ms = self._get_effective_min_score()
            mb = self._get_effective_min_budget_usd()
            co = self._is_crypto_only_external()
            nd = self._is_no_legal_docs_only()
            try:
                await callback.message.edit_text(
                    format_filters_message(
                        min_score=ms,
                        min_budget_usd=mb,
                        min_hourly_usd=float(self.config.min_hourly_usd),
                        crypto_only_external=co,
                        no_legal_docs_only=nd,
                        auto_draft_enabled=self.config.auto_draft_enabled,
                    ),
                    reply_markup=build_filters_keyboard(
                        min_score=ms,
                        min_budget_usd=mb,
                        crypto_only_external=co,
                        no_legal_docs_only=nd,
                    ),
                    disable_web_page_preview=True,
                )
            except TelegramBadRequest:
                pass

    async def _handle_export(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        fmt = (_extract_command_arg(message.text).split()[0].lower() if _extract_command_arg(message.text) else "md")
        leads = self.storage.list_leads(limit=20)
        if not leads:
            await message.answer("ℹ️ В базе пока нет лидов для экспорта.")
            return
        try:
            from lead_exporter import export_leads_csv, export_leads_json, export_leads_markdown

            if fmt == "json":
                payload = export_leads_json(leads)
            elif fmt == "csv":
                payload = export_leads_csv(leads, include_bom=False)
            else:
                payload = export_leads_markdown(leads, title=f"TG-Scout Export ({len(leads)})")
            preview = payload[:3600]
            await message.answer(
                f"<b>📤 Экспорт лидов ({html.escape(fmt.upper())}, {len(leads)} шт.)</b>\n\n"
                f"<pre>{html.escape(preview)}</pre>",
                disable_web_page_preview=True,
            )
        except Exception as exc:
            await message.answer(f"❌ Ошибка экспорта: <code>{html.escape(str(exc))}</code>")

    async def _handle_minbudget(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text)
        if not raw_arg:
            await message.answer(
                f"Текущий порог: <b>${self._get_effective_min_budget_usd():.0f}</b>\n"
                "Изменить: <code>/minbudget 50</code>"
            )
            return
        try:
            val = max(0.0, float(raw_arg.split()[0].replace(",", ".")))
        except ValueError:
            await message.answer("❌ Укажите число в USD, например: <code>/minbudget 50</code>")
            return
        self.storage.set_setting("min_budget_usd", str(val))
        await message.answer(f"✅ Минимальный бюджет установлен: <b>${val:.0f}</b>")

    async def _handle_minscore(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text)
        if not raw_arg:
            await message.answer(
                f"Текущий порог: <b>{self._get_effective_min_score()}/100</b>\n"
                "Изменить: <code>/minscore 70</code>"
            )
            return
        try:
            val = max(0, min(100, int(raw_arg.split()[0])))
        except ValueError:
            await message.answer("❌ Укажите целое число от 0 до 100, например: <code>/minscore 70</code>")
            return
        self.storage.set_setting("min_score", str(val))
        await message.answer(f"✅ Минимальный score установлен: <b>{val}/100</b>")

    async def _handle_crypto(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text).lower()
        if not raw_arg:
            new_state = not self._is_crypto_only_external()
        elif raw_arg in ("on", "1", "true", "yes", "вкл"):
            new_state = True
        elif raw_arg in ("off", "0", "false", "no", "выкл"):
            new_state = False
        else:
            await message.answer("Используйте: <code>/crypto [on|off]</code>")
            return
        self.storage.set_setting("crypto_only_external", "1" if new_state else "0")
        state_text = "🪙 Включён (только крипто-лиды с внешних источников)" if new_state else "🌐 Выключен (все оплачиваемые лиды)"
        await message.answer(f"Режим crypto_only_external: <b>{state_text}</b>")

    async def _handle_leads(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text).lower()
        token = raw_arg.split()[0] if raw_arg else ""

        status_filter = None
        source_filter: SourceType | None = None
        crypto_only = False

        if token in ("new", "новые"):
            status_filter = STATUS_NEW
        elif token in ("applied", "work", "вработе"):
            status_filter = STATUS_APPLIED
        elif token == "crypto":
            crypto_only = True
        elif token in _SOURCE_ALIASES:
            source_filter = _SOURCE_ALIASES[token]
        elif token:
            await message.answer(
                "Фильтр не распознан. Используйте: <code>/leads [new|applied|crypto|tg|reddit|github|rss]</code>"
            )
            return

        leads = self.storage.list_leads(
            status=status_filter,
            limit=5,
            source_type=source_filter,
            crypto_only=crypto_only,
        )
        if not leads:
            await message.answer("ℹ️ Подходящих лидов пока нет.")
            return

        if message.bot is not None:
            await self.send_new_leads(message.bot, leads)

    async def _handle_mute(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text)
        if not raw_arg:
            await message.answer("Укажите автора: <code>/mute @username</code> или <code>/mute reddit:user</code>")
            return
        author = raw_arg.split()[0]
        if self.storage.mute_author(author, reason="manual"):
            await message.answer(f"🔇 Автор <code>{html.escape(normalize_author(author))}</code> добавлен в чёрный список.")
        else:
            await message.answer("❌ Некорректное имя автора.")

    async def _handle_unmute(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        raw_arg = _extract_command_arg(message.text)
        if not raw_arg:
            await message.answer("Укажите автора: <code>/unmute @username</code>")
            return
        author = raw_arg.split()[0]
        if self.storage.unmute_author(author):
            await message.answer(f"🔊 Автор <code>{html.escape(normalize_author(author))}</code> удалён из чёрного списка.")
        else:
            await message.answer(f"ℹ️ Автор <code>{html.escape(author)}</code> не найден в чёрном списке.")

    async def _handle_muted(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        muted = self.storage.list_muted_authors(limit=100)
        if not muted:
            await message.answer("🔊 Чёрный список авторов пуст.")
            return
        lines = [f"<b>🔇 Замученные авторы ({len(muted)}):</b>"]
        lines.extend(f"• <code>{html.escape(a)}</code>" for a in muted)
        lines.append("")
        lines.append("<i>Размутить: /unmute &lt;author&gt;</i>")
        await message.answer("\n".join(lines))

    async def _handle_stats(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        stats = self.storage.get_stats()
        active_ch = self._get_active_channels()
        disc_active_count = self.storage.count_channels(active_only=True)
        disc_total_count = self.storage.count_channels(active_only=False)
        active_sources = self.storage.count_sources(active_only=True)
        total_sources = self.storage.count_sources(active_only=False)
        muted_count = len(self.storage.list_muted_authors(limit=500))
        text = format_stats_message(
            stats,
            paused=self.paused,
            channels=active_ch,
            poll_interval_sec=self.config.poll_interval_sec,
            discovered_channels_count=disc_active_count,
            total_channels_count=disc_total_count,
            filter_model=self.config.filter_model,
            active_sources_count=active_sources,
            total_sources_count=total_sources,
            muted_authors_count=muted_count,
            min_score=self._get_effective_min_score(),
            min_budget_usd=self._get_effective_min_budget_usd(),
            crypto_only_external=self._is_crypto_only_external(),
            external_poll_interval_sec=self.config.external_poll_interval_sec,
        )
        await message.answer(text, disable_web_page_preview=True)

    async def _handle_pause(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        self.paused = True
        await message.answer("⏸ Фоновый мониторинг поставлен на паузу.")

    async def _handle_resume(self, message: Message) -> None:
        if not self._is_admin_message(message):
            return
        self.paused = False
        await message.answer("▶️ Фоновый мониторинг возобновлён.")

    async def _update_lead_card(self, callback: CallbackQuery, lead_id: int) -> None:
        if not isinstance(callback.message, Message):
            return
        lead = self.storage.get_lead(lead_id)
        if lead is None:
            return
        try:
            await callback.message.edit_text(
                format_lead_message(lead),
                reply_markup=build_lead_keyboard(lead_id, lead=lead),
                disable_web_page_preview=True,
            )
        except TelegramBadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                logger.warning("Failed to edit lead card %s: %s", lead_id, exc)

    async def _handle_source_callback(self, callback: CallbackQuery) -> None:
        if not self._is_admin_callback(callback):
            return
        data = callback.data or ""
        parts = data.split(":")
        if len(parts) != 3 or parts[0] != "src" or parts[1] != "toggle":
            await callback.answer("Некорректное действие.")
            return
        try:
            source_id = int(parts[2])
        except ValueError:
            await callback.answer("Некорректный ID источника.")
            return

        src = self.storage.get_source_by_id(source_id)
        if src is None:
            await callback.answer("Источник не найден.")
            return
        new_state = not src.is_active
        self.storage.set_source_active(source_id, new_state)
        await callback.answer("Включён 🟢" if new_state else "Выключен 🔴")

        if isinstance(callback.message, Message):
            sources = self.storage.list_sources(active_only=False, limit=100)
            try:
                await callback.message.edit_text(
                    format_sources_message(sources),
                    reply_markup=build_sources_keyboard(sources),
                    disable_web_page_preview=True,
                )
            except TelegramBadRequest:
                pass

    async def _handle_lead_callback(self, callback: CallbackQuery) -> None:
        if not self._is_admin_callback(callback):
            return
        parsed = parse_lead_callback(callback.data)
        if parsed is None:
            await callback.answer("Некорректное действие.", show_alert=False)
            return

        action, lead_id = parsed

        if action in ("draft", "redraft"):
            await callback.answer("Генерирую черновик...")
            lead = self.storage.get_lead(lead_id)
            if lead is None:
                if callback.bot is not None:
                    await callback.bot.send_message(
                        self.config.admin_chat_id,
                        f"Лид #{lead_id} не найден в базе.",
                    )
                return

            draft = lead.draft_reply if action == "draft" else ""
            if not draft:
                try:
                    draft = await generate_draft_reply_async(
                        lead,
                        router_url=self.config.router_url,
                        model=self.config.router_model,
                    )
                    self.storage.save_draft_reply(lead_id, draft)
                    await self._update_lead_card(callback, lead_id)
                except Exception as exc:
                    logger.exception("Failed to generate draft reply for lead %s", lead_id)
                    if callback.bot is not None:
                        await callback.bot.send_message(
                            self.config.admin_chat_id,
                            f"Не удалось сгенерировать черновик для лида #{lead_id}: "
                            f"<code>{html.escape(str(exc))}</code>",
                        )
                    return

            if callback.bot is not None:
                await callback.bot.send_message(
                    self.config.admin_chat_id,
                    f"<b>Черновик отклика (лид #{lead_id})</b>\n\n<pre>{html.escape(draft)}</pre>",
                    disable_web_page_preview=True,
                )
            return

        if action == "apply":
            self.storage.update_status(lead_id, STATUS_APPLIED)
            await self._update_lead_card(callback, lead_id)
            await callback.answer("Отмечено: В работу ✅")
            return

        if action == "skip":
            self.storage.update_status(lead_id, STATUS_SKIPPED)
            await self._update_lead_card(callback, lead_id)
            await callback.answer("Заказ пропущен ⏭")
            return

        if action in ("mute", "ipdocs"):
            lead = self.storage.get_lead(lead_id)
            if lead is None:
                await callback.answer("Лид не найден.")
                return
            raw_author = lead.author or lead.sender_username or ""
            norm_author = normalize_author(raw_author, source_type=lead.source_type)
            reason = f"ip_docs lead #{lead_id}" if action == "ipdocs" else f"lead #{lead_id}"
            if norm_author:
                self.storage.mute_author(norm_author, reason=reason)
            self.storage.update_status(lead_id, STATUS_SKIPPED)
            await self._update_lead_card(callback, lead_id)
            await callback.answer("🚫 ИП/Доки — автор замучен" if action == "ipdocs" else "Автор замучен 🔇")

    async def send_new_leads(self, bot: Bot, leads: Sequence[Lead]) -> int:
        """Send new lead cards to admin_chat_id with RetryAfter flood-limit protection."""
        sent = 0
        for lead in leads:
            reply_markup = build_lead_keyboard(lead.id, lead=lead) if lead.id is not None else None
            card_text = format_lead_message(lead)
            try:
                await bot.send_message(
                    self.config.admin_chat_id,
                    card_text,
                    reply_markup=reply_markup,
                    disable_web_page_preview=True,
                )
                sent += 1
            except TelegramRetryAfter as exc:
                wait_sec = max(0.0, float(exc.retry_after)) + 0.5
                logger.warning(
                    "Flood limit hit sending lead (chat=%s, msg=%s); sleeping %.2fs before retry",
                    lead.chat_id,
                    lead.message_id,
                    wait_sec,
                )
                await asyncio.sleep(wait_sec)
                try:
                    await bot.send_message(
                        self.config.admin_chat_id,
                        card_text,
                        reply_markup=reply_markup,
                        disable_web_page_preview=True,
                    )
                    sent += 1
                except Exception:
                    logger.exception(
                        "Retry failed sending lead card (chat=%s, msg=%s)",
                        lead.chat_id,
                        lead.message_id,
                    )
            except Exception:
                logger.exception(
                    "Failed to send lead card (chat=%s, msg=%s)",
                    lead.chat_id,
                    lead.message_id,
                )
            await asyncio.sleep(_SEND_INTERVAL_SEC)
        return sent

    async def _poll_loop(self, bot: Bot) -> None:
        """Periodically scan Telegram and external sources with independent intervals."""
        while not self._stop_event.is_set():
            if not self.paused:
                now = time.monotonic()

                if self._is_us_usd_card_mode():
                    if (
                        self.last_external_scan_ts == 0.0
                        or now - self.last_external_scan_ts >= self.config.external_poll_interval_sec
                    ):
                        self.last_external_scan_ts = now
                        try:
                            from v6_ai_radar import format_v6_order_card_html, run_v6_ai_radar_scan

                            v6_report = await run_v6_ai_radar_scan(
                                storage=self.storage,
                                max_age_hours=72,
                                limit=10,
                                router_url=self.config.router_url,
                                model=self.config.router_model,
                                usd_kzt_rate=float(getattr(self.config, "usd_kzt_rate", 505.0) or 505.0),
                                include_browser_boards=True,
                                skip_already_in_db=True,
                                github_token=str(getattr(self.config, "github_token", "") or ""),
                            )
                            for order in v6_report.accepted:
                                if not order.is_new_in_db:
                                    continue
                                card_html = format_v6_order_card_html(order)
                                kb = (
                                    build_lead_keyboard(order.lead.id, lead=order.lead)
                                    if order.lead.id is not None
                                    else None
                                )
                                try:
                                    await bot.send_message(
                                        self.config.admin_chat_id,
                                        card_html,
                                        reply_markup=kb,
                                        disable_web_page_preview=True,
                                    )
                                except Exception:
                                    logger.exception("Failed sending v6 order card for %s", order.item.url)
                                await asyncio.sleep(_SEND_INTERVAL_SEC)
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            logger.exception("Background v6 AI-Reader scan iteration failed")
                else:
                    if self._is_source_type_enabled(SOURCE_TELEGRAM) and (
                        self.last_tg_scan_ts == 0.0
                        or now - self.last_tg_scan_ts >= self.config.poll_interval_sec
                    ):
                        self.last_tg_scan_ts = now
                        try:
                            report = await self.scout_service.scan_once()
                            if report.new_leads:
                                await self.send_new_leads(bot, report.new_leads)
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            logger.exception("Background Telegram scan iteration failed")

                    any_external_enabled = any(
                        self._is_source_type_enabled(st) for st in EXTERNAL_SOURCE_TYPES
                    )
                    if (
                        any_external_enabled
                        and hasattr(self.scout_service, "scan_external_once")
                        and (
                            self.last_external_scan_ts == 0.0
                            or now - self.last_external_scan_ts >= self.config.external_poll_interval_sec
                        )
                    ):
                        self.last_external_scan_ts = now
                        try:
                            ext_report = await self.scout_service.scan_external_once()
                            if ext_report.new_leads:
                                await self.send_new_leads(bot, ext_report.new_leads)
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            logger.exception("Background external radar iteration failed")

                if self.config.discovery_enabled and self._is_source_type_enabled(SOURCE_TELEGRAM):
                    if now - self.last_discovery_ts >= self.config.discovery_interval_sec:
                        self.last_discovery_ts = now
                        try:
                            await self.scout_service.discover_channels()
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            logger.exception("Background channel discovery iteration failed")

            wait_sec = max(
                1,
                min(
                    30,
                    int(self.config.poll_interval_sec),
                    int(self.config.external_poll_interval_sec),
                ),
            )
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=wait_sec)
            except TimeoutError:
                continue

    def create_bot(self) -> Bot:
        """Instantiate aiogram Bot with HTML default parse mode."""
        return Bot(
            token=self.config.bot_token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )

    def create_dispatcher(self) -> Dispatcher:
        """Create aiogram Dispatcher with router and background poll lifecycle hooks."""
        dp = Dispatcher()
        dp.include_router(self.router)

        async def _on_startup(bot: Bot) -> None:
            self._stop_event.clear()
            self.last_tg_scan_ts = 0.0
            self.last_external_scan_ts = 0.0
            self.last_discovery_ts = time.monotonic()
            self._poll_task = asyncio.create_task(self._poll_loop(bot), name="scout_poll_loop")

        async def _on_shutdown() -> None:
            self._stop_event.set()
            if self._poll_task is not None:
                self._poll_task.cancel()
                try:
                    await self._poll_task
                except asyncio.CancelledError:
                    pass
                self._poll_task = None

        dp.startup.register(_on_startup)
        dp.shutdown.register(_on_shutdown)
        return dp

    async def run(self) -> None:
        """Create bot and dispatcher and run long polling until stopped."""
        bot = self.create_bot()
        dp = self.create_dispatcher()
        try:
            await dp.start_polling(bot)
        finally:
            await bot.session.close()
