"""Deterministic integration tests for multi-source ScoutService, ScoutBot, and run_bot.py."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
from typing import Any
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram import Bot
from aiogram.types import CallbackQuery, CopyTextButton, InlineKeyboardButton, Message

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
    SOURCE_TELEGRAM,
    STATUS_APPLIED,
    STATUS_NEW,
    STATUS_SKIPPED,
    SourceType,
)
import run_bot
from scout_service import ScoutService
from storage import LeadStorage
from tg_bot import ScoutBot, build_lead_keyboard, format_lead_message

ADMIN_ID = 999000111
NON_ADMIN_ID = 111222333


def _iso_minutes_ago(minutes: int = 5) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


class DummyMTProtoClient:
    """Async context manager stub for Kurigram Client."""

    async def __aenter__(self) -> DummyMTProtoClient:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class FakeExternalFetcher:
    """In-memory ExternalFetcherProtocol double with zero network calls."""

    def __init__(self, results: Sequence[ExternalFetchResult] = ()) -> None:
        self._results = list(results)
        self.calls: list[list[ExternalSource]] = []

    def set_results(self, results: Sequence[ExternalFetchResult]) -> None:
        self._results = list(results)

    async def fetch_sources(self, sources: Sequence[ExternalSource]) -> list[ExternalFetchResult]:
        self.calls.append(list(sources))
        return list(self._results)


class FakePostFilter:
    """Deterministic PostFilterProtocol double recording every LLM batch call."""

    def __init__(self, handler: Any = None) -> None:
        self._handler = handler
        self.calls: list[list[dict[str, Any]]] = []

    def _default_result(self, post: dict[str, Any]) -> PostFilterResult:
        if self._handler is not None:
            return self._handler(post)
        stype = post.get("source_type", SOURCE_TELEGRAM)
        draft = (
            "Hi! I can build this Python automation and deliver cleanly."
            if stype in (SOURCE_REDDIT, SOURCE_GITHUB)
            else "Здравствуйте! Готов выполнить задачу, опыт в Python и Telegram-ботах."
        )
        return PostFilterResult(
            is_order=True,
            relevance_score=88,
            title=post.get("title") or "Python Automation Task",
            budget="$150",
            stack=["Python", "Telegram"],
            category="bots",
            contact=str(post.get("sender_username") or "@client"),
            reason="clear client order",
            used_llm=True,
            is_crypto_payment="usdt" in post.get("text", "").lower() or "btc" in post.get("text", "").lower(),
            payment_methods=["USDT"] if "usdt" in post.get("text", "").lower() else [],
            budget_usd=150.0,
            draft_reply=draft,
            language="en" if stype in (SOURCE_REDDIT, SOURCE_GITHUB) else "ru",
        )

    def analyze_post(self, text: str, **kwargs: Any) -> PostFilterResult:
        return self._default_result({"text": text, **kwargs})

    async def analyze_post_async(self, text: str, **kwargs: Any) -> PostFilterResult:
        return self._default_result({"text": text, **kwargs})

    async def analyze_posts_batch_async(
        self,
        posts: Sequence[dict[str, Any]],
        *,  # noqa: ARG002
        concurrency: int = 2,
        batch_size: int | None = None,
    ) -> list[PostFilterResult]:
        batch = [dict(p) for p in posts]
        self.calls.append(batch)
        return [self._default_result(p) for p in batch]


def _make_config(tmpdir: str, **overrides: Any) -> BotConfig:
    defaults: dict[str, Any] = dict(
        tg_api_id=12345,
        tg_api_hash="0123456789abcdef0123456789abcdef",
        tg_session_name=str(Path(tmpdir) / "test_session"),
        bot_token="123456789:TEST-DUMMY-TOKEN-INTEGRATION",
        admin_chat_id=ADMIN_ID,
        db_path=Path(tmpdir) / "leads.db",
        channels=("itmankz",),
        reddit_subreddits=("forhire", "Jobs4Bitcoins"),
        github_queries=("is:issue is:open label:bounty",),
        github_repos=(),
        rss_feeds=(),
        min_score=70,
        min_budget_usd=30.0,
        min_hourly_usd=15.0,
        auto_draft_enabled=True,
        llm_filter_enabled=True,
    )
    defaults.update(overrides)
    return BotConfig(**defaults)


def _make_message(
    text: str,
    *,  # noqa: ARG002
    chat_id: int = ADMIN_ID,
    user_id: int = ADMIN_ID,
    bot: Any = None,
) -> MagicMock:
    msg = MagicMock(spec=Message)
    msg.text = text
    msg.chat = MagicMock()
    msg.chat.id = chat_id
    msg.from_user = MagicMock()
    msg.from_user.id = user_id
    msg.answer = AsyncMock()
    if bot is None:
        bot = MagicMock(spec=Bot)
        bot.send_message = AsyncMock()
    msg.bot = bot
    return msg


def _make_callback(
    data: str,
    *,  # noqa: ARG002
    user_id: int = ADMIN_ID,
    chat_id: int = ADMIN_ID,
) -> MagicMock:
    cb = MagicMock(spec=CallbackQuery)
    cb.data = data
    cb.from_user = MagicMock()
    cb.from_user.id = user_id
    cb.answer = AsyncMock()
    cb.bot = MagicMock(spec=Bot)
    cb.bot.send_message = AsyncMock()
    cb.message = MagicMock(spec=Message)
    cb.message.chat = MagicMock()
    cb.message.chat.id = chat_id
    cb.message.edit_text = AsyncMock()
    return cb


class TestScoutServiceMultiSource(unittest.IsolatedAsyncioTestCase):
    """Integration tests for ScoutService multi-source pipeline."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.config = _make_config(self._tmp.name)
        self.storage = LeadStorage(self.config.db_path)

    def tearDown(self) -> None:
        self.storage.close()
        self._tmp.cleanup()

    async def test_cross_subreddit_author_dedup_and_body_hash_dedup(self) -> None:
        # 1. Same author u/crossposter posts slightly rephrased order across 2 subreddits
        item_1 = ExternalItem(
            source_type=SOURCE_REDDIT,
            source_key="reddit:forhire",
            external_id="t3_post1",
            title="[Hiring] Need Python developer for Telegram scraper bot $200",
            text="[Hiring] Need Python developer for Telegram scraper bot $200. Must build async aiogram parser with SQLite storage and Docker deployment.",
            body="Must build async aiogram parser with SQLite storage and Docker deployment.",
            url="https://reddit.com/r/forhire/comments/post1",
            published_at=_iso_minutes_ago(10),
            author="u/crossposter",
            flair="Hiring",
        )
        item_2 = ExternalItem(
            source_type=SOURCE_REDDIT,
            source_key="reddit:Jobs4Bitcoins",
            external_id="t3_post2",
            title="[Hiring] Looking for Python developer for Telegram scraper bot $200",
            text="[Hiring] Looking for Python developer for Telegram scraper bot $200. Async aiogram parser with SQLite storage and Docker deployment needed.",
            body="Async aiogram parser with SQLite storage and Docker deployment needed.",
            url="https://reddit.com/r/Jobs4Bitcoins/comments/post2",
            published_at=_iso_minutes_ago(5),
            author="u/crossposter",
            flair="Hiring",
        )

        # 2. Completely different titles & authors, but identical body >= 60 chars
        shared_body = (
            "We need a senior backend engineer to integrate Stripe webhooks, PostgreSQL migrations, "
            "and automated invoice PDF generation into our FastAPI service."
        )
        item_3 = ExternalItem(
            source_type=SOURCE_REDDIT,
            source_key="reddit:forhire",
            external_id="t3_body1",
            title="[Hiring] FastAPI Stripe integration specialist needed $400",
            text=f"[Hiring] FastAPI Stripe integration specialist needed $400\n\n{shared_body}",
            body=shared_body,
            url="https://reddit.com/r/forhire/comments/body1",
            published_at=_iso_minutes_ago(8),
            author="u/author_alpha",
            flair="Hiring",
        )
        item_4 = ExternalItem(
            source_type=SOURCE_REDDIT,
            source_key="reddit:Jobs4Bitcoins",
            external_id="t3_body2",
            title="[Task] Backend developer for payment gateway & PDF invoices $400",
            text=f"[Task] Backend developer for payment gateway & PDF invoices $400\n\n{shared_body}",
            body=shared_body,
            url="https://reddit.com/r/Jobs4Bitcoins/comments/body2",
            published_at=_iso_minutes_ago(4),
            author="u/author_beta",
            flair="Task",
        )

        fetcher = FakeExternalFetcher(
            [ExternalFetchResult(source_type=SOURCE_REDDIT, target="forhire", items=[item_1, item_2, item_3, item_4])]
        )
        post_filter = FakePostFilter()
        service = ScoutService(
            config=self.config,
            storage=self.storage,
            external_fetcher=fetcher,
            post_filter=post_filter,
        )

        report = await service.scan_external_once(source_types=[SOURCE_REDDIT])

        self.assertEqual(report.fetched_items, 4)
        self.assertEqual(report.content_deduped, 2)
        self.assertEqual(report.llm_checked, 2)
        self.assertEqual(len(report.new_leads), 2)
        self.assertEqual(len(post_filter.calls), 1)
        self.assertEqual(len(post_filter.calls[0]), 2)

    async def test_muted_author_and_dynamic_min_budget_gate(self) -> None:
        self.storage.mute_author("reddit:muted_spammer", reason="spam")

        muted_item = ExternalItem(
            source_type=SOURCE_REDDIT,
            source_key="reddit:forhire",
            external_id="t3_muted",
            title="[Hiring] Python bot developer needed $250",
            text="[Hiring] Python bot developer needed $250 for Telegram automation project.",
            published_at=_iso_minutes_ago(5),
            author="u/muted_spammer",
            flair="Hiring",
        )
        cheap_item = ExternalItem(
            source_type=SOURCE_REDDIT,
            source_key="reddit:forhire",
            external_id="t3_cheap",
            title="[Task] Quick Python script fix $10",
            text="[Task] Quick Python script fix $10, need someone right now.",
            published_at=_iso_minutes_ago(5),
            author="u/cheap_client",
            flair="Task",
        )
        mid_item = ExternalItem(
            source_type=SOURCE_REDDIT,
            source_key="reddit:forhire",
            external_id="t3_mid",
            title="[Hiring] Build REST API endpoint in FastAPI $80",
            text="[Hiring] Build REST API endpoint in FastAPI $80 with unit tests.",
            published_at=_iso_minutes_ago(5),
            author="u/mid_client",
            flair="Hiring",
        )

        def _filter_handler(post: dict[str, Any]) -> PostFilterResult:
            return PostFilterResult(
                is_order=True,
                relevance_score=85,
                title=post.get("title", ""),
                budget="$80",
                stack=["Python", "FastAPI"],
                contact=str(post.get("sender_username") or ""),
                used_llm=True,
                budget_usd=80.0,
                draft_reply="Hi, I can build the FastAPI endpoint.",
                language="en",
            )

        fetcher = FakeExternalFetcher(
            [
                ExternalFetchResult(
                    source_type=SOURCE_REDDIT,
                    target="forhire",
                    items=[muted_item, cheap_item, mid_item],
                )
            ]
        )
        post_filter = FakePostFilter(handler=_filter_handler)
        service = ScoutService(
            config=self.config,
            storage=self.storage,
            external_fetcher=fetcher,
            post_filter=post_filter,
        )

        # With default min_budget_usd=30: muted_item -> author_muted, cheap_item ($10) -> budget_rejected, mid_item ($80) -> passes
        report1 = await service.scan_external_once(source_types=[SOURCE_REDDIT])
        self.assertGreaterEqual(report1.author_muted, 1)
        self.assertGreaterEqual(report1.budget_rejected, 1)
        self.assertEqual(len(report1.new_leads), 1)
        self.assertEqual(report1.new_leads[0].external_id, "t3_mid")

        # Dynamically raise min_budget_usd to 100 -> new $80 item must be rejected before/without passing
        self.storage.set_setting("min_budget_usd", "100")
        mid_item_2 = ExternalItem(
            source_type=SOURCE_REDDIT,
            source_key="reddit:Jobs4Bitcoins",
            external_id="t3_mid_2",
            title="[Hiring] Build GraphQL API in Python $80",
            text="[Hiring] Build GraphQL API in Python $80 with unit tests and docs.",
            published_at=_iso_minutes_ago(3),
            author="u/another_mid_client",
            flair="Hiring",
        )
        fetcher.set_results(
            [ExternalFetchResult(source_type=SOURCE_REDDIT, target="Jobs4Bitcoins", items=[mid_item_2])]
        )
        report2 = await service.scan_external_once(source_types=[SOURCE_REDDIT])
        self.assertGreaterEqual(report2.budget_rejected, 1)
        self.assertEqual(len(report2.new_leads), 0)

    async def test_crypto_only_external_priority_sorting_and_draft_fallback(self) -> None:
        self.storage.set_setting("crypto_only_external", "1")

        non_crypto = ExternalItem(
            source_type=SOURCE_REDDIT,
            source_key="reddit:forhire",
            external_id="t3_fiat",
            title="[Hiring] Need React frontend developer $300",
            text="[Hiring] Need React frontend developer $300, payment via PayPal invoice.",
            published_at=_iso_minutes_ago(5),
            author="u/fiat_client",
            flair="Hiring",
            is_crypto_hint=False,
        )
        crypto_item = ExternalItem(
            source_type=SOURCE_REDDIT,
            source_key="reddit:Jobs4Bitcoins",
            external_id="t3_crypto",
            title="[Hiring] Python trading bot developer $400 USDT",
            text="[Hiring] Python trading bot developer $400 paid in USDT TRC20.",
            published_at=_iso_minutes_ago(5),
            author="u/crypto_client",
            flair="Hiring",
            is_crypto_hint=True,
        )

        def _empty_draft_handler(post: dict[str, Any]) -> PostFilterResult:
            is_crypto = "usdt" in post.get("text", "").lower()
            return PostFilterResult(
                is_order=True,
                relevance_score=90,
                title=post.get("title", ""),
                budget="$400" if is_crypto else "$300",
                stack=["Python"],
                contact=str(post.get("sender_username") or ""),
                used_llm=True,
                is_crypto_payment=is_crypto,
                payment_methods=["USDT"] if is_crypto else [],
                budget_usd=400.0 if is_crypto else 300.0,
                draft_reply="",  # Empty -> must trigger local fallback without HTTP
                language="en",
            )

        fetcher = FakeExternalFetcher(
            [ExternalFetchResult(source_type=SOURCE_REDDIT, target="forhire", items=[non_crypto, crypto_item])]
        )
        service = ScoutService(
            config=self.config,
            storage=self.storage,
            external_fetcher=fetcher,
            post_filter=FakePostFilter(handler=_empty_draft_handler),
        )

        report = await service.scan_external_once(source_types=[SOURCE_REDDIT])
        self.assertEqual(len(report.new_leads), 1)
        saved_lead = report.new_leads[0]
        self.assertEqual(saved_lead.external_id, "t3_crypto")
        self.assertTrue(saved_lead.is_crypto_payment)
        self.assertTrue(bool(saved_lead.draft_reply.strip()))

        # Priority sorting check: KZT -> Crypto -> relevance_score
        self.storage.set_setting("crypto_only_external", "0")
        items = [
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key="rss:feed",
                external_id="rss_reg_99",
                title="[Hiring] Regular high score $500",
                text="[Hiring] Regular high score $500 Python Django backend developer needed.",
                published_at=_iso_minutes_ago(5),
                author="reg_client",
            ),
            ExternalItem(
                source_type=SOURCE_GITHUB,
                source_key="github:org/repo",
                external_id="gh_crypto_80",
                title="Bounty: Go indexer $300 USDC",
                text="[Hiring] Bounty $300 USDC for Go blockchain indexer bugfix.",
                published_at=_iso_minutes_ago(5),
                author="gh_org",
                is_crypto_hint=True,
            ),
            ExternalItem(
                source_type=SOURCE_GITHUB,
                source_key="github:org/repo2",
                external_id="gh_crypto_95",
                title="Bounty: Rust CLI tool $600 BTC",
                text="[Hiring] Bounty $600 BTC for Rust CLI tool implementation.",
                published_at=_iso_minutes_ago(5),
                author="gh_org2",
                is_crypto_hint=True,
            ),
            ExternalItem(
                source_type=SOURCE_RSS,
                source_key="rss:kzfeed",
                external_id="rss_kzt_75",
                title="Нужен Python разработчик, оплата на Kaspi 150000 тг",
                text="Нужен Python разработчик для Telegram бота, оплата на Kaspi 150000 тг.",
                published_at=_iso_minutes_ago(5),
                author="kz_client",
            ),
        ]

        def _prio_handler(post: dict[str, Any]) -> PostFilterResult:
            txt = post.get("text", "")
            if "kaspi" in txt.lower():
                return PostFilterResult(
                    is_order=True, relevance_score=75, is_kzt_payment=True, used_llm=True, draft_reply="Привет!"
                )
            if "btc" in txt.lower():
                return PostFilterResult(
                    is_order=True, relevance_score=95, is_crypto_payment=True, used_llm=True, draft_reply="Hi!"
                )
            if "usdc" in txt.lower():
                return PostFilterResult(
                    is_order=True, relevance_score=80, is_crypto_payment=True, used_llm=True, draft_reply="Hi!"
                )
            return PostFilterResult(
                is_order=True, relevance_score=99, is_crypto_payment=False, used_llm=True, draft_reply="Hi!"
            )

        service_prio = ScoutService(
            config=self.config,
            storage=self.storage,
            external_fetcher=fetcher,
            post_filter=FakePostFilter(handler=_prio_handler),
        )
        sorted_leads, *_ = await service_prio.filter_external_items_async(items)
        self.assertEqual(
            [ld.external_id for ld in sorted_leads],
            ["rss_kzt_75", "gh_crypto_95", "gh_crypto_80", "rss_reg_99"],
        )

    def test_get_active_external_sources_merges_and_respects_overrides(self) -> None:
        # Add a custom RSS source to DB
        self.storage.save_source(
            ExternalSource(source_type=SOURCE_RSS, target="https://example.com/jobs.xml", label="JobsRSS")
        )
        # Disable one default reddit subreddit ('forhire') in DB
        disabled_sub, _ = self.storage.save_source(
            ExternalSource(source_type=SOURCE_REDDIT, target="forhire", is_active=False)
        )
        self.assertFalse(disabled_sub.is_active)

        service = ScoutService(config=self.config, storage=self.storage)
        active = service.get_active_external_sources()
        keys = {(s.source_type, s.target) for s in active}

        self.assertNotIn((SOURCE_REDDIT, "forhire"), keys)
        self.assertIn((SOURCE_REDDIT, "jobs4bitcoins"), keys)
        self.assertIn((SOURCE_RSS, "https://example.com/jobs.xml"), keys)
        self.assertIn((SOURCE_GITHUB, "is:issue is:open label:bounty"), keys)

        # Disable entire reddit source_type via runtime setting
        self.storage.set_setting("source_enabled:reddit", "0")
        active_no_reddit = service.get_active_external_sources()
        self.assertFalse(any(s.source_type == SOURCE_REDDIT for s in active_no_reddit))

    async def test_scan_all_combines_telegram_and_external(self) -> None:
        tg_payload = {
            "chats": [
                {
                    "status": "ok",
                    "username": "itmankz",
                    "title": "IT Man KZ",
                    "fetched_count": 1,
                    "messages": [
                        {
                            "id": 5001,
                            "date": _iso_minutes_ago(5),
                            "text": "Нужен Python разработчик для парсера и Telegram бота, бюджет 120000 тг на Kaspi, писать @zakaz_kz",
                            "sender_username": "zakaz_kz",
                            "sender_id": 777,
                            "msg_link": "https://t.me/itmankz/5001",
                            "direct_contacts": ["@zakaz_kz"],
                        }
                    ],
                }
            ]
        }
        ext_item = ExternalItem(
            source_type=SOURCE_GITHUB,
            source_key="github:org/bounty-repo",
            external_id="gh_issue_42",
            title="[Bounty $250 USDC] Fix async webhook retry",
            text="[Hiring] Bounty $250 USDC to fix async webhook retry logic in Python.",
            url="https://github.com/org/bounty-repo/issues/42",
            published_at=_iso_minutes_ago(5),
            author="maintainer_dev",
            is_crypto_hint=True,
        )
        fetcher = FakeExternalFetcher(
            [ExternalFetchResult(source_type=SOURCE_GITHUB, target="org/bounty-repo", items=[ext_item])]
        )
        post_filter = FakePostFilter()
        service = ScoutService(
            config=self.config,
            storage=self.storage,
            client_factory=lambda: DummyMTProtoClient(),
            external_fetcher=fetcher,
            post_filter=post_filter,
        )

        with patch("scout_service.dump_candidates", new=AsyncMock(return_value=tg_payload)):
            report = await service.scan_all()

        self.assertEqual(report.scanned_chats, 1)
        self.assertEqual(report.fetched_messages, 1)
        self.assertEqual(report.scanned_sources, 1)
        self.assertEqual(report.fetched_items, 1)
        self.assertEqual(len(report.new_leads), 2)
        self.assertEqual(report.source_breakdown.get(SOURCE_TELEGRAM), 1)
        self.assertEqual(report.source_breakdown.get(SOURCE_GITHUB), 1)


