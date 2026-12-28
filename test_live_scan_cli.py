"""Offline unit and async integration tests for live_radar_scan.py and audit_sources.py."""

from __future__ import annotations

from collections import Counter
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import audit_sources
from contracts import (
    BotConfig,
    ExternalFetchResult,
    ExternalItem,
    ExternalSource,
    Lead,
    PostFilterResult,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
)
import live_radar_scan


def _make_candidate(
    source_type: str,
    idx: int,
    *,
    score: int = 60,
    is_kzt: bool = False,
    is_crypto: bool = False,
) -> tuple[ExternalItem, Lead]:
    ext_id = f"{source_type}-{idx}"
    item = ExternalItem(
        source_type=source_type,  # type: ignore[arg-type]
        source_key=f"{source_type}_src",
        external_id=ext_id,
        title=f"{source_type} order #{idx}",
        text=f"Need Python developer for {source_type} task #{idx}, budget $200",
        url=f"https://example.com/{ext_id}",
        is_crypto_hint=is_crypto,
    )
    lead = Lead(
        chat_id=f"{source_type}_src",
        message_id=1000 + idx,
        text=item.text,
        title=item.title,
        msg_link=item.url,
        source_type=source_type,  # type: ignore[arg-type]
        source_key=item.source_key,
        external_id=ext_id,
        relevance_score=score,
        is_kzt_payment=is_kzt,
        is_crypto_payment=is_crypto,
    )
    return item, lead


class LiveScanCliSyncTests(unittest.TestCase):
    def test_stratified_candidates_prioritizes_kzt_and_prevents_source_starvation(self) -> None:
        candidates: list[tuple[ExternalItem, Lead]] = []
        # 20 GitHub crypto items
        for i in range(20):
            candidates.append(_make_candidate(SOURCE_GITHUB, i, score=70 + (i % 10), is_crypto=True))
        # 5 Superteam items
        for i in range(5):
            candidates.append(_make_candidate(SOURCE_SUPERTEAM, i, score=65 + i, is_crypto=True))
        # 5 TG Web items
        for i in range(5):
            candidates.append(_make_candidate(SOURCE_TG_WEB, i, score=60 + i, is_crypto=False))
        # 3 KZT items
        for i in range(3):
            candidates.append(_make_candidate(SOURCE_TG_WEB, 100 + i, score=55 + i, is_kzt=True))

        selected = live_radar_scan._select_stratified_candidates(candidates, llm_cap=10)
        self.assertEqual(len(selected), 10)

        # First 3 slots must be the 3 KZT items
        for i in range(3):
            self.assertTrue(selected[i][1].is_kzt_payment, f"Expected KZT lead at slot {i}")

        # Remaining 7 slots must be round-robined across superteam, tg_web, github without starvation
        remaining_counts = Counter(item.source_type for item, _ in selected[3:])
        self.assertGreaterEqual(remaining_counts[SOURCE_SUPERTEAM], 2)
        self.assertGreaterEqual(remaining_counts[SOURCE_TG_WEB], 2)
        self.assertGreaterEqual(remaining_counts[SOURCE_GITHUB], 2)

    def test_stratified_candidates_balances_all_four_buckets_including_rss(self) -> None:
        candidates: list[tuple[ExternalItem, Lead]] = []
        for i in range(10):
            candidates.append(_make_candidate(SOURCE_GITHUB, i, score=80, is_crypto=True))
        for i in range(4):
            candidates.append(_make_candidate(SOURCE_SUPERTEAM, i, score=75, is_crypto=True))
        for i in range(4):
            candidates.append(_make_candidate(SOURCE_TG_WEB, i, score=65))
        for i in range(4):
            candidates.append(_make_candidate(SOURCE_RSS, i, score=65))
        candidates.append(_make_candidate(SOURCE_TG_WEB, 99, score=50, is_kzt=True))

        selected = live_radar_scan._select_stratified_candidates(candidates, llm_cap=9)
        self.assertEqual(len(selected), 9)
        self.assertTrue(selected[0][1].is_kzt_payment)

        counts = Counter(item.source_type for item, _ in selected[1:])
        self.assertEqual(counts[SOURCE_SUPERTEAM], 2)
        self.assertEqual(counts[SOURCE_TG_WEB], 2)
        self.assertEqual(counts[SOURCE_RSS], 2)
        self.assertEqual(counts[SOURCE_GITHUB], 2)

    def test_build_sources_subsets(self) -> None:
        config = BotConfig(
            tg_api_id=0,
            tg_api_hash="",
            superteam_targets=("bounty",),
            tg_web_channels=("kzfreelance", "it_zakazy"),
            github_queries=("is:issue is:open label:bounty",),
            github_repos=("ton-society/grants-and-bounties",),
            rss_feeds=("https://example.com/feed.rss",),
            reddit_subreddits=("forhire",),
        )
        sources = live_radar_scan.build_sources(config, [SOURCE_SUPERTEAM, SOURCE_TG_WEB, SOURCE_GITHUB])
        expected = [
            ExternalSource(SOURCE_SUPERTEAM, "bounty"),
            ExternalSource(SOURCE_TG_WEB, "kzfreelance"),
            ExternalSource(SOURCE_TG_WEB, "it_zakazy"),
            ExternalSource(SOURCE_GITHUB, "is:issue is:open label:bounty"),
            ExternalSource(SOURCE_GITHUB, "ton-society/grants-and-bounties"),
        ]
        self.assertEqual([(s.source_type, s.target) for s in sources], [(s.source_type, s.target) for s in expected])

        rss_only = live_radar_scan.build_sources(config, [SOURCE_RSS, SOURCE_REDDIT])
        self.assertEqual(
            [(s.source_type, s.target) for s in rss_only],
            [(SOURCE_RSS, "https://example.com/feed.rss"), (SOURCE_REDDIT, "forhire")],
        )


class LiveScanCliAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_run_scan_rejects_invalid_source_names(self) -> None:
        args = live_radar_scan.parse_args(["--sources", "superteam,not_a_source"])
        with self.assertRaises(ValueError) as ctx:
            await live_radar_scan.run_scan(args)
        self.assertIn("Unsupported sources", str(ctx.exception))
        self.assertIn("not_a_source", str(ctx.exception))

    async def test_run_scan_end_to_end_filters_exports_and_crypto_kzt_only(self) -> None:
        legal_item = ExternalItem(
            source_type=SOURCE_TG_WEB,
            source_key="kzfreelance",
            external_id="tg-legal-1",
            title="Python Telegram Bot (ИП и ЭСФ)",
            text="Нужен Python разработчик для создания телеграм бота. Требуется ИП и ЭСФ, оплата по безналу 250000 тг.",
            url="https://t.me/kzfreelance/101",
            author="hr_corp",
        )
        kzt_item = ExternalItem(
            source_type=SOURCE_TG_WEB,
            source_key="kzfreelance",
            external_id="tg-kzt-2",
            title="Telegram бот под ключ (Kaspi)",
            text="Нужен Python разработчик для Telegram бота под ключ. Оплата на Kaspi 150000 тг ($300). Писать @kz_client",
            url="https://t.me/kzfreelance/102",
            author="kz_client",
        )
        crypto_item = ExternalItem(
            source_type=SOURCE_GITHUB,
            source_key="ton-society/grants-and-bounties",
            external_id="gh-crypto-3",
            title="[Bounty] Rust Solana CLI indexer",
            text="Looking for Rust / Solana developer to build a CLI indexer. Bounty $500 USDC / USDT paid on completion. Contact @sol_bounty",
            url="https://github.com/ton-society/grants-and-bounties/issues/3",
            author="sol_bounty",
            is_crypto_hint=True,
        )
        std_item = ExternalItem(
            source_type=SOURCE_TG_WEB,
            source_key="it_zakazy",
            external_id="tg-std-4",
            title="Доработка FastAPI backend",
            text="Нужен Backend Python разработчик для доработки FastAPI сервиса, бюджет 25000 руб, оплата на карту. Контакт @std_client",
            url="https://t.me/it_zakazy/104",
            author="std_client",
        )

        mock_fetch_results = [
            ExternalFetchResult(
                source_type=SOURCE_TG_WEB,
                target="kzfreelance",
                items=[legal_item, kzt_item, std_item],
            ),
            ExternalFetchResult(
                source_type=SOURCE_GITHUB,
                target="ton-society/grants-and-bounties",
                items=[crypto_item],
            ),
        ]

        async def _fake_llm_batch(posts: list[dict[str, object]], **kwargs: object) -> list[PostFilterResult]:
            results: list[PostFilterResult] = []
            for post in posts:
                text = str(post.get("text", ""))
                if "Kaspi" in text:
                    results.append(
                        PostFilterResult(
                            is_order=True,
                            relevance_score=92,
                            title="Telegram бот под ключ (Kaspi)",
                            budget="150000 тг",
                            stack=["Python", "Telegram"],
                            contact="@kz_client",
                            is_kzt_payment=True,
                            budget_usd=300.0,
                        )
                    )
                elif "USDC" in text:
                    results.append(
                        PostFilterResult(
                            is_order=True,
                            relevance_score=88,
                            title="Rust Solana CLI indexer",
                            budget="$500 USDC",
                            stack=["Rust", "Solana"],
                            contact="@sol_bounty",
                            is_crypto_payment=True,
                            budget_usd=500.0,
                        )
                    )
                else:
                    results.append(
                        PostFilterResult(
                            is_order=True,
                            relevance_score=76,
                            title="Доработка FastAPI backend",
                            budget="25000 руб",
                            stack=["Python", "FastAPI"],
                            contact="@std_client",
                            is_kzt_payment=False,
                            is_crypto_payment=False,
                            budget_usd=270.0,
                        )
                    )
            return results

        with tempfile.TemporaryDirectory() as tmpdir:
            md_path = Path(tmpdir) / "leads.md"
            csv_path = Path(tmpdir) / "leads.csv"

            with (
                patch("live_radar_scan.ExternalRadarFetcher") as mock_fetcher_cls,
                patch("live_radar_scan.LLMPostFilter") as mock_llm_cls,
            ):
                mock_fetcher_cls.return_value.fetch_sources = AsyncMock(return_value=mock_fetch_results)
                mock_llm_cls.return_value.analyze_posts_batch_async = AsyncMock(side_effect=_fake_llm_batch)

                # 1. Full scan with exports (all 3 non-legal orders survive)
                args_all = live_radar_scan.parse_args([
                    "--sources", "tg_web,github",
                    "--use-llm",
                    "--min-score", "45",
                    "--export-md", str(md_path),
                    "--export-csv", str(csv_path),
                ])
                report_all = await live_radar_scan.run_scan(args_all)

                self.assertGreaterEqual(report_all["legal_docs_rejected"], 1)
                self.assertEqual(report_all["leads_matched"], 3)
                self.assertTrue(md_path.exists())
                self.assertTrue(csv_path.exists())
                md_text = md_path.read_text(encoding="utf-8")
                csv_text = csv_path.read_text(encoding="utf-8")
                self.assertIn("Telegram бот под ключ (Kaspi)", md_text)
                self.assertIn("Rust Solana CLI indexer", csv_text)

                # 2. Scan with --crypto-kzt-only filters out standard non-crypto/non-KZT lead
                args_filtered = live_radar_scan.parse_args([
                    "--sources", "tg_web,github",
                    "--use-llm",
                    "--min-score", "45",
                    "--crypto-kzt-only",
                ])
                report_filtered = await live_radar_scan.run_scan(args_filtered)

                self.assertGreaterEqual(report_filtered["legal_docs_rejected"], 1)
                self.assertEqual(report_filtered["leads_matched"], 2)
                matched_ids = {lead["external_id"] for lead in report_filtered["leads"]}
                self.assertEqual(matched_ids, {"tg-kzt-2", "gh-crypto-3"})


