from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from typing import Any
import unittest
from unittest.mock import AsyncMock, MagicMock

import aiohttp

from contracts import BotConfig, SOURCE_SUPERTEAM
from superteam_fetcher import (
    MAX_RESPONSE_BYTES,
    SUPERTEAM_API_BASE,
    SuperteamEarnFetcher,
    _validate_http_url,
    parse_superteam_listings,
)


class _AsyncContextManager:
    def __init__(self, resp: Any) -> None:
        self._resp = resp

    async def __aenter__(self) -> Any:
        return self._resp

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


class _FakeStreamContent:
    def __init__(self, data: bytes, chunk_size: int | None = None) -> None:
        self._data = data
        self._chunk_size = chunk_size

    def iter_chunked(self, size: int):
        step = self._chunk_size or size

        async def _gen():
            for i in range(0, len(self._data), step):
                yield self._data[i : i + step]

        return _gen()


class _FakeResponse:
    def __init__(
        self,
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
        body: bytes = b"",
        chunk_size: int | None = None,
    ) -> None:
        self.status = status
        self.headers = headers or {}
        self.content = _FakeStreamContent(body, chunk_size=chunk_size)


def _make_session(resp: _FakeResponse) -> MagicMock:
    session = MagicMock()
    session.get = MagicMock(return_value=_AsyncContextManager(resp))
    return session


def _make_config() -> BotConfig:
    return BotConfig(
        tg_api_id=12345,
        tg_api_hash="test_hash",
        superteam_limit=10,
        min_budget_usd=10.0,
    )


class TestParseSuperteamListings(unittest.TestCase):
    def test_parse_valid_listing(self) -> None:
        payload = {
            "listings": [
                {
                    "id": "123",
                    "title": "Build a Solana Bot",
                    "status": "OPEN",
                    "rewardAmount": 500,
                    "token": "USDC",
                    "slug": "/bounty/123",
                    "deadline": "2099-01-01T00:00:00Z",
                }
            ]
        }
        items = parse_superteam_listings(payload)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Build a Solana Bot")
        self.assertIn("500 USDC", items[0].budget_hint)
        self.assertEqual(items[0].source_type, SOURCE_SUPERTEAM)

    def test_parse_empty_payload(self) -> None:
        self.assertEqual(parse_superteam_listings({}), [])
        self.assertEqual(parse_superteam_listings([]), [])

    def test_parse_non_dev_contest_filter(self) -> None:
        payload = {
            "listings": [
                {
                    "id": "1",
                    "title": "Best Meme Contest",
                    "status": "OPEN",
                    "slug": "/m",
                }
            ]
        }
        items = parse_superteam_listings(payload)
        self.assertEqual(len(items), 0)

    def test_parse_invalid_date(self) -> None:
        payload = {
            "listings": [
                {
                    "id": "1",
                    "title": "Valid",
                    "status": "OPEN",
                    "slug": "/s",
                    "deadline": "invalid-date",
                }
            ]
        }
        items = parse_superteam_listings(payload)
        self.assertEqual(len(items), 1)

    def test_parse_low_budget_filter(self) -> None:
        payload = {
            "listings": [
                {
                    "id": "1",
                    "title": "Low Reward",
                    "status": "OPEN",
                    "slug": "/s",
                    "rewardAmount": 5,
                    "token": "USDC",
                }
            ]
        }
        items = parse_superteam_listings(payload)
        self.assertEqual(len(items), 0)

    def test_parse_closed_status(self) -> None:
        payload = {"listings": [{"id": "1", "status": "CLOSED", "slug": "/s"}]}
        items = parse_superteam_listings(payload)
        self.assertEqual(len(items), 0)

    def test_parse_expired_deadline(self) -> None:
        past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        payload = {
            "listings": [
                {
                    "id": "1",
                    "title": "Old",
                    "status": "OPEN",
                    "slug": "/s",
                    "deadline": past,
                }
            ]
        }
        items = parse_superteam_listings(payload)
        self.assertEqual(len(items), 0)

    def test_parse_range_reward_and_bare_list(self) -> None:
        payload = [
            {
                "id": "42",
                "title": "Build Python SDK",
                "status": "OPEN",
                "minRewardAsk": 100,
                "maxRewardAsk": 300,
                "token": "USDC",
                "slug": "build-python-sdk",
            }
        ]
        items = parse_superteam_listings(payload, target="project")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].budget_hint, "100-300 USDC")

    def test_build_url_validation(self) -> None:
        fetcher = SuperteamEarnFetcher(_make_config(), min_interval_sec=0.0)
        self.assertEqual(
            fetcher._build_url("bounty"),
            f"{SUPERTEAM_API_BASE}?take=10&type=bounty",
        )
        self.assertEqual(
            fetcher._build_url("project"),
            f"{SUPERTEAM_API_BASE}?take=10&type=project",
        )
        self.assertEqual(
            fetcher._build_url("https://earn.superteam.fun/api/listings/?take=5"),
            "https://earn.superteam.fun/api/listings/?take=5",
        )
        with self.assertRaises(ValueError):
            fetcher._build_url("https://")
        with self.assertRaises(ValueError):
            _validate_http_url("file:///etc/passwd")


