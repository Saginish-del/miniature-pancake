"""Offline E2E tests for radar presets, grouped Markdown digests, DB persistence, and dev-first ranking."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts import (
    ExternalFetchResult,
    ExternalItem,
    ExternalSource,
    Lead,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
)
from digest_builder import SECTION_CRYPTO, SECTION_KZT
import live_radar_scan
from source_presets import build_preset_sources, get_preset
from storage import LeadStorage


def _make_fake_fetcher_cls(
    results_by_source: list[ExternalFetchResult],
    captured_sources: list[ExternalSource],
) -> type:
    class _FakeExternalRadarFetcher:
        def __init__(self, config: object, max_concurrency: int = 6) -> None:
            self.config = config
            self.max_concurrency = max_concurrency

        async def fetch_sources(self, sources: list[ExternalSource]) -> list[ExternalFetchResult]:
            captured_sources.extend(sources)
            return list(results_by_source)

    return _FakeExternalRadarFetcher


class TestPresetsAndDigestE2E(unittest.IsolatedAsyncioTestCase):
    async def test_crypto_bounty_hunter_preset_enforces_crypto_kzt_only(self) -> None:
        preset = get_preset("crypto_bounty_hunter")
        expected_sources = build_preset_sources(preset)
        self.assertTrue(preset.crypto_kzt_only)

        crypto_item = ExternalItem(
            source_type=SOURCE_SUPERTEAM,
            source_key="superteam:bounty",
            external_id="st-bounty-901",
            title="Build Python Telegram Bot for Solana Alerts ($500 USDC)",
            text=(
                "Looking for a Python developer to build a Telegram alert bot using aiogram "
                "and Solana RPC. Reward: $500 USDC paid directly to wallet. No KYC required."
            ),
            url="https://earn.superteam.fun/listings/bounty/python-tg-alerts-901",
            published_at="2026-04-01T10:00:00Z",
            author="solana_team",
            contact="https://earn.superteam.fun/listings/bounty/python-tg-alerts-901",
            chat_title="Superteam Earn",
            budget_hint="$500 USDC",
            is_crypto_hint=True,
        )
        non_crypto_item = ExternalItem(
            source_type=SOURCE_RSS,
            source_key="example-board.test",
            external_id="rss-std-902",
            title="Need help editing a presentation document",
            text=(
                "We need someone to polish formatting and slide layout for an internal "
                "quarterly report document. Budget $120 via standard bank transfer."
            ),
            url="https://example-board.test/jobs/902",
            published_at="2026-04-01T11:00:00Z",
            author="office_mgr",
            contact="hr@example-board.test",
            chat_title="Example Board",
            budget_hint="$120",
            is_crypto_hint=False,
        )

        captured_sources: list[ExternalSource] = []
        fake_results = [
            ExternalFetchResult(
                source_type=SOURCE_SUPERTEAM,
                target="bounty",
                items=[crypto_item],
            ),
            ExternalFetchResult(
                source_type=SOURCE_RSS,
                target="https://cryptojobslist.com/rss",
                items=[non_crypto_item],
            ),
        ]
        fake_cls = _make_fake_fetcher_cls(fake_results, captured_sources)

        args = live_radar_scan.parse_args([
            "--preset",
            "crypto_bounty_hunter",
            "--min-score",
            "0",
        ])

        with patch.object(live_radar_scan, "ExternalRadarFetcher", fake_cls):
            report = await live_radar_scan.run_scan(args)

        self.assertEqual(report["preset"], "crypto_bounty_hunter")
        self.assertEqual(report["sources_requested"], list(preset.sources))
        self.assertEqual(
            [(s.source_type, s.target) for s in captured_sources],
            [(s.source_type, s.target) for s in expected_sources],
        )
        self.assertEqual(report["leads_matched"], 1)
        self.assertEqual(len(report["leads"]), 1)

        lead = report["leads"][0]
        self.assertEqual(lead["external_id"], "st-bounty-901")
        self.assertTrue(lead["is_crypto_payment"] or lead["is_kzt_payment"])
        self.assertTrue(lead["is_crypto_payment"])

    async def test_digest_md_and_save_db_end_to_end(self) -> None:
        kzt_item = ExternalItem(
            source_type=SOURCE_TG_WEB,
            source_key="kzfreelance",
            external_id="tgw-kz-101",
            title="Нужен Telegram бот на Python (aiogram) — оплата Kaspi",
            text=(
                "Алматы. Нужен разработчик на Python (aiogram + PostgreSQL) для создания "
                "Telegram бота приёма заявок и выгрузки в таблицу. "
                "Бюджет 150000 тенге, оплата переводом на Kaspi, без договора. Писать @kz_client_test"
            ),
            url="https://t.me/kzfreelance/101",
            published_at="2026-04-02T09:00:00Z",
            author="kz_client_test",
            contact="@kz_client_test",
            chat_title="@kzfreelance (web)",
            budget_hint="150000 тенге",
            is_crypto_hint=False,
        )
        crypto_item = ExternalItem(
            source_type=SOURCE_SUPERTEAM,
            source_key="superteam:bounty",
            external_id="st-crypto-202",
            title="FastAPI Webhook & Scraper Bounty ($400 USDT)",
            text=(
                "Need a backend engineer to build a FastAPI webhook service and async "
                "Python scraper with retry logic. Bounty: $400 USDT on-chain, no paperwork."
            ),
            url="https://earn.superteam.fun/listings/bounty/fastapi-webhook-202",
            published_at="2026-04-02T10:00:00Z",
            author="web3_builder",
            contact="https://earn.superteam.fun/listings/bounty/fastapi-webhook-202",
            chat_title="Superteam Earn",
            budget_hint="$400 USDT",
            is_crypto_hint=True,
        )

        captured_sources: list[ExternalSource] = []
        fake_results = [
            ExternalFetchResult(
                source_type=SOURCE_TG_WEB,
                target="kzfreelance",
                items=[kzt_item],
            ),
            ExternalFetchResult(
                source_type=SOURCE_SUPERTEAM,
                target="bounty",
                items=[crypto_item],
            ),
        ]
        fake_cls = _make_fake_fetcher_cls(fake_results, captured_sources)

        with tempfile.TemporaryDirectory() as tmpdir:
            digest_path = Path(tmpdir) / "digest.md"
            db_path = Path(tmpdir) / "leads.db"

            args = live_radar_scan.parse_args([
                "--sources",
                "superteam,tg_web",
                "--min-score",
                "0",
                "--digest-md",
                str(digest_path),
                "--save-db",
                str(db_path),
            ])

            with patch.object(live_radar_scan, "ExternalRadarFetcher", fake_cls):
                report = await live_radar_scan.run_scan(args)

            self.assertEqual(report["leads_matched"], 2)
            self.assertGreaterEqual(report["saved_to_db"], 1)
            self.assertEqual(report["saved_to_db"], 2)

            self.assertTrue(digest_path.exists())
            digest_text = digest_path.read_text(encoding="utf-8")
            self.assertIn("# TG-Scout Digest", digest_text)
            self.assertIn(SECTION_KZT, digest_text)
            self.assertIn(SECTION_CRYPTO, digest_text)
            self.assertIn("Telegram бот на Python", digest_text)
            self.assertIn("FastAPI Webhook", digest_text)

            self.assertTrue(db_path.exists())
            storage = LeadStorage(db_path)
            try:
                stored = storage.list_leads(limit=10)
                stored_ext_ids = {lead.external_id for lead in stored}
                self.assertEqual(stored_ext_ids, {"tgw-kz-101", "st-crypto-202"})
            finally:
                storage.close()

            # Re-running with the same leads should be idempotent.
            with patch.object(live_radar_scan, "ExternalRadarFetcher", fake_cls):
                second_report = await live_radar_scan.run_scan(args)
            self.assertEqual(second_report["saved_to_db"], 0)

    def test_dev_signal_rank_prioritizes_python_bot_over_generic_post(self) -> None:
        dev_item = ExternalItem(
            source_type=SOURCE_TG_WEB,
            source_key="it_zakazy",
            external_id="tgw-dev-1",
            title="Нужен Telegram бот на Python (aiogram)",
            text=(
                "Требуется разработать Telegram бота на Python, aiogram, PostgreSQL "
                "с REST API и Docker деплоем. Бюджет $250."
            ),
        )
        generic_item = ExternalItem(
            source_type=SOURCE_TG_WEB,
            source_key="it_zakazy",
            external_id="tgw-gen-2",
            title="Нужна помощь по проекту",
            text=(
                "Ищем ответственного исполнителя на простую задачу, "
                "подробности обсудим в личных сообщениях, срочно."
            ),
        )

        dev_lead = Lead(
            chat_id="it_zakazy",
            message_id=1001,
            title=dev_item.title,
            text=dev_item.text,
            source_type=SOURCE_TG_WEB,
            source_key="it_zakazy",
            stack=["Python", "aiogram", "PostgreSQL"],
            relevance_score=60,
            is_kzt_payment=False,
            is_crypto_payment=False,
        )
        generic_lead = Lead(
            chat_id="it_zakazy",
            message_id=1002,
            title=generic_item.title,
            text=generic_item.text,
            source_type=SOURCE_TG_WEB,
            source_key="it_zakazy",
            stack=[],
            relevance_score=60,
            is_kzt_payment=False,
            is_crypto_payment=False,
        )

        dev_rank = live_radar_scan._dev_signal_rank(dev_lead)
        generic_rank = live_radar_scan._dev_signal_rank(generic_lead)
        self.assertGreater(dev_rank, generic_rank)
        self.assertGreater(
            live_radar_scan._lead_sort_key(dev_lead),
            live_radar_scan._lead_sort_key(generic_lead),
        )

        selected = live_radar_scan._select_stratified_candidates(
            [(generic_item, generic_lead), (dev_item, dev_lead)],
            llm_cap=1,
        )
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0][1].message_id, dev_lead.message_id)


if __name__ == "__main__":
    unittest.main()
