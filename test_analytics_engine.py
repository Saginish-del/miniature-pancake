"""Unit tests for analytics_engine.py."""

from __future__ import annotations

import unittest

from analytics_engine import (
    MarketSnapshot,
    NicheStats,
    SourceStats,
    compute_market_snapshot,
    compute_snapshot_from_storage,
    format_analytics_ascii,
    format_analytics_html,
)
from contracts import (
    Lead,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_TELEGRAM,
    STATUS_APPLIED,
    STATUS_NEW,
    STATUS_SKIPPED,
)
from storage import LeadStorage


class TestAnalyticsEngine(unittest.TestCase):
    """Tests for market intelligence and funnel analytics."""

    def test_empty_leads_snapshot(self) -> None:
        snapshot = compute_market_snapshot([])

        self.assertIsInstance(snapshot, MarketSnapshot)
        self.assertEqual(snapshot.total_leads, 0)
        self.assertEqual(snapshot.new_count, 0)
        self.assertEqual(snapshot.applied_count, 0)
        self.assertEqual(snapshot.skipped_count, 0)
        self.assertEqual(snapshot.crypto_share_pct, 0.0)
        self.assertEqual(snapshot.kzt_share_pct, 0.0)
        self.assertIsNone(snapshot.median_budget_usd)
        self.assertEqual(snapshot.top_niches, [])
        self.assertEqual(snapshot.top_sources, [])

        empty_html = format_analytics_html(snapshot)
        self.assertIn("Market Analytics", empty_html)
        self.assertIn("No leads collected yet.", empty_html)

        empty_ascii = format_analytics_ascii(snapshot)
        self.assertIn("=== Market Analytics ===", empty_ascii)
        self.assertIn("(no leads)", empty_ascii)

    def test_mixed_kzt_crypto_cis_leads_and_sorting(self) -> None:
        leads = [
            # Source A: 2 leads (avg_score = (90 + 70) / 2 = 80.0), 1 KZT, 1 CIS
            Lead(
                chat_id="kz_channel",
                message_id=1,
                source_type=SOURCE_TELEGRAM,
                source_key="kz_channel",
                title="Нужен Telegram бот на Python",
                text="Сделать телеграм бота с оплатой в тенге Kaspi, бюджет 150000 KZT",
                stack=["python", "aiogram"],
                relevance_score=90,
                status=STATUS_APPLIED,
                is_kzt_payment=True,
                budget_usd=300.0,
            ),
            Lead(
                chat_id="kz_channel",
                message_id=2,
                source_type=SOURCE_TELEGRAM,
                source_key="kz_channel",
                title="Доработка Telegram бота",
                text="Нужен бот для рассылки, оплата на карту РФ",
                stack=["python", "telegram"],
                relevance_score=70,
                status=STATUS_NEW,
                budget_usd=100.0,
            ),
            # Source B: 2 leads (avg_score = (95 + 85) / 2 = 90.0) -> sorts before Source A
            Lead(
                chat_id="reddit:forhire",
                message_id=3,
                source_type=SOURCE_REDDIT,
                source_key="reddit:forhire",
                title="[Hiring] Python web scraper",
                text="Need a scraper for e-commerce prices, paying in USDT",
                stack=["python", "playwright"],
                relevance_score=95,
                status=STATUS_APPLIED,
                is_crypto_payment=True,
                budget_usd=500.0,
            ),
            Lead(
                chat_id="reddit:forhire",
                message_id=4,
                source_type=SOURCE_REDDIT,
                source_key="reddit:forhire",
                title="[Hiring] FastAPI backend",
                text="Build REST API with FastAPI and Postgres, paying USDC",
                stack=["python", "fastapi"],
                relevance_score=85,
                status=STATUS_SKIPPED,
                is_crypto_payment=True,
                budget_usd=200.0,
            ),
            # Source C: 1 lead without numeric budget
            Lead(
                chat_id="github:bounties",
                message_id=5,
                source_type=SOURCE_GITHUB,
                source_key="github:bounties",
                title="Fix Android Kotlin crash",
                text="Investigate startup crash in Compose app",
                stack=["kotlin", "android"],
                relevance_score=80,
                status=STATUS_NEW,
                is_crypto_payment=False,
                is_kzt_payment=False,
                budget_usd=None,
            ),
        ]

        snapshot = compute_market_snapshot(leads)

        self.assertEqual(snapshot.total_leads, 5)
        self.assertEqual(snapshot.new_count, 2)
        self.assertEqual(snapshot.applied_count, 2)
        self.assertEqual(snapshot.skipped_count, 1)
        # 2 of 5 crypto -> 40.0%, 1 of 5 kzt -> 20.0%
        self.assertEqual(snapshot.crypto_share_pct, 40.0)
        self.assertEqual(snapshot.kzt_share_pct, 20.0)
        # Budgets: [100.0, 200.0, 300.0, 500.0] -> median is (200 + 300) / 2 = 250.0
        self.assertEqual(snapshot.median_budget_usd, 250.0)

        # Verify top_sources sorting: (-total, -avg_score, source_key)
        self.assertEqual(
            [src.source_key for src in snapshot.top_sources],
            ["reddit:forhire", "kz_channel", "github:bounties"],
        )
        reddit_src = snapshot.top_sources[0]
        self.assertEqual(reddit_src.total, 2)
        self.assertEqual(reddit_src.applied, 1)
        self.assertEqual(reddit_src.skipped, 1)
        self.assertEqual(reddit_src.avg_score, 90.0)
        self.assertEqual(reddit_src.crypto_or_kzt, 2)

        kz_src = snapshot.top_sources[1]
        self.assertEqual(kz_src.total, 2)
        self.assertEqual(kz_src.applied, 1)
        self.assertEqual(kz_src.skipped, 0)
        self.assertEqual(kz_src.avg_score, 80.0)
        self.assertEqual(kz_src.crypto_or_kzt, 1)

        gh_src = snapshot.top_sources[2]
        self.assertEqual(gh_src.total, 1)
        self.assertEqual(gh_src.applied, 0)
        self.assertEqual(gh_src.skipped, 0)
        self.assertEqual(gh_src.avg_score, 80.0)
        self.assertEqual(gh_src.crypto_or_kzt, 0)

        # Verify top_niches sorting: (-count, niche) and aggregated totals
        self.assertGreaterEqual(len(snapshot.top_niches), 2)
        niche_sort_keys = [(-n.count, n.niche) for n in snapshot.top_niches]
        self.assertEqual(niche_sort_keys, sorted(niche_sort_keys))
        self.assertEqual(sum(n.count for n in snapshot.top_niches), 5)
        self.assertEqual(sum(n.crypto_count for n in snapshot.top_niches), 2)
        self.assertEqual(sum(n.kzt_count for n in snapshot.top_niches), 1)

    def test_compute_snapshot_from_storage(self) -> None:
        storage = LeadStorage(":memory:")
        self.addCleanup(storage.close)

        storage.save_leads(
            [
                Lead(
                    chat_id="zakazy_it",
                    message_id=101,
                    source_type=SOURCE_TELEGRAM,
                    source_key="zakazy_it",
                    title="Telegram bot",
                    text="Create aiogram bot, budget 50000 KZT",
                    stack=["python", "aiogram"],
                    relevance_score=88,
                    status=STATUS_NEW,
                    is_kzt_payment=True,
                    budget_usd=100.0,
                ),
                Lead(
                    chat_id="reddit:slavelabour",
                    message_id=102,
                    source_type=SOURCE_REDDIT,
                    source_key="reddit:slavelabour",
                    title="Python script",
                    text="Automation script paid in BTC",
                    stack=["python"],
                    relevance_score=82,
                    status=STATUS_APPLIED,
                    is_crypto_payment=True,
                    budget_usd=150.0,
                ),
                Lead(
                    chat_id="zakazy_it",
                    message_id=103,
                    source_type=SOURCE_TELEGRAM,
                    source_key="zakazy_it",
                    title="Backend API",
                    text="Django API task",
                    stack=["python", "django"],
                    relevance_score=76,
                    status=STATUS_SKIPPED,
                    budget_usd=300.0,
                ),
            ]
        )

        full_snapshot = compute_snapshot_from_storage(storage)
        self.assertEqual(full_snapshot.total_leads, 3)
        self.assertEqual(full_snapshot.new_count, 1)
        self.assertEqual(full_snapshot.applied_count, 1)
        self.assertEqual(full_snapshot.skipped_count, 1)
        self.assertEqual(full_snapshot.crypto_share_pct, 33.3)
        self.assertEqual(full_snapshot.kzt_share_pct, 33.3)
        self.assertEqual(full_snapshot.median_budget_usd, 150.0)

        limited_snapshot = compute_snapshot_from_storage(storage, limit=2)
        self.assertEqual(limited_snapshot.total_leads, 2)

    def test_format_analytics_html_escapes_xss_and_ascii_summary(self) -> None:
        snapshot = MarketSnapshot(
            total_leads=3,
            new_count=1,
            applied_count=1,
            skipped_count=1,
            crypto_share_pct=33.3,
            kzt_share_pct=33.3,
            median_budget_usd=250.0,
            top_niches=[
                NicheStats(
                    niche="<script>alert('niche')</script>",
                    count=2,
                    median_usd=300.0,
                    crypto_count=1,
                    kzt_count=1,
                ),
                NicheStats(
                    niche="backend_api",
                    count=1,
                    median_usd=200.0,
                    crypto_count=0,
                    kzt_count=0,
                ),
            ],
            top_sources=[
                SourceStats(
                    source_key="<script>alert('src')</script>",
                    total=3,
                    applied=1,
                    skipped=1,
                    avg_score=85.5,
                    crypto_or_kzt=2,
                ),
            ],
        )

        html_out = format_analytics_html(snapshot)
        self.assertNotIn("<script>", html_out)
        self.assertNotIn("</script>", html_out)
        self.assertIn("&lt;script&gt;alert(&#x27;niche&#x27;)&lt;/script&gt;", html_out)
        self.assertIn("&lt;script&gt;alert(&#x27;src&#x27;)&lt;/script&gt;", html_out)
        self.assertIn("Apply rate: <b>33.3%</b>", html_out)
        self.assertIn("Median budget: <b>$250</b>", html_out)

        ascii_out = format_analytics_ascii(snapshot)
        self.assertIn("=== Market Analytics ===", ascii_out)
        self.assertIn("Total: 3 | New: 1 | Applied: 1 | Skipped: 1", ascii_out)
        self.assertIn("Crypto: 33.3% | KZT: 33.3% | Median Budget: $250", ascii_out)
        self.assertIn("Top Niches:", ascii_out)
        self.assertIn("Top Sources:", ascii_out)
        self.assertIn("#", ascii_out)
        self.assertIn("backend_api", ascii_out)
        self.assertNotIn("<b>", ascii_out)


if __name__ == "__main__":
    unittest.main()
