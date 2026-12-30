from __future__ import annotations

import asyncio
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from audit_sources import (
    DEFAULT_AUDIT_SOURCES,
    SourceAuditRow,
    _build_sources,
    _evaluate_result,
    _find_disable_recommendations,
    _is_valid_target_url,
    _parse_sources_arg,
    _render_table,
    _truncate,
    main,
    run_audit,
)
from contracts import (
    BotConfig,
    ExternalFetchResult,
    ExternalItem,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
)


def _make_config(**overrides: object) -> BotConfig:
    defaults: dict[str, object] = {
        "tg_api_id": 12345,
        "tg_api_hash": "test_api_hash",
    }
    defaults.update(overrides)
    return BotConfig(**defaults)  # type: ignore[arg-type]


def _make_item(
    *,
    source_type: str = SOURCE_SUPERTEAM,
    source_key: str = "superteam:bounty",
    external_id: str = "1",
    title: str = "Test bounty",
    text: str = "Develop python bot for crypto",
    is_crypto_hint: bool = False,
) -> ExternalItem:
    return ExternalItem(
        source_type=source_type,  # type: ignore[arg-type]
        source_key=source_key,
        external_id=external_id,
        title=title,
        text=text,
        is_crypto_hint=is_crypto_hint,
    )


class TestAuditSources(unittest.TestCase):
    def test_parse_sources_arg_default(self) -> None:
        result = _parse_sources_arg("")
        self.assertEqual(result, list(DEFAULT_AUDIT_SOURCES))

    def test_parse_sources_arg_valid_and_dedup(self) -> None:
        result = _parse_sources_arg("superteam, github, SUPERTEAM, ")
        self.assertEqual(result, [SOURCE_SUPERTEAM, SOURCE_GITHUB])

    def test_parse_sources_arg_invalid(self) -> None:
        with self.assertRaises(ValueError):
            _parse_sources_arg("superteam, invalid_source")

    def test_is_valid_target_url(self) -> None:
        self.assertTrue(_is_valid_target_url(SOURCE_RSS, "https://example.com/rss"))
        self.assertTrue(_is_valid_target_url(SOURCE_RSS, "http://example.com/feed.xml"))
        self.assertFalse(_is_valid_target_url(SOURCE_RSS, "ftp://example.com/rss"))
        self.assertFalse(_is_valid_target_url(SOURCE_RSS, "file:///etc/passwd"))
        self.assertFalse(_is_valid_target_url(SOURCE_RSS, "   "))
        self.assertTrue(_is_valid_target_url(SOURCE_SUPERTEAM, "bounty"))
        self.assertFalse(_is_valid_target_url(SOURCE_TG_WEB, "javascript://alert(1)"))

    def test_build_sources(self) -> None:
        config = _make_config(
            superteam_targets=("bounty", "bounty"),
            tg_web_channels=("@chan1", "chan1"),
            github_queries=("python bounty",),
            github_repos=("owner/repo",),
            rss_feeds=("https://example.com/rss",),
            reddit_subreddits=("forhire",),
        )
        sources = _build_sources(
            config,
            [SOURCE_SUPERTEAM, SOURCE_TG_WEB, SOURCE_GITHUB, SOURCE_RSS, SOURCE_REDDIT],
        )
        keys = [(s.source_type, s.target) for s in sources]
        self.assertEqual(
            keys,
            [
                (SOURCE_SUPERTEAM, "bounty"),
                (SOURCE_TG_WEB, "chan1"),
                (SOURCE_GITHUB, "python bounty"),
                (SOURCE_GITHUB, "owner/repo"),
                (SOURCE_RSS, "https://example.com/rss"),
                (SOURCE_REDDIT, "forhire"),
            ],
        )

    def test_truncate(self) -> None:
        self.assertEqual(_truncate("short", 10), "short")
        self.assertEqual(_truncate("thisisverylongstring", 6), "thisi…")
        self.assertEqual(_truncate("abc", 1), "a")
        self.assertEqual(_truncate("abc", 0), "")

    def test_render_table(self) -> None:
        rows = [
            SourceAuditRow(
                source_type=SOURCE_SUPERTEAM,
                target="bounty",
                fetched_count=10,
                legal_docs_blocked=2,
                clean_candidates=8,
                crypto_or_kzt_hits=5,
                health_score=90,
                error="",
            )
        ]
        table = _render_table(rows)
        self.assertIn("Source Quality Leaderboard", table)
        self.assertIn("superteam", table)
        self.assertIn("bounty", table)
        self.assertIn("90", table)

    @patch("audit_sources._passes_prefilter", return_value=True)
    @patch("audit_sources.detect_legal_docs_requirement", return_value=(False, ""))
    @patch("audit_sources.is_crypto_or_kzt_payable", return_value=True)
    def test_evaluate_result_clean(self, _mock_payable, _mock_legal, _mock_prefilter) -> None:
        item = _make_item(
            source_type=SOURCE_SUPERTEAM,
            source_key="superteam:bounty",
            external_id="1",
            text="Develop python bot for crypto",
        )
        fetch_result = ExternalFetchResult(
            source_type=SOURCE_SUPERTEAM,
            target="bounty",
            items=[item],
            error="",
        )
        row = _evaluate_result(fetch_result)
        self.assertEqual(row.fetched_count, 1)
        self.assertEqual(row.clean_candidates, 1)
        self.assertEqual(row.crypto_or_kzt_hits, 1)
        self.assertEqual(row.legal_docs_blocked, 0)
        self.assertEqual(row.error, "")
        self.assertGreater(row.health_score, 0)

    @patch("audit_sources.detect_legal_docs_requirement", return_value=(True, "legal requirement found"))
    def test_evaluate_result_legal_blocked(self, _mock_legal) -> None:
        item = _make_item(
            source_type=SOURCE_RSS,
            source_key="rss:feed",
            external_id="2",
            text="Sign NDA and legal agreement first",
        )
        fetch_result = ExternalFetchResult(
            source_type=SOURCE_RSS,
            target="https://example.com/rss",
            items=[item],
            error="",
        )
        row = _evaluate_result(fetch_result)
        self.assertEqual(row.fetched_count, 1)
        self.assertEqual(row.legal_docs_blocked, 1)
        self.assertEqual(row.clean_candidates, 0)
        self.assertEqual(row.crypto_or_kzt_hits, 0)

    def test_find_disable_recommendations(self) -> None:
        rows = [
            SourceAuditRow(source_type=SOURCE_RSS, target="bad_rss", error="Connection timeout"),
            SourceAuditRow(source_type=SOURCE_GITHUB, target="empty_repo", fetched_count=0),
            SourceAuditRow(
                source_type=SOURCE_TG_WEB,
                target="spam_chan",
                fetched_count=5,
                legal_docs_blocked=5,
                clean_candidates=0,
            ),
            SourceAuditRow(
                source_type=SOURCE_SUPERTEAM,
                target="good",
                fetched_count=10,
                clean_candidates=8,
                health_score=95,
            ),
        ]
        recs = _find_disable_recommendations(rows)
        self.assertEqual(len(recs), 3)
        self.assertTrue(any("Connection timeout" in r for r in recs))
        self.assertTrue(any("dead/empty" in r for r in recs))
        self.assertTrue(any("100% HR/legal-docs spam" in r for r in recs))


