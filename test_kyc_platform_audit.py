"""Unit tests for kyc_platform_audit.py (hermetic, no live network calls)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

import kyc_platform_audit as audit


def _make_item(
    *,
    title: str = "",
    body: str = "",
    text: str = "",
    url: str = "",
    contact: str = "",
    author: str = "",
    source_key: str = "",
    source_type: str = "",
    tags: tuple[str, ...] = (),
) -> SimpleNamespace:
    return SimpleNamespace(
        title=title,
        body=body,
        text=text,
        url=url,
        contact=contact,
        author=author,
        source_key=source_key,
        source_type=source_type,
        tags=tags,
    )


def _make_config(**overrides: Any) -> SimpleNamespace:
    defaults = {
        "superteam_targets": ("earn",),
        "tg_web_channels": ("dev_direct",),
        "github_queries": ("label:bounty",),
        "github_repos": ("org/repo",),
        "rss_feeds": ("https://example.com/feed.xml",),
        "reddit_subreddits": ("forhire",),
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


@pytest.fixture
def force_fallback_inspectors(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force fallback regex paths by masking optional shield/verifier modules."""
    monkeypatch.setitem(sys.modules, "docs_and_kyc_shield", None)
    monkeypatch.setitem(sys.modules, "direct_contact_verifier", None)


class TestParseSourcesArg:
    def test_default_sources(self) -> None:
        assert audit._parse_sources_arg(",".join(audit.DEFAULT_AUDIT_SOURCES)) == list(
            audit.DEFAULT_AUDIT_SOURCES
        )

    def test_whitespace_case_and_deduplication(self) -> None:
        assert audit._parse_sources_arg(" TG_WEB, github , tg_web, , reddit ") == [
            "tg_web",
            "github",
            "reddit",
        ]

    def test_empty_string_falls_back_to_defaults(self) -> None:
        assert audit._parse_sources_arg("   , , ") == list(audit.DEFAULT_AUDIT_SOURCES)

    def test_unsupported_source_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="Unsupported source type"):
            audit._parse_sources_arg("superteam,unknown_board")


class TestBuildSources:
    def test_builds_selected_sources_and_deduplicates(self) -> None:
        cfg = _make_config(
            superteam_targets=("earn", "earn"),
            tg_web_channels=("chan1", ""),
            github_queries=("q1",),
            github_repos=("org/repo", "q1"),
            rss_feeds=("https://example.com/rss",),
            reddit_subreddits=("pythonjobs",),
        )
        sources = audit._build_sources(
            cfg, ["superteam", "tg_web", "github", "rss", "reddit"]
        )
        pairs = [(s.source_type, s.target) for s in sources]
        assert pairs == [
            ("superteam", "earn"),
            ("tg_web", "chan1"),
            ("github", "q1"),
            ("github", "org/repo"),
            ("rss", "https://example.com/rss"),
            ("reddit", "pythonjobs"),
        ]
        assert all(s.is_active for s in sources)

    def test_filters_to_requested_source_types_only(self) -> None:
        cfg = _make_config()
        sources = audit._build_sources(cfg, ["tg_web"])
        assert [(s.source_type, s.target) for s in sources] == [("tg_web", "dev_direct")]


