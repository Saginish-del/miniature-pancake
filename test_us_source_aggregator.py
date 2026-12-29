from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from contracts import ExternalFetchResult, ExternalItem, SOURCE_RSS
from us_source_aggregator import (
    DEFAULT_US_SOURCES,
    USAggregateReport,
    USSourceAggregator,
    deduplicate_external_items,
    _normalize_url,
    _normalize_title_fingerprint,
)


class TestUSSourceAggregator(unittest.TestCase):
    def test_default_us_sources_presence(self):
        self.assertIn("hn_contract", DEFAULT_US_SOURCES)
        self.assertIn("remotive", DEFAULT_US_SOURCES)
        self.assertIn("jobicy", DEFAULT_US_SOURCES)
        self.assertIn("remoteok", DEFAULT_US_SOURCES)
        self.assertIn("himalayas", DEFAULT_US_SOURCES)
        self.assertIn("workingnomads", DEFAULT_US_SOURCES)
        self.assertIn("rss_boards", DEFAULT_US_SOURCES)
        self.assertIn("github_fiat", DEFAULT_US_SOURCES)

    def test_normalize_url(self):
        self.assertEqual(_normalize_url("https://Example.com/Path/"), "https://example.com/Path")
        self.assertEqual(_normalize_url(""), "")
        self.assertEqual(_normalize_url(None), "")
        self.assertEqual(_normalize_url("not-a-valid-url///"), "not-a-valid-url")

    def test_normalize_title_fingerprint(self):
        title = "  Senior   Python   Developer  "
        self.assertEqual(_normalize_title_fingerprint(title), "senior python developer")
        long_title = "a" * 100
        self.assertEqual(len(_normalize_title_fingerprint(long_title)), 80)

    def test_deduplicate_external_items_by_url(self):
        item1 = ExternalItem(source_type=SOURCE_RSS, source_key="test", external_id="1", title="Job 1", text="...", url="https://example.com/job1/")
        item2 = ExternalItem(source_type=SOURCE_RSS, source_key="test", external_id="2", title="Job 1 Different Title", text="...", url="https://example.com/job1")
        deduped, count = deduplicate_external_items([item1, item2])
        self.assertEqual(len(deduped), 1)
        self.assertEqual(count, 1)
        self.assertEqual(deduped[0].url, "https://example.com/job1/")

    def test_deduplicate_external_items_by_title_and_id(self):
        item1 = ExternalItem(source_type=SOURCE_RSS, source_key="test", external_id="123", title="Python Dev", text="...")
        item2 = ExternalItem(source_type=SOURCE_RSS, source_key="test", external_id="123", title="Python Dev", text="...")
        deduped, count = deduplicate_external_items([item1, item2])
        self.assertEqual(len(deduped), 1)
        self.assertEqual(count, 1)

    def test_deduplicate_external_items_no_duplicates(self):
        item1 = ExternalItem(source_type=SOURCE_RSS, source_key="test", external_id="1", title="Job 1", text="...", url="https://example.com/1")
        item2 = ExternalItem(source_type=SOURCE_RSS, source_key="test", external_id="2", title="Job 2", text="...", url="https://example.com/2")
        deduped, count = deduplicate_external_items([item1, item2])
        self.assertEqual(len(deduped), 2)
        self.assertEqual(count, 0)

    def test_aggregator_initialization(self):
        agg = USSourceAggregator(timeout=10.0, max_concurrency=3, github_token="secret")
        self.assertEqual(agg.timeout, 10.0)
        self.assertEqual(agg.max_concurrency, 3)
        self.assertEqual(agg.github_token, "secret")

    @patch("us_source_aggregator.USHNContractFetcher")
    @patch("us_source_aggregator.USRemotiveFetcher")
    @patch("us_source_aggregator.USJobicyFetcher")
    @patch("us_source_aggregator.USRemoteOKFetcher")
    @patch("us_source_aggregator.USHimalayasFetcher")
    @patch("us_source_aggregator.USWorkingNomadsFetcher")
    @patch("us_source_aggregator.USRSSBoardsFetcher")
    @patch("us_source_aggregator.USGitHubFiatFetcher")
    def test_fetch_all_success_default_sources(
        self,
        mock_github,
        mock_rss,
        mock_workingnomads,
        mock_himalayas,
        mock_remoteok,
        mock_jobicy,
        mock_remotive,
        mock_hn,
    ):
        for m in [mock_github, mock_workingnomads, mock_himalayas, mock_remoteok, mock_jobicy, mock_remotive, mock_hn]:
            instance = m.return_value
            instance.fetch = AsyncMock(return_value=[
                ExternalItem(source_type=SOURCE_RSS, source_key="test", external_id="1", title="Test Job", text="...", url="https://example.com/job")
            ])
        
        rss_instance = mock_rss.return_value
        rss_instance.fetch_all = AsyncMock(return_value=[
            ExternalFetchResult(source_type=SOURCE_RSS, target="board1", items=[
                ExternalItem(source_type=SOURCE_RSS, source_key="board1", external_id="2", title="RSS Job", text="...", url="https://example.com/rss")
            ])
        ])

        agg = USSourceAggregator()
        report = asyncio.run(agg.fetch_all(sources=["hn_contract", "rss_boards"]))

        self.assertIsInstance(report, USAggregateReport)
        self.assertEqual(report.total_fetched, 2)
        self.assertEqual(len(report.items), 2)
        self.assertEqual(report.errors_by_source, {})

    @patch("us_source_aggregator.USHNContractFetcher")
    def test_fetch_all_partial_failure_isolation(self, mock_hn):
        instance = mock_hn.return_value
        instance.fetch = AsyncMock(side_effect=Exception("API Timeout"))

        agg = USSourceAggregator()
        report = asyncio.run(agg.fetch_all(sources=["hn_contract"]))

        self.assertEqual(report.total_fetched, 0)
        self.assertIn("hn_contract", report.errors_by_source)
        self.assertEqual(report.errors_by_source["hn_contract"], "API Timeout")

    @patch("us_source_aggregator.USRemotiveFetcher")
    def test_fetch_all_dedup_counts(self, mock_remotive):
        instance = mock_remotive.return_value
        instance.fetch = AsyncMock(return_value=[
            ExternalItem(source_type=SOURCE_RSS, source_key="r1", external_id="a", title="Duplicate Job", text="...", url="https://example.com/dup"),
            ExternalItem(source_type=SOURCE_RSS, source_key="r1", external_id="b", title="Duplicate Job", text="...", url="https://example.com/dup"),
            ExternalItem(source_type=SOURCE_RSS, source_key="r1", external_id="c", title="Unique Job", text="...", url="https://example.com/unique"),
        ])

        agg = USSourceAggregator()
        report = asyncio.run(agg.fetch_all(sources=["remotive"]))

        self.assertEqual(report.total_fetched, 3)
        self.assertEqual(report.deduped_count, 1)
        self.assertEqual(len(report.items), 2)

    @patch("us_source_aggregator.USRSSBoardsFetcher")
    def test_fetch_all_rss_boards_flattening(self, mock_rss):
        rss_instance = mock_rss.return_value
        rss_instance.fetch_all = AsyncMock(return_value=[
            ExternalFetchResult(source_type=SOURCE_RSS, target="board_a", items=[
                ExternalItem(source_type=SOURCE_RSS, source_key="ba", external_id="1", title="Board A Job", text="...", url="https://example.com/a")
            ]),
            ExternalFetchResult(source_type=SOURCE_RSS, target="board_b", items=[
                ExternalItem(source_type=SOURCE_RSS, source_key="bb", external_id="2", title="Board B Job", text="...", url="https://example.com/b")
            ]),
        ])

        agg = USSourceAggregator()
        report = asyncio.run(agg.fetch_all(sources=["rss_boards"]))

        self.assertEqual(report.total_fetched, 2)
        self.assertIn("rss_boards:board_a", report.results_by_source)
        self.assertIn("rss_boards:board_b", report.results_by_source)

    def test_fetch_all_unknown_source(self):
        agg = USSourceAggregator()
        report = asyncio.run(agg.fetch_all(sources=["unknown_source"]))
        self.assertIn("unknown_source", report.errors_by_source)


if __name__ == "__main__":
    unittest.main()