class TestScoutBotFormattingAndKeyboards(unittest.TestCase):
    """Tests for HTML lead formatting and inline keyboards."""

    def test_format_lead_message_variants(self) -> None:
        reddit_lead = Lead(
            id=1,
            chat_id="reddit:forhire",
            source_type=SOURCE_REDDIT,
            source_key="reddit:forhire",
            message_id=101,
            title="Python Scraper Needed",
            text="Need a Python scraper with Playwright.",
            budget="$200",
            stack=["Python", "Playwright"],
            relevance_score=92,
            is_crypto_payment=True,
            payment_methods=["usdt", "btc"],
            published_at=_iso_minutes_ago(3),
            msg_link="https://reddit.com/r/forhire/comments/abc",
            draft_reply="Hi! I can build this scraper in 2 days.",
            language="en",
        )
        reddit_html = format_lead_message(reddit_lead)
        self.assertIn("🪙 CRYPTO", reddit_html)
        self.assertIn("🟠 Reddit · r/forhire", reddit_html)
        self.assertIn("мин назад", reddit_html)
        self.assertIn("<pre>Hi! I can build this scraper in 2 days.</pre>", reddit_html)

        gh_lead = Lead(
            id=2,
            chat_id="github:org/repo",
            source_type=SOURCE_GITHUB,
            source_key="github:org/repo",
            chat_title="org/repo",
            message_id=102,
            title="Fix OAuth flow",
            text="Bounty $300 USDC",
            relevance_score=85,
        )
        self.assertIn("🐙 GitHub Bounty", format_lead_message(gh_lead))

        rss_lead = Lead(
            id=3,
            chat_id="rss:weworkremotely",
            source_type=SOURCE_RSS,
            source_key="rss:weworkremotely",
            chat_title="WeWorkRemotely",
            message_id=103,
            title="Backend Python Engineer",
            text="Remote contract",
            relevance_score=80,
        )
        self.assertIn("📡 RSS", format_lead_message(rss_lead))

        tg_kzt_lead = Lead(
            id=4,
            chat_id="itmankz",
            source_type=SOURCE_TELEGRAM,
            message_id=104,
            text="Нужен бот, оплата на Kaspi",
            is_kzt_payment=True,
            relevance_score=95,
        )
        tg_html = format_lead_message(tg_kzt_lead)
        first_line = tg_html.splitlines()[0]
        self.assertEqual(first_line, "🔥 ПРИОРИТЕТ | #оплата_тг")

    def test_build_lead_keyboard_reddit_and_legacy(self) -> None:
        reddit_lead = Lead(
            id=42,
            chat_id="reddit:forhire",
            source_type=SOURCE_REDDIT,
            source_key="reddit:forhire",
            message_id=420,
            title="Need FastAPI dev",
            text="Need FastAPI dev",
            author="u/test_poster",
            msg_link="https://www.reddit.com/r/forhire/comments/xyz",
            draft_reply="Hello! Happy to help with FastAPI.",
        )
        kb = build_lead_keyboard(42, lead=reddit_lead)
        buttons: list[InlineKeyboardButton] = [btn for row in kb.inline_keyboard for btn in row]
        texts = [b.text for b in buttons]

        self.assertIn("📋 Скопировать отклик", texts)
        self.assertIn("🔄 Новый черновик", texts)
        self.assertIn("🔗 Открыть", texts)
        self.assertIn("✉️ DM автору", texts)
        self.assertIn("✅ В работу", texts)
        self.assertIn("⏭ Скип", texts)
        self.assertIn("🔇 Игнор автора", texts)

        copy_btn = next(b for b in buttons if b.text == "📋 Скопировать отклик")
        self.assertIsInstance(copy_btn.copy_text, CopyTextButton)
        self.assertEqual(copy_btn.copy_text.text, "Hello! Happy to help with FastAPI.")

        dm_btn = next(b for b in buttons if b.text == "✉️ DM автору")
        self.assertIsNotNone(dm_btn.url)
        self.assertIn("https://www.reddit.com/message/compose/?to=test_poster", dm_btn.url)

        # Backward compatibility without lead kwarg
        legacy_kb = build_lead_keyboard(77)
        legacy_cbs = [b.callback_data for row in legacy_kb.inline_keyboard for b in row]
        self.assertEqual(legacy_cbs, ["lead:draft:77", "lead:apply:77", "lead:skip:77"])