class TestExtractItemFields:
    def test_extracts_from_dict_and_synthesizes_text(self) -> None:
        item = {
            "title": "Build Python CLI",
            "body": "DM @alice_dev for details",
            "url": "https://github.com/org/repo/issues/12",
            "contact": "@alice_dev",
            "author": "alice",
        }
        fields = audit._extract_item_fields(item, "github", "org/repo")
        assert fields == {
            "text": "Build Python CLI\nDM @alice_dev for details",
            "title": "Build Python CLI",
            "url": "https://github.com/org/repo/issues/12",
            "contact": "@alice_dev",
            "author": "alice",
            "source_key": "org/repo",
            "source_type": "github",
        }

    def test_prefers_explicit_text_over_title_body(self) -> None:
        item = _make_item(
            title="Ignored title",
            body="Ignored body",
            text="Explicit body @bob_dev",
            source_key="custom_key",
            source_type="tg_web",
            tags=("url:https://example.com/outbound",),
        )
        fields = audit._extract_item_fields(item, "rss", "default_key")
        assert fields["text"] == "Explicit body @bob_dev"
        assert fields["source_key"] == "custom_key"
        assert fields["source_type"] == "tg_web"
        # kyc_platform_audit._extract_item_fields reads item.url directly (not tags).
        assert fields["url"] == ""

    def test_handles_none_values_on_item_object(self) -> None:
        item = SimpleNamespace(
            title=None,
            body=None,
            text=None,
            url=None,
            contact=None,
            author=None,
            source_key=None,
            source_type=None,
        )
        fields = audit._extract_item_fields(item, "rss", "feed_1")
        assert fields["text"] == ""
        assert fields["url"] == ""
        assert fields["source_key"] == "feed_1"
        assert fields["source_type"] == "rss"


class TestCallWithSupportedKwargs:
    def test_filters_to_accepted_parameters(self) -> None:
        def fn(text: str, url: str = "") -> tuple[str, str]:
            return text, url

        result = audit._call_with_supported_kwargs(
            fn, "hello", {"url": "https://a.test", "unused": "x"}
        )
        assert result == ("hello", "https://a.test")

    def test_passes_all_kwargs_for_var_keyword_callable(self) -> None:
        def fn(text: str, **kwargs: str) -> dict[str, Any]:
            return {"text": text, "kwargs": kwargs}

        result = audit._call_with_supported_kwargs(
            fn, "hi", {"url": "https://a.test", "source_type": "tg_web"}
        )
        assert result == {"text": "hi", "kwargs": {"url": "https://a.test", "source_type": "tg_web"}}


class TestResultInterpreters:
    @pytest.mark.parametrize(
        ("res", "expected"),
        [
            ({"platform_wall": True}, (True, False)),
            ({"requires_kyc": True}, (True, False)),
            ({"docs_blocked": True}, (False, True)),
            ({"requires_legal_docs": True}, (False, True)),
            ({"blocked": True, "reason": "passport required"}, (True, False)),
            ({"blocked": True, "category": "contract_docs"}, (False, True)),
            ({"blocked": False}, (False, False)),
            ((True, "kyc verification"), (True, False)),
            ((True, "llc required"), (False, True)),
            ((False, "kyc"), (False, False)),
            (True, (False, True)),
            (False, (False, False)),
            (SimpleNamespace(is_platform_wall=True), (True, False)),
            (SimpleNamespace(blocked=True, reason="identity check"), (True, False)),
            (SimpleNamespace(blocked=True, reason="invoice only"), (False, True)),
        ],
    )
    def test_interpret_docs_kyc_result(self, res: Any, expected: tuple[bool, bool]) -> None:
        assert audit._interpret_docs_kyc_result(res) == expected

    @pytest.mark.parametrize(
        ("res", "expected"),
        [
            ({"is_direct": True}, True),
            ({"has_direct_contact": False}, False),
            ({"verified": True}, True),
            ({"unknown": True}, False),
            ((True, "telegram"), True),
            ((False, "none"), False),
            (True, True),
            (False, False),
            (SimpleNamespace(direct_ok=True), True),
            (SimpleNamespace(passed=False), False),
        ],
    )
    def test_interpret_direct_contact_result(self, res: Any, expected: bool) -> None:
        assert audit._interpret_direct_contact_result(res) is expected


