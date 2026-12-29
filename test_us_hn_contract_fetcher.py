import unittest
from unittest.mock import patch, MagicMock
import asyncio
from datetime import datetime, timezone

from us_hn_contract_fetcher import (
    parse_hn_us_hits,
    USHNContractFetcher,
    SOURCE_KEY
)

class TestUSHNContractFetcher(unittest.TestCase):

    def setUp(self):
        self.now = datetime.now(tz=timezone.utc).timestamp()

    def test_parse_hn_us_hits_empty(self):
        results = parse_hn_us_hits([])
        self.assertEqual(len(results), 0)

    def test_parse_hn_us_hits_seeking_freelancer_accepted(self):
        hit = {
            "objectID": "123",
            "comment_text": "We are seeking a freelancer for a remote Python project. Paid in USD.",
            "story_title": "Ask HN: Who is hiring?"
        }
        results = parse_hn_us_hits([hit])
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].flair, "SEEKING FREELANCER")

    def test_parse_hn_us_hits_seeking_work_rejected(self):
        hit = {
            "objectID": "124",
            "comment_text": "I am a senior developer seeking work, available for hire.",
            "story_title": "Ask HN: Who is hiring?"
        }
        results = parse_hn_us_hits([hit])
        self.assertEqual(len(results), 0)

    def test_parse_hn_us_hits_crypto_only_rejected(self):
        hit = {
            "objectID": "125",
            "comment_text": "Hiring developer for Web3 project. Payment in ETH/USDT only.",
            "story_title": "Ask HN: Who is hiring?"
        }
        results = parse_hn_us_hits([hit])
        self.assertEqual(len(results), 0)

    def test_parse_hn_us_hits_us_only_rejected(self):
        hit = {
            "objectID": "126",
            "comment_text": "Looking for a remote contractor. Must be US citizen only.",
            "story_title": "Ask HN: Who is hiring?"
        }
        results = parse_hn_us_hits([hit])
        self.assertEqual(len(results), 0)

    def test_parse_hn_us_hits_email_extraction(self):
        hit = {
            "objectID": "127",
            "comment_text": "Seeking freelancer, contact me at dev [at] realdomain [dot] com.",
            "story_title": "Ask HN: Who is hiring?"
        }
        results = parse_hn_us_hits([hit])
        self.assertEqual(results[0].contact, "dev@realdomain.com")

    def test_parse_hn_us_hits_usd_budget_extraction(self):
        hit = {
            "objectID": "128",
            "comment_text": "Hiring freelancer, paying $150/hr for remote work.",
            "story_title": "Ask HN: Who is hiring?"
        }
        results = parse_hn_us_hits([hit])
        self.assertEqual(results[0].budget_hint, "$150/hr")

    def test_parse_hn_us_hits_location_extraction(self):
        hit = {
            "objectID": "129",
            "comment_text": "Hiring remote contractor, based in San Francisco (PST).",
            "story_title": "Ask HN: Who is hiring?"
        }
        results = parse_hn_us_hits([hit])
        self.assertIn("San Francisco (PST)", results[0].text)

    def test_parse_hn_us_hits_stack_tags(self):
        hit = {
            "objectID": "130",
            "comment_text": "Seeking freelancer for Python and Django development.",
            "story_title": "Ask HN: Who is hiring?"
        }
        results = parse_hn_us_hits([hit])
        self.assertIn("python", results[0].tags)
        self.assertIn("django", results[0].tags)

    def test_parse_hn_us_hits_limit_enforced(self):
        hits = [{"objectID": str(i), "comment_text": "Seeking freelancer remote", "story_title": "Hiring"} for i in range(5)]
        results = parse_hn_us_hits(hits, limit=2)
        self.assertEqual(len(results), 2)

    def test_parse_hn_us_hits_age_filtering(self):
        hit = {
            "objectID": "131",
            "comment_text": "Seeking freelancer remote",
            "story_title": "Hiring",
            "created_at_i": self.now - 200000
        }
        results = parse_hn_us_hits([hit], max_age_hours=24)
        self.assertEqual(len(results), 0)

    def test_parse_hn_us_hits_html_cleaning(self):
        hit = {
            "objectID": "132",
            "comment_text": "<p>Seeking <i>freelancer</i> for remote work</p><a href=\"http://test.com\">Link</a>",
            "story_title": "Hiring"
        }
        results = parse_hn_us_hits([hit])
        self.assertNotIn("<p>", results[0].text)
        self.assertIn("Seeking freelancer for remote work", results[0].text)

    def test_parse_hn_us_hits_global_remote_override(self):
        hit = {
            "objectID": "133",
            "comment_text": "We are seeking a freelancer. Must be US only, but we are a global remote team, international contractors welcome.",
            "story_title": "Ask HN: Who is hiring?"
        }
        results = parse_hn_us_hits([hit])
        self.assertEqual(len(results), 1)

    @patch("asyncio.to_thread")
    @patch("urllib.request.urlopen")
    def test_fetch_mocked_success(self, mock_urlopen, mock_thread):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b'{"hits": [{"objectID": "1", "comment_text": "Seeking freelancer remote"}]}'
        mock_resp.__enter__.return_value = mock_resp
        mock_thread.return_value = {"hits": [{"objectID": "1", "comment_text": "Seeking freelancer remote"}]}

        fetcher = USHNContractFetcher()
        result = asyncio.run(fetcher.fetch())
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.target, SOURCE_KEY)

    @patch("asyncio.to_thread")
    def test_fetch_mocked_failure(self, mock_thread):
        mock_thread.side_effect = Exception("Connection error")
        fetcher = USHNContractFetcher()
        result = asyncio.run(fetcher.fetch())
        self.assertTrue(result.error)
        self.assertEqual(len(result.items), 0)

if __name__ == "__main__":
    unittest.main()
