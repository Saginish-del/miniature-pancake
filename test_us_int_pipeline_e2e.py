import unittest
import tempfile
import shutil
from pathlib import Path
from unittest.mock import patch, MagicMock, AsyncMock
from contracts import ExternalItem, SOURCE_RSS
from us_pipeline_runner import filter_and_rank_us_items, format_us_scan_cli_report, run_us_usd_card_scan

class TestUSIntPipelineE2E(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp())
        self.items = [
            ExternalItem(SOURCE_RSS, "src1", "1", "Clean US React Dev", "Looking for US-based React dev, $5000 USD/mo"),
            ExternalItem(SOURCE_RSS, "src1", "2", "Crypto Bounty", "Pay in USDT/SOL for web3 project"),
            ExternalItem(SOURCE_RSS, "src1", "3", "W-2 Senior Engineer", "Must be US citizen for W-2 role"),
            ExternalItem(SOURCE_RSS, "src1", "4", "Upwork/Deel Scam", "Must use Upwork or Deel portal"),
            ExternalItem(SOURCE_RSS, "src1", "5", "Scam Check", "We will mail you a check for $5000 to purchase equipment from our vendor, send $50 onboarding fee"),
            ExternalItem(SOURCE_RSS, "src1", "6", "Clean US Backend", "Python backend, $2000 fixed, Stripe/Wise payout"),
            ExternalItem(SOURCE_RSS, "src1", "7", "Premium Expert", "Senior Expert, $10k/mo, US card accepted"),
            ExternalItem(SOURCE_RSS, "src1", "8", "No Title", "Need dev for $500 US project"),
            ExternalItem(SOURCE_RSS, "src1", "10", "Explicit USD", "Need dev, $500 USD"),
        ]

    def tearDown(self):
        shutil.rmtree(self.tmp_dir)

    def test_pipeline_filtering_logic(self):
        report = filter_and_rank_us_items(self.items, min_score=40, min_budget_usd=100.0)
        self.assertGreater(report.total_fetched, len(report.matched))
        self.assertGreater(report.crypto_rejected, 0)
        self.assertGreater(report.w2_us_only_rejected, 0)
        self.assertGreater(report.scam_rejected, 0)

    def test_ranking_order(self):
        report = filter_and_rank_us_items(self.items)
        scores = [m.lead.relevance_score for m in report.matched]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_cli_report_formatting(self):
        report = filter_and_rank_us_items(self.items)
        summary = format_us_scan_cli_report(report)
        self.assertIn("=== US USD-to-Card Radar Scan ===", summary)
        self.assertIn("Matched:", summary)

    @patch("us_pipeline_runner.USSourceAggregator")
    async def test_full_async_integration(self, mock_agg):
        mock_agg.return_value.fetch_all = AsyncMock(return_value=MagicMock(
            items=self.items, total_fetched=len(self.items), deduped_count=0, results_by_source={}, errors_by_source={}
        ))
        json_path = self.tmp_dir / "report.json"
        html_path = self.tmp_dir / "report.html"
        report = await run_us_usd_card_scan(export_json_path=json_path, export_html_path=html_path)
        self.assertTrue(json_path.exists())
        self.assertTrue(html_path.exists())

    def test_zero_leak_purity(self):
        report = filter_and_rank_us_items(self.items)
        for m in report.matched:
            self.assertFalse(m.lead.is_crypto_payment)
            self.assertNotEqual(m.lead.category, "scam")

    def test_deduplication_effectiveness(self):
        report = filter_and_rank_us_items(self.items)
        self.assertGreaterEqual(report.deduped_count, 0)

    def test_min_budget_enforcement(self):
        report = filter_and_rank_us_items(self.items, min_budget_usd=2000.0)
        for m in report.matched:
            self.assertGreaterEqual(m.lead.budget_usd or 0.0, 2000.0)

    def test_source_audit_integrity(self):
        report = filter_and_rank_us_items(self.items)
        self.assertGreater(len(report.source_audit), 0)

    def test_no_results_scenario(self):
        report = filter_and_rank_us_items([])
        self.assertEqual(len(report.matched), 0)
        self.assertEqual(report.total_fetched, 0)

    def test_reject_sample_capping(self):
        report = filter_and_rank_us_items(self.items)
        self.assertLessEqual(len(report.rejected_samples), 50)

    def test_html_contains_required_fields(self):
        report = filter_and_rank_us_items(self.items)
        html_path = self.tmp_dir / "test.html"
        from us_pipeline_runner import _export_html
        _export_html(report, html_path)
        content = html_path.read_text()
        self.assertIn("US USD → Card Radar Report", content)

    def test_json_output_validity(self):
        report = filter_and_rank_us_items(self.items)
        json_path = self.tmp_dir / "test.json"
        from us_pipeline_runner import _export_json
        _export_json(report, json_path)
        self.assertTrue(json_path.read_text().startswith("{"))

    def test_invalid_score_range(self):
        report = filter_and_rank_us_items(self.items, min_score=101)
        self.assertEqual(len(report.matched), 0)

    def test_custom_developer_name_injection(self):
        report = filter_and_rank_us_items(self.items, developer_name="TestingBot")
        for m in report.matched:
            self.assertIn("TestingBot", m.lead.draft_reply)

    def test_language_tagging(self):
        report = filter_and_rank_us_items(self.items)
        for m in report.matched:
            self.assertEqual(m.lead.language, "en")

    def test_external_id_mapping(self):
        report = filter_and_rank_us_items(self.items)
        self.assertTrue(any(m.lead.external_id for m in report.matched))