class TestDetermineVerdict:
    def test_empty(self) -> None:
        assert audit._determine_verdict(0, 0, 0, 0.0) == audit.VERDICT_EMPTY

    def test_purge_kyc_wall_when_ratio_ge_40_and_dominates(self) -> None:
        assert audit._determine_verdict(10, 4, 4, 20.0) == audit.VERDICT_PURGE_KYC_WALL
        assert audit._determine_verdict(10, 6, 1, 30.0) == audit.VERDICT_PURGE_KYC_WALL

    def test_purge_docs_heavy_when_docs_ratio_ge_40_and_exceeds_plat(self) -> None:
        assert audit._determine_verdict(10, 3, 5, 20.0) == audit.VERDICT_PURGE_DOCS_HEAVY

    def test_keep_clean(self) -> None:
        assert audit._determine_verdict(10, 1, 1, 60.0) == audit.VERDICT_KEEP_CLEAN
        assert audit._determine_verdict(5, 0, 0, 100.0) == audit.VERDICT_KEEP_CLEAN

    def test_review_mixed(self) -> None:
        assert audit._determine_verdict(10, 2, 1, 50.0) == audit.VERDICT_REVIEW_MIXED
        assert audit._determine_verdict(10, 3, 0, 70.0) == audit.VERDICT_REVIEW_MIXED


