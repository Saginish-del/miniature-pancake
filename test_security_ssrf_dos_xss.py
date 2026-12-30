"""Offline security & resilience test suite covering SSRF, DoS, XSS, gather isolation, and SQLite WAL."""

from __future__ import annotations

import asyncio
import importlib
import inspect
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from contracts import ExternalItem, Lead, ScanReport, SOURCE_RSS, SOURCE_TELEGRAM, STATUS_NEW
from scout_service import ScoutService
import us_jobicy_fetcher
import us_opire_fiat_fetcher
import us_pipeline_runner
import us_reddit_direct_fetcher

_OVER_5MB = 6 * 1024 * 1024
_OVER_6MB = 7 * 1024 * 1024
_DISALLOWED_SCHEMES = ("file:///etc/passwd", "ftp://evil.com/payload")


class _FakeHeaders:
    """Minimal HTTP headers double supporting get_content_charset()."""

    def get_content_charset(self, failobj: str | None = None) -> str | None:
        return "utf-8" if failobj is None else failobj

    def get(self, key: str, default: str | None = None) -> str | None:
        if key.lower() == "content-type":
            return "application/json; charset=utf-8"
        return default


class _OversizedHTTPResponse:
    """Fake urlopen response simulating an oversized body without allocating huge buffers."""

    def __init__(self, total_bytes: int = _OVER_5MB, status: int = 200) -> None:
        self.total_bytes = total_bytes
        self.status = status
        self.code = status
        self.headers = _FakeHeaders()
        self.read_args: list[int | None] = []

    def getcode(self) -> int:
        return self.status

    def read(self, amt: int | None = -1) -> bytes:
        self.read_args.append(amt)
        if amt is None or amt < 0:
            return b"A" * self.total_bytes
        return b"A" * min(int(amt), self.total_bytes)

    def __enter__(self) -> _OversizedHTTPResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def _import_optional_module(module_name: str):
    """Import a sibling module or skip cleanly if absent in an isolated workspace."""
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        raise unittest.SkipTest(f"Module {module_name!r} is not importable: {exc}") from exc


def _find_url_validator(module):
    for name, obj in inspect.getmembers(module, inspect.isfunction):
        if obj.__module__ != module.__name__:
            continue
        low = name.lower()
        if "validate" in low and "url" in low:
            return obj
    return None


def _find_fetcher_class(module):
    for name, obj in inspect.getmembers(module, inspect.isclass):
        if obj.__module__ != module.__name__:
            continue
        if name.endswith("Fetcher"):
            return obj
    return None


def _instantiate_fetcher(cls, url: str):
    """Instantiate a fetcher class, injecting ``url`` when supported."""
    sig = inspect.signature(cls.__init__)
    for param_name in ("api_url", "url", "feed_url", "base_url"):
        if param_name in sig.parameters:
            return cls(**{param_name: url})
    return cls()


def _assert_generic_fetcher_rejects_ssrf(testcase: unittest.TestCase, module_name: str) -> None:
    module = _import_optional_module(module_name)
    validator = _find_url_validator(module)
    fetcher_cls = _find_fetcher_class(module)

    with patch("urllib.request.urlopen", side_effect=AssertionError("network call attempted")):
        for bad_url in _DISALLOWED_SCHEMES:
            if validator is not None:
                with testcase.assertRaises(ValueError, msg=f"{module_name} accepted {bad_url}"):
                    validator(bad_url)
                continue

            if fetcher_cls is None:
                testcase.fail(f"No URL validator or Fetcher class found in {module_name}")

            fetcher = _instantiate_fetcher(fetcher_cls, bad_url)
            if hasattr(fetcher, "_fetch_url"):
                with testcase.assertRaises(ValueError, msg=f"{module_name} accepted {bad_url}"):
                    fetcher._fetch_url(bad_url)
            elif hasattr(fetcher, "_fetch_json_sync"):
                with testcase.assertRaises(ValueError, msg=f"{module_name} accepted {bad_url}"):
                    fetcher._fetch_json_sync()
            elif hasattr(fetcher, "_fetch_sync"):
                with testcase.assertRaises(ValueError, msg=f"{module_name} accepted {bad_url}"):
                    fetcher._fetch_sync()
            else:
                result = asyncio.run(fetcher.fetch())
                testcase.assertTrue(
                    bool(getattr(result, "error", "")),
                    f"{module_name} did not report error for {bad_url}",
                )