class AuditSourcesTests(unittest.IsolatedAsyncioTestCase):
    async def test_audit_sources_leaderboard_sorts_by_health_and_flags_legal_spam(self) -> None:
        healthy_res = ExternalFetchResult(
            source_type=SOURCE_SUPERTEAM,
            target="bounty",
            items=[
                ExternalItem(
                    source_type=SOURCE_SUPERTEAM,
                    source_key="bounty",
                    external_id="st-1",
                    title="Build Solana Telegram Bot",
                    text="Looking for Python/Rust developer for Solana Telegram bot bounty, reward $600 USDC.",
                    is_crypto_hint=True,
                ),
                ExternalItem(
                    source_type=SOURCE_SUPERTEAM,
                    source_key="bounty",
                    external_id="st-2",
                    title="Build Analytics CLI",
                    text="Need Golang developer to build CLI dashboard for Web3 protocol, bounty 400 USDT.",
                    is_crypto_hint=True,
                ),
            ],
        )
        legal_spam_res = ExternalFetchResult(
            source_type=SOURCE_TG_WEB,
            target="legal_spam_channel",
            items=[
                ExternalItem(
                    source_type=SOURCE_TG_WEB,
                    source_key="legal_spam_channel",
                    external_id="ls-1",
                    title="Требуется ИП и ЭСФ",
                    text="Нужен разработчик 1С, строго официальное оформление, требуется ИП и ЭСФ и договор ГПХ.",
                ),
                ExternalItem(
                    source_type=SOURCE_TG_WEB,
                    source_key="legal_spam_channel",
                    external_id="ls-2",
                    title="Работа по договору с юрлицом",
                    text="Ищем программиста, оплата только на расчётный счёт, требуется ИП и ЭСФ.",
                ),
            ],
        )
        error_res = ExternalFetchResult(
            source_type=SOURCE_RSS,
            target="https://broken.example.com/rss",
            items=[],
            error="HTTP 403 Forbidden",
        )

        fake_config = BotConfig(
            tg_api_id=0,
            tg_api_hash="",
            superteam_targets=("bounty",),
            tg_web_channels=("legal_spam_channel",),
            rss_feeds=("https://broken.example.com/rss",),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            json_out = Path(tmpdir) / "audit.json"
            stdout_buf = io.StringIO()
            with (
                patch("audit_sources.load_bot_config", return_value=fake_config),
                patch("audit_sources.ExternalRadarFetcher") as mock_fetcher_cls,
                contextlib.redirect_stdout(stdout_buf),
            ):
                mock_fetcher_cls.return_value.fetch_sources = AsyncMock(
                    return_value=[legal_spam_res, error_res, healthy_res]
                )
                rc = await audit_sources.run_audit(
                    [SOURCE_SUPERTEAM, SOURCE_TG_WEB, SOURCE_RSS],
                    json_out,
                )

            self.assertEqual(rc, 0)
            self.assertTrue(json_out.exists())
            payload = json.loads(json_out.read_text(encoding="utf-8"))
            rows = payload["sources"]
            self.assertEqual(len(rows), 3)

            # Healthy superteam source must rank first with highest health_score
            self.assertEqual(rows[0]["source_type"], SOURCE_SUPERTEAM)
            self.assertGreater(rows[0]["health_score"], rows[1]["health_score"])
            self.assertGreater(rows[0]["health_score"], rows[2]["health_score"])
            self.assertEqual(rows[0]["clean_candidates"], 2)

            # Legal-docs-heavy source and broken RSS source must appear in disable recommendations
            recs_text = "\n".join(payload["disable_recommendations"])
            self.assertIn("legal_spam_channel", recs_text)
            self.assertIn("broken.example.com", recs_text)


if __name__ == "__main__":
    unittest.main()
