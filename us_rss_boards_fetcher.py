"""Multi-board US remote & contract RSS feeds and 4DayWeek JSON API fetcher."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
import email.utils
import html
import json
import logging
import re
from typing import Any
import urllib.parse
import xml.etree.ElementTree as ET

import aiohttp

from contracts import ExternalFetchResult, ExternalItem, SOURCE_RSS

logger = logging.getLogger(__name__)

MAX_FEED_BYTES: int = 6 * 1024 * 1024  # 6 MiB hard cap
DEFAULT_HTTP_TIMEOUT_SEC: float = 20.0
DEFAULT_MAX_CONCURRENCY: int = 4
DEFAULT_USER_AGENT: str = "tg-scout-radar/2.0"

FOURDAYWEEK_API_URL: str = "https://4dayweek.io/api"

US_RSS_FEEDS: tuple[tuple[str, str], ...] = (
    (
        "weworkremotely_programming",
        "https://weworkremotely.com/categories/remote-programming-jobs.rss",
    ),
    (
        "weworkremotely_fullstack",
        "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss",
    ),
    (
        "weworkremotely_design",
        "https://weworkremotely.com/categories/remote-design-jobs.rss",
    ),
    (
        "weworkremotely_devops",
        "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",
    ),
    ("authenticjobs", "https://authenticjobs.com/feed/"),
    ("nodesk", "https://nodesk.co/remote-jobs/index.xml"),
    ("jobspresso", "https://jobspresso.co/feed/?post_type=job_listing"),
    ("realworkfromanywhere", "https://www.realworkfromanywhere.com/rss.xml"),
    ("python_org", "https://www.python.org/jobs/feed/rss/"),
    ("golangprojects", "https://golangprojects.com/rss.xml"),
)

_INVALID_XML_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DOCTYPE_WITH_SUBSET_RE = re.compile(r"<!DOCTYPE\b[^>]*\[.*?\]\s*>", re.IGNORECASE | re.DOTALL)
_DOCTYPE_SIMPLE_RE = re.compile(r"<!DOCTYPE\b[^>]*>", re.IGNORECASE | re.DOTALL)
_ENTITY_DECL_RE = re.compile(r"<!ENTITY\b[^>]*>", re.IGNORECASE | re.DOTALL)
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_BR_P_TAG_RE = re.compile(r"<\s*(?:br\s*/?|/p|/div|/li|/tr|/h[1-6])\s*>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_COLLAPSE_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")

_DIRECT_CONTACT_RE = re.compile(
    r"(?:https?://t\.me/[A-Za-z0-9_]{4,}|@[A-Za-z][A-Za-z0-9_]{4,}|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})",
    re.IGNORECASE,
)

_SALARY_HINT_RES: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\$\s*\d[\d,]*(?:\.\d{1,2})?(?:\s*[kK])?\s*(?:-|–|to)\s*\$?\s*\d[\d,]*(?:\.\d{1,2})?(?:\s*[kK])?(?:\s*/\s*(?:hr|hour|yr|year|mo|month))?",
        re.IGNORECASE,
    ),
    re.compile(
        r"\$\s*\d[\d,]*(?:\.\d{1,2})?(?:\s*[kK])?\s*(?:/\s*(?:hr|hour|yr|year|mo|month)|per\s+(?:hour|year|month))",
        re.IGNORECASE,
    ),
    re.compile(r"\$\s*\d[\d,]*(?:\.\d{1,2})?(?:\s*[kK])?", re.IGNORECASE),
)

_CRYPTO_EXCLUDE_RE = re.compile(
    r"\b(?:crypto|cryptocurrency|web3|blockchain|solana|ethereum|bitcoin|btc|eth|usdt|usdc|defi|nft|smart\s+contracts?|solidity|tokenomics)\b",
    re.IGNORECASE,
)

_GEO_RESTRICTED_RE = re.compile(
    r"(?:"
    r"\b(?:us|u\.s\.|usa|united\s+states|uk|u\.k\.|united\s+kingdom|canada|eu|europe|emea|apac|latam|americas|australia|germany)\s+only\b"
    r"|\bmust\s+(?:be\s+(?:located|based)|reside)\s+in\s+(?:the\s+)?(?:us|u\.s\.|usa|united\s+states|uk|canada|eu|europe)\b"
    r"|\b(?:us|u\.s\.|united\s+states)\s+(?:citizens?|residents?)\s+only\b"
    r"|\bwork\s+authorization\s+in\s+(?:the\s+)?(?:us|u\.s\.|united\s+states)\b"
    r"|\bauthorized\s+to\s+work\s+in\s+(?:the\s+)?(?:us|u\.s\.|united\s+states)\b"
    r")",
    re.IGNORECASE,
)

_WORLDWIDE_REGION_TOKENS: tuple[str, ...] = (
    "anywhere",
    "worldwide",
    "global",
    "remote",
    "all",
)


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported or invalid URL scheme for feed URL: {url!r}")
    return url


def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _sanitize_xml(xml_text: str) -> str:
    text = xml_text.lstrip("\ufeff")
    if len(text.encode("utf-8", errors="ignore")) > MAX_FEED_BYTES:
        raise ValueError(f"XML payload exceeds max size of {MAX_FEED_BYTES} bytes")
    text = _INVALID_XML_CHARS_RE.sub("", text)
    text = _DOCTYPE_WITH_SUBSET_RE.sub("", text)
    text = _DOCTYPE_SIMPLE_RE.sub("", text)
    text = _ENTITY_DECL_RE.sub("", text)
    text = re.sub(r"&(?!#?\w+;)", "&amp;", text)
    return text.strip()


def _clean_html(raw: str) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = _SCRIPT_STYLE_RE.sub(" ", text)
    text = _BR_P_TAG_RE.sub("\n", text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [_WS_COLLAPSE_RE.sub(" ", line).strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def _to_utc_datetime(raw: str | int | float | None) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        try:
            return datetime.fromtimestamp(float(raw), tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None

    text = str(raw).strip()
    if not text:
        return None

    try:
        num = float(text)
        if 1_000_000_000 <= num <= 10_000_000_000:
            return datetime.fromtimestamp(num, tz=timezone.utc)
    except ValueError:
        pass

    iso_candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def _to_utc_iso(raw: str | int | float | None) -> str:
    dt = _to_utc_datetime(raw)
    return dt.isoformat() if dt is not None else ""


def _is_within_max_age(published_at: str, max_age_hours: int) -> bool:
    if max_age_hours <= 0 or not published_at:
        return True
    dt = _to_utc_datetime(published_at)
    if dt is None:
        return True
    cutoff = datetime.now(timezone.utc) - timedelta(hours=int(max_age_hours))
    return dt >= cutoff


def _is_worldwide_compatible(text: str, *, region: str = "") -> bool:
    if region:
        reg_low = region.strip().lower()
        if reg_low and not any(tok in reg_low for tok in _WORLDWIDE_REGION_TOKENS):
            return False
    if text and _GEO_RESTRICTED_RE.search(text):
        return False
    return True


def _extract_budget_hint(title: str, body: str) -> str:
    for chunk in (title, body[:1500]):
        if not chunk:
            continue
        for pattern in _SALARY_HINT_RES:
            m = pattern.search(chunk)
            if m:
                return _WS_COLLAPSE_RE.sub(" ", m.group(0)).strip()
    return ""


def _extract_direct_contact(text: str) -> str:
    if not text:
        return ""
    m = _DIRECT_CONTACT_RE.search(text)
    return m.group(0).strip() if m else ""


def _child_text(elem: ET.Element, *names: str) -> str:
    name_set = {n.lower() for n in names}
    for child in elem:
        if _strip_ns(child.tag) in name_set:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _extract_atom_link(entry: ET.Element) -> str:
    fallback = ""
    for child in entry:
        if _strip_ns(child.tag) != "link":
            continue
        href = (child.attrib.get("href") or "").strip()
        rel = (child.attrib.get("rel") or "alternate").strip().lower()
        if href:
            if rel == "alternate":
                return href
            if not fallback:
                fallback = href
        else:
            text = (child.text or "").strip()
            if text and not fallback:
                fallback = text
    return fallback


def _extract_atom_author(entry: ET.Element) -> str:
    for child in entry:
        tag = _strip_ns(child.tag)
        if tag == "author":
            name = _child_text(child, "name", "uri", "email")
            if name:
                return name
            text = "".join(child.itertext()).strip()
            if text:
                return text
        elif tag == "creator":
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _extract_categories(elem: ET.Element) -> list[str]:
    categories: list[str] = []
    seen: set[str] = set()
    for child in elem:
        if _strip_ns(child.tag) != "category":
            continue
        val = (child.attrib.get("term") or child.attrib.get("label") or child.text or "").strip()
        if val and val.lower() not in seen:
            seen.add(val.lower())
            categories.append(val)
    return categories


async def _read_limited_bytes(response: aiohttp.ClientResponse, *, max_bytes: int = MAX_FEED_BYTES) -> bytes:
    cl_header = response.headers.get("Content-Length") if response.headers else None
    if cl_header:
        try:
            cl_val = int(cl_header)
        except (TypeError, ValueError):
            cl_val = None
        if cl_val is not None and cl_val > max_bytes:
            raise ValueError(f"Response Content-Length {cl_header} exceeds limit of {max_bytes} bytes")

    chunks: list[bytes] = []
    total = 0
    if hasattr(response, "content") and response.content is not None and hasattr(response.content, "iter_chunked"):
        async for chunk in response.content.iter_chunked(65536):
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Response body exceeds limit of {max_bytes} bytes")
            chunks.append(chunk)
        return b"".join(chunks)

    data = await response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"Response body exceeds limit of {max_bytes} bytes")
    return data


async def _read_limited_text(response: aiohttp.ClientResponse, *, max_bytes: int = MAX_FEED_BYTES) -> str:
    raw = await _read_limited_bytes(response, max_bytes=max_bytes)
    charset = response.charset or "utf-8"
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def parse_us_rss_xml(
    xml_text: str,
    *,
    board_name: str,
    limit: int = 30,
    max_age_hours: int = 168,
    worldwide_only: bool = True,
    exclude_crypto: bool = True,
) -> list[ExternalItem]:
    """Parse RSS 2.0, Atom 1.0, or RDF/RSS 1.0 XML from a US remote board into ExternalItem objects."""
    if not xml_text or not xml_text.strip():
        return []

    sanitized = _sanitize_xml(xml_text)
    if not sanitized:
        return []

    try:
        root = ET.fromstring(sanitized)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid XML feed for board {board_name!r}: {exc}") from exc

    root_name = _strip_ns(root.tag)
    source_key = f"us_board:{board_name}"
    max_items = max(1, int(limit))
    items: list[ExternalItem] = []

    if root_name == "feed":
        feed_title = _clean_html(_child_text(root, "title")) or board_name
        entries = [el for el in root if _strip_ns(el.tag) == "entry"]
        for entry in entries:
            if len(items) >= max_items:
                break
            title = _clean_html(_child_text(entry, "title"))
            body = _clean_html(_child_text(entry, "content", "summary"))
            if not title and not body:
                continue

            link = _extract_atom_link(entry)
            external_id = _child_text(entry, "id") or link or f"{source_key}:{title[:64]}"
            published_at = _to_utc_iso(_child_text(entry, "published", "updated", "date"))
            if not _is_within_max_age(published_at, max_age_hours):
                continue

            author = _extract_atom_author(entry)
            categories = _extract_categories(entry)
            region = _clean_html(_child_text(entry, "region", "location"))
            combined = f"{title}\n\n{body}".strip() if (title and body) else (title or body)

            if worldwide_only and not _is_worldwide_compatible(combined, region=region):
                continue
            if exclude_crypto and _CRYPTO_EXCLUDE_RE.search(f"{title} {' '.join(categories)} {body[:1500]}"):
                continue

            items.append(
                ExternalItem(
                    source_type=SOURCE_RSS,
                    source_key=source_key,
                    external_id=external_id,
                    title=title,
                    text=combined,
                    body=body,
                    url=link,
                    published_at=published_at,
                    author=author,
                    contact=_extract_direct_contact(combined) or link or author,
                    chat_title=feed_title,
                    tags=categories,
                    budget_hint=_extract_budget_hint(title, body),
                    is_crypto_hint=False,
                )
            )
        return items

    channel_title = ""
    entry_elements: list[ET.Element] = []
    if root_name in ("rss", "rdf"):
        channel_el = next((el for el in root if _strip_ns(el.tag) == "channel"), None)
        if channel_el is not None:
            channel_title = _clean_html(_child_text(channel_el, "title"))
            if root_name == "rss":
                entry_elements = [el for el in channel_el if _strip_ns(el.tag) == "item"]
            else:
                entry_elements = [el for el in root if _strip_ns(el.tag) == "item"]
    else:
        entry_elements = [el for el in root.iter() if _strip_ns(el.tag) in ("item", "entry")]

    resolved_chat_title = channel_title or board_name

    for entry in entry_elements:
        if len(items) >= max_items:
            break
        title = _clean_html(_child_text(entry, "title"))
        body = _clean_html(_child_text(entry, "encoded", "content", "description", "summary"))
        if not title and not body:
            continue

        link = _child_text(entry, "link") or _extract_atom_link(entry)
        guid = _child_text(entry, "guid", "id")
        external_id = guid or link or f"{source_key}:{title[:64]}"
        published_at = _to_utc_iso(_child_text(entry, "pubdate", "published", "updated", "date"))
        if not _is_within_max_age(published_at, max_age_hours):
            continue

        author = _clean_html(_child_text(entry, "creator", "author", "company"))
        categories = _extract_categories(entry)
        region = _clean_html(_child_text(entry, "region", "location"))
        combined = f"{title}\n\n{body}".strip() if (title and body) else (title or body)

        if worldwide_only and not _is_worldwide_compatible(combined, region=region):
            continue
        if exclude_crypto and _CRYPTO_EXCLUDE_RE.search(f"{title} {' '.join(categories)} {body[:1500]}"):
            continue

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key=source_key,
                external_id=external_id,
                title=title,
                text=combined,
                body=body,
                url=link,
                published_at=published_at,
                author=author,
                contact=_extract_direct_contact(combined) or link or author,
                chat_title=resolved_chat_title,
                tags=categories,
                budget_hint=_extract_budget_hint(title, body),
                is_crypto_hint=False,
            )
        )

    return items


def parse_4dayweek_payload(
    data: dict[str, Any],
    *,
    limit: int = 30,
    max_age_hours: int = 168,
    worldwide_only: bool = True,
) -> list[ExternalItem]:
    """Parse 4DayWeek JSON API payload into ExternalItem objects."""
    if not isinstance(data, dict):
        return []
    raw_jobs = data.get("jobs")
    if not isinstance(raw_jobs, list):
        return []

    max_items = max(1, int(limit))
    items: list[ExternalItem] = []

    for job in raw_jobs:
        if len(items) >= max_items:
            break
        if not isinstance(job, dict):
            continue

        is_remote = job.get("is_remote")
        if worldwide_only and is_remote is False:
            continue

        location_country = str(job.get("location_country") or "").strip()
        location_continent = str(job.get("location_continent") or "").strip()
        if worldwide_only:
            country_low = location_country.lower()
            continent_low = location_continent.lower()
            if country_low and country_low not in _WORLDWIDE_REGION_TOKENS:
                continue
            if continent_low and continent_low not in _WORLDWIDE_REGION_TOKENS:
                continue

        title = _clean_html(str(job.get("title") or "").strip())
        body = _clean_html(str(job.get("description") or "").strip())
        if not title and not body:
            continue

        published_at = _to_utc_iso(job.get("posted"))
        if not _is_within_max_age(published_at, max_age_hours):
            continue

        raw_url = str(job.get("url") or "").strip()
        if raw_url.startswith("/"):
            url = f"https://4dayweek.io{raw_url}"
        else:
            url = raw_url

        id_str = str(job.get("id_str") or "").strip()
        external_id = id_str or url or f"us_board:4dayweek:{title[:64]}"
        company_name = str(job.get("company_name") or "").strip()

        tags: list[str] = []
        seen_tags: set[str] = set()
        for field_name in ("category", "role", "level"):
            val = str(job.get(field_name) or "").strip()
            if val and val.lower() not in seen_tags:
                seen_tags.add(val.lower())
                tags.append(val)

        header = f"{title} — {company_name}" if (title and company_name) else (title or company_name)
        combined = f"{header}\n\n{body}".strip() if (header and body) else (header or body)

        if worldwide_only and not _is_worldwide_compatible(combined):
            continue

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key="us_board:4dayweek",
                external_id=external_id,
                title=title,
                text=combined,
                body=body,
                url=url,
                published_at=published_at,
                author=company_name,
                contact=_extract_direct_contact(combined) or url or company_name,
                chat_title="4DayWeek",
                tags=tags,
                budget_hint=_extract_budget_hint(title, body),
                is_crypto_hint=False,
            )
        )

    return items


class USRSSBoardsFetcher:
    """Concurrent fetcher for verified US remote RSS boards and 4DayWeek JSON API."""

    def __init__(
        self,
        *,
        session: aiohttp.ClientSession | None = None,
        session_factory: Callable[[], aiohttp.ClientSession] | None = None,
        timeout_sec: float = DEFAULT_HTTP_TIMEOUT_SEC,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self._session = session
        self._session_factory = session_factory
        self._timeout_sec = max(1.0, float(timeout_sec))
        self._max_concurrency = max(1, min(4, int(max_concurrency)))
        self._user_agent = user_agent or DEFAULT_USER_AGENT

    def _create_session(self) -> aiohttp.ClientSession:
        if self._session_factory is not None:
            return self._session_factory()
        timeout = aiohttp.ClientTimeout(total=self._timeout_sec)
        return aiohttp.ClientSession(timeout=timeout)

    def _rss_headers(self) -> dict[str, str]:
        return {
            "User-Agent": self._user_agent,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.5",
        }

    def _json_headers(self) -> dict[str, str]:
        return {
            "User-Agent": self._user_agent,
            "Accept": "application/json, */*;q=0.5",
        }

    async def fetch_board(
        self,
        session: aiohttp.ClientSession,
        board_name: str,
        url: str,
        *,
        limit: int = 25,
        max_age_hours: int = 168,
        worldwide_only: bool = True,
        exclude_crypto: bool = True,
    ) -> ExternalFetchResult:
        try:
            _validate_http_url(url)
            async with session.get(url, headers=self._rss_headers()) as resp:
                if resp.status != 200:
                    return ExternalFetchResult(
                        source_type=SOURCE_RSS,
                        target=url,
                        error=f"US board {board_name} HTTP {resp.status}",
                    )
                xml_text = await _read_limited_text(resp)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=url,
                error=f"US board {board_name} fetch error: {exc}",
            )

        try:
            items = parse_us_rss_xml(
                xml_text,
                board_name=board_name,
                limit=limit,
                max_age_hours=max_age_hours,
                worldwide_only=worldwide_only,
                exclude_crypto=exclude_crypto,
            )
        except ValueError as exc:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=url,
                error=str(exc),
            )

        return ExternalFetchResult(
            source_type=SOURCE_RSS,
            target=url,
            items=items,
        )

    async def fetch_4dayweek(
        self,
        session: aiohttp.ClientSession,
        *,
        limit: int = 25,
        max_age_hours: int = 168,
        worldwide_only: bool = True,
    ) -> ExternalFetchResult:
        try:
            _validate_http_url(FOURDAYWEEK_API_URL)
            async with session.get(FOURDAYWEEK_API_URL, headers=self._json_headers()) as resp:
                if resp.status != 200:
                    return ExternalFetchResult(
                        source_type=SOURCE_RSS,
                        target=FOURDAYWEEK_API_URL,
                        error=f"4DayWeek HTTP {resp.status}",
                    )
                raw_text = await _read_limited_text(resp)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=FOURDAYWEEK_API_URL,
                error=f"4DayWeek fetch error: {exc}",
            )

        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=FOURDAYWEEK_API_URL,
                error=f"4DayWeek invalid JSON: {exc}",
            )

        items = parse_4dayweek_payload(
            payload,
            limit=limit,
            max_age_hours=max_age_hours,
            worldwide_only=worldwide_only,
        )
        return ExternalFetchResult(
            source_type=SOURCE_RSS,
            target=FOURDAYWEEK_API_URL,
            items=items,
        )

    async def fetch_all(
        self,
        *,
        boards: Sequence[tuple[str, str]] | None = None,
        include_4dayweek: bool = True,
        limit_per_board: int = 25,
        max_age_hours: int = 168,
        worldwide_only: bool = True,
        exclude_crypto: bool = True,
    ) -> list[ExternalFetchResult]:
        selected_boards = list(US_RSS_FEEDS if boards is None else boards)
        if not selected_boards and not include_4dayweek:
            return []

        semaphore = asyncio.Semaphore(self._max_concurrency)

        async def _run(session: aiohttp.ClientSession) -> list[ExternalFetchResult]:
            async def _board_worker(name: str, url: str) -> ExternalFetchResult:
                async with semaphore:
                    try:
                        return await self.fetch_board(
                            session,
                            name,
                            url,
                            limit=limit_per_board,
                            max_age_hours=max_age_hours,
                            worldwide_only=worldwide_only,
                            exclude_crypto=exclude_crypto,
                        )
                    except Exception as exc:  # pragma: no cover - defensive boundary
                        logger.exception("Unexpected error fetching US board %s", name)
                        return ExternalFetchResult(
                            source_type=SOURCE_RSS,
                            target=url,
                            error=f"Unexpected error for {name}: {exc}",
                        )

            async def _fourday_worker() -> ExternalFetchResult:
                async with semaphore:
                    try:
                        return await self.fetch_4dayweek(
                            session,
                            limit=limit_per_board,
                            max_age_hours=max_age_hours,
                            worldwide_only=worldwide_only,
                        )
                    except Exception as exc:  # pragma: no cover - defensive boundary
                        logger.exception("Unexpected error fetching 4DayWeek")
                        return ExternalFetchResult(
                            source_type=SOURCE_RSS,
                            target=FOURDAYWEEK_API_URL,
                            error=f"Unexpected error for 4dayweek: {exc}",
                        )

            tasks = [_board_worker(name, url) for name, url in selected_boards]
            if include_4dayweek:
                tasks.append(_fourday_worker())
            return list(await asyncio.gather(*tasks))

        if self._session is not None:
            results = await _run(self._session)
        else:
            async with self._create_session() as owned_session:
                results = await _run(owned_session)

        seen_ids: set[str] = set()
        for result in results:
            if not result.items:
                continue
            unique_items: list[ExternalItem] = []
            for item in result.items:
                if item.external_id and item.external_id in seen_ids:
                    continue
                if item.external_id:
                    seen_ids.add(item.external_id)
                unique_items.append(item)
            result.items = unique_items

        return results


__all__ = [
    "MAX_FEED_BYTES",
    "DEFAULT_HTTP_TIMEOUT_SEC",
    "DEFAULT_MAX_CONCURRENCY",
    "FOURDAYWEEK_API_URL",
    "US_RSS_FEEDS",
    "parse_us_rss_xml",
    "parse_4dayweek_payload",
    "USRSSBoardsFetcher",
]