def _assert_generic_fetcher_bounds_response(
    testcase: unittest.TestCase,
    module_name: str,
    *,
    total_bytes: int = _OVER_5MB,
    max_read_bytes: int = 5 * 1024 * 1024,
) -> None:
    module = _import_optional_module(module_name)
    fetcher_cls = _find_fetcher_class(module)
    if fetcher_cls is None:
        testcase.fail(f"No Fetcher class found in {module_name}")

    response = _OversizedHTTPResponse(total_bytes=total_bytes, status=200)
    fetcher = _instantiate_fetcher(fetcher_cls, "https://example.com/api/jobs")

    def _invoke() -> None:
        if hasattr(fetcher, "_fetch_url"):
            try:
                fetcher._fetch_url("https://example.com/api/jobs")
            except ValueError:
                pass
        elif hasattr(fetcher, "_fetch_json_sync"):
            try:
                fetcher._fetch_json_sync()
            except ValueError:
                pass
        elif hasattr(fetcher, "fetch"):
            result = asyncio.run(fetcher.fetch())
            testcase.assertTrue(
                bool(getattr(result, "error", "")) or len(getattr(result, "items", ())) == 0,
                f"{module_name} unexpectedly accepted oversized payload",
            )
        else:
            testcase.fail(f"No fetch method found on {fetcher_cls.__name__} in {module_name}")

    with patch("urllib.request.urlopen", return_value=response):
        if hasattr(module, "aiohttp"):
            with patch.object(module, "aiohttp", None):
                _invoke()
        else:
            _invoke()

    testcase.assertTrue(
        response.read_args,
        f"{module_name} did not read from mocked HTTP response",
    )
    first_read = response.read_args[0]
    testcase.assertIsNotNone(
        first_read,
        f"{module_name} performed an unbounded response.read()",
    )
    testcase.assertGreater(first_read, 0)
    testcase.assertLessEqual(
        first_read,
        max_read_bytes,
        f"{module_name} attempted to read >{max_read_bytes} bytes ({first_read} bytes)",
    )


def _instantiate_sqlite_component(module, db_path: Path):
    """Locate and instantiate a SQLite-backed class or factory in ``module``."""
    path_params = ("db_path", "path", "cache_path", "sqlite_path", "db")
    candidates = []
    for name, obj in inspect.getmembers(module, inspect.isclass):
        if obj.__module__ != module.__name__:
            continue
        if name.endswith(("Error", "Row", "Record", "Entry", "Match", "Result", "Item", "Stats")):
            continue
        sig = inspect.signature(obj.__init__)
        if any(p in sig.parameters for p in path_params):
            candidates.append((name, obj, sig))

    if not candidates:
        raise AssertionError(f"No SQLite-backed class accepting a path found in {module.__name__}")

    _, cls, sig = candidates[0]
    for param_name in path_params:
        if param_name in sig.parameters:
            value = str(db_path) if param_name == "db" else db_path
            return cls(**{param_name: value})
    return cls(db_path)


def _extract_sqlite_conn(obj):
    for attr in ("_conn", "conn", "_connection", "connection"):
        conn = getattr(obj, attr, None)
        if isinstance(conn, sqlite3.Connection):
            return conn
    return None


def _assert_sqlite_wal_and_busy_timeout(testcase: unittest.TestCase, module_name: str) -> None:
    module = _import_optional_module(module_name)
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / f"{module_name}.db"
        instance = _instantiate_sqlite_component(module, db_path)
        conn = _extract_sqlite_conn(instance)
        try:
            if conn is not None:
                journal_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
                busy_timeout = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
                testcase.assertEqual(
                    journal_mode,
                    "wal",
                    f"{module_name} journal_mode is {journal_mode!r}, expected 'wal'",
                )
                testcase.assertGreaterEqual(
                    busy_timeout,
                    5000,
                    f"{module_name} busy_timeout is {busy_timeout}, expected >= 5000",
                )
            else:
                with sqlite3.connect(db_path) as check_conn:
                    journal_mode = str(
                        check_conn.execute("PRAGMA journal_mode").fetchone()[0]
                    ).lower()
                testcase.assertEqual(
                    journal_mode,
                    "wal",
                    f"{module_name} DB file journal_mode is {journal_mode!r}, expected 'wal'",
                )
        finally:
            close_fn = getattr(instance, "close", None)
            if callable(close_fn):
                close_fn()