class TestSuperteamEarnFetcher(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.config = _make_config()
        self.fetcher = SuperteamEarnFetcher(self.config, min_interval_sec=0.0)

    async def test_read_response_bytes_limit_iter_chunked(self) -> None:
        resp = _FakeResponse(body=b"x" * (MAX_RESPONSE_BYTES + 10), chunk_size=65536)
        with self.assertRaisesRegex(
            ValueError, f"Response exceeded {MAX_RESPONSE_BYTES} bytes limit"
        ):
            await SuperteamEarnFetcher._read_response_bytes(resp)

    async def test_read_response_bytes_limit_content_read(self) -> None:
        mock_resp = MagicMock()
        mock_resp.content.iter_chunked = None
        mock_resp.content.read = AsyncMock(return_value=b"x" * (MAX_RESPONSE_BYTES + 10))
        with self.assertRaisesRegex(
            ValueError, f"Response exceeded {MAX_RESPONSE_BYTES} bytes limit"
        ):
            await SuperteamEarnFetcher._read_response_bytes(mock_resp)

    async def test_fetch_invalid_target(self) -> None:
        session = _make_session(_FakeResponse())
        result = await self.fetcher.fetch(session, "file:///etc/passwd")
        self.assertIsNotNone(result.error)
        self.assertIn("Invalid Superteam target", result.error)
        session.get.assert_not_called()

    async def test_fetch_429_retry_after_and_deferral(self) -> None:
        resp = _FakeResponse(status=429, headers={"Retry-After": "45"})
        session = _make_session(resp)

        result = await self.fetcher.fetch(session, "bounty")
        self.assertIsNotNone(result.error)
        self.assertIn("429", result.error)
        self.assertIn("45", result.error)

        deferred = await self.fetcher.fetch(session, "bounty")
        self.assertIsNotNone(deferred.error)
        self.assertIn("Rate limit deferral active", deferred.error)
        self.assertEqual(session.get.call_count, 1)

    async def test_fetch_304_etag(self) -> None:
        url = f"{SUPERTEAM_API_BASE}?take=10&type=bounty"
        self.fetcher._etag_cache[url] = ('"v1"', "Wed, 01 Jan 2025 00:00:00 GMT")
        session = _make_session(_FakeResponse(status=304))

        result = await self.fetcher.fetch(session, "bounty")
        self.assertEqual(result.items, [])
        self.assertFalse(result.error)
        sent_headers = session.get.call_args.kwargs["headers"]
        self.assertEqual(sent_headers["If-None-Match"], '"v1"')
        self.assertEqual(sent_headers["If-Modified-Since"], "Wed, 01 Jan 2025 00:00:00 GMT")

    async def test_fetch_invalid_json(self) -> None:
        session = _make_session(_FakeResponse(status=200, body=b"not json"))

        result = await self.fetcher.fetch(session, "bounty")
        self.assertIsNotNone(result.error)
        self.assertIn("Invalid JSON", result.error)

    async def test_fetch_http_error(self) -> None:
        session = _make_session(_FakeResponse(status=503))

        result = await self.fetcher.fetch(session, "bounty")
        self.assertIsNotNone(result.error)
        self.assertIn("HTTP 503", result.error)

    async def test_fetch_network_error(self) -> None:
        session = MagicMock()
        session.get = MagicMock(side_effect=aiohttp.ClientError("Connection failed"))

        result = await self.fetcher.fetch(session, "bounty")
        self.assertIsNotNone(result.error)
        self.assertIn("Connection failed", result.error)

    async def test_fetch_success_and_caches_etag(self) -> None:
        payload = {
            "listings": [
                {
                    "id": "99",
                    "title": "Build a Rust Indexer",
                    "status": "OPEN",
                    "rewardAmount": 1000,
                    "token": "USDC",
                    "slug": "rust-indexer",
                    "deadline": "2099-01-01T00:00:00Z",
                }
            ]
        }
        resp = _FakeResponse(
            status=200,
            headers={"ETag": '"abc"', "Last-Modified": "Thu, 02 Jan 2025 00:00:00 GMT"},
            body=json.dumps(payload).encode("utf-8"),
        )
        session = _make_session(resp)

        result = await self.fetcher.fetch(session, "bounty")
        self.assertFalse(result.error)
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0].title, "Build a Rust Indexer")
        url = f"{SUPERTEAM_API_BASE}?take=10&type=bounty"
        self.assertEqual(
            self.fetcher._etag_cache[url],
            ('"abc"', "Thu, 02 Jan 2025 00:00:00 GMT"),
        )


if __name__ == "__main__":
    unittest.main()
