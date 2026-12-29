import unittest
from unittest.mock import MagicMock, patch
from datetime import datetime, timedelta, timezone
import urllib.error
from us_himalayas_fetcher import (
    is_himalayas_location_eligible,
    _parse_pub_date,
    _format_budget_hint,
    parse_himalayas_payload,
    USHimalayasFetcher
)

class TestHimalayasFetcher(unittest.TestCase):

    def test_location_eligibility(self):
        self.assertTrue(is_himalayas_location_eligible([]))
        self.assertTrue(is_himalayas_location_eligible(["Worldwide"]))
        self.assertTrue(is_himalayas_location_eligible(["Asia", "United States"]))
        self.assertFalse(is_himalayas_location_eligible(["United States"]))
        self.assertFalse(is_himalayas_location_eligible(["U.S. Only"]))
        self.assertFalse(is_himalayas_location_eligible(["Must reside in USA"]))

    def test_parse_pub_date(self):
        # Integer timestamp
        self.assertIsNotNone(_parse_pub_date(1672531200))
        # ISO string
        self.assertEqual(_parse_pub_date("2023-01-01T00:00:00Z").year, 2023)
        # None / Empty
        self.assertIsNone(_parse_pub_date(None))
        self.assertIsNone(_parse_pub_date(""))

    def test_format_budget_hint(self):
        self.assertEqual(_format_budget_hint(75000, 100000, "USD", "yearly"), "$75k-$100k USD")
        self.assertEqual(_format_budget_hint(50, 60, "USD", "hourly"), "$50-$60/hr USD")
        self.assertEqual(_format_budget_hint(None, None, "EUR", None), "")

    def test_parse_payload_filtering(self):
        payload = {
            "jobs": [
                {
                    "title": "Developer",
                    "locationRestrictions": ["United States"],
                    "currency": "USD",
                    "pubDate": datetime.now(timezone.utc).isoformat()
                },
                {
                    "title": "Global Dev",
                    "locationRestrictions": ["Worldwide"],
                    "currency": "USD",
                    "pubDate": datetime.now(timezone.utc).isoformat()
                }
            ]
        }
        # Test worldwide_only filter
        items = parse_himalayas_payload(payload, worldwide_only=True)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Global Dev")

    def test_parse_usd_only_filter(self):
        payload = {
            "jobs": [
                {"title": "EUR Job", "currency": "EUR", "pubDate": datetime.now(timezone.utc).isoformat()}
            ]
        }
        items = parse_himalayas_payload(payload, usd_only=True)
        self.assertEqual(len(items), 0)

    @patch("urllib.request.urlopen")
    def test_fetcher_success(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b'{"jobs": []}'
        mock_resp.status = 200
        mock_urlopen.return_value.__enter__.return_value = mock_resp

        fetcher = USHimalayasFetcher()
        import asyncio
        result = asyncio.run(fetcher.fetch())
        self.assertEqual(result.items, [])
        self.assertEqual(result.error, "")

    @patch("urllib.request.urlopen")
    def test_fetcher_network_error(self, mock_urlopen):
        mock_urlopen.side_effect = urllib.error.URLError("Connection failed")
        fetcher = USHimalayasFetcher()
        import asyncio
        result = asyncio.run(fetcher.fetch())
        self.assertIn("Himalayas network error", result.error)

    def test_date_cutoff(self):
        payload = {
            "jobs": [
                {"title": "Old Job", "pubDate": (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()}
            ]
        }
        # 168 hours = 7 days
        items = parse_himalayas_payload(payload, max_age_hours=168)
        self.assertEqual(len(items), 0)

if __name__ == "__main__":
    unittest.main()
