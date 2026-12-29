"""Comprehensive pytest suite for hn_freelance_fetcher.py."""

from __future__ import annotations

import asyncio
from typing import Any
import urllib.parse

import aiohttp
import pytest

from contracts import SOURCE_RSS
from hn_freelance_fetcher import (
    DEFAULT_HN_FREELANCE_LIMIT,
    DEFAULT_HN_FREELANCE_URL,
    HN_ALGOLIA_BASE_URL,
    HN_SOURCE_KEY,
    HNFreelanceFetcher,
    build_hn_freelance_url,
    is_hn_freelance_url,
    parse_hn_algolia_hits,
)


class _MockResponse:
    """Minimal async context manager mocking aiohttp.ClientResponse."""

    def __init__(
        self,
        *,
        status: int = 200,
        payload: Any = None,
        headers: dict[str, str] | None = None,
        json_error: Exception | None = None,
    ) -> None:
        self.status = status
        self._payload = payload
        self.headers = headers or {}
        self._json_error = json_error

    async def json(self, content_type: str | None = None) -> Any:
        if self._json_error is not None:
            raise self._json_error
        return self._payload

    async def __aenter__(self) -> _MockResponse:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


class _MockSession:
    """Minimal aiohttp.ClientSession mock recording calls and returning queued responses."""

    def __init__(self, responses: list[_MockResponse | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: aiohttp.ClientTimeout | None = None,
    ) -> _MockResponse:
        self.calls.append({"url": url, "headers": dict(headers or {}), "timeout": timeout})
        if not self._responses:
            raise AssertionError("Unexpected extra session.get() call")
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def _make_hit(
    object_id: str = "12345678",
    comment_text: str = "SEEKING FREELANCER | Remote | Python dev needed. Email jobs@example.com",
    **overrides: Any,
) -> dict[str, Any]:
    hit: dict[str, Any] = {
        "objectID": object_id,
        "comment_text": comment_text,
        "story_title": "Ask HN: Freelancer? Seeking freelancer? (May 2025)",
        "author": "founder_hn",
        "created_at": "2025-05-01T12:00:00.000Z",
    }
    hit.update(overrides)
    return hit


class TestBuildHnFreelanceUrl:
    def test_default_limit_matches_constant(self) -> None:
        url = build_hn_freelance_url()
        assert url == DEFAULT_HN_FREELANCE_URL
        assert url.startswith(HN_ALGOLIA_BASE_URL + "?")
        parsed = urllib.parse.urlsplit(url)
        params = urllib.parse.parse_qs(parsed.query)
        assert params["query"] == ['"SEEKING FREELANCER"']
        assert params["tags"] == ["comment"]
        assert params["hitsPerPage"] == [str(DEFAULT_HN_FREELANCE_LIMIT)]

    def test_custom_limit_in_range(self) -> None:
        url = build_hn_freelance_url(35)
        assert "hitsPerPage=35" in url
        assert "query=%22SEEKING+FREELANCER%22" in url
        assert "tags=comment" in url

    @pytest.mark.parametrize(
        "raw_limit,expected",
        [
            (0, 1),
            (-10, 1),
            (1, 1),
            (100, 100),
            (101, 100),
            (999, 100),
        ],
    )
    def test_clamping_bounds(self, raw_limit: int, expected: int) -> None:
        url = build_hn_freelance_url(raw_limit)
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        assert params["hitsPerPage"] == [str(expected)]


class TestIsHnFreelanceUrl:
    @pytest.mark.parametrize(
        "url",
        [
            DEFAULT_HN_FREELANCE_URL,
            "https://hn.algolia.com/api/v1/search_by_date?tags=comment",
            "http://hn.algolia.com/api/v1/search",
            "https://HN.ALGOLIA.COM/api/v1/search_by_date",
            "https://api.hn.algolia.com/api/v1/search_by_date",
            "  https://hn.algolia.com/api/v1/search_by_date  ",
        ],
    )
    def test_valid_hn_algolia_urls(self, url: str) -> None:
        assert is_hn_freelance_url(url) is True

    @pytest.mark.parametrize(
        "url",
        [
            "",
            "   ",
            "https://news.ycombinator.com/item?id=123",
            "https://algolia.com/api/v1/search_by_date",
            "https://evilhn.algolia.com/api/v1/search_by_date",
            "https://example.com/?redirect=https://hn.algolia.com",
            "not-a-url",
            None,
        ],
    )
    def test_invalid_urls_and_empty_inputs(self, url: Any) -> None:
        assert is_hn_freelance_url(url) is False


class TestParseHnAlgoliaHits:
    def test_keeps_seeking_and_hiring_freelancer_rejects_self_promo(self) -> None:
        payload = {
            "hits": [
                _make_hit("1", "SEEKING FREELANCER | Build FastAPI backend. jobs@alpha.dev"),
                _make_hit("2", "Hiring freelancers for a 4-week React sprint. hi@beta.io"),
                _make_hit("3", "SEEKING WORK | Full-stack Python dev available immediately."),
                _make_hit("4", "FOR HIRE | Senior Rust engineer, 10 years exp."),
                _make_hit("5", "SEEKING FREELANCER (also seeking work on the side)"),
                _make_hit("6", "We are looking for a designer to help with branding."),
                _make_hit("7", "Available for hire this month!"),
            ]
        }
        items = parse_hn_algolia_hits(payload)
        assert [item.external_id for item in items] == ["hn:1", "hn:2"]
        for item in items:
            assert item.source_type == SOURCE_RSS
            assert item.source_key == HN_SOURCE_KEY
            assert item.flair == "SEEKING FREELANCER"
            assert item.url.startswith("https://news.ycombinator.com/item?id=")
            assert "hn" in item.tags
            assert "freelance" in item.tags

    def test_html_unescaping_and_full_href_preservation(self) -> None:
        raw_html = (
            "SEEKING FREELANCER &amp; Tech Lead&lt;br/&gt;"
            "<p>Details at "
            '<a href="https://example.com/very/long/project/spec?a=1&amp;b=2" rel="nofollow">'
            "https://example.com/very/lo...</a></p>"
            "Contact: founder&#x27;s desk &lt;hiring@example.com&gt;"
        )
        items = parse_hn_algolia_hits({"hits": [_make_hit("10", raw_html)]})
        assert len(items) == 1
        item = items[0]
        assert "SEEKING FREELANCER & Tech Lead" in item.text
        assert "https://example.com/very/long/project/spec?a=1&b=2" in item.text
        assert "https://example.com/very/lo..." not in item.text
        assert "founder's desk <hiring@example.com>" in item.text
        assert "<p>" not in item.text
        assert "</a>" not in item.text
        assert item.body == item.text
        assert item.contact == "hiring@example.com"

    def test_contact_extraction_email_telegram_github_and_fallback_url(self) -> None:
        payload = {
            "hits": [
                _make_hit(
                    "20",
                    "SEEKING FREELANCER | Email alice@acme.io or Telegram: @alice_dev",
                ),
                _make_hit(
                    "21",
                    "SEEKING FREELANCER | Ping https://t.me/build_team or https://github.com/acme/repo",
                ),
                _make_hit(
                    "22",
                    "SEEKING FREELANCER | Apply at https://news.ycombinator.com/item?id=999 or https://acme.io/careers",
                ),
            ]
        }
        items = parse_hn_algolia_hits(payload)
        assert len(items) == 3
        assert "alice@acme.io" in items[0].contact
        assert "@alice_dev" in items[0].contact
        assert "https://t.me/build_team" in items[1].contact
        assert "https://github.com/acme/repo" in items[1].contact
        assert items[2].contact == "https://acme.io/careers"

    @pytest.mark.parametrize(
        "text,expected_budget",
        [
            ("SEEKING FREELANCER | Rate is $120/hr remote", "$120/hr"),
            ("SEEKING FREELANCER | Fixed project budget $5,000 for MVP", "$5,000"),
            ("SEEKING FREELANCER | Bounty 2000 USDC on completion", "2000 USDC"),
            ("SEEKING FREELANCER | Competitive compensation TBD", ""),
        ],
    )
    def test_budget_hint_extraction(self, text: str, expected_budget: str) -> None:
        items = parse_hn_algolia_hits({"hits": [_make_hit("30", text)]})
        assert len(items) == 1
        assert items[0].budget_hint == expected_budget

    def test_crypto_payment_detection(self) -> None:
        payload = {
            "hits": [
                _make_hit(
                    "40",
                    "SEEKING FREELANCER | Smart contract audit. Budget 2000 USDC, pay in crypto (USDT/USDC).",
                ),
                _make_hit(
                    "41",
                    "SEEKING FREELANCER | Django dashboard work. Paid via bank wire transfer.",
                ),
            ]
        }
        items = parse_hn_algolia_hits(payload)
        assert len(items) == 2
        assert items[0].is_crypto_hint is True
        assert "crypto" in items[0].tags
        assert items[1].is_crypto_hint is False
        assert "crypto" not in items[1].tags

    def test_dedup_by_object_id_and_limit_cap(self) -> None:
        payload = {
            "hits": [
                _make_hit("100", "SEEKING FREELANCER | First copy"),
                _make_hit("100", "SEEKING FREELANCER | Duplicate copy"),
                _make_hit("101", "SEEKING FREELANCER | Second unique"),
                _make_hit("102", "SEEKING FREELANCER | Third unique"),
            ]
        }
        items = parse_hn_algolia_hits(payload, limit=2)
        assert [item.external_id for item in items] == ["hn:100", "hn:101"]
        assert "First copy" in items[0].text

    def test_title_truncation_and_timestamp_fallback(self) -> None:
        long_line = "SEEKING FREELANCER | " + ("A" * 150)
        hit = {
            "objectID": "200",
            "comment_text": long_line,
            "created_at_i": 1700000000,
            "author": "bob",
        }
        items = parse_hn_algolia_hits({"hits": [hit]})
        assert len(items) == 1
        assert len(items[0].title) <= 120
        assert items[0].title.endswith("...")
        assert items[0].published_at == "2023-11-14T22:13:20+00:00"
        assert items[0].chat_title == "HN Seeking Freelancer"
        assert items[0].author == "bob"

    def test_malformed_payloads_and_non_positive_limit(self) -> None:
        assert parse_hn_algolia_hits(None) == []
        assert parse_hn_algolia_hits([]) == []
        assert parse_hn_algolia_hits({}) == []
        assert parse_hn_algolia_hits({"hits": "not-a-list"}) == []
        assert parse_hn_algolia_hits({"hits": [_make_hit("1")]}, limit=0) == []
        assert parse_hn_algolia_hits({"hits": [_make_hit("1")]}, limit=-3) == []

        noisy = {
            "hits": [
                "not-a-dict",
                {"objectID": "", "comment_text": "SEEKING FREELANCER"},
                {"objectID": "50", "comment_text": ""},
                {"objectID": "51", "comment_text": None},
                {"objectID": "52", "comment_text": "<p><br/></p>"},
                _make_hit("53", "SEEKING FREELANCER | Valid item", created_at="", created_at_i="bad"),
            ]
        }
        items = parse_hn_algolia_hits(noisy)
        assert [item.external_id for item in items] == ["hn:53"]
        assert items[0].published_at == ""


class TestHNFreelanceFetcher:
    def test_fetch_200_ok_and_etag_caching_then_304(self) -> None:
        payload = {
            "hits": [
                _make_hit("901", "SEEKING FREELANCER | Build CLI tool. $120/hr. dev@example.com"),
                _make_hit("902", "SEEKING WORK | Hire me please"),
            ]
        }
        session = _MockSession(
            [
                _MockResponse(status=200, payload=payload, headers={"ETag": '"etag-abc"'}),
                _MockResponse(status=304),
            ]
        )
        fetcher = HNFreelanceFetcher(timeout_sec=10.0)
        url = build_hn_freelance_url(15)

        res1 = asyncio.run(fetcher.fetch(session, url))
        assert res1.source_type == SOURCE_RSS
        assert res1.target == url
        assert res1.error == ""
        assert [item.external_id for item in res1.items] == ["hn:901"]
        assert "If-None-Match" not in session.calls[0]["headers"]
        assert session.calls[0]["headers"]["Accept"] == "application/json"

        res2 = asyncio.run(fetcher.fetch(session, url))
        assert res2.source_type == SOURCE_RSS
        assert res2.target == url
        assert res2.items == []
        assert res2.error == ""
        assert session.calls[1]["headers"]["If-None-Match"] == '"etag-abc"'

    def test_fetch_http_500_error(self) -> None:
        session = _MockSession([_MockResponse(status=500)])
        fetcher = HNFreelanceFetcher()

        res = asyncio.run(fetcher.fetch(session))
        assert res.source_type == SOURCE_RSS
        assert res.target == DEFAULT_HN_FREELANCE_URL
        assert res.items == []
        assert res.error == "HTTP 500"

    def test_fetch_timeout_error(self) -> None:
        session = _MockSession([asyncio.TimeoutError()])
        fetcher = HNFreelanceFetcher(timeout_sec=7.0)

        res = asyncio.run(fetcher.fetch(session, DEFAULT_HN_FREELANCE_URL))
        assert res.source_type == SOURCE_RSS
        assert res.target == DEFAULT_HN_FREELANCE_URL
        assert res.items == []
        assert res.error == "timeout after 7s"

    def test_fetch_client_error_and_invalid_json(self) -> None:
        session = _MockSession(
            [
                aiohttp.ClientConnectionError("connection reset"),
                _MockResponse(status=200, json_error=ValueError("bad json")),
            ]
        )
        fetcher = HNFreelanceFetcher()

        res1 = asyncio.run(fetcher.fetch(session))
        assert res1.items == []
        assert "connection reset" in res1.error

        res2 = asyncio.run(fetcher.fetch(session))
        assert res2.items == []
        assert "bad json" in res2.error

    def test_fetch_freelance_delegates_with_clamped_limit(self) -> None:
        payload = {
            "hits": [
                _make_hit("1", "SEEKING FREELANCER | Task 1"),
                _make_hit("2", "SEEKING FREELANCER | Task 2"),
                _make_hit("3", "SEEKING FREELANCER | Task 3"),
            ]
        }
        session = _MockSession([_MockResponse(status=200, payload=payload)])
        fetcher = HNFreelanceFetcher()

        res = asyncio.run(fetcher.fetch_freelance(session, limit=2))
        assert res.error == ""
        assert res.target == build_hn_freelance_url(2)
        assert len(res.items) == 2
