"""Offline unit tests for tg_bot v2 interactive features, callbacks, and health metrics."""

from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from contracts import (
    BotConfig,
    Lead,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_TELEGRAM,
    STATUS_NEW,
    STATUS_SKIPPED,
)
from source_health import SourceHealthTracker
from storage import LeadStorage
from tg_bot import ScoutBot, build_lead_keyboard, parse_lead_callback


def _make_config(admin_chat_id: int = 123456789) -> BotConfig:
    return BotConfig(
        tg_api_id=10001,
        tg_api_hash="test_api_hash",
        bot_token="123456:TEST_TOKEN",
        admin_chat_id=admin_chat_id,
        min_score=70,
        min_budget_usd=30.0,
        min_hourly_usd=15.0,
        crypto_only_external=False,
        no_legal_docs_only=True,
        auto_draft_enabled=True,
    )


def _make_message(
    text: str,
    *,
    chat_id: int,
    user_id: int | None = None,
    bot: object | None = None,
) -> SimpleNamespace:
    effective_user_id = chat_id if user_id is None else user_id
    return SimpleNamespace(
        text=text,
        chat=SimpleNamespace(id=chat_id),
        from_user=SimpleNamespace(id=effective_user_id),
        bot=bot,
        answer=AsyncMock(),
    )


def _make_callback(
    data: str,
    *,
    user_id: int,
    chat_id: int | None = None,
    bot: object | None = None,
) -> SimpleNamespace:
    effective_chat_id = user_id if chat_id is None else chat_id
    return SimpleNamespace(
        data=data,
        from_user=SimpleNamespace(id=user_id),
        message=SimpleNamespace(chat=SimpleNamespace(id=effective_chat_id), edit_text=AsyncMock()),
        bot=bot,
        answer=AsyncMock(),
    )


def _flatten_callbacks(markup) -> list[str]:
    callbacks: list[str] = []
    for row in markup.inline_keyboard:
        for btn in row:
            if btn.callback_data is not None:
                callbacks.append(btn.callback_data)
    return callbacks


