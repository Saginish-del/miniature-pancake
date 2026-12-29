import unittest
from unittest.mock import MagicMock, patch, AsyncMock
import asyncio
from us_remoteok_fetcher import (
    is_remoteok_location_eligible,
    _format_remoteok_budget,
    parse_remoteok_payload,
    USRemoteOKFetcher
)

class TestUSRemoteOKFetcher(unittest.IsolatedAsyncioTestCase):

    def test_location_eligibility(self):
        self.assertTrue(is_remoteok_location_eligible(""))
        self.assertTrue(is_remoteok_location_eligible("Worldwide"))
        self.assertTrue(is_remoteok_location_eligible("Anywhere"))
        self.assertFalse(is_remoteok_location_eligible("US Only"))
        self.assertFalse(is_remoteok_location_eligible("USA"))
        self.assertFalse(is_remoteok_location_eligible("United States"))
        self.assertFalse(is_remoteok_location_eligible("Remote, CA"))
        self.assertTrue(is_remoteok_location_eligible("Remote"))

    def test_budget_formatting(self):
        self.assertEqual(_format_remoteok_budget(100000, 120000), "$100,000 - $120,000 USD/yr")
        self.assertEqual(_format_remoteok_budget(50, 50), "$50 USD/hr")
        self.assertEqual(_format_remoteok_budget(None, None), "")
        self.assertEqual(_format_remoteok_budget(1000, None), "From $1,000 USD/yr")
        self.assertEqual(_format_remoteok_budget(None, 2000), "Up to $2,000 USD/yr")

    def test_parse_header_skip(self):
        # Entry 0 is assumed to be metadata/legal
        payload = [{"legal": "info"}, {"position": "Dev", "company": "A"}]
        items = parse_remoteok_payload(payload)
        self.assertEqual(len(items), 1)

    def test_crypto_filtering_tags(self):
        payload = [{"position": "Dev", "tags": ["crypto"]}]
        items = parse_remoteok_payload(payload, exclude_crypto=True)
        self.assertEqual(len(items), 0)

    def test_crypto_filtering_position(self):
        payload = [{"position": "Blockchain Engineer", "tags": ["rust"]}]
        items = parse_remoteok_payload(payload, exclude_crypto=True)
        self.assertEqual(len(items), 0)

    def test_limit_constraint(self):
        payload = [{"position": f"Dev {i}"} for i in range(5)]
        items = parse_remoteok_payload(payload, limit=2)
        self.assertEqual(len(items), 2)

    def test_location_filtering(self):
        payload = [{"position": "Dev", "location": "US Only"}]
        items = parse_remoteok_payload(payload, worldwide_only=True)
        self.assertEqual(len(items), 0)

    async def test_fetch_success(self):
        mock_resp = b'[{"position": "Job", "company": "Corp"}]'
        with patch("urllib.request.urlopen") as mock_urlopen:
            cm = MagicMock()
            cm.read.return_value = mock_resp
            cm.__enter__.return_value = cm
            mock_urlopen.return_value = cm
            
            fetcher = USRemoteOKFetcher()
            result = await fetcher.fetch()
            self.assertEqual(len(result.items), 1)
            self.assertEqual(result.items[0].title, "Job at Corp")

    async def test_fetch_failure(self):
        with patch("urllib.request.urlopen", side_effect=Exception("Network error")):
            fetcher = USRemoteOKFetcher()
            result = await fetcher.fetch()
            self.assertTrue(result.error != "")
            self.assertEqual(len(result.items), 0)

    def test_item_data_extraction(self):
        payload = [{"position": "Eng", "company": "Co", "tags": ["python"], "url": "/jobs/1"}]
        items = parse_remoteok_payload(payload)
        self.assertEqual(items[0].title, "Eng at Co")
        self.assertEqual(items[0].url, "https://remoteok.com/jobs/1")
        self.assertIn("python", items[0].tags)

    def test_age_filtering(self):
        # epoch 1000 is very old
        payload = [{"position": "Old", "epoch": 1000}]
        items = parse_remoteok_payload(payload, max_age_hours=1)
        self.assertEqual(len(items), 0)

    def test_contract_detection(self):
        payload = [{"position": "Freelance Dev", "tags": []}]
        items = parse_remoteok_payload(payload)
        self.assertIn("contract", items[0].tags)

    def test_no_company_title(self):
        payload = [{"position": "Job"}]
        items = parse_remoteok_payload(payload)
        self.assertEqual(items[0].title, "Job")

    def test_invalid_json_payload(self):
        # Not a list
        items = parse_remoteok_payload({"a": 1})
        self.assertEqual(len(items), 0)

if __name__ == '__main__':
    unittest.main()