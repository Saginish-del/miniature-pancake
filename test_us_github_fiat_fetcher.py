import unittest
from unittest.mock import MagicMock, patch
from datetime import datetime, timedelta, timezone
import json

from us_github_fiat_fetcher import (
    parse_github_usd_issues, 
    USGitHubFiatFetcher, 
    _GitHubRateLimitError
)

class TestUSGitHubFiatFetcher(unittest.TestCase):

    def test_parse_empty_payload(self):
        self.assertEqual(parse_github_usd_issues({}), [])

    def test_parse_simple_valid(self):
        payload = {"items": [{"title": "Bug fix", "state": "open", "html_url": "https://github.com/a/b/issues/1"}]}
        items = parse_github_usd_issues(payload)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Bug fix")

    def test_parse_exclude_crypto(self):
        payload = {"items": [{"title": "Bounty for Solana", "body": "crypto", "state": "open", "html_url": "https://github.com/a/b/issues/1"}]}
        items = parse_github_usd_issues(payload, exclude_crypto=True)
        self.assertEqual(len(items), 0)

    def test_parse_budget_extraction_prefix(self):
        payload = {"items": [{"title": "Fix for $500", "state": "open", "html_url": "https://github.com/a/b/issues/1"}]}
        items = parse_github_usd_issues(payload)
        self.assertEqual(items[0].budget_hint, "$500")

    def test_parse_budget_extraction_suffix(self):
        payload = {"items": [{"title": "Task for 1000 USD", "state": "open", "html_url": "https://github.com/a/b/issues/1"}]}
        items = parse_github_usd_issues(payload)
        self.assertEqual(items[0].budget_hint, "$1,000")

    def test_parse_ignore_closed_issues(self):
        payload = {"items": [{"title": "Old", "state": "closed", "html_url": "https://github.com/a/b/issues/1"}]}
        items = parse_github_usd_issues(payload)
        self.assertEqual(len(items), 0)

    def test_parse_ignore_pr(self):
        payload = {"items": [{"title": "PR", "state": "open", "pull_request": {}, "html_url": "https://github.com/a/b/pull/1"}]}
        items = parse_github_usd_issues(payload)
        self.assertEqual(len(items), 0)

    def test_parse_max_age(self):
        old_date = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        payload = {"items": [{"title": "Old", "state": "open", "created_at": old_date, "html_url": "https://github.com/a/b/issues/1"}]}
        items = parse_github_usd_issues(payload, max_age_hours=100)
        self.assertEqual(len(items), 0)

    def test_parse_deduplication(self):
        item = {"title": "Dup", "state": "open", "html_url": "https://github.com/a/b/issues/1"}
        payload = {"items": [item, item]}
        items = parse_github_usd_issues(payload)
        self.assertEqual(len(items), 1)

    def test_parse_multiple_labels(self):
        payload = {"items": [{"title": "T", "state": "open", "labels": [{"name": "bug"}, "urgent"], "html_url": "https://github.com/a/b/issues/1"}]}
        items = parse_github_usd_issues(payload)
        self.assertIn("bug", items[0].tags)
        self.assertIn("urgent", items[0].tags)

    def test_fetcher_init(self):
        fetcher = USGitHubFiatFetcher(token="test")
        self.assertEqual(fetcher._token, "test")

    @patch("us_github_fiat_fetcher.USGitHubFiatFetcher._fetch_query_sync")
    def test_fetcher_rate_limit_403(self, mock_sync):
        mock_sync.side_effect = _GitHubRateLimitError("403")
        fetcher = USGitHubFiatFetcher()
        import asyncio
        res = asyncio.run(fetcher.fetch())
        self.assertIn("403", res.error)

    @patch("us_github_fiat_fetcher.USGitHubFiatFetcher._fetch_query_sync")
    def test_fetcher_rate_limit_429(self, mock_sync):
        mock_sync.side_effect = _GitHubRateLimitError("429")
        fetcher = USGitHubFiatFetcher()
        import asyncio
        res = asyncio.run(fetcher.fetch())
        self.assertIn("429", res.error)

    @patch("us_github_fiat_fetcher.USGitHubFiatFetcher._fetch_query_sync")
    def test_fetcher_success(self, mock_sync):
        mock_sync.return_value = {"items": [{"title": "Task", "state": "open", "html_url": "https://github.com/a/b/issues/1"}]}
        fetcher = USGitHubFiatFetcher()
        import asyncio
        res = asyncio.run(fetcher.fetch(limit=1))
        self.assertEqual(len(res.items), 1)

    def test_fetcher_no_token_limit(self):
        fetcher = USGitHubFiatFetcher(token="", max_unauth_queries=1)
        import asyncio
        with patch("us_github_fiat_fetcher.USGitHubFiatFetcher._fetch_query_sync", return_value={"items": []}) as mock_sync:
            asyncio.run(fetcher.fetch())
            self.assertEqual(mock_sync.call_count, 1)

if __name__ == "__main__":
    unittest.main()