from __future__ import annotations

import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from bounty_boards_fetcher import (
    JsonBoardFetcher,
    _format_remoteok_salary,
    _normalize_iso_timestamp,
    _normalize_tags,
    _strip_html,
    is_json_board_url,
    parse_remoteok_json,
    parse_remotive_json,
)
from contracts import BotConfig


class _AsyncResponseCM:
    def __init__(self, resp: MagicMock) -> None:
        self._resp = resp

    async def __aenter__(self) -> MagicMock:
        return self._resp

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False


def _make_chunked_content(chunks: list[bytes]) -> MagicMock:
    content = MagicMock()

    def _iter_chunked(_size: int):
        async def _gen():
            for chunk in chunks:
                yield chunk

        return _gen()

    content.iter_chunked = _iter_chunked
    return content


class TestBountyBoardsFetcher(unittest.TestCase):
    def test_is_json_board_url(self):
        self.assertTrue(is_json_board_url("https://remoteok.com/api?tag=dev"))
        self.assertTrue(is_json_board_url("https://www.remotive.com/api/remote-jobs"))
        self.assertFalse(is_json_board_url("https://remoteok.com/api/other"))
        self.assertFalse(is_json_board_url("ftp://remotive.com/api/remote-jobs"))
        self.assertFalse(is_json_board_url(""))
        self.assertFalse(is_json_board_url(None))

    def test_strip_html(self):
        html_content = "<p>Hello <b>world</b>!</p><br/>&amp; test"
        cleaned = _strip_html(html_content)
        self.assertIn("Hello world !", cleaned)
        self.assertIn("& test", cleaned)
        self.assertEqual(_strip_html(""), "")

        long_html = "<p>" + ("a" * 5000) + "</p>"
        truncated = _strip_html(long_html, max_chars=100)
        self.assertTrue(truncated.endswith("..."))
        self.assertLessEqual(len(truncated), 104)

    def test_normalize_iso_timestamp(self):
        self.assertEqual(_normalize_iso_timestamp(None), "")
        self.assertEqual(_normalize_iso_timestamp(""), "")
        self.assertEqual(_normalize_iso_timestamp(1700000000), "2023-11-14T22:13:20+00:00")
        self.assertEqual(_normalize_iso_timestamp("1700000000"), "2023-11-14T22:13:20+00:00")
        self.assertEqual(_normalize_iso_timestamp("2023-01-01T00:00:00Z"), "2023-01-01T00:00:00+00:00")
        self.assertEqual(_normalize_iso_timestamp("invalid-date"), "invalid-date")
        self.assertEqual(_normalize_iso_timestamp(999999999999999), "")

    def test_normalize_tags(self):
        self.assertEqual(_normalize_tags([" Python ", "PYTHON", "", None, "rust"]), ["python", "rust"])
        self.assertEqual(_normalize_tags("not-a-list"), [])

    def test_format_remoteok_salary(self):
        self.assertEqual(_format_remoteok_salary({"salary_min": 100000, "salary_max": 150000}), "$100,000 - $150,000")
        self.assertEqual(_format_remoteok_salary({"salary_min": 100000, "salary_max": 100000}), "$100,000")
        self.assertEqual(_format_remoteok_salary({"salary_min": 80000}), "from $80,000")
        self.assertEqual(_format_remoteok_salary({"salary_max": 200000}), "up to $200,000")
        self.assertEqual(_format_remoteok_salary({}), "")

    def test_parse_remoteok_json_valid(self):
        payload = [
            {"legal": "metadata"},
            {
                "id": "123",
                "position": "Python Developer",
                "company": "Acme Corp",
                "location": "Worldwide",
                "tags": ["python", "contract"],
                "description": "Looking for a Python contract developer.",
                "salary_min": 50000,
                "salary_max": 80000,
                "date": "2023-01-01T00:00:00Z",
                "url": "https://remoteok.com/remote-jobs/123",
            },
        ]
        items = parse_remoteok_json(payload, limit=10)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Python Developer")
        self.assertEqual(items[0].external_id, "remoteok:123")
        self.assertEqual(items[0].author, "Acme Corp")
        self.assertIn("Python Developer", items[0].text)

    def test_parse_remoteok_json_filters(self):
        payload = [
            {
                "id": "1",
                "position": "US Only W2 Job",
                "location": "US Only",
                "description": "Must be US based W2 employee only.",
                "tags": ["python"],
            },
            {
                "id": "2",
                "position": "US Only Contract",
                "location": "US Only",
                "description": "US only contract or freelance.",
                "tags": ["python", "contract"],
            },
        ]
        items = parse_remoteok_json(payload)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].external_id, "remoteok:2")

    def test_parse_remotive_json_valid(self):
        payload = {
            "jobs": [
                {
                    "id": 456,
                    "title": "Solidity Smart Contract Dev",
                    "company_name": "Web3 Labs",
                    "job_type": "contract",
                    "candidate_required_location": "Worldwide",
                    "salary": "$100k",
                    "tags": ["web3", "solidity"],
                    "description": "Build smart contracts.",
                    "publication_date": "2023-01-01T00:00:00Z",
                }
            ]
        }
        items = parse_remotive_json(payload)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Solidity Smart Contract Dev")
        self.assertEqual(items[0].external_id, "remotive:456")
        self.assertEqual(items[0].author, "Web3 Labs")
        self.assertTrue(items[0].is_crypto_hint)

    def test_parse_remotive_json_filters(self):
        payload = {
            "jobs": [
                {
                    "id": 1,
                    "title": "Regular Job Germany Only",
                    "job_type": "full_time",
                    "candidate_required_location": "Germany Only",
                    "description": "Standard dev job.",
                    "tags": ["java"],
                }
            ]
        }
        items = parse_remotive_json(payload)
        self.assertEqual(len(items), 0)


