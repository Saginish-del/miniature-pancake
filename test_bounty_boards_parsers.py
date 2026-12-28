"""Unit tests for bounty_boards_fetcher (RemoteOK & Remotive JSON board parsers and fetcher)."""

from __future__ import annotations

import json
import unittest
from typing import Any, AsyncIterator

from bounty_boards_fetcher import (
    JsonBoardFetcher,
    REMOTIVE_API_URL,
    REMOTEOK_API_URL,
    is_json_board_url,
    parse_remoteok_json,
    parse_remotive_json,
)
from contracts import BotConfig, SOURCE_RSS


class _MockStreamContent:
    """Minimal async chunked stream mock matching aiohttp.StreamReader.iter_chunked."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    async def iter_chunked(self, n: int) -> AsyncIterator[bytes]:
        for i in range(0, len(self._data), n):
            yield self._data[i : i + n]


class _MockResponse:
    """Minimal async context-manager mock for aiohttp.ClientResponse."""

    def __init__(
        self,
        *,
        status: int = 200,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self.headers = headers or {}
        self.content = _MockStreamContent(body)

    async def __aenter__(self) -> "_MockResponse":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class _MockSession:
    """Minimal mock for aiohttp.ClientSession with zero network I/O."""

    def __init__(self, response: _MockResponse) -> None:
        self._response = response
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.closed = False

    def get(self, url: str, *, headers: dict[str, str] | None = None) -> _MockResponse:
        self.calls.append((url, dict(headers or {})))
        return self._response


class TestIsJsonBoardUrl(unittest.TestCase):
    def test_remoteok_and_remotive_urls_return_true(self) -> None:
        self.assertTrue(is_json_board_url(REMOTEOK_API_URL))
        self.assertTrue(is_json_board_url("https://www.remoteok.com/api"))
        self.assertTrue(is_json_board_url(REMOTIVE_API_URL))
        self.assertTrue(is_json_board_url("https://www.remotive.com/api/remote-jobs/"))

    def test_standard_rss_and_invalid_urls_return_false(self) -> None:
        self.assertFalse(is_json_board_url("https://freelancehunt.com/projects.rss"))
        self.assertFalse(is_json_board_url("https://cryptojobslist.com/rss"))
        self.assertFalse(is_json_board_url("https://www.fl.ru/rss/all.xml?category=5"))
        self.assertFalse(is_json_board_url("https://remoteok.com/remote-dev-jobs.rss"))
        self.assertFalse(is_json_board_url(""))


class TestParseRemoteokJson(unittest.TestCase):
    def test_skips_legal_metadata_parses_dev_and_filters_noise(self) -> None:
        payload = [
            {
                "legal": "API Terms of Service",
                "last_updated": 1700000000,
            },
            {
                "id": "9001",
                "position": "Senior Python Telegram Bot Contractor",
                "company": "Acme Labs",
                "location": "Worldwide",
                "tags": ["Python", "Telegram", "Web3"],
                "salary_min": 60000,
                "salary_max": 90000,
                "url": "/remote-jobs/9001",
                "date": "2025-02-01T12:00:00Z",
                "description": "<p>Build <b>Telegram</b> trading bots in Python.</p>",
            },
            {
                "id": "9002",
                "position": "Executive Assistant & Office Coordinator",
                "company": "Corp Inc",
                "location": "Worldwide",
                "tags": ["admin", "operations"],
                "description": "<p>Calendar management and travel booking.</p>",
            },
            {
                "id": "9003",
                "position": "Python Backend Engineer",
                "company": "US Corp",
                "location": "USA Only",
                "tags": ["python"],
                "description": "<p>Full-time W-2 employee only, US citizens only.</p>",
            },
        ]

        items = parse_remoteok_json(payload, limit=25)
        self.assertEqual(len(items), 1)

        item = items[0]
        self.assertEqual(item.source_type, SOURCE_RSS)
        self.assertEqual(item.source_key, "rss:remoteok")
        self.assertEqual(item.external_id, "remoteok:9001")
        self.assertEqual(item.title, "Senior Python Telegram Bot Contractor")
        self.assertEqual(item.author, "Acme Labs")
        self.assertEqual(item.chat_title, "RemoteOK")
        self.assertEqual(item.url, "https://remoteok.com/remote-jobs/9001")
        self.assertEqual(item.budget_hint, "$60,000 - $90,000")
        self.assertEqual(item.tags, ["python", "telegram", "web3"])
        self.assertTrue(item.is_crypto_hint)
        self.assertEqual(item.published_at, "2025-02-01T12:00:00+00:00")
        self.assertEqual(item.body, "Build Telegram trading bots in Python.")
        self.assertIn("Budget: $60,000 - $90,000", item.text)

    def test_non_list_or_zero_limit_returns_empty(self) -> None:
        self.assertEqual(parse_remoteok_json({"error": "bad"}), [])
        self.assertEqual(parse_remoteok_json([{"id": "1", "position": "Python Dev"}], limit=0), [])


class TestParseRemotiveJson(unittest.TestCase):
    def test_extracts_fields_and_strips_html(self) -> None:
        payload = {
            "job-count": 2,
            "jobs": [
                {
                    "id": 4242,
                    "title": "Freelance Solidity & Python Engineer",
                    "company_name": "DeFi Studio",
                    "job_type": "freelance",
                    "category": "Software Development",
                    "candidate_required_location": "Worldwide",
                    "salary": "$5,000 - $8,000",
                    "url": "https://remotive.com/remote-jobs/software-dev/4242",
                    "publication_date": "2025-02-10T08:30:00",
                    "tags": ["Solidity", "Python"],
                    "description": (
                        "<div><p>Smart contract &amp; backend integration.</p>"
                        "<ul><li>Audit scripts</li><li>USDT payouts</li></ul></div>"
                    ),
                },
                {
                    "id": 4243,
                    "title": "Senior Java Developer",
                    "company_name": "Local Bank",
                    "job_type": "full_time",
                    "candidate_required_location": "Germany only",
                    "salary": "EUR 70k",
                    "url": "https://remotive.com/remote-jobs/software-dev/4243",
                    "publication_date": "2025-02-10T09:00:00",
                    "tags": ["java"],
                    "description": "<p>On-site EU bank role.</p>",
                },
            ],
        }

        items = parse_remotive_json(payload, limit=25)
        self.assertEqual(len(items), 1)

        item = items[0]
        self.assertEqual(item.source_type, SOURCE_RSS)
        self.assertEqual(item.source_key, "rss:remotive")
        self.assertEqual(item.external_id, "remotive:4242")
        self.assertEqual(item.title, "Freelance Solidity & Python Engineer")
        self.assertEqual(item.author, "DeFi Studio")
        self.assertEqual(item.chat_title, "Remotive")
        self.assertEqual(item.flair, "freelance")
        self.assertEqual(item.budget_hint, "$5,000 - $8,000")
        self.assertEqual(item.url, "https://remotive.com/remote-jobs/software-dev/4242")
        self.assertEqual(item.published_at, "2025-02-10T08:30:00+00:00")
        self.assertTrue(item.is_crypto_hint)
        self.assertIn("solidity", item.tags)
        self.assertIn("software development", item.tags)
        self.assertNotIn("<p>", item.body)
        self.assertNotIn("<li>", item.body)
        self.assertIn("Smart contract & backend integration.", item.body)
        self.assertIn("USDT payouts", item.body)

    def test_invalid_payload_returns_empty(self) -> None:
        self.assertEqual(parse_remotive_json(["not-a-dict"]), [])
        self.assertEqual(parse_remotive_json({"jobs": "not-a-list"}), [])


class TestJsonBoardFetcher(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.config = BotConfig(tg_api_id=12345, tg_api_hash="test_hash", rss_limit=10)
        self.fetcher = JsonBoardFetcher(self.config, min_interval_sec=0.0)

    async def test_fetch_board_http_200_json_remoteok_and_remotive(self) -> None:
        remoteok_payload = [
            {"legal": "notice"},
            {
                "id": "101",
                "position": "Python Crypto Bot Developer",
                "company": "ChainBot",
                "location": "Worldwide",
                "tags": ["python", "crypto", "telegram"],
                "salary_min": 4000,
                "salary_max": 6000,
                "url": "https://remoteok.com/remote-jobs/101",
                "date": "2025-02-15T10:00:00Z",
                "description": "<p>Build a Telegram bot.</p>",
            },
        ]
        session_ok = _MockSession(
            _MockResponse(
                status=200,
                body=json.dumps(remoteok_payload).encode("utf-8"),
                headers={"ETag": '"etag-101"'},
            )
        )

        res_ok = await self.fetcher.fetch_remoteok(session=session_ok)
        self.assertEqual(res_ok.error, "")
        self.assertEqual(res_ok.source_type, SOURCE_RSS)
        self.assertEqual(len(res_ok.items), 1)
        self.assertEqual(res_ok.items[0].external_id, "remoteok:101")
        self.assertEqual(len(session_ok.calls), 1)

        remotive_payload = {
            "jobs": [
                {
                    "id": 202,
                    "title": "Contract Go Developer",
                    "company_name": "NodeWorks",
                    "job_type": "contract",
                    "candidate_required_location": "Anywhere",
                    "salary": "$70/hr",
                    "url": "https://remotive.com/remote-jobs/software-dev/202",
                    "publication_date": "2025-02-15T11:00:00Z",
                    "tags": ["golang"],
                    "description": "<p>High-throughput API services.</p>",
                }
            ]
        }
        session_rem = _MockSession(
            _MockResponse(status=200, body=json.dumps(remotive_payload).encode("utf-8"))
        )
        res_rem = await self.fetcher.fetch_remotive(session=session_rem)
        self.assertEqual(res_rem.error, "")
        self.assertEqual(len(res_rem.items), 1)
        self.assertEqual(res_rem.items[0].external_id, "remotive:202")

    async def test_fetch_board_http_500_returns_error(self) -> None:
        session = _MockSession(_MockResponse(status=500, body=b"Internal Server Error"))
        result = await self.fetcher.fetch_board(REMOTEOK_API_URL, session=session)
        self.assertEqual(result.items, [])
        self.assertIn("HTTP 500", result.error)

    async def test_fetch_board_invalid_json_returns_error(self) -> None:
        session = _MockSession(_MockResponse(status=200, body=b"{not valid json"))
        result = await self.fetcher.fetch_board(REMOTIVE_API_URL, session=session)
        self.assertEqual(result.items, [])
        self.assertTrue(result.error)

    async def test_fetch_board_unsupported_url_returns_error(self) -> None:
        session = _MockSession(_MockResponse(status=200, body=b"{}"))
        result = await self.fetcher.fetch_board("https://example.com/feed.rss", session=session)
        self.assertEqual(result.items, [])
        self.assertIn("Unsupported JSON board URL", result.error)
        self.assertEqual(session.calls, [])


if __name__ == "__main__":
    unittest.main()
