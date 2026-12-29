"""Verify whether a freelance order has a real direct contact outside KYC walls."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Sequence
from urllib.parse import urlparse

from contact_extractor import extract_all_contacts

__all__ = [
    "DirectContactReport",
    "extract_outbound_urls",
    "verify_direct_contact",
]

_MAX_TEXT_LEN = 6000
_MAX_FIELD_LEN = 1024

_URL_RE = re.compile(r"https?://[^\s<>\"'`\)\]]{1,512}", re.IGNORECASE)
_DIGITS_RE = re.compile(r"\d+")
_GITHUB_ISSUE_URL_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/[^/\s]{1,100}/[^/\s]{1,100}/issues/\d{1,10}(?:[/?#].*)?$",
    re.IGNORECASE,
)
_SUPERTEAM_URL_RE = re.compile(
    r"^https?://(?:www\.)?earn\.superteam\.fun/[^\s]{1,300}$",
    re.IGNORECASE,
)
_REDDIT_URL_RE = re.compile(
    r"^https?://(?:www\.|old\.|new\.)?reddit\.com/[^\s]{1,300}$",
    re.IGNORECASE,
)
_KZ_MOBILE_RE = re.compile(r"^77\d{9}$")
_TRAILING_PUNCT = ".,;:!?)]}\"'»>"

_PLATFORM_WALL_DOMAINS: tuple[str, ...] = (
    "fl.ru",
    "kwork.ru",
    "freelancehunt.com",
    "freelance.ru",
    "habr.com",
    "hh.ru",
    "hh.kz",
    "upwork.com",
    "fiverr.com",
    "intwork.top",
    "finder.work",
    "jobss.ru",
    "deel.com",
    "greenhouse.io",
    "lever.co",
)
_PLATFORM_WALL_SUBSTRINGS: tuple[str, ...] = (
    "solarstaff",
    "easystaff",
)

_BLOCKED_EMAIL_PREFIXES: tuple[str, ...] = (
    "noreply@",
    "no-reply@",
    "donotreply@",
    "do-not-reply@",
    "support@",
    "mailer-daemon@",
)

_CHANNEL_SCORES: dict[str, int] = {
    "telegram_dm": 95,
    "whatsapp_kz": 90,
    "github_pr_bounty": 85,
    "superteam_wallet": 80,
    "phone_kz": 75,
    "direct_email": 70,
    "reddit_dm": 60,
}


@dataclass(slots=True)
class DirectContactReport:
    """Structured direct-contact verification result for an order."""

    has_direct_contact: bool = False
    direct_channels: list[str] = field(default_factory=list)
    best_contact: str = ""
    outbound_urls: list[str] = field(default_factory=list)
    platform_wall_urls: list[str] = field(default_factory=list)
    reachability_score: int = 0


def _normalize_url(raw: str) -> str:
    cleaned = (raw or "").strip().rstrip(_TRAILING_PUNCT)
    if not cleaned or len(cleaned) > 600:
        return ""
    if not cleaned.lower().startswith(("http://", "https://")):
        return ""
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return ""
    host = (parsed.netloc or "").strip().lower()
    if not host or "." not in host:
        return ""
    scheme = parsed.scheme.lower()
    path = parsed.path or ""
    query = f"?{parsed.query}" if parsed.query else ""
    fragment = f"#{parsed.fragment}" if parsed.fragment else ""
    return f"{scheme}://{host}{path}{query}{fragment}"


def _is_platform_wall_url(url: str) -> bool:
    try:
        host = (urlparse(url).netloc or "").lower().split(":", 1)[0]
    except ValueError:
        return False
    if not host:
        return False
    for domain in _PLATFORM_WALL_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return True
    for token in _PLATFORM_WALL_SUBSTRINGS:
        if token in host:
            return True
    return False


def _normalize_source_handle(source_key: str) -> str:
    raw = (source_key or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    for prefix in ("https://t.me/", "http://t.me/", "t.me/", "telegram:", "tg:"):
        if low.startswith(prefix):
            raw = raw[len(prefix) :]
            break
    raw = raw.strip().lstrip("@").split("/", 1)[0].split("?", 1)[0]
    if not raw:
        return ""
    return raw.lower()


def _extract_kz_phone(phones: Sequence[str]) -> str:
    for phone in phones:
        if phone.lower().startswith("wa.me/"):
            continue
        digits = "".join(_DIGITS_RE.findall(phone))
        if len(digits) == 11 and digits.startswith("8"):
            digits = "7" + digits[1:]
        if _KZ_MOBILE_RE.fullmatch(digits):
            return phone
    return ""


def extract_outbound_urls(
    text: str,
    *,
    extra_urls: Sequence[str] = (),
) -> list[str]:
    """Extract normalized, deduplicated HTTP(S) URLs from text and extra_urls."""
    bounded_text = (text or "")[:_MAX_TEXT_LEN]
    results: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        norm = _normalize_url(candidate)
        if not norm:
            return
        key = norm.lower()
        if key not in seen:
            seen.add(key)
            results.append(norm)

    for match in _URL_RE.finditer(bounded_text):
        _add(match.group(0))
    for item in extra_urls:
        _add(item)
    return results


def verify_direct_contact(
    text: str,
    *,
    url: str = "",
    contact: str = "",
    outbound_urls: Sequence[str] = (),
    source_type: str = "",
    source_key: str = "",
) -> DirectContactReport:
    """Verify whether an order exposes a real direct contact outside KYC walls."""
    bounded_text = (text or "")[:_MAX_TEXT_LEN]
    bounded_contact = (contact or "")[:_MAX_FIELD_LEN].strip()
    bounded_url = (url or "")[:_MAX_FIELD_LEN].strip()
    src_type = (source_type or "").strip().lower()
    self_handle = _normalize_source_handle(source_key)

    combined = f"{bounded_contact}\n{bounded_text}" if bounded_contact else bounded_text
    combined = combined[: _MAX_TEXT_LEN + _MAX_FIELD_LEN]

    all_urls = extract_outbound_urls(
        combined,
        extra_urls=[bounded_url, *outbound_urls],
    )
    platform_wall_urls = [u for u in all_urls if _is_platform_wall_url(u)]
    clean_outbound_urls = [u for u in all_urls if not _is_platform_wall_url(u)]

    ignore_handles = (self_handle,) if self_handle else ()
    extracted = extract_all_contacts(combined, ignore_handles=ignore_handles)

    valid_telegram = [
        handle
        for handle in extracted.telegram
        if not handle.lower().endswith("bot")
        and handle.lstrip("@").lower() != self_handle
    ]
    wa_links = [p for p in extracted.phones if p.lower().startswith("wa.me/")]
    kz_phone = _extract_kz_phone(extracted.phones)
    valid_emails = [
        email
        for email in extracted.emails
        if not email.lower().startswith(_BLOCKED_EMAIL_PREFIXES)
    ]

    github_issue_url = ""
    if src_type == "github":
        for candidate in all_urls:
            if _GITHUB_ISSUE_URL_RE.fullmatch(candidate):
                github_issue_url = candidate
                break

    superteam_url = ""
    if src_type == "superteam":
        for candidate in all_urls:
            if _SUPERTEAM_URL_RE.fullmatch(candidate):
                superteam_url = candidate
                break

    reddit_contact = ""
    if src_type == "reddit":
        for candidate in all_urls:
            if _REDDIT_URL_RE.fullmatch(candidate):
                reddit_contact = candidate
                break
        if not reddit_contact and bounded_contact:
            reddit_contact = bounded_contact

    direct_channels: list[str] = []
    best_contact = ""

    if valid_telegram:
        direct_channels.append("telegram_dm")
        best_contact = best_contact or valid_telegram[0]
    if wa_links:
        direct_channels.append("whatsapp_kz")
        best_contact = best_contact or wa_links[0]
    if kz_phone:
        direct_channels.append("phone_kz")
        best_contact = best_contact or kz_phone
    if valid_emails:
        direct_channels.append("direct_email")
        best_contact = best_contact or valid_emails[0]
    if github_issue_url:
        direct_channels.append("github_pr_bounty")
        best_contact = best_contact or github_issue_url
    if superteam_url:
        direct_channels.append("superteam_wallet")
        best_contact = best_contact or superteam_url
    if reddit_contact:
        direct_channels.append("reddit_dm")
        best_contact = best_contact or reddit_contact

    has_direct = bool(direct_channels)
    if not has_direct:
        score = 0
    else:
        base = max(_CHANNEL_SCORES[ch] for ch in direct_channels)
        bonus = 5 * (len(direct_channels) - 1)
        score = min(100, base + bonus)

    return DirectContactReport(
        has_direct_contact=has_direct,
        direct_channels=direct_channels,
        best_contact=best_contact,
        outbound_urls=clean_outbound_urls,
        platform_wall_urls=platform_wall_urls,
        reachability_score=score,
    )
