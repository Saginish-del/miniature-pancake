import asyncio
import html
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from contracts import ExternalItem, ExternalFetchResult, SOURCE_RSS

JOBICY_API_URL = "https://jobicy.com/api/v2/remote-jobs"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024 + 1
REQUEST_TIMEOUT_SECONDS = 15

def _validate_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")

def _strip_html(text: str) -> str:
    if not text:
        return ""
    clean = re.sub("<.*?>", "", text)
    return html.unescape(clean).strip()

def is_jobicy_geo_eligible(job_geo: str) -> bool:
    if not job_geo:
        return True
    geo = job_geo.lower()
    if any(x in geo for x in ("worldwide", "anywhere", "global", "international")):
        return True
    if any(x in geo for x in ("usa only", "united states only", "us only", "uk only", "canada only", "europe only")):
        return False
    return True

def parse_jobicy_payload(
    data: dict[str, Any], 
    *, 
    limit: int = 50, 
    max_age_hours: int = 168, 
    worldwide_only: bool = True
) -> list[ExternalItem]:
    items: list[ExternalItem] = []
    now = datetime.now(timezone.utc)
    
    jobs = data.get("jobs", [])
    if not isinstance(jobs, list):
        return []

    for job in jobs:
        if len(items) >= limit:
            break

        job_geo = job.get("jobGeo", "")
        if worldwide_only and not is_jobicy_geo_eligible(job_geo):
            continue

        pub_date_str = job.get("pubDate", "")
        try:
            pub_dt = datetime.strptime(pub_date_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            if now - pub_dt > timedelta(hours=max_age_hours):
                continue
        except (ValueError, TypeError):
            continue

        salary_min = job.get("annualSalaryMin")
        salary_max = job.get("annualSalaryMax")
        currency = job.get("salaryCurrency") or ""
        budget_hint = ""
        if salary_min or salary_max:
            parts = [str(salary_min) if salary_min else "", str(salary_max) if salary_max else ""]
            formatted = "-".join(filter(None, parts))
            budget_hint = f"{formatted} {currency}".strip()

        text = _strip_html(job.get("jobDescription", ""))
        
        items.append(ExternalItem(
            source_type=SOURCE_RSS,
            source_key="us_jobicy",
            external_id=str(job.get("id", "")),
            title=job.get("jobTitle", ""),
            text=text[:3500],
            body=text[:3500],
            url=job.get("url", ""),
            published_at=pub_date_str,
            author=job.get("companyName", ""),
            tags=job.get("jobIndustry", []), 
            budget_hint=budget_hint,
            is_crypto_hint=False
        ))
    return items

class USJobicyFetcher:
    async def fetch(self, *, count: int = 50, max_age_hours: int = 168, worldwide_only: bool = True) -> ExternalFetchResult:
        try:
            loop = asyncio.get_running_loop()
            def _fetch_sync():
                _validate_url(JOBICY_API_URL)
                req = urllib.request.Request(JOBICY_API_URL, headers={"User-Agent": "tg-scout-radar/2.0"})
                with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                    if response.status != 200:
                        raise Exception(f"HTTP {response.status}")
                    raw = response.read(MAX_RESPONSE_BYTES)
                    if len(raw) >= MAX_RESPONSE_BYTES:
                        raise ValueError(f"Response exceeded maximum size of {MAX_RESPONSE_BYTES - 1} bytes")
                    return json.loads(raw.decode("utf-8"))

            data = await loop.run_in_executor(None, _fetch_sync)
            items = parse_jobicy_payload(data, limit=count, max_age_hours=max_age_hours, worldwide_only=worldwide_only)
            return ExternalFetchResult(source_type=SOURCE_RSS, target="us_jobicy", items=items)
        except Exception as e:
            return ExternalFetchResult(source_type=SOURCE_RSS, target="us_jobicy", items=[], error=str(e))
