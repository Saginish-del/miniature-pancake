from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch, MagicMock
import urllib.error

from us_freelancer_projects_fetcher import (
    DEFAULT_US_GIG_QUERIES,
    build_freelancer_us_url,
    parse_freelancer_us_projects,
    USFreelancerProjectsFetcher,
    MAX_RESPONSE_BYTES,
)


class _FakeHTTPResponse:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            return self._payload
        return self._payload[:n]

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class TestUSFreelancerProjectsFetcher(unittest.TestCase):
    def test_build_freelancer_us_url_basic(self):
        url = build_freelancer_us_url("python automation", limit=20, offset=10)
        self.assertIn("query=python+automation", url)
        self.assertIn("currencies%5B%5D=1", url)
        self.assertIn("countries%5B%5D=United+States", url)
        self.assertIn("limit=20", url)
        self.assertIn("offset=10", url)

    def test_build_freelancer_us_url_limit_clamping(self):
        url_high = build_freelancer_us_url("api", limit=500)
        self.assertIn("limit=100", url_high)
        url_low = build_freelancer_us_url("api", limit=-5)
        self.assertIn("limit=1", url_low)

    def test_parse_freelancer_us_projects_valid_fixed(self):
        payload = {
            "result": {
                "projects": [
                    {
                        "id": 12345,
                        "title": "Build Python REST API",
                        "description": "We need a robust FastAPI backend.",
                        "currency": {"code": "USD"},
                        "budget": {"minimum": 200, "maximum": 500},
                        "type": "fixed",
                        "submitdate": 1700000000,
                        "seo_url": "projects/build-python-rest-api",
                        "jobs": [{"name": "Python"}, {"name": "API"}],
                    }
                ]
            }
        }
        items = parse_freelancer_us_projects(payload, min_budget_usd=100.0, exclude_crypto=True)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item.external_id, "freelancer_us:12345")
        self.assertEqual(item.title, "Build Python REST API")
        self.assertIn("$200-$500 USD fixed", item.budget_hint)
        self.assertIn("Python", item.tags)

    def test_parse_freelancer_us_projects_valid_hourly(self):
        payload = {
            "result": {
                "projects": [
                    {
                        "id": 67890,
                        "title": "React Frontend Developer",
                        "description": "Build components in Next.js.",
                        "currency": {"code": "USD"},
                        "budget": {"minimum": 40, "maximum": 80},
                        "type": "hourly",
                        "submitdate": 1700000000,
                        "jobs": [{"name": "React.js"}],
                    }
                ]
            }
        }
        items = parse_freelancer_us_projects(payload, min_budget_usd=30.0)
        self.assertEqual(len(items), 1)
        self.assertIn("$40-$80/hr USD", items[0].budget_hint)

    def test_parse_freelancer_us_projects_non_usd_ignored(self):
        payload = {
            "result": {
                "projects": [
                    {
                        "id": 111,
                        "title": "EUR Project",
                        "currency": {"code": "EUR"},
                        "budget": {"maximum": 500},
                    }
                ]
            }
        }
        items = parse_freelancer_us_projects(payload)
        self.assertEqual(len(items), 0)

    def test_parse_freelancer_us_projects_low_budget_filtered(self):
        payload = {
            "result": {
                "projects": [
                    {
                        "id": 222,
                        "title": "Cheap Script",
                        "currency": {"code": "USD"},
                        "budget": {"maximum": 50},
                    }
                ]
            }
        }
        items = parse_freelancer_us_projects(payload, min_budget_usd=100.0)
        self.assertEqual(len(items), 0)

    def test_parse_freelancer_us_projects_crypto_excluded(self):
        payload = {
            "result": {
                "projects": [
                    {
                        "id": 333,
                        "title": "Solana NFT minting bot development",
                        "description": "Smart contract integration in solidity",
                        "currency": {"code": "USD"},
                        "budget": {"maximum": 1000},
                        "jobs": [{"name": "Solidity"}],
                    }
                ]
            }
        }
        items = parse_freelancer_us_projects(payload, exclude_crypto=True)
        self.assertEqual(len(items), 0)

        items_allowed = parse_freelancer_us_projects(payload, exclude_crypto=False)
        self.assertEqual(len(items_allowed), 1)

    def test_parse_freelancer_us_projects_malformed_input(self):
        self.assertEqual(parse_freelancer_us_projects(None), [])
        self.assertEqual(parse_freelancer_us_projects("not-a-dict"), [])
        self.assertEqual(parse_freelancer_us_projects({"result": "not-a-dict"}), [])
        self.assertEqual(parse_freelancer_us_projects({"result": {"projects": "not-a-list"}}), [])

    def test_fetcher_url_scheme_validation_rejects_file(self):
        fetcher = USFreelancerProjectsFetcher()
        with self.assertRaises(ValueError):
            fetcher._fetch_json("file:///etc/passwd")

    def test_fetcher_oversized_response_rejected(self):
        fetcher = USFreelancerProjectsFetcher()
        fake_resp = _FakeHTTPResponse(b"A" * MAX_RESPONSE_BYTES)
        with patch("urllib.request.urlopen", return_value=fake_resp):
            with self.assertRaises(ValueError) as ctx:
                fetcher._fetch_json("https://www.freelancer.com/api/projects/0.1/projects/active/")
            self.assertIn("Response exceeded", str(ctx.exception))

    def test_fetcher_success_mocked(self):
        fetcher = USFreelancerProjectsFetcher()
        sample_payload = {
            "result": {
                "projects": [
                    {
                        "id": 999,
                        "title": "Scraper Bot",
                        "description": "Web scraping in Python",
                        "currency": {"code": "USD"},
                        "budget": {"maximum": 300},
                        "submitdate": 1700000000,
                    }
                ]
            }
        }
        with patch.object(fetcher, "_fetch_json", return_value=sample_payload):
            result = asyncio.run(fetcher.fetch(queries=("python",)))
            self.assertEqual(len(result.items), 1)
            self.assertEqual(result.error, "")
            self.assertEqual(result.items[0].external_id, "freelancer_us:999")

    def test_fetcher_network_error_isolation(self):
        fetcher = USFreelancerProjectsFetcher()
        with patch.object(fetcher, "_fetch_json", side_effect=urllib.error.URLError("Network down")):
            result = asyncio.run(fetcher.fetch(queries=("python",)))
            self.assertEqual(len(result.items), 0)
            self.assertIn("Network down", result.error)

    def test_fetcher_multiple_queries_deduplication(self):
        fetcher = USFreelancerProjectsFetcher()
        sample_payload = {
            "result": {
                "projects": [
                    {
                        "id": 777,
                        "title": "Duplicate Project",
                        "currency": {"code": "USD"},
                        "budget": {"maximum": 500},
                        "submitdate": 1700000000,
                    }
                ]
            }
        }
        with patch.object(fetcher, "_fetch_json", return_value=sample_payload):
            result = asyncio.run(fetcher.fetch(queries=("python", "scraper")))
            self.assertEqual(len(result.items), 1)
            self.assertEqual(result.items[0].external_id, "freelancer_us:777")

    def test_fetcher_empty_queries(self):
        fetcher = USFreelancerProjectsFetcher()
        with patch.object(fetcher, "_fetch_json") as mock_fetch:
            result = asyncio.run(fetcher.fetch(queries=("", "   ")))
            self.assertEqual(len(result.items), 0)
            self.assertEqual(result.error, "")
            mock_fetch.assert_not_called()

    def test_fetcher_empty_tuple_falls_back_to_default_queries(self):
        fetcher = USFreelancerProjectsFetcher()
        mock_fetch = MagicMock(return_value={"result": {"projects": []}})
        with patch.object(fetcher, "_fetch_json", mock_fetch):
            result = asyncio.run(fetcher.fetch(queries=()))
            self.assertEqual(len(result.items), 0)
            self.assertEqual(result.error, "")
            self.assertEqual(mock_fetch.call_count, len(DEFAULT_US_GIG_QUERIES))


if __name__ == "__main__":
    unittest.main()