def _make_dummy_scout_service() -> ScoutService:
    config = SimpleNamespace(
        router_url="http://127.0.0.1:1",
        filter_model="test-model",
        filter_tpm_limit=1000,
        llm_batch_size=1,
        llm_filter_enabled=False,
        telegram_enabled=True,
        reddit_enabled=True,
        github_enabled=True,
        rss_enabled=True,
        superteam_enabled=False,
        tg_web_enabled=False,
        min_score=40,
        min_budget_usd=50.0,
        crypto_only_external=False,
        channels=(),
        reddit_subreddits=(),
        github_queries=(),
        github_repos=(),
        rss_feeds=(),
        superteam_targets=(),
        tg_web_channels=(),
        max_post_age_hours=48,
        reddit_max_age_hours=48,
        github_max_age_hours=48,
        rss_max_age_hours=48,
        superteam_max_age_hours=48,
        tg_web_max_age_hours=48,
        content_dedup_hours=24,
        fetch_limit=20,
        llm_concurrency=1,
        auto_draft_enabled=False,
        session_path=Path("/tmp/nonexistent.session"),
        tg_api_id=1,
        tg_api_hash="dummy",
    )
    storage = SimpleNamespace(
        get_setting=lambda key, default=None: None,
        list_channels=lambda active_only=True: [],
        list_sources=lambda active_only=False: [],
        save_leads=lambda leads: list(leads),
    )
    post_filter = SimpleNamespace(analyze_posts_batch_async=AsyncMock(return_value=[]))
    external_fetcher = SimpleNamespace(fetch_sources=AsyncMock(return_value=[]))
    return ScoutService(
        config=config,
        storage=storage,
        post_filter=post_filter,
        external_fetcher=external_fetcher,
        health_tracker=None,
    )


class TestSSRFSchemeValidation(unittest.TestCase):
    """Verify disallowed URL schemes are rejected by all hardened fetchers."""

    def test_jobicy_rejects_disallowed_schemes(self) -> None:
        for bad_url in _DISALLOWED_SCHEMES:
            with self.assertRaises(ValueError):
                us_jobicy_fetcher._validate_url(bad_url)

    def test_reddit_direct_rejects_disallowed_schemes(self) -> None:
        fetcher = us_reddit_direct_fetcher.USRedditDirectFetcher()
        with patch("urllib.request.urlopen", side_effect=AssertionError("network call attempted")):
            for bad_url in _DISALLOWED_SCHEMES:
                with self.assertRaises(ValueError):
                    fetcher._fetch_url(bad_url)

    def test_opire_rejects_disallowed_schemes(self) -> None:
        for bad_url in _DISALLOWED_SCHEMES:
            with self.assertRaises(ValueError):
                us_opire_fiat_fetcher._validate_api_url(bad_url)
            fetcher = us_opire_fiat_fetcher.USOpireFiatFetcher(api_url=bad_url)
            with patch("urllib.request.urlopen", side_effect=AssertionError("network call attempted")):
                with self.assertRaises(ValueError):
                    fetcher._fetch_json_sync()

    def test_remotive_rejects_disallowed_schemes(self) -> None:
        module = _import_optional_module("us_remotive_fetcher")
        fetcher = module.USRemotiveFetcher()
        with patch("urllib.request.urlopen", side_effect=AssertionError("network call attempted")):
            for bad_url in _DISALLOWED_SCHEMES:
                with self.assertRaises(ValueError, msg=f"us_remotive_fetcher accepted {bad_url}"):
                    fetcher._fetch_sync(bad_url, {}, 10, 72, False)

    def test_workingnomads_rejects_disallowed_schemes(self) -> None:
        _assert_generic_fetcher_rejects_ssrf(self, "us_workingnomads_fetcher")

    def test_github_fiat_rejects_disallowed_schemes(self) -> None:
        _assert_generic_fetcher_rejects_ssrf(self, "us_github_fiat_fetcher")

    def test_remoteok_rejects_disallowed_schemes(self) -> None:
        _assert_generic_fetcher_rejects_ssrf(self, "us_remoteok_fetcher")