class TestEvaluateSourcePurity:
    def test_clean_superteam_github_source_is_keep_clean(
        self, force_fallback_inspectors: None
    ) -> None:
        items = [
            _make_item(
                title="Build Solana indexer",
                body="Apply directly via DM @sol_builder",
                url="https://github.com/org/repo/issues/101",
                contact="@sol_builder",
            ),
            _make_item(
                title="Fix async retry bug",
                body="Reach out on Telegram t.me/py_maintainer",
                url="https://github.com/org/repo/issues/102",
            ),
            {
                "title": "CLI benchmark task",
                "body": "Email dev@example.org with proposal",
                "url": "https://github.com/org/repo/issues/103",
            },
        ]
        result = audit.evaluate_source_purity("github", "org/repo", items)
        assert result == {
            "source_type": "github",
            "target": "org/repo",
            "fetched": 3,
            "platform_wall": 0,
            "docs_blocked": 0,
            "direct_ok": 3,
            "purity_pct": 100.0,
            "verdict": audit.VERDICT_KEEP_CLEAN,
            "error": "",
        }

    def test_mixed_tg_channel_is_review_mixed(
        self, force_fallback_inspectors: None
    ) -> None:
        items = [
            _make_item(text="Need scraper script, DM @client_one"),
            _make_item(text="Need FastAPI bugfix, ping @client_two"),
            _make_item(text="Task via Upwork only, send proposal"),
            _make_item(text="Short description with no contact info at all"),
        ]
        result = audit.evaluate_source_purity("tg_web", "mixed_jobs_tg", items)
        assert result["fetched"] == 4
        assert result["platform_wall"] == 1
        assert result["docs_blocked"] == 0
        assert result["direct_ok"] == 2
        assert result["purity_pct"] == 50.0
        assert result["verdict"] == audit.VERDICT_REVIEW_MIXED

    def test_kyc_heavy_source_is_purge_kyc_wall(
        self, force_fallback_inspectors: None
    ) -> None:
        items = [
            _make_item(
                text="KYC identity verification required before payout",
                url="https://example.com/job/1",
            ),
            _make_item(
                text="Must submit passport and selfie verification",
                url="https://example.com/job/2",
            ),
            _make_item(
                text="Apply on Upwork with escrow account",
                url="https://www.upwork.com/jobs/3",
            ),
            _make_item(
                text="Fiverr gig only, platform fee applies",
                url="https://www.fiverr.com/gigs/4",
            ),
            _make_item(
                text="Direct task, message @direct_owner",
                url="https://t.me/direct_owner",
            ),
        ]
        result = audit.evaluate_source_purity("rss", "kyc_heavy_mirror", items)
        assert result["fetched"] == 5
        assert result["platform_wall"] == 4
        assert result["docs_blocked"] == 0
        assert result["direct_ok"] == 1
        assert result["purity_pct"] == 20.0
        assert result["verdict"] == audit.VERDICT_PURGE_KYC_WALL

    def test_docs_heavy_source_is_purge_docs_heavy(
        self, force_fallback_inspectors: None
    ) -> None:
        items = [
            _make_item(text="Требуется ИП или ООО, оплата по безналу"),
            _make_item(text="Оформление по ТК РФ, договор ГПХ"),
            _make_item(text="Legal entity LLC required, send VAT invoice"),
            _make_item(text="Direct task, contact @clean_dev"),
            _make_item(text="Another direct task, email hi@example.com"),
        ]
        result = audit.evaluate_source_purity("tg_web", "corp_docs_channel", items)
        assert result["fetched"] == 5
        assert result["platform_wall"] == 0
        assert result["docs_blocked"] == 3
        assert result["direct_ok"] == 2
        assert result["purity_pct"] == 40.0
        assert result["verdict"] == audit.VERDICT_PURGE_DOCS_HEAVY

    def test_empty_source_preserves_error(self) -> None:
        result = audit.evaluate_source_purity(
            "rss", "https://dead.example/rss", [], error="HTTP 502 Bad Gateway"
        )
        assert result == {
            "source_type": "rss",
            "target": "https://dead.example/rss",
            "fetched": 0,
            "platform_wall": 0,
            "docs_blocked": 0,
            "direct_ok": 0,
            "purity_pct": 0.0,
            "verdict": audit.VERDICT_EMPTY,
            "error": "HTTP 502 Bad Gateway",
        }

    def test_priority_platform_wall_over_docs_and_direct(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(audit, "_inspect_docs_and_kyc", lambda _f: (True, True))
        verify_mock = AsyncMock()
        monkeypatch.setattr(audit, "_verify_direct_contact", verify_mock)

        result = audit.evaluate_source_purity(
            "tg_web", "chan", [_make_item(text="KYC + LLC + @user")]
        )
        assert result["platform_wall"] == 1
        assert result["docs_blocked"] == 0
        assert result["direct_ok"] == 0
        verify_mock.assert_not_called()


class TestFormattingAndSorting:
    def test_truncate(self) -> None:
        assert audit._truncate("short", 10) == "short"
        assert audit._truncate("exact10chr", 10) == "exact10chr"
        assert audit._truncate("abcdefghijklmnop", 8) == "abcdefg…"

    def test_row_sort_key_orders_by_purity_then_direct_then_blocks(self) -> None:
        rows = [
            {
                "source_type": "rss",
                "target": "b",
                "fetched": 5,
                "platform_wall": 3,
                "docs_blocked": 0,
                "direct_ok": 1,
                "purity_pct": 20.0,
                "verdict": audit.VERDICT_PURGE_KYC_WALL,
            },
            {
                "source_type": "superteam",
                "target": "a",
                "fetched": 4,
                "platform_wall": 0,
                "docs_blocked": 0,
                "direct_ok": 4,
                "purity_pct": 100.0,
                "verdict": audit.VERDICT_KEEP_CLEAN,
            },
            {
                "source_type": "github",
                "target": "c",
                "fetched": 10,
                "platform_wall": 0,
                "docs_blocked": 0,
                "direct_ok": 10,
                "purity_pct": 100.0,
                "verdict": audit.VERDICT_KEEP_CLEAN,
            },
        ]
        ordered = sorted(rows, key=audit._row_sort_key)
        assert [r["target"] for r in ordered] == ["c", "a", "b"]

    def test_render_table_includes_headers_and_rows(self) -> None:
        long_target = "https://very-long-domain.example.com/some/very/deep/feed.xml"
        rows = [
            {
                "source_type": "superteam",
                "target": long_target,
                "fetched": 5,
                "platform_wall": 0,
                "docs_blocked": 0,
                "direct_ok": 5,
                "purity_pct": 100.0,
                "verdict": audit.VERDICT_KEEP_CLEAN,
            }
        ]
        table = audit._render_table(rows)
        assert "No-Docs & No-KYC Purity Leaderboard" in table
        assert "PURITY_%" in table
        assert "100.0%" in table
        assert "KEEP_CLEAN" in table
        assert audit._truncate(long_target, 34) in table


class TestRunAuditAndCLI:
    def test_run_audit_no_active_sources_returns_one(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        empty_cfg = _make_config(
            superteam_targets=(),
            tg_web_channels=(),
            github_queries=(),
            github_repos=(),
            rss_feeds=(),
            reddit_subreddits=(),
        )
        monkeypatch.setattr(audit, "load_bot_config", lambda **_kw: empty_cfg)
        rc = asyncio.run(audit.run_audit(["superteam"], None))
        assert rc == 1
        assert "No active sources found" in capsys.readouterr().err

    def test_run_audit_prints_table_and_writes_json_report(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        force_fallback_inspectors: None,
    ) -> None:
        cfg = _make_config(
            superteam_targets=("earn",),
            tg_web_channels=("kyc_chan",),
            github_queries=(),
            github_repos=(),
            rss_feeds=("https://dead.example/rss",),
            reddit_subreddits=(),
        )
        fake_results = [
            SimpleNamespace(
                source_type="superteam",
                target="earn",
                items=[_make_item(text="Build tool, DM @builder_one")],
                error="",
            ),
            SimpleNamespace(
                source_type="tg_web",
                target="kyc_chan",
                items=[_make_item(text="KYC passport required")],
                error="",
            ),
            SimpleNamespace(
                source_type="rss",
                target="https://dead.example/rss",
                items=[],
                error="timeout",
            ),
        ]

        class FakeFetcher:
            def __init__(self, _config: Any, max_concurrency: int = 8) -> None:
                self.max_concurrency = max_concurrency

            async def fetch_sources(self, _sources: list[Any]) -> list[Any]:
                return fake_results

        monkeypatch.setattr(audit, "load_bot_config", lambda **_kw: cfg)
        monkeypatch.setattr(audit, "ExternalRadarFetcher", FakeFetcher)

        out_file = tmp_path / "reports" / "purity.json"
        rc = asyncio.run(audit.run_audit(["superteam", "tg_web", "rss"], out_file))
        assert rc == 0

        stdout = capsys.readouterr().out
        assert "No-Docs & No-KYC Purity Leaderboard" in stdout
        assert "Recommended to review/purge:" in stdout
        assert "tg_web:kyc_chan -> PURGE_KYC_WALL" in stdout
        assert "rss:https://dead.example/rss -> EMPTY (timeout)" in stdout

        payload = json.loads(out_file.read_text(encoding="utf-8"))
        assert payload["summary"] == {
            "total_sources": 3,
            "keep_clean": 1,
            "review_mixed": 0,
            "purge_kyc_wall": 1,
            "purge_docs_heavy": 0,
            "empty": 1,
        }
        assert payload["sources"][0]["verdict"] == audit.VERDICT_KEEP_CLEAN
        assert set(row["verdict"] for row in payload["sources"]) == {
            audit.VERDICT_KEEP_CLEAN,
            audit.VERDICT_PURGE_KYC_WALL,
            audit.VERDICT_EMPTY,
        }

    def test_main_parses_cli_args_and_delegates(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        captured: dict[str, Any] = {}

        async def fake_run_audit(source_types: list[str], json_out: Path | None) -> int:
            captured["source_types"] = source_types
            captured["json_out"] = json_out
            return 0

        monkeypatch.setattr(audit, "run_audit", fake_run_audit)
        out_file = tmp_path / "audit.json"
        rc = audit.main(["--sources", "tg_web, github", "--json-out", str(out_file)])
        assert rc == 0
        assert captured == {"source_types": ["tg_web", "github"], "json_out": out_file}

    def test_main_rejects_invalid_source(self) -> None:
        with pytest.raises(ValueError, match="Unsupported source type"):
            audit.main(["--sources", "invalid_source"])
