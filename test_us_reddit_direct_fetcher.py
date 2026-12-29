import unittest
from unittest.mock import patch
import asyncio
import urllib.error

from us_reddit_direct_fetcher import USRedditDirectFetcher

class TestUSRedditDirectFetcher(unittest.TestCase):

    def setUp(self):
        self.fetcher = USRedditDirectFetcher()

    def test_parse_reddit_us_json_valid_hiring(self):
        data = {"data": {"children": [{"data": {"id": "abc123", "title": "[Hiring] Python Developer needed", "selftext": "Looking for a developer, budget is $100/hr", "permalink": "/r/forhire/comments/abc123/python_developer/", "author": "test_user", "created_utc": 1600000000}}]}}
        items = self.fetcher.parse_reddit_us_json(data, "forhire")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].budget_hint, "$100.0")

    def test_parse_reddit_us_json_missing_hiring(self):
        data = {"data": {"children": [{"data": {"id": "abc124", "title": "Python Developer needed", "selftext": "Looking for a developer"}}]}}
        items = self.fetcher.parse_reddit_us_json(data, "forhire")
        self.assertEqual(len(items), 0)

    def test_parse_reddit_us_json_for_hire_rejected(self):
        data = {"data": {"children": [{"data": {"id": "abc125", "title": "[For Hire] Python Developer available", "selftext": "I am looking for work"}}]}}
        items = self.fetcher.parse_reddit_us_json(data, "forhire")
        self.assertEqual(len(items), 0)

    def test_parse_reddit_us_json_offer_rejected(self):
        data = {"data": {"children": [{"data": {"id": "abc126", "title": "[Offer] Web design services", "selftext": "I offer web design"}}]}}
        items = self.fetcher.parse_reddit_us_json(data, "forhire")
        self.assertEqual(len(items), 0)

    def test_parse_reddit_us_json_task_rejected(self):
        data = {"data": {"children": [{"data": {"id": "abc127", "title": "[Task] Quick script", "selftext": "Hiring for a quick task"}}]}}
        items = self.fetcher.parse_reddit_us_json(data, "forhire")
        self.assertEqual(len(items), 0)

    def test_parse_reddit_us_json_crypto_without_usd(self):
        data = {"data": {"children": [{"data": {"id": "abc128", "title": "[Hiring] Crypto developer", "selftext": "Pay in Bitcoin only"}}]}}
        items = self.fetcher.parse_reddit_us_json(data, "forhire")
        self.assertEqual(len(items), 0)

    def test_parse_reddit_us_json_crypto_with_usd(self):
        data = {"data": {"children": [{"data": {"id": "abc129", "title": "[Hiring] Crypto developer", "selftext": "Pay in crypto, USD equivalent $150"}}]}}
        items = self.fetcher.parse_reddit_us_json(data, "forhire")
        self.assertEqual(len(items), 1)

    def test_parse_reddit_us_json_author_unknown(self):
        data = {"data": {"children": [{"data": {"id": "abc130", "title": "[Hiring] Role", "selftext": "Details"}}]}}
        items = self.fetcher.parse_reddit_us_json(data, "forhire")
        self.assertEqual(items[0].author, "u/unknown")

    def test_parse_reddit_us_json_budget_valid(self):
        data = {"data": {"children": [{"data": {"id": "abc131", "title": "[Hiring] Role", "selftext": "Budget is $50"}}]}}
        items = self.fetcher.parse_reddit_us_json(data, "forhire")
        self.assertEqual(items[0].budget_hint, "$50.0")

    def test_parse_reddit_us_json_budget_too_low(self):
        data = {"data": {"children": [{"data": {"id": "abc132", "title": "[Hiring] Role", "selftext": "Budget is $5"}}]}}
        items = self.fetcher.parse_reddit_us_json(data, "forhire")
        self.assertEqual(items[0].budget_hint, "")

    def test_parse_reddit_us_atom_valid(self):
        xml_text = '<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>[Hiring] Atom Post</title><content>Content text with $200 budget</content><id>https://reddit.com/r/forhire/comments/xyz789/atom_post/</id><link href="https://reddit.com/r/forhire/comments/xyz789/atom_post/"/><published>2023-01-01T00:00:00Z</published></entry></feed>'
        items = self.fetcher.parse_reddit_us_atom(xml_text, "forhire")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].external_id, "atom_post")

    def test_parse_reddit_us_atom_invalid_xml(self):
        items = self.fetcher.parse_reddit_us_atom("invalid", "forhire")
        self.assertEqual(len(items), 0)

    def test_extract_budget_variations(self):
        self.assertEqual(self.fetcher._extract_budget("Earn $30/hr working here"), "$30.0")
        self.assertEqual(self.fetcher._extract_budget("Budget: $500 total"), "$500.0")
        self.assertEqual(self.fetcher._extract_budget("No budget"), "")

    @patch('us_reddit_direct_fetcher.USRedditDirectFetcher._fetch_url')
    def test_fetch_subreddit_http_403_429(self, mock_fetch):
        mock_fetch.side_effect = urllib.error.HTTPError(url="", code=403, msg="Forbidden", hdrs=None, fp=None)
        res = asyncio.run(self.fetcher.fetch_subreddit("forhire"))
        self.assertEqual(res.error, "HTTP 403/429 rate-limited")

    @patch('us_reddit_direct_fetcher.USRedditDirectFetcher._fetch_url')
    def test_fetch_subreddit_generic_exception(self, mock_fetch):
        mock_fetch.side_effect = Exception("Network error")
        res = asyncio.run(self.fetcher.fetch_subreddit("forhire"))
        self.assertEqual(res.error, "Network error")

    @patch('us_reddit_direct_fetcher.USRedditDirectFetcher.fetch_subreddit')
    def test_fetch_all(self, mock_fetch_sub):
        from us_reddit_direct_fetcher import US_FREELANCE_SUBREDDITS
        asyncio.run(self.fetcher.fetch_all())
        self.assertEqual(mock_fetch_sub.call_count, len(US_FREELANCE_SUBREDDITS))

if __name__ == '__main__':
    unittest.main()