class TestMemoryDoSBoundedReads(unittest.TestCase):
    """Verify fetchers cap or reject oversized HTTP responses without unbounded reads."""

    def test_jobicy_rejects_oversized_response(self) -> None:
        response = _OversizedHTTPResponse()
        with patch("urllib.request.urlopen", return_value=response):
            result = asyncio.run(us_jobicy_fetcher.USJobicyFetcher().fetch())
        self.assertEqual(result.items, [])
        self.assertIn("maximum size", result.error.lower())
        self.assertEqual(response.read_args, [us_jobicy_fetcher.MAX_RESPONSE_BYTES])

    def test_reddit_direct_rejects_oversized_response(self) -> None:
        response = _OversizedHTTPResponse()
        fetcher = us_reddit_direct_fetcher.USRedditDirectFetcher()
        with patch("urllib.request.urlopen", return_value=response):
            with self.assertRaises(ValueError) as ctx:
                fetcher._fetch_url("https://www.reddit.com/r/forhire/new/.json?limit=25")
        self.assertIn("maximum size", str(ctx.exception).lower())
        self.assertEqual(response.read_args, [us_reddit_direct_fetcher.MAX_RESPONSE_BYTES])

    def test_opire_rejects_oversized_response(self) -> None:
        response = _OversizedHTTPResponse()
        fetcher = us_opire_fiat_fetcher.USOpireFiatFetcher()
        with patch("urllib.request.urlopen", return_value=response):
            with self.assertRaises(ValueError) as ctx:
                fetcher._fetch_json_sync()
        self.assertIn("maximum size", str(ctx.exception).lower())
        self.assertEqual(response.read_args, [us_opire_fiat_fetcher.MAX_RESPONSE_BYTES])

    def test_remotive_bounds_or_rejects_oversized_response(self) -> None:
        _assert_generic_fetcher_bounds_response(self, "us_remotive_fetcher")

    def test_workingnomads_bounds_or_rejects_oversized_response(self) -> None:
        _assert_generic_fetcher_bounds_response(self, "us_workingnomads_fetcher")

    def test_github_fiat_bounds_or_rejects_oversized_response(self) -> None:
        _assert_generic_fetcher_bounds_response(self, "us_github_fiat_fetcher")

    def test_remoteok_bounds_or_rejects_oversized_response(self) -> None:
        _assert_generic_fetcher_bounds_response(
            self,
            "us_remoteok_fetcher",
            total_bytes=_OVER_6MB,
            max_read_bytes=6 * 1024 * 1024 + 1,
        )


