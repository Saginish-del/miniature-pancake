from __future__ import annotations

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

from contracts import ExternalItem, Lead, SOURCE_RSS
from us_pipeline_runner import (
    USMatchedOrder,
    USScanReport,
    _build_arg_parser,
    _classify_rejection,
    _export_html,
    _export_json,
    _extract_budget_usd,
    format_us_scan_cli_report,
)


def _make_item(
    *,
    title: str = "Test",
    url: str = "https://example.com/job",
    text: str = "Need a Python developer for a remote USD project.",
    source_key: str = "github_bounty",
    source_type: str = SOURCE_RSS,
    external_id: str = "ext-1",
    published_at: str = "2026-01-01T00:00:00+00:00",
    author: str = "client",
    contact: str = "dev@us.com",
    budget_hint: str = "$500 USD",
    chat_title: str = "Test Source",
) -> ExternalItem:
    return ExternalItem(
        source_type=source_type,
        source_key=source_key,
        external_id=external_id,
        title=title,
        text=text,
        url=url,
        published_at=published_at,
        author=author,
        contact=contact,
        budget_hint=budget_hint,
        chat_title=chat_title,
    )


def _make_lead(
    *,
    chat_id: str = "test",
    message_id: int = 1,
    text: str = "Need a Python developer for a remote USD project.",
    chat_title: str = "Test",
    msg_link: str = "https://example.com/job",
    published_at: str = "2026-01-01T00:00:00+00:00",
    contact: str = "email@example.com",
    budget: str = "$500 USD",
    title: str = "Test",
    source_type: str = SOURCE_RSS,
    source_key: str = "github_bounty",
    external_id: str = "ext-1",
    relevance_score: int = 80,
    budget_usd: float | None = 500.0,
) -> Lead:
    return Lead(
        chat_id=chat_id,
        message_id=message_id,
        text=text,
        chat_title=chat_title,
        msg_link=msg_link,
        published_at=published_at,
        contact=contact,
        budget=budget,
        title=title,
        source_type=source_type,
        source_key=source_key,
        external_id=external_id,
        relevance_score=relevance_score,
        budget_usd=budget_usd,
    )


