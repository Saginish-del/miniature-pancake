"""Offline resilience tests for live JSON board and security bounty adapters."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch

from bounty_boards_fetcher import (
    JsonBoardFetcher,
    REMOTEOK_API_URL,
    REMOTIVE_API_URL,
)
from contracts import BotConfig, SOURCE_GITHUB, SOURCE_RSS
from security_bounties_fetcher import (
    parse_audit_contests_json,
    parse_ton_bounties_issues,
)


class _FakeContent:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    async def iter_chunked(self, size: int):
        for i in range(0, len(self._payload), max(1, size)):
            yield self._payload[i : i + max(1, size)]


class _FakeResponse:
    def __init__(
        self,
        payload: object,
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        raw = (
            payload
            if isinstance(payload, bytes)
            else json.dumps(payload).encode("utf-8")
        )
        self.status = status
        self.headers = headers or {}
        self.content = _FakeContent(raw)

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False


class _FakeSession:
    def __init__(self, responses: dict[str, _FakeResponse]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get(self, url: str, headers: dict[str, str] | None = None) -> _FakeResponse:
        hdrs = dict(headers or {})
        self.calls.append((url, hdrs))
        resp = self._responses.get(url)
        if resp is None:
            return _FakeResponse({"error": "not found"}, status=404)
        return resp


def _make_config() -> BotConfig:
    return BotConfig(
        tg_api_id=12345,
        tg_api_hash="test_hash",
        rss_limit=25,
    )


class TestJsonBoardFetcherAdapter(unittest.IsolatedAsyncioTestCase):
    """Tests for JsonBoardFetcher.fetch(session, url) delegation and parsing."""

    async def test_fetch_delegates_remoteok_with_mocked_session(self) -> None:
        payload = [
            {"legal": "API notice metadata row"},
            {
                "id": 9001,
                "position": "Senior Python Telegram Bot Engineer (Contract)",
                "company": "TON Labs",
                "location": "Worldwide",
                "tags": ["python", "telegram", "crypto"],
                "description": "<p>Build a <b>TON</b> Telegram bot with USDT payouts.</p>",
                "salary_min": 6000,
                "salary_max": 9000,
                "url": "/remote-jobs/9001",
                "date": "2025-01-15T12:00:00Z",
            },
            {
                "id": 9002,
                "position": "Full-Time Office Manager",
                "company": "LocalCorp",
                "location": "US Only",
                "tags": ["admin"],
                "description": "<p>W2 only, US citizens only.</p>",
            },
        ]
        session = _FakeSession(
            {
                REMOTEOK_API_URL: _FakeResponse(
                    payload,
                    status=200,
                    headers={"ETag": '"rok-v1"'},
                )
            }
        )
        fetcher = JsonBoardFetcher(_make_config(), min_interval_sec=0.0)

        result = await fetcher.fetch(session, REMOTEOK_API_URL)

        self.assertEqual(result.error, "")
        self.assertEqual(result.source_type, SOURCE_RSS)
        self.assertEqual(result.target, REMOTEOK_API_URL)
        self.assertEqual(len(result.items), 1)
        item = result.items[0]
        self.assertEqual(item.source_key, "rss:remoteok")
        self.assertEqual(item.external_id, "remoteok:9001")
        self.assertEqual(item.url, "https://remoteok.com/remote-jobs/9001")
        self.assertTrue(item.is_crypto_hint)
        self.assertEqual(item.budget_hint, "$6,000 - $9,000")
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(session.calls[0][0], REMOTEOK_API_URL)

    async def test_fetch_delegates_remotive_with_mocked_session(self) -> None:
        payload = {
            "jobs": [
                {
                    "id": 42,
                    "title": "Freelance Web3 Solidity Auditor",
                    "company_name": "AuditDAO",
                    "job_type": "freelance",
                    "candidate_required_location": "Worldwide",
                    "salary": "$5,000 - $12,000",
                    "tags": ["solidity", "web3"],
                    "category": "Software Development",
                    "description": "<div>Smart contract audit paid in USDC.</div>",
                    "url": "https://remotive.com/remote-jobs/software-dev/42",
                    "publication_date": "2025-01-16T08:30:00Z",
                },
                {
                    "id": 43,
                    "title": "Regional Enterprise Sales",
                    "company_name": "CorpInc",
                    "job_type": "full_time",
                    "candidate_required_location": "USA only",
                    "salary": "$80,000",
                    "tags": ["sales"],
                    "description": "<p>W2 employee only.</p>",
                },
            ]
        }
        session = _FakeSession(
            {
                REMOTIVE_API_URL: _FakeResponse(
                    payload,
                    status=200,
                    headers={"Last-Modified": "Thu, 16 Jan 2025 08:30:00 GMT"},
                )
            }
        )
        fetcher = JsonBoardFetcher(_make_config(), min_interval_sec=0.0)

        result = await fetcher.fetch(session, REMOTIVE_API_URL)

        self.assertEqual(result.error, "")
        self.assertEqual(result.source_type, SOURCE_RSS)
        self.assertEqual(result.target, REMOTIVE_API_URL)
        self.assertEqual(len(result.items), 1)
        item = result.items[0]
        self.assertEqual(item.source_key, "rss:remotive")
        self.assertEqual(item.external_id, "remotive:42")
        self.assertEqual(item.flair, "freelance")
        self.assertEqual(item.budget_hint, "$5,000 - $12,000")
        self.assertTrue(item.is_crypto_hint)
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(session.calls[0][0], REMOTIVE_API_URL)

    async def test_fetch_handles_unsupported_url_and_304(self) -> None:
        session = _FakeSession(
            {
                REMOTEOK_API_URL: _FakeResponse(b"", status=304),
            }
        )
        fetcher = JsonBoardFetcher(_make_config(), min_interval_sec=0.0)

        bad_res = await fetcher.fetch(session, "https://example.com/feed.xml")
        self.assertEqual(bad_res.items, [])
        self.assertIn("Unsupported", bad_res.error)

        cached_res = await fetcher.fetch(session, REMOTEOK_API_URL)
        self.assertEqual(cached_res.error, "")
        self.assertEqual(cached_res.items, [])


class TestSecurityBountiesParsers(unittest.TestCase):
    """Tests for parse_audit_contests_json and parse_ton_bounties_issues."""

    def test_parse_audit_contests_filters_status_deadline_and_prize(self) -> None:
        now = datetime.now(timezone.utc)
        future_iso = (now + timedelta(days=7)).isoformat()
        past_iso = (now - timedelta(days=2)).isoformat()

        payload = {
            "contests": [
                {
                    "id": "c-open",
                    "title": "VaultX Protocol Audit",
                    "status": "open",
                    "ends_at": future_iso,
                    "prize_pool": "150,000 USDC",
                    "url": "https://audits.example/vaultx",
                    "short_description": "Audit lending pools.",
                    "languages": ["Solidity"],
                },
                {
                    "id": "c-finished",
                    "title": "Old DEX Audit",
                    "status": "FINISHED",
                    "ends_at": future_iso,
                    "prize_pool": "80,000 USDC",
                },
                {
                    "id": "c-expired",
                    "title": "Expired Bridge Audit",
                    "status": "open",
                    "ends_at": past_iso,
                    "prize_pool": "50,000 USDC",
                },
                {
                    "id": "c-zero-prize",
                    "title": "Unfunded Contest",
                    "status": "open",
                    "ends_at": future_iso,
                    "prize_pool": 0,
                },
                {
                    "id": "c-open-no-deadline",
                    "title": "Ongoing Bug Bounty",
                    "status": "live",
                    "prize_pool": 25000,
                    "url": "https://audits.example/ongoing",
                },
            ]
        }

        items = parse_audit_contests_json(payload, platform="sherlock", limit=15)

        ids = [item.external_id for item in items]
        self.assertEqual(ids, ["sherlock:c-open", "sherlock:c-open-no-deadline"])

        first = items[0]
        self.assertEqual(first.source_type, SOURCE_RSS)
        self.assertEqual(first.source_key, "rss:sherlock")
        self.assertEqual(first.budget_hint, "150,000 USDC")
        self.assertTrue(first.is_crypto_hint)
        self.assertEqual(first.tags, ["Solidity"])

        second = items[1]
        self.assertEqual(second.budget_hint, "$25,000 USDC")
        self.assertTrue(second.is_crypto_hint)

    def test_parse_ton_bounties_skips_prs_closed_and_traps(self) -> None:
        raw_issues = [
            {
                "number": 101,
                "state": "open",
                "title": "Build TON Jetton Indexer - $2,500",
                "body": "Deliver a Golang indexer with documentation.",
                "html_url": "https://github.com/ton-society/grants-and-bounties/issues/101",
                "comments": 2,
                "labels": [{"name": "bounty"}, {"name": "ton"}],
                "user": {"login": "ton_maintainer"},
                "created_at": "2025-01-10T10:00:00Z",
            },
            {
                "number": 102,
                "state": "open",
                "title": "Fix typo in README",
                "body": "PR entry should be skipped.",
                "pull_request": {"url": "https://api.github.com/repos/x/y/pulls/102"},
                "comments": 0,
                "labels": [],
            },
            {
                "number": 103,
                "state": "closed",
                "title": "Old closed bounty - $1,000",
                "body": "Already completed.",
                "comments": 1,
                "labels": [{"name": "bounty"}],
            },
            {
                "number": 104,
                "state": "open",
                "title": "TRAP crowded giveaway issue",
                "body": "Free exposure, no clear payout.",
                "comments": 50,
                "labels": [{"name": "spam"}],
            },
        ]

        def _fake_trap(title: str, body: str, *, comments_count: int = 0, labels=None):
            if "TRAP" in title or comments_count >= 20:
                return True, "simulated_trap"
            return False, ""

        with patch(
            "security_bounties_fetcher.detect_bounty_trap",
            side_effect=_fake_trap,
        ) as mock_trap:
            items = parse_ton_bounties_issues(raw_issues, limit=25)

        self.assertEqual(mock_trap.call_count, 2)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item.source_type, SOURCE_GITHUB)
        self.assertEqual(item.source_key, "github:ton-society/grants-and-bounties")
        self.assertEqual(item.external_id, "ton-society/grants-and-bounties#101")
        self.assertEqual(item.author, "ton_maintainer")
        self.assertEqual(item.budget_hint, "$2,500")
        self.assertEqual(item.tags, ["bounty", "ton"])
        self.assertTrue(item.is_crypto_hint)


if __name__ == "__main__":
    unittest.main()
