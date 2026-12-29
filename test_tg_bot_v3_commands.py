"""Offline unit tests for ScoutBot v3 admin commands (/pitch, /watch, /watchlist, /unwatch, /analytics, /presets)."""

from __future__ import annotations

from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from contracts import (
    BotConfig,
    Lead,
    SOURCE_GITHUB,
    SOURCE_TELEGRAM,
    STATUS_APPLIED,
    STATUS_NEW,
)
from storage import LeadStorage
from tg_bot import ScoutBot


ADMIN_ID = 999001
NON_ADMIN_ID = 111222


def _make_message(text: str, *, user_id: int = ADMIN_ID, chat_id: int | None = None) -> SimpleNamespace:
    resolved_chat_id = user_id if chat_id is None else chat_id
    return SimpleNamespace(
        text=text,
        chat=SimpleNamespace(id=resolved_chat_id),
        from_user=SimpleNamespace(id=user_id),
        bot=None,
        answer=AsyncMock(),
    )


class TestScoutBotV3Commands(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.storage = LeadStorage(":memory:")
        self.config = BotConfig(
            tg_api_id=12345,
            tg_api_hash="test_api_hash",
            bot_token="123456:TEST_TOKEN",
            admin_chat_id=ADMIN_ID,
            db_path=Path(":memory:"),
        )
        self.bot = ScoutBot(
            config=self.config,
            storage=self.storage,
            scout_service=SimpleNamespace(),
        )

    def tearDown(self) -> None:
        self.storage.close()

    async def test_pitch_existing_missing_and_invalid_args(self) -> None:
        lead, is_new = self.storage.save_lead(
            Lead(
                chat_id="it_zakazy",
                message_id=101,
                title="Telegram бот на Python",
                text="Нужен Telegram бот на aiogram с оплатой на Kaspi, бюджет 50000 тг.",
                budget="50000 тг",
                budget_usd=100.0,
                stack=["Python", "aiogram"],
                relevance_score=88,
                is_kzt_payment=True,
                language="ru",
                source_type=SOURCE_TELEGRAM,
            )
        )
        self.assertTrue(is_new)
        assert lead.id is not None

        msg_ok = _make_message(f"/pitch {lead.id}")
        await self.bot._handle_pitch(msg_ok)
        msg_ok.answer.assert_awaited_once()
        html_reply = msg_ok.answer.await_args.args[0]
        self.assertIn("<b>Pitch Pack</b>", html_reply)
        self.assertIn("<b>Short DM</b>", html_reply)
        self.assertIn("<b>Detailed Bid</b>", html_reply)
        self.assertIn("<b>GitHub / Bounty Claim</b>", html_reply)
        self.assertIn("<pre>", html_reply)
        self.assertIn("Kaspi/KZT", html_reply)
        self.assertIn("Python", html_reply)
        self.assertTrue(msg_ok.answer.await_args.kwargs.get("disable_web_page_preview"))

        msg_missing = _make_message("/pitch 999999")
        await self.bot._handle_pitch(msg_missing)
        msg_missing.answer.assert_awaited_once()
        self.assertIn("не найден", msg_missing.answer.await_args.args[0])

        msg_bad = _make_message("/pitch")
        await self.bot._handle_pitch(msg_bad)
        msg_bad.answer.assert_awaited_once()
        self.assertIn("/pitch", msg_bad.answer.await_args.args[0])

    async def test_watch_watchlist_and_unwatch_lifecycle(self) -> None:
        msg_watch = _make_message("/watch python+kaspi min:100 -wordpress")
        await self.bot._handle_watch(msg_watch)
        msg_watch.answer.assert_awaited_once()
        watch_reply = msg_watch.answer.await_args.args[0]
        self.assertIn("добавлено", watch_reply)
        match = re.search(r"\(#(\d+)\)", watch_reply)
        self.assertIsNotNone(match, f"Expected rule ID in reply: {watch_reply!r}")
        assert match is not None
        rule_id = match.group(1)

        msg_list = _make_message("/watchlist")
        await self.bot._handle_watchlist(msg_list)
        msg_list.answer.assert_awaited_once()
        list_reply = msg_list.answer.await_args.args[0]
        self.assertIn("<b>Watchlist (1)</b>", list_reply)
        self.assertIn(f"#{rule_id}", list_reply)
        self.assertIn("python", list_reply)
        self.assertIn("KZT", list_reply)
        self.assertIn("min:$100", list_reply)
        self.assertIn("-wordpress", list_reply)

        msg_unwatch = _make_message(f"/unwatch {rule_id}")
        await self.bot._handle_unwatch(msg_unwatch)
        msg_unwatch.answer.assert_awaited_once()
        self.assertIn("удалено", msg_unwatch.answer.await_args.args[0])

        msg_list_after = _make_message("/watchlist")
        await self.bot._handle_watchlist(msg_list_after)
        msg_list_after.answer.assert_awaited_once()
        self.assertIn("Нет сохранённых правил", msg_list_after.answer.await_args.args[0])

        msg_unwatch_missing = _make_message(f"/unwatch {rule_id}")
        await self.bot._handle_unwatch(msg_unwatch_missing)
        msg_unwatch_missing.answer.assert_awaited_once()
        self.assertIn("не найдено", msg_unwatch_missing.answer.await_args.args[0])

    async def test_watch_invalid_or_empty_expression(self) -> None:
        msg_empty = _make_message("/watch")
        await self.bot._handle_watch(msg_empty)
        msg_empty.answer.assert_awaited_once()
        self.assertIn("/watch", msg_empty.answer.await_args.args[0])

        msg_neg_only = _make_message("/watch -wordpress")
        await self.bot._handle_watch(msg_neg_only)
        msg_neg_only.answer.assert_awaited_once()
        self.assertIn("Не удалось добавить правило", msg_neg_only.answer.await_args.args[0])

    async def test_analytics_renders_empty_and_populated_snapshot(self) -> None:
        msg_empty = _make_message("/analytics")
        await self.bot._handle_analytics(msg_empty)
        msg_empty.answer.assert_awaited_once()
        empty_reply = msg_empty.answer.await_args.args[0]
        self.assertIn("<b>📊 Market Analytics</b>", empty_reply)
        self.assertIn("No leads collected yet.", empty_reply)

        self.storage.save_lead(
            Lead(
                chat_id="it_zakazy",
                message_id=201,
                title="Парсер на Python",
                text="Нужен парсер маркетплейса, оплата Kaspi",
                budget="60000 тг",
                budget_usd=120.0,
                stack=["Python"],
                relevance_score=85,
                status=STATUS_APPLIED,
                is_kzt_payment=True,
                source_type=SOURCE_TELEGRAM,
                source_key="it_zakazy",
            )
        )
        self.storage.save_lead(
            Lead(
                chat_id="github:owner/repo",
                message_id=202,
                title="Bounty: Fix FastAPI auth",
                text="Security audit and fix for FastAPI JWT middleware, $250 USDC",
                budget="$250",
                budget_usd=250.0,
                stack=["Python", "FastAPI"],
                relevance_score=92,
                status=STATUS_NEW,
                is_crypto_payment=True,
                payment_methods=["usdc"],
                source_type=SOURCE_GITHUB,
                source_key="github:owner/repo",
                external_id="gh-202",
            )
        )

        msg_full = _make_message("/analytics")
        await self.bot._handle_analytics(msg_full)
        msg_full.answer.assert_awaited_once()
        full_reply = msg_full.answer.await_args.args[0]
        self.assertIn("<b>📊 Market Analytics</b>", full_reply)
        self.assertIn("Leads: <b>2</b>", full_reply)
        self.assertIn("Apply rate: <b>50.0%</b>", full_reply)
        self.assertIn("<b>Top Niches</b>", full_reply)
        self.assertIn("<b>Top Sources</b>", full_reply)
        self.assertIn("it_zakazy", full_reply)
        self.assertIn("github:owner/repo", full_reply)
        self.assertTrue(msg_full.answer.await_args.kwargs.get("disable_web_page_preview"))

    async def test_presets_renders_curated_presets_html(self) -> None:
        msg = _make_message("/presets")
        await self.bot._handle_presets(msg)
        msg.answer.assert_awaited_once()
        reply = msg.answer.await_args.args[0]
        self.assertIn("<b>Radar Presets</b>", reply)
        for preset_name in (
            "kz_kzt_focus",
            "crypto_bounty_hunter",
            "appsec_auditor",
            "python_bot_sniper",
            "full_radar",
        ):
            self.assertIn(preset_name, reply)
        self.assertTrue(msg.answer.await_args.kwargs.get("disable_web_page_preview"))

    async def test_non_admin_silently_ignored_for_all_six_commands(self) -> None:
        commands = [
            (self.bot._handle_pitch, "/pitch 1"),
            (self.bot._handle_watch, "/watch python+kaspi min:100"),
            (self.bot._handle_watchlist, "/watchlist"),
            (self.bot._handle_unwatch, "/unwatch 1"),
            (self.bot._handle_analytics, "/analytics"),
            (self.bot._handle_presets, "/presets"),
        ]
        for handler, cmd_text in commands:
            with self.subTest(command=cmd_text):
                msg = _make_message(cmd_text, user_id=NON_ADMIN_ID, chat_id=NON_ADMIN_ID)
                await handler(msg)
                msg.answer.assert_not_awaited()

        self.assertEqual(self.bot._get_watchlist_store().list_rules(active_only=False), [])


if __name__ == "__main__":
    unittest.main()