class TestUSPipelineRunnerUnit(unittest.TestCase):
    def test_build_arg_parser_defaults(self) -> None:
        parser = _build_arg_parser()
        args = parser.parse_args([])
        self.assertEqual(args.sources, "")
        self.assertEqual(args.limit_per_source, 30)
        self.assertEqual(args.min_score, 45)
        self.assertFalse(args.allow_exchanges)
        self.assertFalse(args.include_jobs)

    def test_build_arg_parser_custom_args(self) -> None:
        parser = _build_arg_parser()
        args = parser.parse_args(
            [
                "--sources",
                "github,rss",
                "--min-score",
                "60",
                "--allow-exchanges",
                "--include-jobs",
            ]
        )
        self.assertEqual(args.sources, "github,rss")
        self.assertEqual(args.min_score, 60)
        self.assertTrue(args.allow_exchanges)
        self.assertTrue(args.include_jobs)

    def test_classify_rejection_crypto(self) -> None:
        eval_obj = MagicMock()
        eval_obj.crypto_rejected = True
        eval_obj.w2_us_only_rejected = False
        eval_obj.scam_rejected = False
        eval_obj.platform_wall_rejected = False
        eval_obj.reject_reason = ""
        self.assertEqual(_classify_rejection(eval_obj), "crypto_rejected")

    def test_classify_rejection_w2(self) -> None:
        eval_obj = MagicMock()
        eval_obj.crypto_rejected = False
        eval_obj.w2_us_only_rejected = True
        eval_obj.scam_rejected = False
        eval_obj.platform_wall_rejected = False
        eval_obj.reject_reason = ""
        self.assertEqual(_classify_rejection(eval_obj), "w2_us_only_rejected")

    def test_classify_rejection_scam(self) -> None:
        eval_obj = MagicMock()
        eval_obj.crypto_rejected = False
        eval_obj.w2_us_only_rejected = False
        eval_obj.scam_rejected = True
        eval_obj.platform_wall_rejected = False
        eval_obj.reject_reason = ""
        self.assertEqual(_classify_rejection(eval_obj), "scam_rejected")

    def test_classify_rejection_platform_wall(self) -> None:
        eval_obj = MagicMock()
        eval_obj.crypto_rejected = False
        eval_obj.w2_us_only_rejected = False
        eval_obj.scam_rejected = False
        eval_obj.platform_wall_rejected = True
        eval_obj.reject_reason = ""
        self.assertEqual(_classify_rejection(eval_obj), "platform_wall_rejected")

    def test_classify_rejection_low_score(self) -> None:
        eval_obj = MagicMock()
        eval_obj.crypto_rejected = False
        eval_obj.w2_us_only_rejected = False
        eval_obj.scam_rejected = False
        eval_obj.platform_wall_rejected = False
        eval_obj.reject_reason = "score is too low"
        self.assertEqual(_classify_rejection(eval_obj), "low_score_rejected")

    def test_extract_budget_usd_direct(self) -> None:
        eval_obj = SimpleNamespace(budget_usd=500.0)
        item = _make_item(title="Test")
        self.assertEqual(_extract_budget_usd(eval_obj, item), 500.0)

    def test_extract_budget_usd_rate_object(self) -> None:
        rate_obj = SimpleNamespace(estimated_project_usd=1200.0)
        eval_obj = SimpleNamespace(budget_usd=None, rate=rate_obj)
        item = _make_item(title="Test")
        self.assertEqual(_extract_budget_usd(eval_obj, item), 1200.0)

    def test_extract_budget_usd_none(self) -> None:
        eval_obj = SimpleNamespace(budget_usd=None, rate=None)
        item = _make_item(title="Test")
        self.assertIsNone(_extract_budget_usd(eval_obj, item))

    def test_export_html_basic(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "digest.html"
            lead = _make_lead(
                chat_id="test",
                message_id=1,
                chat_title="Test",
                contact="email@example.com",
                budget="$500",
                text="Build Python FastAPI backend microservice, $500 USD via Wise, worldwide remote.",
                title="Python Developer",
                msg_link="https://example.com/job",
            )
            item = _make_item(title="Python Developer", url="https://example.com/job")
            eval_obj = SimpleNamespace(
                total_score=80,
                net_usd_on_card=470.0,
                recommended_rail="Wise",
                kz_timezone_badge="",
            )
            matched = USMatchedOrder(lead=lead, evaluation=eval_obj, outreach=None, item=item)
            report = USScanReport(sources_scanned=1, total_fetched=5, matched=[matched])

            _export_html(report, path)
            self.assertTrue(path.exists())
            html = path.read_text(encoding="utf-8")
            self.assertIn("Python Developer", html)
            self.assertIn("https://example.com/job", html)

    def test_export_html_xss_and_javascript_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "digest_xss.html"
            payload = "<script>alert('xss')</script>"
            bad_url = "javascript:alert(1)"
            lead = _make_lead(
                chat_id="test",
                message_id=1,
                chat_title="Test",
                contact="email@example.com",
                budget="$500",
                title=payload,
                msg_link=bad_url,
                text=payload,
            )
            item = _make_item(title=payload, url=bad_url, text=payload)
            eval_obj = SimpleNamespace(
                total_score=75,
                net_usd_on_card=450.0,
                recommended_rail="Wise",
                kz_timezone_badge="",
            )
            matched = USMatchedOrder(lead=lead, evaluation=eval_obj, outreach=None, item=item)
            report = USScanReport(sources_scanned=1, total_fetched=1, matched=[matched])

            _export_html(report, path)
            html = path.read_text(encoding="utf-8")
            self.assertNotIn("<script>", html)
            self.assertNotIn("href='javascript:", html)
            self.assertNotIn('href="javascript:', html)

    def test_export_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "digest.json"
            report = USScanReport(sources_scanned=2, total_fetched=10, deduped_count=2)
            _export_json(report, path)
            self.assertTrue(path.exists())
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["sources_scanned"], 2)
            self.assertEqual(data["total_fetched"], 10)

    def test_format_us_scan_cli_report_empty(self) -> None:
        report = USScanReport(sources_scanned=1, total_fetched=0)
        formatted = format_us_scan_cli_report(report)
        self.assertIn("=== US USD-to-Card Radar Scan ===", formatted)
        self.assertIn("No matching US USD-to-Card orders found.", formatted)

    def test_format_us_scan_cli_report_populated(self) -> None:
        lead = _make_lead(
            chat_id="github",
            message_id=1,
            chat_title="GitHub",
            contact="dev@us.com",
            budget="$2,000 USD",
            title="Build API in Python",
            msg_link="https://github.com/issue/1",
            source_key="github",
            budget_usd=2000.0,
        )
        item = _make_item(
            title="Build API in Python",
            url="https://github.com/issue/1",
            source_key="github",
        )
        eval_obj = SimpleNamespace(
            total_score=85,
            net_usd_on_card=1900.0,
            recommended_rail="Wise",
            kz_timezone_badge="",
        )
        matched = USMatchedOrder(lead=lead, evaluation=eval_obj, outreach=None, item=item)
        report = USScanReport(sources_scanned=1, total_fetched=1, matched=[matched])
        formatted = format_us_scan_cli_report(report)
        self.assertIn("Build API in Python", formatted)
        self.assertIn("Contact: dev@us.com", formatted)


if __name__ == "__main__":
    unittest.main()
