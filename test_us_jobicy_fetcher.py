import asyncio
import json
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock

from us_jobicy_fetcher import (
    _strip_html,
    is_jobicy_geo_eligible,
    parse_jobicy_payload,
    USJobicyFetcher,
)
from contracts import SOURCE_RSS

class TestUSJobicyFetcher(unittest.TestCase):

    def test_is_jobicy_geo_eligible_worldwide(self):
        self.assertTrue(is_jobicy_geo_eligible("Worldwide"))
        self.assertTrue(is_jobicy_geo_eligible("100% Worldwide"))

    def test_is_jobicy_geo_eligible_anywhere(self):
        self.assertTrue(is_jobicy_geo_eligible("Anywhere"))

    def test_is_jobicy_geo_eligible_global(self):
        self.assertTrue(is_jobicy_geo_eligible("Global Remote"))

    def test_is_jobicy_geo_eligible_international(self):
        self.assertTrue(is_jobicy_geo_eligible("International"))

    def test_is_jobicy_geo_eligible_empty(self):
        self.assertTrue(is_jobicy_geo_eligible(""))
        self.assertTrue(is_jobicy_geo_eligible(None))

    def test_is_jobicy_geo_eligible_usa_only(self):
        self.assertFalse(is_jobicy_geo_eligible("USA Only"))
        self.assertFalse(is_jobicy_geo_eligible("United States Only"))

    def test_is_jobicy_geo_eligible_us_only(self):
        self.assertFalse(is_jobicy_geo_eligible("US Only"))

    def test_is_jobicy_geo_eligible_uk_only(self):
        self.assertFalse(is_jobicy_geo_eligible("UK Only"))

    def test_is_jobicy_geo_eligible_other_region(self):
        self.assertTrue(is_jobicy_geo_eligible("Europe, Africa, Asia"))
        self.assertFalse(is_jobicy_geo_eligible("Canada Only"))
        self.assertFalse(is_jobicy_geo_eligible("Europe Only"))

    def test_parse_jobicy_payload_empty_and_invalid(self):
        self.assertEqual(parse_jobicy_payload({}), [])
        self.assertEqual(parse_jobicy_payload({"jobs": "not-a-list"}), [])

    def test_parse_jobicy_payload_limit(self):
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        data = {
            "jobs": [
                {"id": 1, "jobTitle": "Job 1", "pubDate": now_str, "jobGeo": "Worldwide"},
                {"id": 2, "jobTitle": "Job 2", "pubDate": now_str, "jobGeo": "Worldwide"},
            ]
        }
        items = parse_jobicy_payload(data, limit=1)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].external_id, "1")

    def test_parse_jobicy_payload_max_age_filter(self):
        now = datetime.now(timezone.utc)
        recent_str = now.strftime("%Y-%m-%d %H:%M:%S")
        old_str = (now - timedelta(hours=200)).strftime("%Y-%m-%d %H:%M:%S")
        data = {
            "jobs": [
                {"id": 1, "jobTitle": "Recent", "pubDate": recent_str, "jobGeo": "Worldwide"},
                {"id": 2, "jobTitle": "Old", "pubDate": old_str, "jobGeo": "Worldwide"},
            ]
        }
        items = parse_jobicy_payload(data, max_age_hours=168)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].external_id, "1")

    def test_parse_jobicy_payload_worldwide_filter(self):
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        data = {
            "jobs": [
                {"id": 1, "jobTitle": "Global", "pubDate": now_str, "jobGeo": "Worldwide"},
                {"id": 2, "jobTitle": "US Only", "pubDate": now_str, "jobGeo": "USA Only"},
            ]
        }
        items_ww = parse_jobicy_payload(data, worldwide_only=True)
        self.assertEqual(len(items_ww), 1)
        self.assertEqual(items_ww[0].external_id, "1")

        items_all = parse_jobicy_payload(data, worldwide_only=False)
        self.assertEqual(len(items_all), 2)

    def test_parse_jobicy_payload_salary_and_html_cleaning(self):
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        data = {
            "jobs": [
                {
                    "id": 10,
                    "jobTitle": "Dev",
                    "pubDate": now_str,
                    "jobGeo": "Worldwide",
                    "annualSalaryMin": 50000,
                    "annualSalaryMax": 80000,
                    "salaryCurrency": "USD",
                    "jobDescription": "<p>Hello <b>World</b></p>",
                    "companyName": "TechCorp",
                    "jobIndustry": ["Software"],
                    "url": "https://jobicy.com/job/10"
                }
            ]
        }
        items = parse_jobicy_payload(data)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item.budget_hint, "50000-80000 USD")
        self.assertEqual(item.text, "Hello World")
        self.assertEqual(item.author, "TechCorp")
        self.assertEqual(item.tags, ["Software"])
        self.assertEqual(item.url, "https://jobicy.com/job/10")

    def test_parse_jobicy_payload_invalid_pubdate(self):
        data = {
            "jobs": [
                {"id": 1, "jobTitle": "Bad Date", "pubDate": "invalid-date", "jobGeo": "Worldwide"}
            ]
        }
        items = parse_jobicy_payload(data)
        self.assertEqual(len(items), 0)

    @patch("urllib.request.urlopen")
    def test_us_jobicy_fetcher_fetch_success(self, mock_urlopen):
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        payload = {
            "jobs": [
                {"id": 1, "jobTitle": "Fetched Job", "pubDate": now_str, "jobGeo": "Worldwide"}
            ]
        }
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.read.return_value = json.dumps(payload).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_response

        fetcher = USJobicyFetcher()
        result = asyncio.run(fetcher.fetch())
        self.assertEqual(result.source_type, SOURCE_RSS)
        self.assertEqual(result.target, "us_jobicy")
        self.assertFalse(result.error)
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0].title, "Fetched Job")

    @patch("urllib.request.urlopen")
    def test_us_jobicy_fetcher_fetch_http_error(self, mock_urlopen):
        mock_response = MagicMock()
        mock_response.status = 500
        mock_urlopen.return_value.__enter__.return_value = mock_response

        fetcher = USJobicyFetcher()
        result = asyncio.run(fetcher.fetch())
        self.assertEqual(result.items, [])
        self.assertIsNotNone(result.error)
        self.assertIn("HTTP 500", result.error)

    @patch("urllib.request.urlopen")
    def test_us_jobicy_fetcher_fetch_exception(self, mock_urlopen):
        mock_urlopen.side_effect = Exception("Network unreachable")

        fetcher = USJobicyFetcher()
        result = asyncio.run(fetcher.fetch())
        self.assertEqual(result.items, [])
        self.assertIsNotNone(result.error)
        self.assertIn("Network unreachable", result.error)

if __name__ == "__main__":
    unittest.main()