class TestJsonBoardFetcherAsync(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.config = BotConfig(tg_api_id=1, tg_api_hash="test", rss_limit=10)
        self.fetcher = JsonBoardFetcher(self.config, min_interval_sec=0.0)

    async def asyncTearDown(self):
        await self.fetcher.close()

    async def test_fetch_board_invalid_url(self):
        res = await self.fetcher.fetch_board("https://evil.com/api")
        self.assertTrue(res.error)
        self.assertEqual(len(res.items), 0)

    async def test_fetch_board_not_modified_304(self):
        mock_resp = MagicMock()
        mock_resp.status = 304
        mock_resp.headers = {}

        client = MagicMock()
        client.get = MagicMock(return_value=_AsyncResponseCM(mock_resp))

        with patch.object(self.fetcher, "_get_session", new=AsyncMock(return_value=client)):
            res = await self.fetcher.fetch_board("https://remoteok.com/api?tag=dev")
            self.assertEqual(res.error, "")
            self.assertEqual(len(res.items), 0)

    async def test_fetch_board_rate_limit_429(self):
        mock_resp_429 = MagicMock()
        mock_resp_429.status = 429
        mock_resp_429.headers = {"Retry-After": "0"}

        payload_bytes = json.dumps(
            [{"id": "1", "position": "Python Dev", "description": "Python contract"}]
        ).encode("utf-8")
        mock_resp_ok = MagicMock()
        mock_resp_ok.status = 200
        mock_resp_ok.headers = {"ETag": '"etag-1"'}
        mock_resp_ok.content = _make_chunked_content([payload_bytes])

        client = MagicMock()
        client.get = MagicMock(
            side_effect=[_AsyncResponseCM(mock_resp_429), _AsyncResponseCM(mock_resp_ok)]
        )

        with patch.object(self.fetcher, "_get_session", new=AsyncMock(return_value=client)), \
             patch("asyncio.sleep", new_callable=AsyncMock):
            res = await self.fetcher.fetch_board("https://remoteok.com/api?tag=dev")
            self.assertEqual(res.error, "")
            self.assertEqual(len(res.items), 1)
            self.assertEqual(self.fetcher._etag_cache.get("https://remoteok.com/api?tag=dev"), '"etag-1"')

    async def test_read_limited_json_valid_chunked(self):
        mock_resp = MagicMock()
        mock_resp.headers = {}
        mock_resp.content = _make_chunked_content([b'{"jobs":', b' []}'])
        result = await self.fetcher._read_limited_json(mock_resp)
        self.assertEqual(result, {"jobs": []})

    async def test_read_limited_json_exceeds(self):
        mock_resp = MagicMock()
        mock_resp.headers = {"Content-Length": "10000000"}
        with self.assertRaises(ValueError):
            await self.fetcher._read_limited_json(mock_resp)

    async def test_read_limited_json_body_exceeds(self):
        mock_resp = MagicMock()
        mock_resp.headers = {}
        mock_resp.content = _make_chunked_content([b"x" * (self.fetcher.MAX_BODY_BYTES + 1)])
        with self.assertRaises(ValueError):
            await self.fetcher._read_limited_json(mock_resp)

    async def test_fetch_all(self):
        with patch.object(self.fetcher, "fetch_board", new_callable=AsyncMock) as mock_fetch:
            mock_fetch.return_value = MagicMock(items=[])
            results = await self.fetcher.fetch_all(
                ["https://remoteok.com/api?tag=dev", "https://remotive.com/api/remote-jobs"]
            )
            self.assertEqual(len(results), 2)

    async def test_fetch_convenience_methods(self):
        with patch.object(self.fetcher, "fetch_board", new_callable=AsyncMock) as mock_fetch:
            mock_fetch.return_value = MagicMock(items=[])
            await self.fetcher.fetch_remoteok()
            await self.fetcher.fetch_remotive()
            self.assertEqual(mock_fetch.call_count, 2)

    async def test_context_manager(self):
        async with JsonBoardFetcher(self.config) as f:
            self.assertIsNotNone(f)
