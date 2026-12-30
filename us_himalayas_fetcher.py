"""Live JSON API fetcher for Himalayas remote jobs (https://himalayas.app/jobs/api)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import html
import json
import logging
import re
from typing import Any, Sequence
import urllib.error
import urllib.parse
import urllib.request

from contracts import ExternalFetchResult, ExternalItem, SOURCE_RSS

try:
    from http_cache import HTTPCache
except ImportError:  # pragma: no cover - optional cache module
    HTTPCache = None  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)

HIMALAYAS_API_URL: str = "https://himalayas.app/jobs/api"
HIMALAYAS_SOURCE_KEY: str = "us_himalayas"
DEFAULT_TIMEOUT_SEC: float = 15.0
MAX_RESPONSE_BYTES: int = 4 * 1024 * 1024  # 4 MB
MAX_BODY_CHARS: int = 3500
DEFAULT_USER_AGENT: str = "tg-scout-radar/2.0 (+https://himalayas.app/jobs/api)"

_ALLOWED_URL_SCHEMES: frozenset[str] = frozenset({"http", "https"})

_HTML_BLOCK_BREAK_RE = re.compile(r"<(?:br\s*/?|/p|/div|/li|/h[1-6]|/tr)>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_WHITESPACE_RE = re.compile(r"\s+")

_ELIGIBLE_LOCATION_RE = re.compile(
    r"\b(?:worldwide|global|anywhere|kazakhstan|asia|apac|central\s+asia|international)\b",
    re.IGNORECASE,
)
_US_ONLY_TEXT_RE = re.compile(
    r"\b(?:"
    r"us\s+only|u\.s\.\s+only|usa\s+only|united\s+states\s+only"
    r"|must\s+(?:be\s+)?(?:located|reside|based)\s+in\s+(?:the\s+)?(?:us|u\.s\.|usa|united\s+states)"
    r"|us\s+residents?\s+only|authorized\s+to\s+work\s+in\s+the\s+(?:us|united\s+states)\s+without\s+sponsorship"
    r")\b",
    re.IGNORECASE,
)
_CRYPTO_PAYMENT_RE = re.compile(
    r"\b(?:paid\s+in\s+(?:usdt|usdc|btc|eth|sol|ton|crypto)|usdt|usdc|bitcoin|ethereum|solana)\b",
    re.IGNORECASE,
)
_CONTRACT_RE = re.compile(r"\b(?:contract|freelance|contractor|b2b)\b", re.IGNORECASE)


def _strip_html(raw: str, *, max_chars: int = MAX_BODY_CHARS) -> str:
    """Strip HTML tags, decode HTML entities, normalize whitespace, and cap length."""
    if not raw:
        return ""
    text = _HTML_BLOCK_BREAK_RE.sub("\n", str(raw))
    text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned).strip()
    if max_chars > 0 and len(cleaned) > max_chars:
        return cleaned[: max_chars - 3].rstrip() + "..."
    return cleaned


def _parse_pub_date(raw: Any) -> datetime | None:
    """Parse Himalayas pubDate from UNIX timestamp (int/float/numeric str) or ISO/RFC2822 string."""
    if raw is None or raw == "":
        return None

    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        ts = float(raw)
        if ts <= 0:
            return None
        if ts > 1e12:
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None

    raw_str = str(raw).strip()
    if not raw_str:
        return None

    try:
        ts = float(raw_str)
        if ts > 0:
            if ts > 1e12:
                ts /= 1000.0
            return datetime.fromtimestamp(ts, tz=timezone.utc)
    except (ValueError, OverflowError, OSError):
        pass

    try:
        iso_str = raw_str[:-1] + "+00:00" if raw_str.endswith("Z") else raw_str
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    try:
        dt = parsedate_to_datetime(raw_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def is_himalayas_location_eligible(location_restrictions: Sequence[str] | None) -> bool:
    """Return True if job has no location restrictions or allows Worldwide/Global/Anywhere/Kazakhstan/Asia."""
    if not location_restrictions:
        return True
    non_empty = [str(loc).strip() for loc in location_restrictions if str(loc).strip()]
    if not non_empty:
        return True
    for loc in non_empty:
        if _US_ONLY_TEXT_RE.search(loc):
            continue
        if _ELIGIBLE_LOCATION_RE.search(loc):
            return True
    return False


def _format_salary_amount(amount: float, *, hourly: bool = False) -> str:
    """Format a numeric salary amount concisely (e.g. 75k or 60)."""
    if not hourly and amount >= 1000:
        k_val = amount / 1000.0
        if abs(k_val - round(k_val)) < 0.05:
            return f"{int(round(k_val))}k"
        return f"{k_val:.1f}k"
    if abs(amount - round(amount)) < 0.05:
        return str(int(round(amount)))
    return f"{amount:.0f}"


def _format_budget_hint(
    min_salary: Any,
    max_salary: Any,
    currency: str | None,
    salary_period: str | None,
) -> str:
    """Format minSalary/maxSalary/currency/salaryPeriod into a clean budget hint string."""
    nums: list[float] = []
    for val in (min_salary, max_salary):
        if val is None or val == "":
            continue
        try:
            num = float(val)
            if num > 0:
                nums.append(num)
        except (TypeError, ValueError):
            continue

    if not nums:
        return ""

    cur = (currency or "USD").strip().upper() or "USD"
    period_raw = (salary_period or "").strip().lower()
    is_hourly = "hour" in period_raw or period_raw in {"hr", "hrs"}
    is_monthly = "month" in period_raw or period_raw == "mo"
    is_weekly = "week" in period_raw or period_raw == "wk"
    is_daily = "day" in period_raw

    if is_hourly:
        suffix = "/hr"
    elif is_monthly:
        suffix = "/mo"
    elif is_weekly:
        suffix = "/wk"
    elif is_daily:
        suffix = "/day"
    else:
        suffix = ""

    prefix = "$" if cur == "USD" else ""
    if len(nums) == 2 and abs(nums[0] - nums[1]) > 1e-6:
        low, high = min(nums[0], nums[1]), max(nums[0], nums[1])
        range_str = f"{prefix}{_format_salary_amount(low, hourly=is_hourly)}-{prefix}{_format_salary_amount(high, hourly=is_hourly)}"
    else:
        range_str = f"{prefix}{_format_salary_amount(nums[0], hourly=is_hourly)}"

    return f"{range_str}{suffix} {cur}".strip()


def parse_himalayas_payload(
    data: dict[str, Any],
    *,
    limit: int = 50,
    max_age_hours: int = 168,
    worldwide_only: bool = True,
    usd_only: bool = True,
) -> list[ExternalItem]:
    """Parse Himalayas JSON API payload into normalized ExternalItem records."""
    if not isinstance(data, dict):
        return []

    raw_jobs = data.get("jobs")
    if not isinstance(raw_jobs, list):
        return []

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=max(1, int(max_age_hours))) if max_age_hours > 0 else None
    items: list[ExternalItem] = []

    for job in raw_jobs:
        if not isinstance(job, dict):
            continue

        title = _strip_html(str(job.get("title") or ""), max_chars=240)
        if not title:
            continue

        pub_dt = _parse_pub_date(job.get("pubDate"))
        if cutoff is not None and pub_dt is not None and pub_dt < cutoff:
            continue

        raw_currency = job.get("currency")
        currency = str(raw_currency).strip().upper() if raw_currency else ""
        if usd_only and currency and currency not in {"USD", "$"}:
            continue

        loc_restrictions_raw = job.get("locationRestrictions")
        loc_restrictions = (
            [str(x).strip() for x in loc_restrictions_raw if str(x).strip()]
            if isinstance(loc_restrictions_raw, list)
            else []
        )
        location_eligible = is_himalayas_location_eligible(loc_restrictions)
        if worldwide_only and not location_eligible:
            continue

        excerpt = _strip_html(str(job.get("excerpt") or ""), max_chars=800)
        description = _strip_html(str(job.get("description") or ""), max_chars=MAX_BODY_CHARS)
        body = description or excerpt
        if not body:
            body = title

        if worldwide_only and not loc_restrictions:
            combined_check = f"{title}\n{excerpt}\n{body[:1000]}"
            if _US_ONLY_TEXT_RE.search(combined_check):
                continue

        company_name = _strip_html(str(job.get("companyName") or ""), max_chars=120)
        employment_type = _strip_html(str(job.get("employmentType") or ""), max_chars=80)
        app_link = str(job.get("applicationLink") or "").strip()
        guid = str(job.get("guid") or app_link or f"{company_name}:{title}").strip()

        min_sal = job.get("minSalary")
        max_sal = job.get("maxSalary")
        sal_period = job.get("salaryPeriod")
        budget_hint = _format_budget_hint(min_sal, max_sal, currency or None, sal_period)

        categories_raw = job.get("categories")
        categories = (
            [str(c).strip() for c in categories_raw if str(c).strip()]
            if isinstance(categories_raw, list)
            else []
        )

        tags: list[str] = ["us_usd_source"]
        if location_eligible:
            tags.append("worldwide_remote")
        emp_and_text = f"{employment_type} {title}"
        if _CONTRACT_RE.search(emp_and_text):
            if "freelance" in emp_and_text.lower():
                tags.append("freelance")
            else:
                tags.append("contract")
        for cat in categories:
            norm_cat = _WHITESPACE_RE.sub("_", cat.lower())
            if norm_cat and norm_cat not in tags:
                tags.append(norm_cat)

        is_crypto_hint = bool(
            currency in {"USDT", "USDC", "BTC", "ETH", "SOL", "TON"}
            or _CRYPTO_PAYMENT_RE.search(f"{title}\n{body[:1200]}")
        )

        header_parts: list[str] = [title]
        if company_name:
            header_parts.append(f"Company: {company_name}")
        if employment_type:
            header_parts.append(f"Type: {employment_type}")
        if budget_hint:
            header_parts.append(f"Compensation: {budget_hint}")
        if loc_restrictions:
            header_parts.append(f"Locations: {', '.join(loc_restrictions)}")
        else:
            header_parts.append("Locations: Worldwide")
        if categories:
            header_parts.append(f"Categories: {', '.join(categories)}")
        if excerpt and excerpt != body:
            header_parts.append(f"Summary: {excerpt}")

        full_text = "\n".join(header_parts) + f"\n\n{body}"
        published_iso = pub_dt.isoformat() if pub_dt is not None else ""

        items.append(
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key=HIMALAYAS_SOURCE_KEY,
                external_id=f"himalayas:{guid}",
                title=title,
                text=full_text,
                body=body,
                url=app_link,
                published_at=published_iso,
                author=company_name,
                contact=app_link,
                chat_title="Himalayas",
                flair=employment_type,
                tags=tags,
                budget_hint=budget_hint,
                is_crypto_hint=is_crypto_hint,
            )
        )

        if limit > 0 and len(items) >= limit:
            break

    return items


class USHimalayasFetcher:
    """Async fetcher for Himalayas remote jobs JSON API."""

    def __init__(
        self,
        *,
        api_url: str = HIMALAYAS_API_URL,
        timeout: float = DEFAULT_TIMEOUT_SEC,
        user_agent: str = DEFAULT_USER_AGENT,
        cache: Any | None = None,
    ) -> None:
        self.api_url = api_url
        self.timeout = max(1.0, float(timeout))
        self.user_agent = user_agent
        self.cache = cache

    def _fetch_sync(self, url: str) -> tuple[dict[str, Any] | None, str]:
        parsed_url = urllib.parse.urlsplit(url)
        if parsed_url.scheme.lower() not in _ALLOWED_URL_SCHEMES or not parsed_url.netloc:
            return None, f"Himalayas invalid URL scheme: {parsed_url.scheme!r}"

        headers: dict[str, str] = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }
        if self.cache is not None and hasattr(self.cache, "get_headers"):
            try:
                headers.update(self.cache.get_headers(url))
            except Exception:
                pass

        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                status = getattr(resp, "status", 200)
                if status == 304:
                    return {"jobs": []}, ""
                raw_bytes = resp.read(MAX_RESPONSE_BYTES + 1)
                if len(raw_bytes) > MAX_RESPONSE_BYTES:
                    return None, f"Himalayas response exceeded {MAX_RESPONSE_BYTES} bytes"
                if self.cache is not None and hasattr(self.cache, "save_headers"):
                    try:
                        self.cache.save_headers(url, dict(resp.headers))
                    except Exception:
                        pass
                payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
                if not isinstance(payload, dict):
                    return None, "Himalayas response is not a JSON object"
                return payload, ""
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                return {"jobs": []}, ""
            return None, f"Himalayas HTTP {exc.code}: {exc.reason}"
        except urllib.error.URLError as exc:
            return None, f"Himalayas network error: {exc.reason}"
        except (TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
            return None, f"Himalayas fetch error: {exc}"
        except Exception as exc:
            return None, f"Himalayas unexpected error: {exc}"

    async def fetch(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        max_age_hours: int = 168,
        worldwide_only: bool = True,
        usd_only: bool = True,
    ) -> ExternalFetchResult:
        """Fetch and parse jobs from Himalayas API without raising unhandled exceptions."""
        safe_limit = max(1, min(100, int(limit))) if limit > 0 else 50
        safe_offset = max(0, int(offset))
        parsed = urllib.parse.urlsplit(self.api_url)
        query_params = dict(urllib.parse.parse_qsl(parsed.query))
        query_params["limit"] = str(safe_limit)
        query_params["offset"] = str(safe_offset)
        url = urllib.parse.urlunsplit(
            (
                parsed.scheme,
                parsed.netloc,
                parsed.path,
                urllib.parse.urlencode(query_params),
                parsed.fragment,
            )
        )

        try:
            payload, err = await asyncio.to_thread(self._fetch_sync, url)
        except Exception as exc:
            logger.warning("Himalayas fetch failed: %s", exc)
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=self.api_url,
                items=[],
                error=f"Himalayas async error: {exc}",
            )

        if err or payload is None:
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=self.api_url,
                items=[],
                error=err or "Empty Himalayas payload",
            )

        try:
            items = parse_himalayas_payload(
                payload,
                limit=limit,
                max_age_hours=max_age_hours,
                worldwide_only=worldwide_only,
                usd_only=usd_only,
            )
        except Exception as exc:
            logger.warning("Himalayas parse failed: %s", exc)
            return ExternalFetchResult(
                source_type=SOURCE_RSS,
                target=self.api_url,
                items=[],
                error=f"Himalayas parse error: {exc}",
            )

        return ExternalFetchResult(
            source_type=SOURCE_RSS,
            target=self.api_url,
            items=items,
            error="",
        )