class TestScoutBotCommandsAndCallbacks(unittest.IsolatedAsyncioTestCase):
    """Integration tests for ScoutBot handlers, callbacks, and admin-only security."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.config = _make_config(self._tmp.name)
        self.storage = LeadStorage(self.config.db_path)
        self.fetcher = FakeExternalFetcher()
        self.post_filter = FakePostFilter()
        self.service = ScoutService(
            config=self.config,
            storage=self.storage,
            external_fetcher=self.fetcher,
            post_filter=self.post_filter,
        )
        self.bot_app = ScoutBot(config=self.config, storage=self.storage, scout_service=self.service)

    def tearDown(self) -> None:
        self.storage.close()
        self._tmp.cleanup()

    async def test_admin_commands_end_to_end(self) -> None:
        # /start & /stats
        m_start = _make_message("/start")
        await self.bot_app._handle_start(m_start)
        m_start.answer.assert_awaited_once()
        self.assertIn("TG &amp; Bounty Radar", m_start.answer.call_args.args[0])

        m_stats = _make_message("/stats")
        await self.bot_app._handle_stats(m_stats)
        m_stats.answer.assert_awaited_once()
        self.assertIn("Статистика радара", m_stats.answer.call_args.args[0])

        # /addsource reddit PythonJobs & /addsource rss ...
        m_add_reddit = _make_message("/addsource reddit PythonJobs")
        await self.bot_app._handle_addsource(m_add_reddit)
        src_reddit = self.storage.get_source(SOURCE_REDDIT, "pythonjobs")
        self.assertIsNotNone(src_reddit)

        m_add_rss = _make_message("/addsource rss https://example.com/feed.xml CryptoFeed")
        await self.bot_app._handle_addsource(m_add_rss)
        src_rss = self.storage.get_source(SOURCE_RSS, "https://example.com/feed.xml")
        self.assertIsNotNone(src_rss)
        self.assertEqual(src_rss.label, "CryptoFeed")

        # /sources
        m_sources = _make_message("/sources")
        await self.bot_app._handle_sources(m_sources)
        self.assertIn("CryptoFeed", m_sources.answer.call_args.args[0])

        # /delsource by target
        m_del = _make_message("/delsource pythonjobs")
        await self.bot_app._handle_delsource(m_del)
        self.assertIsNone(self.storage.get_source(SOURCE_REDDIT, "pythonjobs"))

        # /toggle reddit
        self.assertTrue(self.service.is_source_type_enabled(SOURCE_REDDIT))
        m_toggle = _make_message("/toggle reddit")
        await self.bot_app._handle_toggle(m_toggle)
        self.assertFalse(self.service.is_source_type_enabled(SOURCE_REDDIT))
        await self.bot_app._handle_toggle(_make_message("/toggle reddit"))
        self.assertTrue(self.service.is_source_type_enabled(SOURCE_REDDIT))

        # /minbudget 50, /minscore 80, /crypto on, /filters
        await self.bot_app._handle_minbudget(_make_message("/minbudget 50"))
        self.assertEqual(self.service.get_effective_min_budget_usd(), 50.0)
        await self.bot_app._handle_minscore(_make_message("/minscore 80"))
        self.assertEqual(self.service.get_effective_min_score(), 80)
        await self.bot_app._handle_crypto(_make_message("/crypto on"))
        self.assertTrue(self.service.is_crypto_only_external())

        m_filters = _make_message("/filters")
        await self.bot_app._handle_filters(m_filters)
        filters_text = m_filters.answer.call_args.args[0]
        self.assertIn("80/100", filters_text)
        self.assertIn("$50", filters_text)

        # /scan reddit
        self.storage.set_setting("crypto_only_external", "0")
        self.fetcher.set_results(
            [
                ExternalFetchResult(
                    source_type=SOURCE_REDDIT,
                    target="forhire",
                    items=[
                        ExternalItem(
                            source_type=SOURCE_REDDIT,
                            source_key="reddit:forhire",
                            external_id="t3_scan_cmd",
                            title="[Hiring] Python bot developer $120 USDT",
                            text="[Hiring] Python bot developer $120 USDT for Telegram notifications.",
                            published_at=_iso_minutes_ago(4),
                            author="u/scan_client",
                            flair="Hiring",
                            is_crypto_hint=True,
                        )
                    ],
                )
            ]
        )
        m_scan = _make_message("/scan reddit")
        await self.bot_app._handle_scan(m_scan)
        self.assertGreaterEqual(m_scan.answer.await_count, 2)
        self.assertIn("Сканирование завершено", m_scan.answer.call_args_list[-1].args[0])

        # /leads crypto
        m_leads = _make_message("/leads crypto")
        await self.bot_app._handle_leads(m_leads)
        m_leads.bot.send_message.assert_awaited()

        # /mute u/spammer, /muted, /unmute u/spammer
        await self.bot_app._handle_mute(_make_message("/mute u/spammer"))
        m_muted = _make_message("/muted")
        await self.bot_app._handle_muted(m_muted)
        self.assertIn("spammer", m_muted.answer.call_args.args[0])
        await self.bot_app._handle_unmute(_make_message("/unmute u/spammer"))
        self.assertFalse(self.storage.is_author_muted("u/spammer"))

    async def test_callbacks_redraft_mute_and_source_toggle(self) -> None:
        saved_lead, _ = self.storage.save_lead(
            Lead(
                chat_id="reddit:forhire",
                source_type=SOURCE_REDDIT,
                source_key="reddit:forhire",
                external_id="t3_cb1",
                message_id=9001,
                title="Need Python scraper",
                text="Need Python scraper $150",
                author="u/cb_author",
                draft_reply="Old draft",
                relevance_score=88,
            )
        )
        assert saved_lead.id is not None

        # lead:redraft:<id>
        cb_redraft = _make_callback(f"lead:redraft:{saved_lead.id}")
        with patch(
            "tg_bot.generate_draft_reply_async",
            new=AsyncMock(return_value="Fresh regenerated EN draft reply"),
        ) as mock_gen:
            await self.bot_app._handle_lead_callback(cb_redraft)
            mock_gen.assert_awaited_once()

        updated = self.storage.get_lead(saved_lead.id)
        self.assertIsNotNone(updated)
        self.assertEqual(updated.draft_reply, "Fresh regenerated EN draft reply")
        cb_redraft.message.edit_text.assert_awaited_once()
        cb_redraft.bot.send_message.assert_awaited_once()

        # lead:mute:<id>
        cb_mute = _make_callback(f"lead:mute:{saved_lead.id}")
        await self.bot_app._handle_lead_callback(cb_mute)
        self.assertTrue(self.storage.is_author_muted("u/cb_author", source_type=SOURCE_REDDIT))
        muted_lead = self.storage.get_lead(saved_lead.id)
        self.assertIsNotNone(muted_lead)
        self.assertEqual(muted_lead.status, STATUS_SKIPPED)

        # src:toggle:<id>
        saved_src, _ = self.storage.save_source(
            ExternalSource(source_type=SOURCE_RSS, target="https://example.com/rss.xml", is_active=True)
        )
        assert saved_src.id is not None
        cb_src = _make_callback(f"src:toggle:{saved_src.id}")
        await self.bot_app._handle_source_callback(cb_src)
        toggled_src = self.storage.get_source_by_id(saved_src.id)
        self.assertIsNotNone(toggled_src)
        self.assertFalse(toggled_src.is_active)
        cb_src.message.edit_text.assert_awaited_once()

    async def test_non_admin_messages_and_callbacks_are_ignored(self) -> None:
        saved_lead, _ = self.storage.save_lead(
            Lead(
                chat_id="itmankz",
                message_id=777,
                text="Нужен бот",
                status=STATUS_NEW,
                relevance_score=80,
            )
        )
        assert saved_lead.id is not None

        non_admin_msg = _make_message("/start", chat_id=NON_ADMIN_ID, user_id=NON_ADMIN_ID)
        await self.bot_app._handle_start(non_admin_msg)
        non_admin_msg.answer.assert_not_called()

        non_admin_minbudget = _make_message("/minbudget 999", chat_id=NON_ADMIN_ID, user_id=NON_ADMIN_ID)
        await self.bot_app._handle_minbudget(non_admin_minbudget)
        non_admin_minbudget.answer.assert_not_called()
        self.assertEqual(self.service.get_effective_min_budget_usd(), 30.0)

        non_admin_cb = _make_callback(
            f"lead:apply:{saved_lead.id}", user_id=NON_ADMIN_ID, chat_id=NON_ADMIN_ID
        )
        await self.bot_app._handle_lead_callback(non_admin_cb)
        non_admin_cb.answer.assert_not_called()
        lead_after = self.storage.get_lead(saved_lead.id)
        self.assertIsNotNone(lead_after)
        self.assertEqual(lead_after.status, STATUS_NEW)


class TestRunBotSelfCheck(unittest.IsolatedAsyncioTestCase):
    """Tests for run_bot.py --check mode."""

    async def test_async_main_check_without_tg_credentials_when_telegram_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = Path(tmpdir) / ".env"
            db_path = Path(tmpdir) / "check_leads.db"
            env_path.write_text(
                "\n".join(
                    [
                        "TELEGRAM_ENABLED=0",
                        "REDDIT_ENABLED=1",
                        "GITHUB_ENABLED=1",
                        "RSS_ENABLED=0",
                        f"SCOUT_DB_PATH={db_path}",
                    ]
                ),
                encoding="utf-8",
            )

            clean_env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith(("TG_", "BOT_", "ADMIN_", "SCOUT_", "TELEGRAM_", "REDDIT_", "GITHUB_", "RSS_"))
            }
            with patch.dict(os.environ, clean_env, clear=True):
                args = run_bot.parse_args(["--env-file", str(env_path), "--check"])
                rc = await run_bot.async_main(args)

            self.assertEqual(rc, 0)
            self.assertTrue(db_path.exists())


if __name__ == "__main__":
    unittest.main()
