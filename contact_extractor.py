"""Zero-dependency direct contact extractor and ranker for freelance leads."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Sequence

_TG_RESERVED_PATHS: frozenset[str] = frozenset(
    {"s", "c", "joinchat", "share", "addstickers", "iv", "boost", "login"}
)
_IGNORED_EMAIL_PREFIXES: tuple[str, ...] = ("noreply@", "no-reply@")
_IGNORED_EMAILS: frozenset[str] = frozenset(
    {"support@example.com", "info@example.com"}
)
_UNLINKABLE_MARKERS: frozenset[str] = frozenset(
    {"", "не указан", "в посте (см. ссылку)", "none", "unknown"}
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_TG_URL_RE = re.compile(
    r"(?i)(?:https?://)?(?:www\.)?t(?:elegram)?\.me/([A-Za-z0-9_]{1,32})(?![A-Za-z0-9_])"
)
_TG_HANDLE_RE = re.compile(
    r"(?<![A-Za-z0-9._%+\-/])@([A-Za-z][A-Za-z0-9_]{3,31})(?![A-Za-z0-9_])"
)
_WA_RE = re.compile(r"(?i)(?:https?://)?(?:www\.)?(wa\.me/\+?\d{7,15})")
_PHONE_RE = re.compile(
    r"(?<!\d)((?:\+7|8)[\s\-()]*[79]\d{2}[\s\-()]*\d{3}[\s\-()]*\d{2}[\s\-()]*\d{2})(?!\d)"
)
_BOUNTY_URL_RE = re.compile(
    r"https?://(?:www\.)?"
    r"(?:github\.com/[^\s<>()\"']+/issues/\d+[^\s<>()\"']*"
    r"|earn\.superteam\.fun/[^\s<>()\"']+"
    r"|freelancehunt\.com/[^\s<>()\"']+"
    r"|fl\.ru/[^\s<>()\"']+)",
    re.IGNORECASE,
)
_DISCORD_INVITE_RE = re.compile(
    r"(?i)(?:https?://)?(?:www\.)?((?:discord\.gg|discord\.com/invite)/[A-Za-z0-9\-]+)"
)
_DISCORD_LABELED_RE = re.compile(
    r"(?i)\bdiscord\s*[:\-]\s*@?([A-Za-z0-9_.]{2,32}(?:#\d{4})?)"
)
_DISCORD_TAG_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z0-9_.-]{2,32}#\d{4})(?!\d)"
)
_PHONE_DIGITS_RE = re.compile(r"\d+")
_WS_RE = re.compile(r"\s+")


@dataclass(slots=True)
class ExtractedContacts:
    """Structured contacts extracted from a freelance post or bounty."""

    telegram: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    discord: list[str] = field(default_factory=list)
    best: str = ""


def _normalize_handle(raw: str) -> str:
    cleaned = raw.strip()
    if cleaned.startswith("@"):
        cleaned = cleaned[1:]
    return cleaned.strip().lower()


def _append_unique(target: list[str], seen: set[str], value: str, key: str | None = None) -> None:
    norm_key = (key if key is not None else value).lower()
    if norm_key and norm_key not in seen:
        seen.add(norm_key)
        target.append(value)


def _strip_trailing_punct(url: str) -> str:
    return url.rstrip(".,;:!?)]}\"'»")


def _extract_telegram(
    text: str,
    ignored: set[str],
) -> list[str]:
    results: list[str] = []
    seen: set[str] = set()

    def _try_add(handle: str) -> None:
        low = handle.lower()
        if not low or low in _TG_RESERVED_PATHS or low in ignored:
            return
        if len(low) < 4 or low.endswith("bot"):
            return
        if not low[0].isalpha():
            return
        _append_unique(results, seen, f"@{handle}", low)

    for match in _TG_URL_RE.finditer(text):
        _try_add(match.group(1))
    for match in _TG_HANDLE_RE.finditer(text):
        _try_add(match.group(1))
    return results


def _extract_emails(text: str) -> list[str]:
    results: list[str] = []
    seen: set[str] = set()
    for match in _EMAIL_RE.finditer(text):
        email = match.group(0).strip().rstrip(".")
        low = email.lower()
        if low in _IGNORED_EMAILS or low.startswith(_IGNORED_EMAIL_PREFIXES):
            continue
        _append_unique(results, seen, email, low)
    return results


def _extract_phones(text: str) -> list[str]:
    results: list[str] = []
    seen: set[str] = set()
    for match in _WA_RE.finditer(text):
        wa = match.group(1).strip()
        digits = "".join(_PHONE_DIGITS_RE.findall(wa))
        _append_unique(results, seen, wa, f"wa:{digits}")
    for match in _PHONE_RE.finditer(text):
        phone = _WS_RE.sub(" ", match.group(1).strip())
        digits = "".join(_PHONE_DIGITS_RE.findall(phone))
        if len(digits) == 11:
            norm_digits = "7" + digits[1:] if digits.startswith("8") else digits
            _append_unique(results, seen, phone, f"tel:{norm_digits}")
    return results


def _extract_urls(text: str) -> list[str]:
    results: list[str] = []
    seen: set[str] = set()
    for match in _BOUNTY_URL_RE.finditer(text):
        url = _strip_trailing_punct(match.group(0))
        _append_unique(results, seen, url, url.lower())
    return results


def _extract_discord(text: str) -> list[str]:
    results: list[str] = []
    seen: set[str] = set()
    for match in _DISCORD_INVITE_RE.finditer(text):
        invite = _strip_trailing_punct(match.group(1))
        _append_unique(results, seen, invite, invite.lower())
    for match in _DISCORD_LABELED_RE.finditer(text):
        handle = match.group(1).strip().rstrip(".,;:")
        if handle:
            _append_unique(results, seen, handle, handle.lower())
    for match in _DISCORD_TAG_RE.finditer(text):
        tag = match.group(1).strip()
        _append_unique(results, seen, tag, tag.lower())
    return results


def extract_all_contacts(
    text: str,
    *,
    ignore_handles: Sequence[str] = (),
    fallback_author: str = "",
    fallback_url: str = "",
) -> ExtractedContacts:
    """Extract and rank direct customer contacts from a freelance post."""
    raw = text or ""
    ignored = {_normalize_handle(h) for h in ignore_handles if _normalize_handle(h)}

    telegram = _extract_telegram(raw, ignored)
    emails = _extract_emails(raw)
    phones = _extract_phones(raw)
    urls = _extract_urls(raw)
    discord = _extract_discord(raw)

    wa_links = [item for item in phones if item.lower().startswith("wa.me/")]
    phone_numbers = [item for item in phones if not item.lower().startswith("wa.me/")]

    fb_author = fallback_author.strip()
    fb_url = fallback_url.strip()

    if telegram:
        best = telegram[0]
    elif wa_links:
        best = wa_links[0]
    elif phone_numbers:
        best = phone_numbers[0]
    elif emails:
        best = emails[0]
    elif fb_author:
        best = fb_author
    elif fb_url:
        best = fb_url
    else:
        best = "в посте (см. ссылку)"

    return ExtractedContacts(
        telegram=telegram,
        emails=emails,
        phones=phones,
        urls=urls,
        discord=discord,
        best=best,
    )


def format_contact_clickable(contact: str) -> str:
    """Convert a contact string into a clickable URL, or '' if not linkable."""
    raw = (contact or "").strip()
    low = raw.lower()
    if low in _UNLINKABLE_MARKERS:
        return ""
    if low.startswith(("https://", "http://")):
        return raw
    if raw.startswith("@") and _TG_HANDLE_RE.fullmatch(raw):
        return f"https://t.me/{raw[1:]}"
    if low.startswith(("t.me/", "telegram.me/", "wa.me/", "discord.gg/")):
        return f"https://{raw}"
    if _EMAIL_RE.fullmatch(raw):
        return f"mailto:{raw}"
    if _PHONE_RE.fullmatch(raw):
        digits = "".join(_PHONE_DIGITS_RE.findall(raw))
        if len(digits) == 11 and digits.startswith("8"):
            digits = "7" + digits[1:]
        return f"tel:+{digits}"
    return ""
