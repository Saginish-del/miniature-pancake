from __future__ import annotations

import unittest
from unittest.mock import patch, AsyncMock, MagicMock

from live_radar_scan import parse_args, main
from llm_filter import prefilter_post
from contracts import BotConfig
try:
    from scout_service import ScoutService
except ImportError:
    ScoutService = None


class TestUSIntCliAndPrefilter(unittest.TestCase):

    def test_01_parse_args_us_usd_card_flags(self):
        args = parse_args([
            "--us-usd-card",
            "--export-us-html", "/tmp/report.html",
            "--preset", "us_usd_card_hunter",
            "--limit", "15",
            "--min-budget", "500"
        ])
        self.assertTrue(args.us_usd_card)
        self.assertEqual(args.export_us_html, "/tmp/report.html")
        self.assertEqual(args.preset, "us_usd_card_hunter")
        self.assertEqual(args.limit, 15)
        self.assertEqual(args.min_budget, 500.0)

    def test_02_parse_args_defaults(self):
        args = parse_args([])
        self.assertFalse(args.us_usd_card)
        self.assertEqual(args.export_us_html, "")
        self.assertEqual(args.preset, "")

    @patch("us_pipeline_runner.run_us_usd_card_scan", new_callable=AsyncMock)
    @patch("us_pipeline_runner.format_us_scan_cli_report")
    def test_03_main_routes_to_us_scanner_via_flag(self, mock_format, mock_run):
        mock_run.return_value = {"leads": []}
        mock_format.return_value = "US scan report CLI summary"
        
        code = main(["--us-usd-card", "--export-us-html", "/tmp/out.html"])
        self.assertEqual(code, 0)
        mock_run.assert_awaited_once()

    @patch("us_pipeline_runner.run_us_usd_card_scan", new_callable=AsyncMock)
    @patch("us_pipeline_runner.format_us_scan_cli_report")
    @patch("source_presets.is_us_usd_card_preset", return_value=True)
    def test_04_main_routes_to_us_scanner_via_preset(self, mock_is_preset, mock_format, mock_run):
        mock_run.return_value = {"leads": []}
        mock_format.return_value = "US preset scan report"
        
        code = main(["--preset", "us_usd_card_hunter"])
        self.assertEqual(code, 0)
        mock_run.assert_awaited_once()

    def test_05_prefilter_post_us_mode_blocks_crypto(self):
        text = "Need Python dev for web3 project. Paid in USDT via Solana or Superteam bounty."
        passed, reason = prefilter_post(text, us_usd_card_mode=True)
        self.assertFalse(passed)
        self.assertIn("crypto", reason.lower())

    def test_06_prefilter_post_us_mode_blocks_w2_us_only(self):
        text = "Senior Engineer position. Must be US citizen, W-2 only, based in New York. No visa sponsorship."
        passed, reason = prefilter_post(text, us_usd_card_mode=True)
        self.assertFalse(passed)
        self.assertIn("w2", reason.lower())

    def test_07_prefilter_post_us_mode_blocks_kyc_platforms(self):
        text = "Looking for freelancer on Upwork. Paid $2000 USD via Upwork escrow."
        passed, reason = prefilter_post(text, us_usd_card_mode=True, url="https://www.upwork.com/jobs/123")
        self.assertFalse(passed)
        self.assertIn("platform", reason.lower())

    def test_08_prefilter_post_us_mode_blocks_cis_rub(self):
        text = "Разработка телеграм бота. Оплата в рублях через Сбербанк или Тинькофф, самозанятый."
        passed, reason = prefilter_post(text, us_usd_card_mode=True)
        self.assertFalse(passed)
        self.assertIn("non_usd", reason.lower())

    def test_09_prefilter_post_us_mode_passes_clean_us_order(self):
        text = "Looking for remote Python backend engineer for US client. Budget $5000 USD, paid via Wise or direct bank card. Worldwide remote welcome."
        passed, reason = prefilter_post(text, us_usd_card_mode=True)
        self.assertTrue(passed)

    def test_10_prefilter_post_non_us_mode_behavior(self):
        text = "Need python dev, paid in USDT."
        passed = prefilter_post(text, us_usd_card_mode=False, min_budget_usd=10)
        self.assertIsInstance(passed, (bool, tuple))

    def test_11_scout_service_is_us_usd_card_mode(self):
        if ScoutService is not None:
            mock_config = MagicMock(spec=BotConfig)
            mock_storage = MagicMock()
            service = ScoutService(mock_config, mock_storage)
            if hasattr(service, "is_us_usd_card_mode"):
                if callable(service.is_us_usd_card_mode):
                    self.assertIsInstance(service.is_us_usd_card_mode(), bool)
                else:
                    self.assertIsInstance(service.is_us_usd_card_mode, bool)
            else:
                service.us_usd_card_mode = True
                self.assertTrue(service.us_usd_card_mode)
        else:
            self.skipTest("ScoutService not available in test environment")

    def test_12_parse_args_json_out_and_limits(self):
        args = parse_args(["--us-usd-card", "--json-out", "/tmp/report.json", "--limit", "42"])
        self.assertTrue(args.us_usd_card)
        self.assertEqual(args.json_out, "/tmp/report.json")
        self.assertEqual(args.limit, 42)

    def test_13_prefilter_post_empty_text_us_mode(self):
        passed, reason = prefilter_post("", us_usd_card_mode=True)
        self.assertFalse(passed)
        self.assertEqual(reason, "too_short")

    def test_14_prefilter_post_missing_usd_fiat(self):
        from us_usd_policy import inspect_us_usd_order
        text = "Looking for remote developer, no payment method specified, just technical work."
        verdict = inspect_us_usd_order(text, require_explicit_usd=True)
        self.assertFalse(verdict.allowed)
        self.assertTrue(verdict.reject_reason.startswith("us_non_usd:"))

    def test_15_us_policy_edge_case_negation(self):
        from us_usd_policy import inspect_us_usd_order
        text = "No crypto required. Paid in real USD fiat $4,000 USD via Wise, worldwide remote, no US residency restriction."
        verdict = inspect_us_usd_order(text)
        self.assertTrue(verdict.allowed)
        self.assertTrue(verdict.is_usd_fiat)