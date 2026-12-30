from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import httpx

from security_bounties_fetcher import (
    _validate_http_url,
    _extract_budget_hint,
    _parse_datetime,
    _parse_prize_amount,
    parse_ton_bounties_issues,
    parse_audit_contests_json,
    SecurityBountiesFetcher,
)


def test_validate_http_url_valid():
    assert _validate_http_url("https://example.com/api") == "https://example.com/api"
    assert _validate_http_url("http://localhost:8000") == "http://localhost:8000"


def test_validate_http_url_invalid():
    with pytest.raises(ValueError):
        _validate_http_url("file:///etc/passwd")
    with pytest.raises(ValueError):
        _validate_http_url("ftp://ftp.example.com")
    with pytest.raises(ValueError):
        _validate_http_url("")


def test_extract_budget_hint():
    assert _extract_budget_hint("Task with $1,500 reward", "other") == "$1,500"
    assert _extract_budget_hint("Earn 500 TON for this fix") == "500 TON"
    assert _extract_budget_hint("No money mentioned here") == ""


def test_parse_datetime_variants():
    assert _parse_datetime(None) is None
    assert _parse_datetime("") is None
    assert _parse_datetime(True) is None
    
    dt_int = _parse_datetime(1700000000)
    assert isinstance(dt_int, datetime)
    
    dt_str = _parse_datetime("2024-01-01T00:00:00Z")
    assert isinstance(dt_str, datetime)
    assert dt_str.year == 2024
    
    assert _parse_datetime("invalid-date") is None


def test_parse_prize_amount():
    val, hint = _parse_prize_amount(1000)
    assert val == 1000.0
    assert "$1,000" in hint

    val, hint = _parse_prize_amount("$50,000 USDC")
    assert val == 50000.0
    assert "USDC" in hint

    val, hint = _parse_prize_amount(0)
    assert val == 0.0

    val, hint = _parse_prize_amount("no price")
    assert val == 0.0


def test_parse_ton_bounties_issues_success():
    raw = [
        {
            "state": "open",
            "title": "Fix smart contract vulnerability",
            "body": "Reward is $2,000 for this task.",
            "number": 1,
            "html_url": "https://github.com/ton-society/grants-and-bounties/issues/1",
            "user": {"login": "alice"},
            "created_at": "2024-01-01T00:00:00Z",
            "labels": [{"name": "audit"}],
        }
    ]
    items = parse_ton_bounties_issues(raw)
    assert len(items) == 1
    assert items[0].title == "Fix smart contract vulnerability"
    assert items[0].budget_hint == "$2,000"


def test_parse_ton_bounties_issues_filters():
    raw = [
        "not-a-dict",
        {"state": "closed", "title": "Closed issue", "number": 1},
        {"state": "open", "title": "PR issue", "pull_request": {}, "number": 2},
        {"state": "open", "title": "   ", "number": 3},
        {
            "state": "open",
            "title": "Bounty trap issue",
            "body": "Highly contested bounty",
            "comments": 50,
            "labels": [{"name": "bounty"}],
            "number": 4,
        },
    ]
    with patch("security_bounties_fetcher.detect_bounty_trap", return_value=(True, "trap")) as mock_trap:
        items = parse_ton_bounties_issues(raw)
    assert len(items) == 0
    mock_trap.assert_called_once_with(
        "Bounty trap issue",
        "Highly contested bounty",
        comments_count=50,
        labels=["bounty"],
    )


def test_parse_audit_contests_json_dict_list():
    future_dt = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat()
    payload_dict = {
        "contests": [
            {
                "status": "active",
                "ends_at": future_dt,
                "prize_pool": "$100,000",
                "title": "Sherlock Audit 1",
                "id": "s1",
                "url": "https://sherlock.xyz/contest/1"
            }
        ]
    }
    items = parse_audit_contests_json(payload_dict, platform="sherlock")
    assert len(items) == 1
    assert items[0].title == "Sherlock Audit 1"

    payload_list = [
        {
            "status": "open",
            "deadline": future_dt,
            "rewards": "50,000 USDC",
            "name": "Code4rena Contest",
            "slug": "c4-1"
        }
    ]
    items2 = parse_audit_contests_json(payload_list, platform="code4rena")
    assert len(items2) == 1
    assert items2[0].title == "Code4rena Contest"


