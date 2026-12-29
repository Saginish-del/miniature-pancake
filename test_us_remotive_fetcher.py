from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta
import unittest
from unittest.mock import patch, MagicMock

from us_remotive_fetcher import (
    is_location_worldwide_eligible,
    strip_html_and_decode,
    extract_contact_from_text,
    parse_remotive_payload,
    USRemotiveFetcher,
)


class TestUSRemotiveFetcher(unittest.TestCase):
    def test_is_location_worldwide_eligible_empty(self):
        self.assertTrue(is_location_worldwide_eligible(""))
        self.assertTrue(is_location_worldwide_eligible("   "))

    def test_is_location_worldwide_eligible_worldwide(self):
        self.assertTrue(is_location_worldwide_eligible("Worldwide"))
        self.assertTrue(is_location_worldwide_eligible("Anywhere, Remote"))
        self.assertTrue(is_location_worldwide_eligible("EMEA or APAC"))

    def test_is_location_worldwide_eligible_us_only(self):
        self.assertFalse(is_location_worldwide_eligible("US"))
        self.assertFalse(is_location_worldwide_eligible("USA Only"))
        self.assertFalse(is_location_worldwide_eligible("United States"))
        self.assertFalse(is_location_worldwide_eligible("Must be based in US"))

    def test_is_location_worldwide_eligible_exclusive_country(self):
        self.assertFalse(is_location_worldwide_eligible("UK Only"))
        self.assertTrue(is_location_worldwide_eligible("UK or Worldwide"))

    def test_strip_html_and_decode_basic(self):
        html_str = "<p>Hello <b>World</b>&amp;co</p>"
        self.assertEqual(strip_html_and_decode(html_str), "Hello World &co")

    def test_strip_html_and_decode_empty(self):
        self.assertEqual(strip_html_and_decode(""), "")
        self.assertEqual(strip_html_and_decode(None), "")

    def test_extract_contact_from_text_email(self):
        text = "Contact us at support@example.com for info."
        self.assertEqual(extract_contact_from_text(text, "http://default.com"), "support@example.com")

    def test_extract_contact_from_text_telegram(self):
        text = "Message https://t.me/remotivebot or apply."
        self.assertEqual(extract_contact_from_text(text, "http://default.com"), "https://t.me/remotivebot")

    def test_extract_contact_from_text_url(self):
        text = "Apply at https://example.com/apply now."
        self.assertEqual(extract_contact_from_text(text, "http://default.com"), "https://example.com/apply")

    def test_extract_contact_from_text_default(self):
        text = "No contact info inside."
        self.assertEqual(extract_contact_from_text(text, "http://default.com"), "http://default.com")
        self.assertEqual(extract_contact_from_text("", ""), "не указан")

    def test_parse_remotive_payload_basic(self):
        now_iso = datetime.now(timezone.utc).isoformat()
        payload = {
            "jobs": [
                {
                    "id": 123,
                    "title": "Python Developer",
                    "company_name": "Acme Corp",
                    "url": "https://remotive.com/job/123",
                    "category": "Software Development",
                    "tags": ["python", "backend"],
                    "job_type": "Full Time",
                    "candidate_required_location": "Worldwide",
                    "salary": "$100k - $120k",
                    "description": "<p>Looking for python dev with crypto knowledge.</p>",
                    "publication_date": now_iso,
                }
            ]
        }
        items = parse_remotive_payload(payload, limit=10, max_age_hours=24, worldwide_only=True)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item.external_id, "remotive:123")
        self.assertEqual(item.title, "Acme Corp: Python Developer")
        self.assertEqual(item.budget_hint, "$100k - $120k")
        self.assertTrue(item.is_crypto_hint)
        self.assertIn("us_usd_source", item.tags)

    def test_parse_remotive_payload_worldwide_filter(self):
        payload = {
            "jobs": [
                {
                    "id": 1,
                    "title": "US Job",
                    "candidate_required_location": "US Only",
                    "publication_date": datetime.now(timezone.utc).isoformat(),
                },
                {
                    "id": 2,
                    "title": "Global Job",
                    "candidate_required_location": "Worldwide",
                    "publication_date": datetime.now(timezone.utc).isoformat(),
                },
            ]
        }
        items_worldwide = parse_remotive_payload(payload, worldwide_only=True)
        self.assertEqual(len(items_worldwide), 1)
        self.assertEqual(items_worldwide[0].external_id, "remotive:2")

        items_all = parse_remotive_payload(payload, worldwide_only=False)
        self.assertEqual(len(items_all), 2)

    def test_parse_remotive_payload_age_filter(self):
        old_date = (datetime.now(timezone.utc) - timedelta(hours=200)).isoformat()
        payload = {
            "jobs": [
                {
                    "id": 99,
                    "title": "Old Job",
                    "candidate_required_location": "Worldwide",
                    "publication_date": old_date,
                }
            ]
        }
        items = parse_remotive_payload(payload, max_age_hours=168, worldwide_only=True)
        self.assertEqual(len(items), 0)

    def test_parse_remotive_payload_malformed_input(self):
        self.assertEqual(parse_remotive_payload(None), [])
        self.assertEqual(parse_remotive_payload("not a dict"), [])
        self.assertEqual(parse_remotive_payload({"jobs": "not a list"}), [])
        self.assertEqual(parse_remotive_payload({"jobs": [{"missing_id": True}]}), [])

    def test_us_remotive_fetcher_fetch_success(self):
        fetcher = USRemotiveFetcher()
        mock_items = [MagicMock()]
        with patch.object(fetcher, "_fetch_sync", return_value=mock_items) as mock_sync:
            result = asyncio.run(fetcher.fetch(category="software-dev"))
            self.assertEqual(result.items, mock_items)
            self.assertEqual(result.error, "")
            mock_sync.assert_called_once()

    def test_us_remotive_fetcher_fetch_error(self):
        fetcher = USRemotiveFetcher()
        with patch.object(fetcher, "_fetch_sync", side_effect=Exception("Network error")) as mock_sync:
            result = asyncio.run(fetcher.fetch())
            self.assertEqual(result.items, [])
            self.assertIn("Network error", result.error)
            mock_sync.assert_called_once()


if __name__ == "__main__":
    unittest.main()
