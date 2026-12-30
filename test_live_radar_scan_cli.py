import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from contracts import BotConfig, SOURCE_TG_WEB
from live_radar_scan import build_sources, main, parse_args, run_scan


def _sample_report() -> dict:
    return {
        "preset": "",
        "saved_to_db": 0,
        "strict_platform_wall": True,
        "sources_requested": ["github"],
        "sources_total": 1,
        "fetched_total": 0,
        "fetched_by_source": {"github": 0},
        "errors": [],
        "platform_kyc_wall_rejected": 0,
        "legal_docs_rejected": 0,
        "legal_docs_samples": [],
        "prefiltered_out": 0,
        "deduped": 0,
        "llm_used": False,
        "llm_checked": 0,
        "llm_rejected": 0,
        "leads_matched": 0,
        "leads": [],
    }


class TestLiveRadarScanCLI(unittest.TestCase):

    def test_parse_args_defaults(self):
        args = parse_args([])
        self.assertEqual(args.limit, 25)
        self.assertFalse(args.use_llm)
        self.assertEqual(args.sources, "superteam,tg_web,github,rss")

    def test_parse_args_us_flags(self):
        args = parse_args(["--us-swarm-direct", "--export-us-html", "report.html"])
        self.assertTrue(args.us_swarm_direct)
        self.assertEqual(args.export_us_html, "report.html")

    def test_parse_args_preset(self):
        args = parse_args(["--preset", "us_ai_swarm_direct"])
        self.assertEqual(args.preset, "us_ai_swarm_direct")

    def test_build_sources(self):
        config = BotConfig(tg_api_id=1, tg_api_hash="x", router_url="", filter_model="", min_budget_usd=0.0)
        sources = build_sources(config, ["tg_web"])
        self.assertTrue(any(s.source_type == SOURCE_TG_WEB for s in sources))

    @patch("live_radar_scan.asyncio.run")
    @patch("us_pipeline_runner.run_us_usd_card_scan", new_callable=MagicMock)
    def test_main_routes_to_us_scan_direct(self, mock_run, mock_asyncio):
        mock_run.return_value = {}
        mock_asyncio.return_value = {}
        with patch("us_pipeline_runner.format_us_scan_cli_report", return_value="report"):
            rc = main(["--us-swarm-direct", "--limit", "10"])

        self.assertEqual(rc, 0)
        mock_asyncio.assert_called_once()
        mock_run.assert_called_once()
        kwargs = mock_run.call_args.kwargs
        self.assertEqual(kwargs["limit"], 10)
        self.assertTrue(kwargs["direct_swarm_mode"])
        self.assertTrue(kwargs["no_exchanges"])
        self.assertTrue(kwargs["gigs_only"])
        self.assertTrue(kwargs["no_paypal_only"])
        self.assertTrue(kwargs["swarm_niche_only"])

    @patch("live_radar_scan.asyncio.run")
    @patch("us_pipeline_runner.run_us_usd_card_scan", new_callable=MagicMock)
    def test_main_routes_to_us_scan_via_preset(self, mock_run, mock_asyncio):
        mock_run.return_value = {}
        mock_asyncio.return_value = {}
        with patch("us_pipeline_runner.format_us_scan_cli_report", return_value="report"):
            rc = main(["--preset", "us_ai_swarm_direct"])

        self.assertEqual(rc, 0)
        mock_asyncio.assert_called_once()
        mock_run.assert_called_once()
        kwargs = mock_run.call_args.kwargs
        self.assertTrue(kwargs["swarm_niche_only"])
        self.assertTrue(kwargs["direct_swarm_mode"])

    @patch("live_radar_scan.asyncio.run")
    @patch("live_radar_scan.run_scan", new_callable=MagicMock)
    def test_main_routes_to_standard_scan(self, mock_run, mock_asyncio):
        report = _sample_report()
        mock_run.return_value = report
        mock_asyncio.return_value = report
        with patch("live_radar_scan.print_report") as mock_print:
            rc = main(["--sources", "github"])

        self.assertEqual(rc, 0)
        mock_run.assert_called_once()
        mock_asyncio.assert_called_once()
        mock_print.assert_called_once()

    def test_build_sources_from_config(self):
        config = BotConfig(
            tg_api_id=1,
            tg_api_hash="x",
            router_url="",
            filter_model="",
            min_budget_usd=0.0,
            tg_web_channels=("test_chan",),
        )
        sources = build_sources(config, ["tg_web"])
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0].target, "test_chan")
        self.assertEqual(sources[0].source_type, SOURCE_TG_WEB)

    def test_parse_args_invalid_sources(self):
        args = parse_args(["--sources", "invalid_source"])
        self.assertEqual(args.sources, "invalid_source")

    @patch("live_radar_scan.asyncio.run")
    @patch("live_radar_scan.run_scan", new_callable=MagicMock)
    def test_main_with_json_out(self, mock_run, mock_asyncio):
        report = _sample_report()
        mock_run.return_value = report
        mock_asyncio.return_value = report
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "test.json"
            with patch("live_radar_scan.print_report"):
                rc = main(["--json-out", str(out_path)])
            self.assertEqual(rc, 0)
            self.assertTrue(out_path.exists())
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["leads"], [])
            self.assertEqual(loaded["leads_matched"], 0)


class TestLiveRadarScanAsync(unittest.IsolatedAsyncioTestCase):

    async def test_run_scan_invalid_sources_raises_value_error(self):
        args = parse_args(["--sources", "invalid_source"])
        with self.assertRaises(ValueError):
            await run_scan(args)


if __name__ == "__main__":
    unittest.main()
