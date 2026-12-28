"""Integration tests for PersistentHttpCache with RSSFetcher, GitHubBountyFetcher, and ExternalRadarFetcher."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from contracts import BotConfig
from external_sources import (
    ExternalRadarFetcher,
    GitHubBountyFetcher,
    RSSFetcher,
    _AsyncRateLimiter,
)
from http_cache import PersistentHttpCache

SAMPLE_RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Example Jobs</title>
    <item>
      <title>Python backend developer needed ($500)</title>
      <link>https://example.com/jobs/1</link>
      <guid>job-1</guid>
      <description>Build a FastAPI microservice.</description>
      <pubDate>Mon, 01 Jan 2025 12:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""

SAMPLE_GITHUB_ISSUES = [
    {
        "id": 101,
        "number": 42,
        "state": "open",
        "title": "Add async retry helper ($250 bounty)",
        "body": "Implement bounded exponential backoff for API calls.",
        "html_url": "https://github.com/acme/demo/issues/42",
        "repository_url": "https://api.github.com/repos/acme/demo",
        "created_at": "2025-01-01T12:00:00Z",
        "comments": 0,
        "assignees": [],
        "labels": [{"name": "bounty"}],
        "user": {"login": "maintainer"},
    }
]


class _FakeResponse:
    def __init__(
        self,
        status: int,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
        charset: str = "utf-8",
    ) -> None:
        self.status = status
        self._body = body
        self.headers = dict(headers or {})
        self.charset = charset
        self.content = None

    async def read(self) -> bytes:
        return self._body

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None


class _FakeSession:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get(self, url: str, *, headers: dict[str, str] | None = None) -> _FakeResponse:
        self.calls.append((url, dict(headers or {})))
        if not self._responses:
            raise AssertionError(f"Unexpected extra session.get call to {url}")
        return self._responses.pop(0)


class TestPersistentCacheIntegration(unittest.IsolatedAsyncioTestCase):
    def _make_config(self) -> BotConfig:
        return BotConfig(
            tg_api_id=12345,
            tg_api_hash="test_hash",
            rss_limit=10,
            github_limit=10,
        )

    async def test_rss_fetcher_persists_etag_and_handles_304_across_instances(self) -> None:
        config = self._make_config()
        feed_url = "https://example.com/jobs.rss"

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "http_cache.db"

            cache1 = PersistentHttpCache(db_path)
            try:
                fetcher1 = RSSFetcher(config, http_cache=cache1)
                session1 = _FakeSession(
                    [
                        _FakeResponse(
                            200,
                            body=SAMPLE_RSS_XML.encode("utf-8"),
                            headers={"ETag": '"v1"'},
                        )
                    ]
                )
                res1 = await fetcher1.fetch(session1, feed_url)  # type: ignore[arg-type]
                self.assertEqual(res1.error, "")
                self.assertEqual(len(res1.items), 1)
                self.assertEqual(res1.items[0].external_id, "job-1")

                entry = cache1.get_entry(feed_url)
                self.assertIsNotNone(entry)
                assert entry is not None
                self.assertEqual(entry.etag, '"v1"')
            finally:
                cache1.close()

            # Second fresh fetcher & cache instance backed by the same SQLite DB
            cache2 = PersistentHttpCache(db_path)
            try:
                fetcher2 = RSSFetcher(config, http_cache=cache2)
                session2 = _FakeSession([_FakeResponse(304, body=b"")])
                res2 = await fetcher2.fetch(session2, feed_url)  # type: ignore[arg-type]
                self.assertEqual(res2.error, "")
                self.assertEqual(res2.items, [])
                self.assertEqual(len(session2.calls), 1)
                _, sent_headers = session2.calls[0]
                self.assertEqual(sent_headers.get("If-None-Match"), '"v1"')
            finally:
                cache2.close()

    async def test_rss_fetcher_429_records_cooldown_and_skips_second_fetch(self) -> None:
        config = self._make_config()
        feed_url = "https://example.com/rate-limited.rss"

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "http_cache.db"
            with PersistentHttpCache(db_path) as cache:
                fetcher = RSSFetcher(config, http_cache=cache)
                session = _FakeSession(
                    [
                        _FakeResponse(
                            429,
                            body=b"Too Many Requests",
                            headers={"Retry-After": "120"},
                        )
                    ]
                )

                res1 = await fetcher.fetch(session, feed_url)  # type: ignore[arg-type]
                self.assertIn("429", res1.error)
                self.assertEqual(len(session.calls), 1)
                self.assertGreater(cache.remaining_cooldown(feed_url), 0.0)

                res2 = await fetcher.fetch(session, feed_url)  # type: ignore[arg-type]
                self.assertIn("cooldown active", res2.error.lower())
                self.assertEqual(len(session.calls), 1)

    async def test_github_fetcher_persists_etag_handles_304_and_respects_429_cooldown(self) -> None:
        config = self._make_config()
        target = "acme/demo"

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "http_cache.db"

            cache1 = PersistentHttpCache(db_path)
            try:
                fetcher1 = GitHubBountyFetcher(
                    config,
                    rate_limiter=_AsyncRateLimiter(0.0),
                    http_cache=cache1,
                )
                session1 = _FakeSession(
                    [
                        _FakeResponse(
                            200,
                            body=json.dumps(SAMPLE_GITHUB_ISSUES).encode("utf-8"),
                            headers={"ETag": '"gh-v1"'},
                        )
                    ]
                )
                res1 = await fetcher1.fetch(session1, target)  # type: ignore[arg-type]
                self.assertEqual(res1.error, "")
                self.assertEqual(len(res1.items), 1)
                self.assertEqual(res1.items[0].external_id, "acme/demo#42")

                requested_url, _ = session1.calls[0]
                entry = cache1.get_entry(requested_url)
                self.assertIsNotNone(entry)
                assert entry is not None
                self.assertEqual(entry.etag, '"gh-v1"')
            finally:
                cache1.close()

            cache2 = PersistentHttpCache(db_path)
            try:
                fetcher2 = GitHubBountyFetcher(
                    config,
                    rate_limiter=_AsyncRateLimiter(0.0),
                    http_cache=cache2,
                )
                session2 = _FakeSession(
                    [
                        _FakeResponse(304, body=b""),
                        _FakeResponse(
                            429,
                            body=b"rate limit",
                            headers={"Retry-After": "60"},
                        ),
                    ]
                )

                res2 = await fetcher2.fetch(session2, target)  # type: ignore[arg-type]
                self.assertEqual(res2.error, "")
                self.assertEqual(res2.items, [])
                self.assertEqual(session2.calls[0][1].get("If-None-Match"), '"gh-v1"')

                res3 = await fetcher2.fetch(session2, target)  # type: ignore[arg-type]
                self.assertIn("429", res3.error)
                self.assertEqual(len(session2.calls), 2)
                self.assertGreater(cache2.remaining_cooldown(requested_url), 0.0)

                res4 = await fetcher2.fetch(session2, target)  # type: ignore[arg-type]
                self.assertIn("cooldown active", res4.error.lower())
                self.assertEqual(len(session2.calls), 2)
            finally:
                cache2.close()

    def test_external_radar_fetcher_owns_and_closes_cache_db_path(self) -> None:
        config = self._make_config()

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "radar_http_cache.db"
            fetcher = ExternalRadarFetcher(config, cache_db_path=db_path)

            self.assertIsNotNone(fetcher.http_cache)
            assert fetcher.http_cache is not None
            self.assertIsInstance(fetcher.http_cache, PersistentHttpCache)
            self.assertTrue(fetcher._owns_http_cache)
            self.assertIs(fetcher.github_fetcher._http_cache, fetcher.http_cache)
            self.assertIs(fetcher.rss_fetcher._http_cache, fetcher.http_cache)
            self.assertTrue(db_path.exists())

            cache_ref = fetcher.http_cache
            fetcher.close()
            self.assertFalse(fetcher._owns_http_cache)

            with self.assertRaises(sqlite3.ProgrammingError):
                cache_ref.get_entry("https://example.com/closed")

            # Calling close() a second time is safe/idempotent
            fetcher.close()


if __name__ == "__main__":
    unittest.main()
