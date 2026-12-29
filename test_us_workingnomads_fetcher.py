from __future__ import annotations

import asyncio
import json
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, patch

from us_workingnomads_fetcher import (
    _clean_text,
    _strip_html,
    _parse_pub_date,
    is_workingnomads_location_eligible,
    parse_workingnomads_payload,
    USWorkingNomadsFetcher,
)


class TestUSWorkingNomadsFetcher(unittest.TestCase):
    def test_clean_text_basic(self):
        self.assertEqual(_clean_text("  hello   world  "), "hello world")
        self.assertEqual(_clean_text("foo&amp;bar"), "foo&bar")
        self.assertEqual(_clean_text(None), "")

    def test_strip_html(self):
        html_snippet = "<p>Hello <b>World</b></p><br/><div>New line</div>"
        cleaned = _strip_html(html_snippet)
        self.assertIn("Hello World", cleaned)
        self.assertIn("New line", cleaned)
        self.assertEqual(_strip_html(None), "")

    def test_parse_pub_date_valid_iso(self):
        dt, iso = _parse_pub_date("2023-05-01T12:00:00Z")
        self.assertIsNotNone(dt)
        self.assertTrue(iso.startswith("2023-05-01"))

    def test_parse_pub_date_rfc(self):
        dt, iso = _parse_pub_date("Mon, 01 May 2023 12:00:00 GMT")
        self.assertIsNotNone(dt)
        self.assertTrue(iso.startswith("2023-05-01"))

    def test_parse_pub_date_invalid(self):
        dt, raw = _parse_pub_date("not-a-date")
        self.assertIsNone(dt)
        self.assertEqual(raw, "not-a-date")
        dt2, raw2 = _parse_pub_date("")
        self.assertIsNone(dt2)
        self.assertEqual(raw2, "")

    def test_is_workingnomads_location_eligible_worldwide(self):
        self.assertTrue(is_workingnomads_location_eligible("Anywhere"))
        self.assertTrue(is_workingnomads_location_eligible("Worldwide"))
        self.assertTrue(is_workingnomads_location_eligible("APAC"))
        self.assertTrue(is_workingnomads_location_eligible("Remote Only"))
        self.assertTrue(is_workingnomads_location_eligible(""))

    def test_is_workingnomads_location_eligible_restricted(self):
        self.assertFalse(is_workingnomads_location_eligible("United States"))
        self.assertFalse(is_workingnomads_location_eligible("US Only"))
        self.assertFalse(is_workingnomads_location_eligible("Germany"))
        self.assertFalse(is_workingnomads_location_eligible("United Kingdom"))

    def test_parse_workingnomads_payload_basic(self):
        now_str = datetime.now(timezone.utc).isoformat()
        data = [
            {
                "title": "Python Developer",
                "url": "https://workingnomads.com/jobs/1",
                "location": "Worldwide",
                "company_name": "Acme Corp",
                "category_name": "Development",
                "description": "Great python job",
                "pub_date": now_str,
                "tags": ["python", "backend"],
            }
        ]
        items = parse_workingnomads_payload(data, worldwide_only=True, exclude_crypto=True)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Python Developer")
        self.assertEqual(items[0].author, "Acme Corp")
        self.assertEqual(items[0].tags, ["python", "backend"])

    def test_parse_workingnomads_payload_comma_tags(self):
        now_str = datetime.now(timezone.utc).isoformat()
        data = [
            {
                "title": "DevOps Engineer",
                "url": "https://workingnomads.com/jobs/2",
                "location": "Anywhere",
                "company_name": "CloudCo",
                "description": "Kubernetes and AWS",
                "pub_date": now_str,
                "tags": "devops, aws, kubernetes",
            }
        ]
        items = parse_workingnomads_payload(data, worldwide_only=True)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].tags, ["devops", "aws", "kubernetes"])

    def test_parse_workingnomads_payload_crypto_excluded(self):
        now_str = datetime.now(timezone.utc).isoformat()
        data = [
            {
                "title": "Solidity Smart Contract Developer",
                "url": "https://workingnomads.com/jobs/crypto1",
                "location": "Worldwide",
                "company_name": "CryptoInc",
                "description": "Build decentralized apps with web3",
                "pub_date": now_str,
                "tags": ["solidity", "web3"],
            },
            {
                "title": "Frontend Engineer",
                "url": "https://workingnomads.com/jobs/fe1",
                "location": "Worldwide",
                "company_name": "WebCo",
                "description": "React and TypeScript",
                "pub_date": now_str,
                "tags": ["react"],
            },
        ]
        items = parse_workingnomads_payload(data, exclude_crypto=True)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Frontend Engineer")

    def test_parse_workingnomads_payload_max_age_filter(self):
        old_dt = datetime.now(timezone.utc) - timedelta(hours=200)
        old_str = old_dt.isoformat()
        data = [
            {
                "title": "Old Job",
                "url": "https://workingnomads.com/jobs/old",
                "location": "Worldwide",
                "pub_date": old_str,
            }
        ]
        items = parse_workingnomads_payload(data, max_age_hours=168)
        self.assertEqual(len(items), 0)

    def test_parse_workingnomads_payload_limit(self):
        now_str = datetime.now(timezone.utc).isoformat()
        data = [
            {
                "title": f"Job {i}",
                "url": f"https://workingnomads.com/jobs/{i}",
                "location": "Worldwide",
                "pub_date": now_str,
            }
            for i in range(10)
        ]
        items = parse_workingnomads_payload(data, limit=3)
        self.assertEqual(len(items), 3)

    def test_parse_workingnomads_payload_location_filtered(self):
        now_str = datetime.now(timezone.utc).isoformat()
        data = [
            {
                "title": "US Only Job",
                "url": "https://workingnomads.com/jobs/us",
                "location": "United States Only",
                "pub_date": now_str,
            }
        ]
        items = parse_workingnomads_payload(data, worldwide_only=True)
        self.assertEqual(len(items), 0)

        items_no_filter = parse_workingnomads_payload(data, worldwide_only=False)
        self.assertEqual(len(items_no_filter), 1)

    def test_fetcher_success_mocked(self):
        now_str = datetime.now(timezone.utc).isoformat()
        payload = [
            {
                "title": "Python Remote",
                "url": "https://workingnomads.com/jobs/fetch1",
                "location": "Worldwide",
                "pub_date": now_str,
            }
        ]
        payload_bytes = json.dumps(payload).encode("utf-8")

        fetcher = USWorkingNomadsFetcher()
        with patch.object(USWorkingNomadsFetcher, "_download_json_bytes", new_callable=AsyncMock) as mock_dl:
            mock_dl.return_value = payload_bytes
            result = asyncio.run(fetcher.fetch())
            self.assertEqual(result.error, "")
            self.assertEqual(len(result.items), 1)
            self.assertEqual(result.items[0].title, "Python Remote")

    def test_fetcher_error_mocked(self):
        fetcher = USWorkingNomadsFetcher()
        with patch.object(USWorkingNomadsFetcher, "_download_json_bytes", new_callable=AsyncMock) as mock_dl:
            mock_dl.side_effect = RuntimeError("Network down")
            result = asyncio.run(fetcher.fetch())
            self.assertIn("Network down", result.error)
            self.assertEqual(len(result.items), 0)

    def test_fetcher_unexpected_json_root(self):
        fetcher = USWorkingNomadsFetcher()
        with patch.object(USWorkingNomadsFetcher, "_download_json_bytes", new_callable=AsyncMock) as mock_dl:
            mock_dl.return_value = b'{"not": "a list"}'
            result = asyncio.run(fetcher.fetch())
            self.assertIn("Unexpected JSON root type", result.error)
            self.assertEqual(len(result.items), 0)