class TestAuditSourcesIntegration(unittest.TestCase):
    @patch("audit_sources.ExternalRadarFetcher")
    @patch("audit_sources.load_bot_config")
    def test_run_audit_success(self, mock_load_config, mock_fetcher_cls) -> None:
        mock_load_config.return_value = _make_config(superteam_targets=("bounty",))

        mock_fetcher = AsyncMock()
        mock_fetcher.fetch_sources.return_value = [
            ExternalFetchResult(
                source_type=SOURCE_SUPERTEAM,
                target="bounty",
                items=[],
                error="",
            )
        ]
        mock_fetcher_cls.return_value = mock_fetcher

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ret = asyncio.run(run_audit([SOURCE_SUPERTEAM], None))

        self.assertEqual(ret, 0)
        mock_fetcher.fetch_sources.assert_awaited_once()
        output = buf.getvalue()
        self.assertIn("Source Quality Leaderboard", output)
        self.assertIn("dead/empty", output)

    @patch("audit_sources.ExternalRadarFetcher")
    @patch("audit_sources.load_bot_config")
    def test_run_audit_no_sources(self, mock_load_config, mock_fetcher_cls) -> None:
        mock_load_config.return_value = _make_config(superteam_targets=())
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            ret = asyncio.run(run_audit([SOURCE_SUPERTEAM], None))

        self.assertEqual(ret, 1)
        self.assertIn("No active sources found", err_buf.getvalue())
        mock_fetcher_cls.assert_not_called()

    @patch("audit_sources.ExternalRadarFetcher")
    @patch("audit_sources.load_bot_config")
    def test_run_audit_rejects_invalid_url_scheme(self, mock_load_config, mock_fetcher_cls) -> None:
        mock_load_config.return_value = _make_config(rss_feeds=("file:///etc/passwd",))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ret = asyncio.run(run_audit([SOURCE_RSS], None))

        self.assertEqual(ret, 0)
        mock_fetcher_cls.assert_not_called()
        self.assertIn("Invalid URL scheme", buf.getvalue())

    @patch("audit_sources.ExternalRadarFetcher")
    @patch("audit_sources.load_bot_config")
    def test_run_audit_with_json_out(self, mock_load_config, mock_fetcher_cls) -> None:
        mock_load_config.return_value = _make_config(superteam_targets=("bounty",))

        mock_fetcher = AsyncMock()
        mock_fetcher.fetch_sources.return_value = [
            ExternalFetchResult(
                source_type=SOURCE_SUPERTEAM,
                target="bounty",
                items=[
                    _make_item(
                        source_type=SOURCE_SUPERTEAM,
                        source_key="superteam:bounty",
                        external_id="1",
                        text="Build a Telegram bot with Python, budget 500 USDT",
                        is_crypto_hint=True,
                    )
                ],
                error="",
            )
        ]
        mock_fetcher_cls.return_value = mock_fetcher

        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = Path(tmpdir) / "report.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                ret = asyncio.run(run_audit([SOURCE_SUPERTEAM], json_path))
            self.assertEqual(ret, 0)
            self.assertTrue(json_path.exists())
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertIn("sources", payload)
            self.assertIn("disable_recommendations", payload)
            self.assertEqual(len(payload["sources"]), 1)
            self.assertEqual(payload["sources"][0]["target"], "bounty")
            self.assertEqual(payload["sources"][0]["fetched_count"], 1)

    @patch("audit_sources.run_audit", new_callable=AsyncMock, return_value=0)
    def test_main_cli(self, mock_run_audit: AsyncMock) -> None:
        ret = main(["--sources", "superteam"])
        self.assertEqual(ret, 0)
        mock_run_audit.assert_awaited_once_with([SOURCE_SUPERTEAM], None)


if __name__ == "__main__":
    unittest.main()
