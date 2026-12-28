"""Integration tests for ScoutService + SourceHealthTracker (zero network calls)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
import unittest
from typing import Any

from contracts import (
    DEFAULT_LLM_CONCURRENCY,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
    BotConfig,
    ExternalFetchResult,
    ExternalItem,
    ExternalSource,
    PostFilterResult,
    SourceType,
)
from scout_service import ScoutService
from source_health import SourceHealthTracker, compute_health_score
from storage import LeadStorage

_DEAD_RSS_URL = "https://dead.example/rss"


class _StubPostFilter:
    """Deterministic PostFilterProtocol stub requiring no LLM or network access."""

    def _classify(self, text: str, *, source_type: str = "", title: str = "") -> PostFilterResult:
        if source_type == SOURCE_SUPERTEAM:
            return PostFilterResult(
                is_order=True,
                relevance_score=90,
                title=title or "Clean Bounty",
                budget="$500 USDC",
                stack=["python"],
                category="dev",
                contact="@bounty_author",
                reason="clean_crypto_bounty",
                used_llm=True,
                is_crypto_payment=True,
                payment_methods=["usdc"],
                budget_usd=500.0,
                draft_reply="Interested in completing this bounty.",
                language="en",
            )
        return PostFilterResult(
            is_order=False,
            relevance_score=10,
            title=title,
            reason="stub_rejected_non_bounty",
            used_llm=True,
        )

    def analyze_post(
        self,
        text: str,
        *,
        sender_username: str | None = None,
        sender_id: int | None = None,
        chat_username: str = "",
        source_type: SourceType = SOURCE_SUPERTEAM,
        title: str = "",
        flair: str = "",
        min_budget_usd: float | None = None,
        min_hourly_usd: float | None = None,
    ) -> PostFilterResult:
        return self._classify(text, source_type=str(source_type), title=title)

    async def analyze_post_async(
        self,
        text: str,
        *,
        sender_username: str | None = None,
        sender_id: int | None = None,
        chat_username: str = "",
        source_type: SourceType = SOURCE_SUPERTEAM,
        title: str = "",
        flair: str = "",
        min_budget_usd: float | None = None,
        min_hourly_usd: float | None = None,
    ) -> PostFilterResult:
        return self._classify(text, source_type=str(source_type), title=title)

    async def analyze_posts_batch_async(
        self,
        posts: Sequence[dict[str, Any]],
        *,
        concurrency: int = DEFAULT_LLM_CONCURRENCY,
        batch_size: int | None = None,
    ) -> list[PostFilterResult]:
        return [
            self._classify(
                str(p.get("text") or ""),
                source_type=str(p.get("source_type") or ""),
                title=str(p.get("title") or ""),
            )
            for p in posts
        ]


class _FakeExternalFetcher:
    """Fake ExternalFetcherProtocol returning preconfigured results with zero HTTP calls."""

    def __init__(self, results: Sequence[ExternalFetchResult]) -> None:
        self._results = list(results)
        self.calls: int = 0

    async def fetch_sources(
        self,
        sources: Sequence[ExternalSource],
    ) -> list[ExternalFetchResult]:
        self.calls += 1
        return list(self._results)


def _make_config() -> BotConfig:
    return BotConfig(
        tg_api_id=12345,
        tg_api_hash="test_hash",
        channels=(),
        reddit_subreddits=(),
        github_queries=(),
        github_repos=(),
        rss_feeds=(_DEAD_RSS_URL,),
        superteam_targets=("bounty",),
        tg_web_channels=("hr_spam",),
        min_score=50,
        min_budget_usd=30.0,
        min_hourly_usd=15.0,
        crypto_only_external=False,
        no_legal_docs_only=True,
        auto_draft_enabled=True,
        llm_filter_enabled=True,
    )


def _build_fetch_results() -> list[ExternalFetchResult]:
    now_iso = datetime.now(timezone.utc).isoformat()

    superteam_items = [
        ExternalItem(
            source_type=SOURCE_SUPERTEAM,
            source_key="superteam:bounty",
            external_id="st-bounty-1",
            title="Build Solana Rust indexer for NFT swaps",
            text=(
                "Build Solana Rust indexer for NFT swaps using Anchor events and PostgreSQL. "
                "Reward $900 USDC paid directly to wallet on completion."
            ),
            body="Implement Anchor event listener with retry queue and REST endpoint for swap history.",
            url="https://earn.superteam.fun/listings/bounty/st-bounty-1",
            published_at=now_iso,
            author="solana_team",
            contact="@solana_team",
            chat_title="Superteam Earn",
            tags=["rust", "solana"],
            budget_hint="$900 USDC",
            is_crypto_hint=True,
        ),
        ExternalItem(
            source_type=SOURCE_SUPERTEAM,
            source_key="superteam:bounty",
            external_id="st-bounty-2",
            title="Create Telegram Mini App analytics dashboard",
            text=(
                "Create Telegram Mini App analytics dashboard with React TypeScript and TonConnect. "
                "Bounty budget $650 USDT settled via TON wallet."
            ),
            body="Build charts for daily active wallets, retention cohorts, and referral conversions.",
            url="https://earn.superteam.fun/listings/bounty/st-bounty-2",
            published_at=now_iso,
            author="ton_builder",
            contact="@ton_builder",
            chat_title="Superteam Earn",
            tags=["typescript", "ton"],
            budget_hint="$650 USDT",
            is_crypto_hint=True,
        ),
        ExternalItem(
            source_type=SOURCE_SUPERTEAM,
            source_key="superteam:bounty",
            external_id="st-bounty-3",
            title="Develop Python FastAPI webhook alerting bot",
            text=(
                "Develop Python FastAPI webhook alerting bot monitoring smart contract gas spikes. "
                "Fixed reward $450 USDC for open-source PR."
            ),
            body="Containerize with Docker Compose, add unit tests, and push alerts to Telegram chat.",
            url="https://earn.superteam.fun/listings/bounty/st-bounty-3",
            published_at=now_iso,
            author="infra_dao",
            contact="@infra_dao",
            chat_title="Superteam Earn",
            tags=["python", "fastapi"],
            budget_hint="$450 USDC",
            is_crypto_hint=True,
        ),
    ]

    hr_spam_items = [
        ExternalItem(
            source_type=SOURCE_TG_WEB,
            source_key="tg_web:hr_spam",
            external_id="tgw-hr-1",
            title="Ищем разработчика по ИП или ТОО",
            text=(
                "Ищем Python разработчика в штат. Оформление строго по ИП или ТОО, "
                "подписание договора и актов выполненных работ. Оплата по счету."
            ),
            body="Требуется наличие ИП/ТОО для официального договора и закрывающих документов.",
            url="https://t.me/hr_spam/101",
            published_at=now_iso,
            author="hr_agency_kz",
            contact="@hr_agency_kz",
            chat_title="@hr_spam",
        ),
        ExternalItem(
            source_type=SOURCE_TG_WEB,
            source_key="tg_web:hr_spam",
            external_id="tgw-hr-2",
            title="Нужен backend по договору ГПХ",
            text=(
                "Требуется Go разработчик. Работа только через ИП/ТОО/ООО по договору, "
                "нужны закрывающие документы и KYC проверка."
            ),
            body="Без ИП или ТОО отклики не рассматриваем, безналичный расчет.",
            url="https://t.me/hr_spam/102",
            published_at=now_iso,
            author="recruiter_corp",
            contact="@recruiter_corp",
            chat_title="@hr_spam",
        ),
    ]

    return [
        ExternalFetchResult(
            source_type=SOURCE_SUPERTEAM,
            target="bounty",
            items=superteam_items,
        ),
        ExternalFetchResult(
            source_type=SOURCE_TG_WEB,
            target="hr_spam",
            items=hr_spam_items,
        ),
        ExternalFetchResult(
            source_type=SOURCE_RSS,
            target=_DEAD_RSS_URL,
            items=[],
            error="HTTP 503 Service Unavailable",
        ),
    ]


class TestSourceHealthIntegration(unittest.IsolatedAsyncioTestCase):
    """Integration tests verifying ScoutService records source health accurately."""

    def setUp(self) -> None:
        self.storage = LeadStorage(":memory:")
        self.config = _make_config()
        self.post_filter = _StubPostFilter()
        self.fetcher = _FakeExternalFetcher(_build_fetch_results())
        self.service = ScoutService(
            config=self.config,
            storage=self.storage,
            post_filter=self.post_filter,
            external_fetcher=self.fetcher,
        )

    def tearDown(self) -> None:
        self.storage.close()

    async def test_scan_external_once_records_metrics_for_all_sources(self) -> None:
        self.assertIsInstance(self.service.health_tracker, SourceHealthTracker)
        tracker = self.service.health_tracker
        assert tracker is not None

        report = await self.service.scan_external_once()

        self.assertEqual(report.scanned_sources, 3)
        self.assertEqual(report.fetched_items, 5)
        self.assertEqual(len(report.new_leads), 3)
        self.assertEqual(len(report.errors), 1)
        self.assertIn(_DEAD_RSS_URL, report.errors[0])

        # 1. Healthy source: superteam:bounty (3 fetched, 3 yielded, 0 HR blocked, 0 errors)
        st_metrics = tracker.get_metrics(SOURCE_SUPERTEAM, "bounty")
        self.assertIsNotNone(st_metrics)
        assert st_metrics is not None
        self.assertEqual(st_metrics.runs, 1)
        self.assertEqual(st_metrics.fetched_total, 3)
        self.assertEqual(st_metrics.leads_yielded, 3)
        self.assertEqual(st_metrics.legal_docs_blocked, 0)
        self.assertEqual(st_metrics.error_streak, 0)
        self.assertEqual(st_metrics.last_error, "")
        self.assertEqual(st_metrics.health_score, compute_health_score(3, 3, 0, 0))

        # 2. HR-heavy source: tg_web:hr_spam (2 fetched, 0 yielded, 2 HR blocked, 0 errors)
        hr_metrics = tracker.get_metrics(SOURCE_TG_WEB, "hr_spam")
        self.assertIsNotNone(hr_metrics)
        assert hr_metrics is not None
        self.assertEqual(hr_metrics.runs, 1)
        self.assertEqual(hr_metrics.fetched_total, 2)
        self.assertEqual(hr_metrics.leads_yielded, 0)
        self.assertEqual(hr_metrics.legal_docs_blocked, 2)
        self.assertEqual(hr_metrics.error_streak, 0)
        self.assertEqual(hr_metrics.last_error, "")
        self.assertEqual(hr_metrics.health_score, compute_health_score(2, 0, 2, 0))

        # 3. Errored source: rss:https://dead.example/rss (0 fetched, 0 yielded, 0 HR blocked, 1 error)
        rss_metrics = tracker.get_metrics(SOURCE_RSS, _DEAD_RSS_URL)
        self.assertIsNotNone(rss_metrics)
        assert rss_metrics is not None
        self.assertEqual(rss_metrics.runs, 1)
        self.assertEqual(rss_metrics.fetched_total, 0)
        self.assertEqual(rss_metrics.leads_yielded, 0)
        self.assertEqual(rss_metrics.legal_docs_blocked, 0)
        self.assertEqual(rss_metrics.error_streak, 1)
        self.assertEqual(rss_metrics.last_error, "HTTP 503 Service Unavailable")
        self.assertEqual(rss_metrics.health_score, compute_health_score(0, 0, 0, 1))

    async def test_healthy_source_scores_higher_than_hr_and_errored_sources(self) -> None:
        tracker = self.service.health_tracker
        assert tracker is not None

        await self.service.scan_external_once()

        st_metrics = tracker.get_metrics(SOURCE_SUPERTEAM, "bounty")
        hr_metrics = tracker.get_metrics(SOURCE_TG_WEB, "hr_spam")
        rss_metrics = tracker.get_metrics(SOURCE_RSS, _DEAD_RSS_URL)
        assert st_metrics is not None and hr_metrics is not None and rss_metrics is not None

        self.assertGreater(st_metrics.health_score, hr_metrics.health_score)
        self.assertGreater(st_metrics.health_score, rss_metrics.health_score)
        self.assertGreaterEqual(st_metrics.health_score, 80)

    async def test_three_consecutive_error_runs_flag_dead_rss_as_unhealthy(self) -> None:
        tracker = self.service.health_tracker
        assert tracker is not None

        for _ in range(3):
            await self.service.scan_external_once()

        rss_metrics = tracker.get_metrics(SOURCE_RSS, _DEAD_RSS_URL)
        self.assertIsNotNone(rss_metrics)
        assert rss_metrics is not None
        self.assertEqual(rss_metrics.runs, 3)
        self.assertEqual(rss_metrics.error_streak, 3)
        self.assertEqual(rss_metrics.health_score, compute_health_score(0, 0, 0, 3))

        unhealthy = tracker.find_unhealthy_sources()
        unhealthy_keys = {(m.source_type, m.target) for m in unhealthy}
        self.assertIn((SOURCE_RSS, _DEAD_RSS_URL), unhealthy_keys)
        self.assertNotIn((SOURCE_SUPERTEAM, "bounty"), unhealthy_keys)


if __name__ == "__main__":
    unittest.main()