def test_parse_audit_contests_json_filters():
    past_dt = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    payload = [
        {"status": "finished", "ends_at": past_dt, "prize_pool": "$10k", "title": "Old"},
        {"status": "active", "ends_at": past_dt, "prize_pool": "$10k", "title": "Expired"},
        {"status": "active", "ends_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(), "prize_pool": 0, "title": "No prize"},
    ]
    items = parse_audit_contests_json(payload)
    assert len(items) == 0


@pytest.mark.asyncio
async def test_security_bounties_fetcher_success():
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_response = MagicMock(spec=httpx.Response)
    mock_response.status_code = 200
    mock_response.headers = {"ETag": 'W/"123"'}
    mock_response.content = b'[{"state": "open", "title": "Test Issue", "number": 1}]'
    mock_response.json.return_value = [{"state": "open", "title": "Test Issue", "number": 1}]
    mock_client.get.return_value = mock_response

    async with SecurityBountiesFetcher(client=mock_client) as fetcher:
        items = await fetcher.fetch_ton_bounties(url="https://api.github.com/repos/test/issues")
        assert len(items) == 1
        assert items[0].title == "Test Issue"


@pytest.mark.asyncio
async def test_security_bounties_fetcher_not_modified():
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_response_304 = MagicMock(spec=httpx.Response)
    mock_response_304.status_code = 304
    mock_client.get.return_value = mock_response_304

    async with SecurityBountiesFetcher(client=mock_client) as fetcher:
        fetcher._cache["https://api.github.com/repos/test/issues"] = []
        items = await fetcher.fetch_ton_bounties(url="https://api.github.com/repos/test/issues")
        assert isinstance(items, list)


@pytest.mark.asyncio
async def test_security_bounties_fetcher_size_limit():
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_response = MagicMock(spec=httpx.Response)
    mock_response.status_code = 200
    mock_response.headers = {"Content-Length": str(7 * 1024 * 1024)}
    mock_client.get.return_value = mock_response

    async with SecurityBountiesFetcher(client=mock_client) as fetcher:
        with pytest.raises(ValueError, match="Response exceeds maximum allowed size"):
            await fetcher.fetch_ton_bounties(url="https://api.github.com/repos/test/issues")


@pytest.mark.asyncio
async def test_security_bounties_fetcher_retry_after():
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_response = MagicMock(spec=httpx.Response)
    mock_response.status_code = 429
    mock_response.headers = {"Retry-After": "1"}
    mock_response.raise_for_status.side_effect = httpx.HTTPStatusError("Rate limited", request=MagicMock(), response=mock_response)
    mock_client.get.return_value = mock_response

    async with SecurityBountiesFetcher(client=mock_client) as fetcher:
        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            with pytest.raises(httpx.HTTPStatusError):
                await fetcher.fetch_ton_bounties(url="https://api.github.com/repos/test/issues")
            mock_sleep.assert_awaited()


@pytest.mark.asyncio
async def test_security_bounties_fetcher_fetch_all():
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_response_gh = MagicMock(spec=httpx.Response)
    mock_response_gh.status_code = 200
    mock_response_gh.headers = {}
    mock_response_gh.content = b'[{"state": "open", "title": "GH Issue", "number": 1}]'
    mock_response_gh.json.return_value = [{"state": "open", "title": "GH Issue", "number": 1}]

    mock_response_rss = MagicMock(spec=httpx.Response)
    mock_response_rss.status_code = 200
    mock_response_rss.headers = {}
    future_dt = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
    mock_response_rss.content = bytes(f'[{{"status": "active", "ends_at": "{future_dt}", "prize_pool": "$10,000", "title": "Audit Contest", "id": "ac1"}}]', "utf-8")
    mock_response_rss.json.return_value = [{"status": "active", "ends_at": future_dt, "prize_pool": "$10,000", "title": "Audit Contest", "id": "ac1"}]

    mock_client.get.side_effect = [mock_response_gh, mock_response_rss]

    async with SecurityBountiesFetcher(client=mock_client) as fetcher:
        items = await fetcher.fetch_all(contest_feeds=[("sherlock", "https://example.com/rss")])
        assert len(items) == 2
        assert items[0].title == "GH Issue"
        assert items[1].title == "Audit Contest"