class TestTgBotV2(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.admin_id = 123456789
        self.other_id = 987654321
        self.config = _make_config(admin_chat_id=self.admin_id)
        self.storage = LeadStorage(":memory:")
        self.health_tracker = SourceHealthTracker(self.storage._conn)
        self.scout_service = SimpleNamespace(
            health_tracker=self.health_tracker,
            get_active_channels=lambda: ["it_zakazy"],
        )
        self.bot = ScoutBot(self.config, self.storage, self.scout_service)

    def tearDown(self) -> None:
        self.storage.close()

    def test_build_lead_keyboard_ipdocs_and_legacy(self) -> None:
        lead = Lead(
            chat_id="it_zakazy",
            message_id=420,
            text="Нужен Python разработчик, оплата по договору ИП",
            author="@hr_recruiter",
            contact="@hr_recruiter",
            source_type=SOURCE_TELEGRAM,
        )
        kb = build_lead_keyboard(42, lead=lead)
        buttons = [btn for row in kb.inline_keyboard for btn in row]
        ipdocs_buttons = [btn for btn in buttons if btn.callback_data == "lead:ipdocs:42"]
        self.assertEqual(len(ipdocs_buttons), 1)
        self.assertEqual(ipdocs_buttons[0].text, "🚫 ИП/Доки")
        self.assertEqual(parse_lead_callback("lead:ipdocs:42"), ("ipdocs", 42))

        legacy_kb = build_lead_keyboard(77)
        self.assertEqual(
            _flatten_callbacks(legacy_kb),
            ["lead:draft:77", "lead:apply:77", "lead:skip:77"],
        )

    async def test_callback_ipdocs_skips_lead_and_mutes_author(self) -> None:
        saved, is_new = self.storage.save_lead(
            Lead(
                chat_id="it_zakazy",
                message_id=501,
                text="Требуется разработчик строго по ИП и ЭСФ",
                title="ИП разработчик",
                author="@ip_hr_boss",
                sender_username="ip_hr_boss",
                source_type=SOURCE_TELEGRAM,
                relevance_score=80,
            )
        )
        self.assertTrue(is_new)
        assert saved.id is not None

        cb = _make_callback(f"lead:ipdocs:{saved.id}", user_id=self.admin_id)
        await self.bot._handle_lead_callback(cb)

        updated = self.storage.get_lead(saved.id)
        assert updated is not None
        self.assertEqual(updated.status, STATUS_SKIPPED)
        self.assertTrue(
            self.storage.is_author_muted("ip_hr_boss", source_type=SOURCE_TELEGRAM)
        )
        cb.answer.assert_awaited_once()
        answer_text = cb.answer.await_args.args[0]
        self.assertIn("ИП/Доки", answer_text)

    async def test_callback_ipdocs_ignored_for_non_admin(self) -> None:
        saved, _ = self.storage.save_lead(
            Lead(
                chat_id="it_zakazy",
                message_id=502,
                text="Нужен бэкенд по договору ГПХ",
                author="@legal_hr",
                source_type=SOURCE_TELEGRAM,
                relevance_score=75,
            )
        )
        assert saved.id is not None

        cb = _make_callback(f"lead:ipdocs:{saved.id}", user_id=self.other_id)
        await self.bot._handle_lead_callback(cb)

        still_new = self.storage.get_lead(saved.id)
        assert still_new is not None
        self.assertEqual(still_new.status, STATUS_NEW)
        self.assertFalse(
            self.storage.is_author_muted("legal_hr", source_type=SOURCE_TELEGRAM)
        )
        cb.answer.assert_not_awaited()

    async def test_handle_health_includes_source_health_metrics(self) -> None:
        self.health_tracker.record_run(
            SOURCE_GITHUB,
            "ton-society/grants-and-bounties",
            fetched=10,
            yielded=3,
            legal_docs_blocked=0,
        )
        self.health_tracker.record_run(
            SOURCE_REDDIT,
            "forhire",
            fetched=12,
            yielded=1,
            legal_docs_blocked=2,
        )

        msg = _make_message("/health", chat_id=self.admin_id)
        await self.bot._handle_health(msg)

        msg.answer.assert_awaited_once()
        text = msg.answer.await_args.args[0]
        self.assertIn("Здоровье источников", text)
        self.assertIn("github", text)
        self.assertIn("ton-society/grants-and-bounties", text)
        self.assertIn("leads 3/10", text)
        self.assertIn("reddit", text)
        self.assertIn("forhire", text)

    async def test_commands_nodocs_search_digest_export_admin_only(self) -> None:
        self.storage.save_lead(
            Lead(
                chat_id="it_zakazy",
                message_id=601,
                title="FastAPI бот Kaspi",
                text="Нужен разработчик FastAPI + Kaspi интеграция, оплата 250000 тг",
                budget="250 000 тг",
                stack=["Python", "FastAPI"],
                relevance_score=92,
                is_kzt_payment=True,
                source_type=SOURCE_TELEGRAM,
                msg_link="https://t.me/it_zakazy/601",
            )
        )
        self.storage.save_lead(
            Lead(
                chat_id="reddit:forhire",
                message_id=602,
                title="Solana USDT Script",
                text="Need Python automation script, paying 150 USDT",
                budget="$150 USDT",
                stack=["Python", "USDT"],
                relevance_score=85,
                is_crypto_payment=True,
                payment_methods=["USDT"],
                source_type=SOURCE_REDDIT,
                source_key="reddit:forhire",
                msg_link="https://reddit.com/r/forhire/comments/abc",
            )
        )

        # /nodocs admin off/on/toggle
        msg_off = _make_message("/nodocs off", chat_id=self.admin_id)
        await self.bot._handle_nodocs(msg_off)
        self.assertEqual(self.storage.get_setting("no_legal_docs_only"), "0")
        msg_off.answer.assert_awaited_once()
        self.assertIn("Выключен", msg_off.answer.await_args.args[0])

        msg_on = _make_message("/nodocs on", chat_id=self.admin_id)
        await self.bot._handle_nodocs(msg_on)
        self.assertEqual(self.storage.get_setting("no_legal_docs_only"), "1")
        msg_on.answer.assert_awaited_once()
        self.assertIn("Включён", msg_on.answer.await_args.args[0])

        # /nodocs non-admin ignored
        msg_nodocs_other = _make_message("/nodocs off", chat_id=self.other_id)
        await self.bot._handle_nodocs(msg_nodocs_other)
        self.assertEqual(self.storage.get_setting("no_legal_docs_only"), "1")
        msg_nodocs_other.answer.assert_not_awaited()

        # /search admin
        fake_bot = SimpleNamespace(send_message=AsyncMock())
        msg_search = _make_message("/search fastapi", chat_id=self.admin_id, bot=fake_bot)
        await self.bot._handle_search(msg_search)
        msg_search.answer.assert_awaited_once()
        self.assertIn("Найдено лидов", msg_search.answer.await_args.args[0])
        fake_bot.send_message.assert_awaited_once()
        self.assertIn("FastAPI", fake_bot.send_message.await_args.args[1])

        # /search non-admin ignored
        fake_bot_other = SimpleNamespace(send_message=AsyncMock())
        msg_search_other = _make_message(
            "/search fastapi", chat_id=self.other_id, bot=fake_bot_other
        )
        await self.bot._handle_search(msg_search_other)
        msg_search_other.answer.assert_not_awaited()
        fake_bot_other.send_message.assert_not_awaited()

        # /digest admin
        msg_digest = _make_message("/digest 24", chat_id=self.admin_id)
        await self.bot._handle_digest(msg_digest)
        msg_digest.answer.assert_awaited_once()
        digest_text = msg_digest.answer.await_args.args[0]
        self.assertIn("Топ заказов", digest_text)
        self.assertIn("FastAPI бот Kaspi", digest_text)
        self.assertIn("Solana USDT Script", digest_text)
        self.assertLess(
            digest_text.index("FastAPI бот Kaspi"),
            digest_text.index("Solana USDT Script"),
        )

        # /digest non-admin ignored
        msg_digest_other = _make_message("/digest 24", chat_id=self.other_id)
        await self.bot._handle_digest(msg_digest_other)
        msg_digest_other.answer.assert_not_awaited()

        # /export md admin
        msg_export = _make_message("/export md", chat_id=self.admin_id)
        await self.bot._handle_export(msg_export)
        msg_export.answer.assert_awaited_once()
        export_text = msg_export.answer.await_args.args[0]
        self.assertIn("Экспорт лидов (MD", export_text)
        self.assertIn("FastAPI бот Kaspi", export_text)

        # /export md non-admin ignored
        msg_export_other = _make_message("/export md", chat_id=self.other_id)
        await self.bot._handle_export(msg_export_other)
        msg_export_other.answer.assert_not_awaited()

    async def test_filter_callbacks_toggle_and_score_admin_only(self) -> None:
        # Admin toggles nodocs from default True -> False
        cb_nodocs = _make_callback("flt:nodocs:toggle", user_id=self.admin_id)
        await self.bot._handle_filter_callback(cb_nodocs)
        self.assertEqual(self.storage.get_setting("no_legal_docs_only"), "0")
        cb_nodocs.answer.assert_awaited_once()
        self.assertIn("ВЫКЛ", cb_nodocs.answer.await_args.args[0])

        # Admin increments score from default 70 -> 75
        cb_score = _make_callback("flt:score:+5", user_id=self.admin_id)
        await self.bot._handle_filter_callback(cb_score)
        self.assertEqual(self.storage.get_setting("min_score"), "75")
        cb_score.answer.assert_awaited_once()
        self.assertIn("75", cb_score.answer.await_args.args[0])

        # Non-admin attempts are completely ignored
        cb_nodocs_other = _make_callback("flt:nodocs:toggle", user_id=self.other_id)
        await self.bot._handle_filter_callback(cb_nodocs_other)
        self.assertEqual(self.storage.get_setting("no_legal_docs_only"), "0")
        cb_nodocs_other.answer.assert_not_awaited()

        cb_score_other = _make_callback("flt:score:+5", user_id=self.other_id)
        await self.bot._handle_filter_callback(cb_score_other)
        self.assertEqual(self.storage.get_setting("min_score"), "75")
        cb_score_other.answer.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
