"""Integration tests verifying RSSFetcher delegates hn.algolia.com URLs to HNFreelanceFetcher."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import contracts
from contracts import SOURCE_RSS
from external_sources import RSSFetcher
from hn_freelance_fetcher import HN_SOURCE_KEY

HN_URL = (
    "https://hn.algolia.com/api/v1/search_by_date"
    "?query=%22SEEKING+FREELANCER%22&tags=comment&hitsPerPage=10"
)


class _MockResponse:
    """Minimal async context-manager mock for aiohttp.ClientResponse."""

    def __init__(
        self,
        *,
        status: int = 200,
        json_payload: Any = None,
        text_body: str = "",
        headers: dict[str, str] | None = None,
        charset: str = "utf-8",
    ) -> None:
        self.status = status
        self._json_payload = json_payload
        self._raw_bytes = text_body.encode(charset)
        self.headers = headers or {}
        self.charset = charset
        self.content = None

    async def __aenter__(self) -> _MockResponse:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False

    async def json(self, content_type: str | None = None) -> Any:
        del content_type
        return self._json_payload

    async def read(self) -> bytes:
        return self._raw_bytes


class _MockSession:
    """Minimal mock aiohttp.ClientSession returning queued responses."""

    def __init__(self, responses: list[_MockResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def get(self, url: str, **kwargs: Any) -> _MockResponse:
        self.calls.append({"url": url, "kwargs": kwargs, "headers": kwargs.get("headers") or {}})
        if not self._responses:
            raise AssertionError(f"Unexpected HTTP GET to {url}")
        return self._responses.pop(0)


def _make_config() -> Any:
    return SimpleNamespace(
        reddit_user_agent="tg-scout-radar-test/1.0",
        rss_limit=20,
    )


def test_rss_fetcher_delegates_hn_algolia_and_filters_seeking_work() -> None:
    payload = {
        "hits": [
            {
                "objectID": "40001001",
                "author": "acme_founder",
                "story_title": "Ask HN: Freelancer? Seeking freelancer? (April 2025)",
                "created_at": "2025-04-02T12:00:00.000Z",
                "comment_text": (
                    "SEEKING FREELANCER | Remote<p>"
                    "Need a Python backend engineer for an API integration. Budget $4000 fixed."
                    "<p>Email: founder@acme.dev"
                ),
            },
            {
                "objectID": "40001002",
                "author": "web3_lead",
                "story_title": "Ask HN: Freelancer? Seeking freelancer? (April 2025)",
                "created_at_i": 1743598800,
                "comment_text": (
                    "SEEKING FREELANCER | Contract<br>"
                    "Building a Telegram bot with USDT billing."
                    "<p>Contact: <a href=\"https://t.me/cryptobuilder\">t.me/cryptobuilder</a>"
                ),
            },
            {
                "objectID": "40001003",
                "author": "solo_dev",
                "story_title": "Ask HN: Freelancer? Seeking freelancer? (April 2025)",
                "created_at": "2025-04-02T13:00:00.000Z",
                "comment_text": (
                    "SEEKING WORK | Remote<p>"
                    "Senior full-stack developer available for hire. Email: dev@example.com"
                ),
            },
        ]
    }

    session = _MockSession(
        [_MockResponse(status=200, json_payload=payload, headers={"ETag": '"hn-v1"'})]
    )
    fetcher = RSSFetcher(_make_config())

    result = asyncio.run(fetcher.fetch(session, HN_URL))

    assert result.error == ""
    assert result.source_type == SOURCE_RSS
    assert result.target == HN_URL
    assert len(session.calls) == 1
    assert session.calls[0]["url"] == HN_URL
    assert session.calls[0]["headers"].get("Accept") == "application/json"

    assert len(result.items) == 2
    assert [item.external_id for item in result.items] == ["hn:40001001", "hn:40001002"]
    assert all(item.source_key == HN_SOURCE_KEY for item in result.items)

    first, second = result.items
    assert "founder@acme.dev" in first.contact
    assert "$4000" in first.budget_hint
    assert "https://t.me/cryptobuilder" in second.contact
    assert second.is_crypto_hint is True


def test_rss_fetcher_hn_algolia_etag_304_caching() -> None:
    session = _MockSession(
        [
            _MockResponse(status=200, json_payload={"hits": []}, headers={"ETag": '"etag-123"'}),
            _MockResponse(status=304, json_payload=None, headers={}),
        ]
    )
    fetcher = RSSFetcher(_make_config())

    first = asyncio.run(fetcher.fetch(session, HN_URL))
    second = asyncio.run(fetcher.fetch(session, HN_URL))

    assert first.error == ""
    assert second.error == ""
    assert second.items == []
    assert session.calls[1]["headers"].get("If-None-Match") == '"etag-123"'


def test_rss_fetcher_routes_standard_xml_to_parse_feed_xml() -> None:
    xml_url = "https://example.com/jobs/feed.xml"
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Example Jobs Feed</title>
        <link>https://example.com/jobs</link>
        <item>
          <title>Need Python Automation Engineer ($2500)</title>
          <link>https://example.com/jobs/101</link>
          <guid>job-101</guid>
          <pubDate>Wed, 02 Apr 2025 12:00:00 GMT</pubDate>
          <description><![CDATA[<p>Build a scraper and reach out at jobs@example.org</p>]]></description>
        </item>
      </channel>
    </rss>
    """

    session = _MockSession([_MockResponse(status=200, text_body=rss_xml)])
    fetcher = RSSFetcher(_make_config())

    result = asyncio.run(fetcher.fetch(session, xml_url))

    assert result.error == ""
    assert result.source_type == SOURCE_RSS
    assert result.target == xml_url
    assert len(session.calls) == 1
    assert "application/rss+xml" in session.calls[0]["headers"].get("Accept", "")

    assert len(result.items) == 1
    item = result.items[0]
    assert item.external_id == "job-101"
    assert item.source_key == f"rss:{xml_url}"
    assert item.title == "Need Python Automation Engineer ($2500)"
    assert item.url == "https://example.com/jobs/101"
    assert item.contact == "jobs@example.org"


def test_default_rss_feeds_contains_hn_and_excludes_fl_ru_and_freelancehunt() -> None:
    feeds = [str(f).lower() for f in contracts.DEFAULT_RSS_FEEDS]

    assert any("hn.algolia.com" in f for f in feeds), (
        f"Expected hn.algolia.com in DEFAULT_RSS_FEEDS, got: {contracts.DEFAULT_RSS_FEEDS!r}"
    )
    assert not any("fl.ru" in f for f in feeds), (
        f"fl.ru must not be in DEFAULT_RSS_FEEDS, got: {contracts.DEFAULT_RSS_FEEDS!r}"
    )
    assert not any("freelancehunt.com" in f for f in feeds), (
        f"freelancehunt.com must not be in DEFAULT_RSS_FEEDS, got: {contracts.DEFAULT_RSS_FEEDS!r}"
    )


def test_default_tg_web_channels_excludes_kyc_mirrors() -> None:
    forbidden = {
        "it_zakazy",
        "zablik_orders",
        "workmasterit",
        "theyseeku",
        "job_developer",
    }
    normalized = {
        str(ch).strip().lstrip("@").lower() for ch in contracts.DEFAULT_TG_WEB_CHANNELS
    }
    overlap = normalized & forbidden
    assert not overlap, (
        f"KYC mirror channels must not be in DEFAULT_TG_WEB_CHANNELS: {sorted(overlap)}"
    )