class TestHTMLDigestXSSProtection(unittest.TestCase):
    """Verify fallback HTML digest blocks javascript: URLs and escapes untrusted markup."""

    def _build_report(self, *, url: str, title: str, contact: str) -> us_pipeline_runner.USScanReport:
        item = ExternalItem(
            source_type=SOURCE_RSS,
            source_key="us_test",
            external_id="xss-1",
            title=title,
            text="Build Python automation",
            url=url,
            contact=contact,
        )
        lead = Lead(
            chat_id="us_test",
            message_id=1,
            text="Build Python automation",
            chat_title="us_test",
            msg_link=url,
            contact=contact,
            budget="$500 USD",
            relevance_score=85,
            status=STATUS_NEW,
            title=title,
            source_type=SOURCE_RSS,
            source_key="us_test",
            external_id="xss-1",
        )
        evaluation = SimpleNamespace(
            total_score=85,
            net_usd_on_card=480.0,
            recommended_rail="Wise",
            kz_timezone_badge="Async",
        )
        order = us_pipeline_runner.USMatchedOrder(
            lead=lead,
            evaluation=evaluation,
            outreach=SimpleNamespace(recommended_rail="Wise"),
            item=item,
        )
        return us_pipeline_runner.USScanReport(sources_scanned=1, total_fetched=1, matched=[order])

    def test_export_html_blocks_javascript_href(self) -> None:
        report = self._build_report(
            url="javascript:alert(1)",
            title="Normal Job Title",
            contact="client@example.com",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "digest.html"
            with patch.object(us_pipeline_runner, "_digest_mod", None):
                us_pipeline_runner._export_html(report, out_path)
            html_text = out_path.read_text(encoding="utf-8")
        self.assertNotIn("javascript:alert(1)", html_text.lower())
        self.assertNotIn("<a href=", html_text.lower())
        self.assertIn("Normal Job Title", html_text)

    def test_export_html_escapes_script_in_title_and_contact(self) -> None:
        report = self._build_report(
            url="https://example.com/jobs/1",
            title="<script>alert('title')</script>",
            contact="<script>alert('contact')</script>",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "digest.html"
            with patch.object(us_pipeline_runner, "_digest_mod", None):
                us_pipeline_runner._export_html(report, out_path)
            html_text = out_path.read_text(encoding="utf-8")
        self.assertNotIn("<script>", html_text.lower())
        self.assertIn("&lt;script&gt;alert(&#x27;title&#x27;)&lt;/script&gt;", html_text)
        self.assertIn("&lt;script&gt;alert(&#x27;contact&#x27;)&lt;/script&gt;", html_text)

    def test_export_html_allows_safe_https_href_with_noopener(self) -> None:
        report = self._build_report(
            url="https://example.com/jobs/42",
            title="Safe Job",
            contact="hiring@example.com",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "digest.html"
            with patch.object(us_pipeline_runner, "_digest_mod", None):
                us_pipeline_runner._export_html(report, out_path)
            html_text = out_path.read_text(encoding="utf-8")
        self.assertIn("href='https://example.com/jobs/42'", html_text)
        self.assertIn("rel='noopener noreferrer'", html_text)


class TestScoutServiceGatherIsolation(unittest.TestCase):
    """Verify ScoutService.scan_all isolates task failures into report.errors."""

    def test_scan_all_isolates_telegram_task_exception(self) -> None:
        service = _make_dummy_scout_service()
        healthy_lead = Lead(
            chat_id="us_opire_usd",
            message_id=101,
            text="Python API task $300",
            relevance_score=80,
            source_type=SOURCE_RSS,
            source_key="us_opire_usd",
        )
        healthy_report = ScanReport(
            matched_orders=1,
            new_leads=[healthy_lead],
            scanned_sources=2,
            fetched_items=5,
        )
        with (
            patch.object(service, "scan_once", AsyncMock(side_effect=RuntimeError("tg boom"))),
            patch.object(service, "scan_external_once", AsyncMock(return_value=healthy_report)),
        ):
            report = asyncio.run(service.scan_all())

        self.assertEqual(report.matched_orders, 1)
        self.assertEqual(len(report.new_leads), 1)
        self.assertEqual(report.scanned_sources, 2)
        self.assertTrue(any("tg boom" in err for err in report.errors))

    def test_scan_all_isolates_external_task_exception(self) -> None:
        service = _make_dummy_scout_service()
        healthy_lead = Lead(
            chat_id="@test_channel",
            message_id=202,
            text="Need backend bot developer $400",
            relevance_score=85,
            source_type=SOURCE_TELEGRAM,
            source_key="@test_channel",
        )
        healthy_report = ScanReport(
            scanned_chats=3,
            fetched_messages=10,
            matched_orders=1,
            new_leads=[healthy_lead],
        )
        with (
            patch.object(service, "scan_once", AsyncMock(return_value=healthy_report)),
            patch.object(service, "scan_external_once", AsyncMock(side_effect=RuntimeError("ext boom"))),
        ):
            report = asyncio.run(service.scan_all())

        self.assertEqual(report.matched_orders, 1)
        self.assertEqual(len(report.new_leads), 1)
        self.assertEqual(report.scanned_chats, 3)
        self.assertTrue(any("ext boom" in err for err in report.errors))


class TestSQLiteWALAndBusyTimeout(unittest.TestCase):
    """Verify SQLite-backed modules enable WAL mode and busy_timeout >= 5000ms."""

    def test_http_cache_wal_and_busy_timeout(self) -> None:
        _assert_sqlite_wal_and_busy_timeout(self, "http_cache")

    def test_us_payout_tracker_wal_and_busy_timeout(self) -> None:
        _assert_sqlite_wal_and_busy_timeout(self, "us_payout_tracker")

    def test_lead_crm_wal_and_busy_timeout(self) -> None:
        _assert_sqlite_wal_and_busy_timeout(self, "lead_crm")

    def test_bounty_claim_tracker_wal_and_busy_timeout(self) -> None:
        _assert_sqlite_wal_and_busy_timeout(self, "bounty_claim_tracker")

    def test_watchlist_matcher_wal_and_busy_timeout(self) -> None:
        _assert_sqlite_wal_and_busy_timeout(self, "watchlist_matcher")


if __name__ == "__main__":
    unittest.main()
