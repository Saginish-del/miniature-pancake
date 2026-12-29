"""US hiring & founder direct-contact extractor and de-obfuscator."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Sequence
from urllib.parse import urlparse

__all__ = [
    "USContactProfile",
    "deobfuscate_emails",
    "extract_us_contacts",
]

_MAX_TEXT_LEN = 8000
_MAX_FIELD_LEN = 1024

_URL_RE = re.compile(r'https?://[^\s<>"\'`\)\]]{1,512}', re.IGNORECASE)
_TRAILING_PUNCT = ".,;:!?)]}\"'»>"

_BLOCKED_EMAIL_PREFIXES: tuple[str, ...] = (
    "noreply@",
    "no-reply@",
    "donotreply@",
    "do-not-reply@",
    "privacy@",
    "legal@",
    "support@",
    "mailer-daemon@",
)

_EXCLUDED_APPLY_DOMAINS: tuple[str, ...] = (
    "upwork.com",
    "fiverr.com",
    "toptal.com",
    "fl.ru",
    "kwork.ru",
    "freelancehunt.com",
    "freelance.ru",
    "habr.com",
    "hh.ru",
    "hh.kz",
    "intwork.top",
    "finder.work",
    "jobss.ru",
    "deel.com",
)

_BOOKING_DOMAINS: tuple[str, ...] = (
    "calendly.com",
    "cal.com",
    "savvycal.com",
    "scheduleonce.com",
)

_APPLY_DOMAINS: tuple[str, ...] = (
    "ashbyhq.com",
    "greenhouse.io",
    "lever.co",
    "workable.com",
    "notion.site",
    "notion.so",
    "airtable.com",
    "typeform.com",
)

_FOUNDER_KEYWORDS: tuple[str, ...] = (
    "founder",
    "co-founder",
    "cofounder",
    "ceo",
    "cto",
    "we're building",
    "our startup",
    "bootstrap",
    "early stage",
)

_CHANNEL_SCORES: dict[str, int] = {
    "email": 95,
    "calendly": 90,
    "direct_apply": 85,
    "github": 75,
    "x_twitter": 70,
    "linkedin": 70,
    "reddit_dm": 65,
    "discord": 65,
    "none": 0,
}


@dataclass(slots=True, frozen=True)
class USContactProfile:
    has_direct_contact: bool = False
    primary_contact: str = ""
    contact_channel: str = "none"
    emails: tuple[str, ...] = field(default_factory=tuple)
    booking_urls: tuple[str, ...] = field(default_factory=tuple)
    apply_urls: tuple[str, ...] = field(default_factory=tuple)
    social_handles: tuple[str, ...] = field(default_factory=tuple)
    is_founder_direct: bool = False
    contact_score: int = 0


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


_OBFUSCATED_EMAIL_AT_RE = re.compile(
    r"\b([a-zA-Z0-9_.+-]{1,64})[ \t]{0,3}(?:\[at\]|\(at\)|[ \t]+at[ \t]+)[ \t]{0,3}([a-zA-Z0-9-]{1,63}(?:\.[a-zA-Z0-9-]{1,63}){0,3})[ \t]{0,3}(?:\[dot\]|\(dot\)|[ \t]+dot[ \t]+)[ \t]{0,3}([a-zA-Z]{2,10})\b",
    re.IGNORECASE,
)
_OBFUSCATED_EMAIL_DOT_RE = re.compile(
    r"\b([a-zA-Z0-9_.+-]{1,64})[ \t]{0,2}@[ \t]{0,2}([a-zA-Z0-9-]{1,63})[ \t]{0,3}(?:\[dot\]|\(dot\)|[ \t]+dot[ \t]+)[ \t]{0,3}([a-zA-Z]{2,10})\b",
    re.IGNORECASE,
)
_STD_EMAIL_RE = re.compile(
    r"\b[a-zA-Z0-9_.+-]{1,64}@[a-zA-Z0-9-]{1,63}(?:\.[a-zA-Z0-9-]{1,63}){1,4}\b",
    re.IGNORECASE,
)


def deobfuscate_emails(text: str) -> list[str]:
    """De-obfuscate emails handling [at]/@(at) and [dot]/(dot) in linear time."""
    bounded = (text or "")[:_MAX_TEXT_LEN]
    if not bounded:
        return []
    low = bounded.lower()
    if "@" not in bounded and "at" not in low:
        return []

    work_text = bounded
    if "dot" in low:
        if "at" in low:
            work_text = _OBFUSCATED_EMAIL_AT_RE.sub(r"\1@\2.\3", work_text)
        if "@" in work_text:
            work_text = _OBFUSCATED_EMAIL_DOT_RE.sub(r"\1@\2.\3", work_text)

    if "@" not in work_text:
        return []
    found = _STD_EMAIL_RE.findall(work_text)
    
    valid: list[str] = []
    seen: set[str] = set()
    for em in found:
        cleaned_em = em.strip().rstrip(".").lower()
        if any(cleaned_em.startswith(pref) for pref in _BLOCKED_EMAIL_PREFIXES):
            continue
        if cleaned_em not in seen:
            seen.add(cleaned_em)
            valid.append(cleaned_em)
    return valid


def _is_excluded_apply(url: str) -> bool:
    try:
        host = (urlparse(url).netloc or "").lower().split(":", 1)[0]
    except ValueError:
        return False
    for dom in _EXCLUDED_APPLY_DOMAINS:
        if host == dom or host.endswith("." + dom):
            return True
    return False


def _is_booking_url(url: str) -> bool:
    try:
        host = (urlparse(url).netloc or "").lower().split(":", 1)[0]
    except ValueError:
        return False
    for dom in _BOOKING_DOMAINS:
        if host == dom or host.endswith("." + dom):
            return True
    return False


def _is_apply_url(url: str) -> bool:
    if _is_excluded_apply(url):
        return False
    try:
        host = (urlparse(url).netloc or "").lower().split(":", 1)[0]
        path = (urlparse(url).path or "").lower()
    except ValueError:
        return False
    for dom in _APPLY_DOMAINS:
        if host == dom or host.endswith("." + dom):
            return True
    if "career" in host or "jobs" in host or "apply" in path or "careers" in path:
        return True
    return False


def _extract_socials(urls: Sequence[str], text: str) -> list[str]:
    handles: list[str] = []
    seen: set[str] = set()
    
    for u in urls:
        try:
            parsed = urlparse(u)
            host = (parsed.netloc or "").lower()
            path = parsed.path or ""
        except ValueError:
            continue
            
        if "github.com" in host:
            parts = [p for p in path.split("/") if p]
            if parts:
                h = f"github:{parts[0]}"
                if h not in seen:
                    seen.add(h)
                    handles.append(h)
        elif "twitter.com" in host or "x.com" in host:
            parts = [p for p in path.split("/") if p]
            if parts:
                h = f"x:{parts[0]}"
                if h not in seen:
                    seen.add(h)
                    handles.append(h)
        elif "linkedin.com" in host:
            if "/in/" in path:
                parts = [p for p in path.split("/") if p]
                try:
                    idx = parts.index("in")
                    if idx + 1 < len(parts):
                        h = f"linkedin:{parts[idx+1]}"
                        if h not in seen:
                            seen.add(h)
                            handles.append(h)
                except ValueError:
                    pass
        elif "reddit.com" in host:
            if "/user/" in path or "/u/" in path:
                h = f"reddit:{u}"
                if h not in seen:
                    seen.add(h)
                    handles.append(h)
                    
    # Check text for Reddit u/
    reddit_u_re = re.compile(r"\bu/([a-zA-Z0-9_-]{3,20})", re.IGNORECASE)
    for match in reddit_u_re.finditer(text):
        h = f"reddit:u/{match.group(1)}"
        if h not in seen:
            seen.add(h)
            handles.append(h)
            
    return handles


def extract_us_contacts(
    text: str,
    *,
    title: str = "",
    url: str = "",
    author: str = "",
    source_key: str = "",
) -> USContactProfile:
    bounded_text = (text or "")[:_MAX_TEXT_LEN]
    bounded_title = (title or "")[:_MAX_FIELD_LEN]
    bounded_author = (author or "")[:_MAX_FIELD_LEN]
    bounded_url = (url or "")[:_MAX_FIELD_LEN]
    src_key = (source_key or "")[:_MAX_FIELD_LEN]

    combined = f"{bounded_title}\n{bounded_author}\n{bounded_text}"
    all_urls = [_normalize_url(bounded_url)] if bounded_url else []
    for match in _URL_RE.finditer(combined):
        norm = _normalize_url(match.group(0))
        if norm:
            all_urls.append(norm)
            
    emails = tuple(deobfuscate_emails(combined))
    booking_urls = tuple(sorted(list(set(u for u in all_urls if _is_booking_url(u)))))
    apply_urls = tuple(sorted(list(set(u for u in all_urls if _is_apply_url(u) and not _is_booking_url(u)))))
    social_handles = tuple(_extract_socials(all_urls, combined))

    # Determine founder direct status
    founder_text = f"{bounded_title} {bounded_author} {bounded_text} {src_key}".lower()
    is_founder_direct = any(kw in founder_text for kw in _FOUNDER_KEYWORDS)

    # Select primary contact & channel
    channel = "none"
    primary = ""

    if emails:
        channel = "email"
        primary = emails[0]
    elif booking_urls:
        channel = "calendly"
        primary = booking_urls[0]
    elif apply_urls:
        channel = "direct_apply"
        primary = apply_urls[0]
    elif social_handles:
        sh = social_handles[0]
        if sh.startswith("github:"):
            channel = "github"
        elif sh.startswith("x:"):
            channel = "x_twitter"
        elif sh.startswith("linkedin:"):
            channel = "linkedin"
        elif sh.startswith("reddit:"):
            channel = "reddit_dm"
        else:
            channel = "discord"
        primary = sh

    has_direct = channel != "none"

    base_score = _CHANNEL_SCORES.get(channel, 0)
    if has_direct and is_founder_direct:
        base_score += 10
    contact_score = min(100, base_score)

    return USContactProfile(
        has_direct_contact=has_direct,
        primary_contact=primary,
        contact_channel=channel,
        emails=emails,
        booking_urls=booking_urls,
        apply_urls=apply_urls,
        social_handles=social_handles,
        is_founder_direct=is_founder_direct,
        contact_score=contact_score,
    )
