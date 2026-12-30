import asyncio
import json
import re
import urllib.request
import urllib.error
from urllib.parse import urlparse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from typing import Any, List, Optional
from contracts import (
    ExternalItem, ExternalFetchResult, SOURCE_REDDIT, 
    DEFAULT_REDDIT_USER_AGENT, DEFAULT_MIN_BUDGET_USD
)

US_FREELANCE_SUBREDDITS = ('forhire', 'freelance_forhire', 'jobbit', 'B2BForHire', 'RemoteJobs')
MAX_RESPONSE_BYTES = 4 * 1024 * 1024 + 1

class USRedditDirectFetcher:
    def __init__(self, user_agent: str = DEFAULT_REDDIT_USER_AGENT):
        self.user_agent = user_agent

    def _get_request(self, url: str) -> urllib.request.Request:
        return urllib.request.Request(url, headers={'User-Agent': self.user_agent})

    def _fetch_url(self, url: str) -> str:
        parsed = urlparse(url)
        if parsed.scheme not in ('http', 'https'):
            raise ValueError(f"Disallowed URL scheme: {parsed.scheme!r}")
        req = self._get_request(url)
        with urllib.request.urlopen(req, timeout=10) as response:
            data = response.read(MAX_RESPONSE_BYTES)
            if len(data) >= MAX_RESPONSE_BYTES:
                raise ValueError(f"Response exceeds maximum size of {MAX_RESPONSE_BYTES - 1} bytes")
            return data.decode('utf-8')

    def parse_reddit_us_json(self, data: dict, subreddit: str) -> List[ExternalItem]:
        items = []
        for child in data.get('data', {}).get('children', []):
            post = child.get('data', {})
            title = post.get('title', '')
            body = post.get('selftext', '')
            if not self._is_valid_hiring_post(title, body):
                continue
            
            items.append(ExternalItem(
                source_type=SOURCE_REDDIT,
                source_key=f"us_reddit:{subreddit}",
                external_id=post.get('id', ''),
                title=title,
                text=body,
                url=f"https://reddit.com{post.get('permalink', '')}",
                author=f"u/{post.get('author', 'unknown')}",
                published_at=datetime.fromtimestamp(post.get('created_utc', 0), tz=timezone.utc).isoformat(),
                budget_hint=self._extract_budget(title + " " + body)
            ))
        return items

    def parse_reddit_us_atom(self, xml_text: str, subreddit: str) -> List[ExternalItem]:
        items = []
        try:
            root = ET.fromstring(xml_text)
            ns = {'atom': 'http://www.w3.org/2005/Atom'}
            for entry in root.findall('atom:entry', ns):
                title = entry.find('atom:title', ns).text or ""
                body = entry.find('atom:content', ns).text or ""
                if not self._is_valid_hiring_post(title, body):
                    continue
                
                items.append(ExternalItem(
                    source_type=SOURCE_REDDIT,
                    source_key=f"us_reddit:{subreddit}",
                    external_id=entry.find('atom:id', ns).text.rstrip('/').split('/')[-1] if entry.find('atom:id', ns) is not None and entry.find('atom:id', ns).text else "",
                    title=title,
                    text=body,
                    url=entry.find('atom:link', ns).attrib.get('href', ''),
                    published_at=entry.find('atom:published', ns).text if entry.find('atom:published', ns) is not None else "",
                    budget_hint=self._extract_budget(title + " " + body)
                ))
        except Exception:
            pass
        return items

    def _is_valid_hiring_post(self, title: str, body: str) -> bool:
        t_low, b_low = title.lower(), body.lower()
        if "[hiring]" not in t_low and "hiring" not in t_low:
            return False
        if "[for hire]" in t_low or "[offer]" in t_low or "[task]" in t_low:
            return False
        crypto_terms = ("crypto", "bitcoin", "btc", "usdt", "usdc", "ethereum", "solana")
        if any(term in b_low for term in crypto_terms) and "usd" not in b_low and "$" not in b_low:
            return False
        return True

    def _extract_budget(self, text: str) -> str:
        matches = re.findall(r'\$(\d+(?:[.,]\d+)?)\s*(?:/\s*hr|hourly)?', text)
        if not matches:
            return ""
        try:
            val = float(matches[0].replace(',', '.'))
            return f"${val}" if val >= DEFAULT_MIN_BUDGET_USD else ""
        except ValueError:
            return ""

    async def fetch_subreddit(self, subreddit: str) -> ExternalFetchResult:
        try:
            content = await asyncio.to_thread(self._fetch_url, f"https://www.reddit.com/r/{subreddit}/new/.json?limit=25")
            data = json.loads(content)
            items = self.parse_reddit_us_json(data, subreddit)
            return ExternalFetchResult(SOURCE_REDDIT, subreddit, items=items)
        except (urllib.error.HTTPError, urllib.error.URLError) as e:
            err_msg = str(e)
            if hasattr(e, 'code') and e.code in (403, 429):
                err_msg = "HTTP 403/429 rate-limited"
            return ExternalFetchResult(SOURCE_REDDIT, subreddit, error=err_msg)
        except Exception as e:
            return ExternalFetchResult(SOURCE_REDDIT, subreddit, error=str(e))

    async def fetch_all(self) -> List[ExternalFetchResult]:
        semaphore = asyncio.Semaphore(4)

        async def _bounded_fetch(sub: str) -> ExternalFetchResult:
            async with semaphore:
                return await self.fetch_subreddit(sub)

        tasks = [_bounded_fetch(sub) for sub in US_FREELANCE_SUBREDDITS]
        return await asyncio.gather(*tasks)
