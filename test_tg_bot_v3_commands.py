"""Tests for tg_bot v3 commands: /strictdocs, /crm, /bounties, and updated /start."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from bounty_claim_tracker import BountyClaim
from contracts import BotConfig
from storage import LeadStorage
from tg_bot import ScoutBot


class DummyScoutService:
    pass


class FakeMessage:
    def __init__(self, text: str, chat_id: int = 777, user_id: int = 777) -> None:
        self.text = text
        self.chat = SimpleNamespace(id=chat_id)
        self.from_user = SimpleNamespace(id=user_id)
        self.bot = None
        self.replies: list[tuple[str, dict[str, Any]]] = []

    async def answer(self, text: str, **kwargs: Any) -> None:
        self.replies.append((text, kwargs))


def _make_bot() -> tuple[ScoutBot, LeadStorage]:
    config = BotConfig(
        tg_api_id=1,
        tg_api_hash="h",
        bot_token="123:ABC",
        admin_chat_id=777,
    )
    storage = LeadStorage(":memory:")
    bot = ScoutBot(config=config, storage=storage, scout_service=DummyScoutService())
    return bot, storage


def test_strictdocs_command_modes() -> None:
    async def _run() -> None:
        bot, storage = _make_bot()
        try:
            msg_off = FakeMessage("/strictdocs off")
            await bot._handle_strictdocs(msg_off)  # type: ignore[arg-type]
            assert storage.get_setting("strict_platform_wall") == "0"
            assert len(msg_off.replies) == 1
            assert "Выключен" in msg_off.replies[0][0]

            msg_on = FakeMessage("/strictdocs on")
            await bot._handle_strictdocs(msg_on)  # type: ignore[arg-type]
            assert storage.get_setting("strict_platform_wall") == "1"
            assert len(msg_on.replies) == 1
            assert "Включён" in msg_on.replies[0][0]

            msg_toggle1 = FakeMessage("/strictdocs")
            await bot._handle_strictdocs(msg_toggle1)  # type: ignore[arg-type]
            assert storage.get_setting("strict_platform_wall") == "0"

            msg_toggle2 = FakeMessage("/strictdocs")
            await bot._handle_strictdocs(msg_toggle2)  # type: ignore[arg-type]
            assert storage.get_setting("strict_platform_wall") == "1"

            msg_invalid = FakeMessage("/strictdocs invalid")
            await bot._handle_strictdocs(msg_invalid)  # type: ignore[arg-type]
            assert storage.get_setting("strict_platform_wall") == "1"
            assert len(msg_invalid.replies) == 1
            assert "/strictdocs [on|off]" in msg_invalid.replies[0][0]
        finally:
            storage.close()

    asyncio.run(_run())


def test_crm_command_renders_pipeline_html() -> None:
    async def _run() -> None:
        bot, storage = _make_bot()
        try:
            crm_store = bot._get_crm_store()
            crm_store.upsert_deal(
                42,
                stage="won",
                agreed_usd=350.0,
                agreed_kzt=175000,
                payment_rail="kaspi",
                notes="Closed bot deal",
            )

            msg = FakeMessage("/crm")
            await bot._handle_crm(msg)  # type: ignore[arg-type]

            assert len(msg.replies) == 1
            reply_text, reply_kwargs = msg.replies[0]
            assert reply_kwargs.get("disable_web_page_preview") is True
            assert "<b>CRM Pipeline</b>" in reply_text
            assert "Total deals: <code>1</code>" in reply_text
            assert "$350.00" in reply_text
            assert "175,000 KZT" in reply_text
        finally:
            storage.close()

    asyncio.run(_run())


def test_bounties_command_renders_summary_and_claims_html() -> None:
    async def _run() -> None:
        bot, storage = _make_bot()
        bounty_store = None
        try:
            bounty_store = bot._get_bounty_store()
            bounty_store.upsert_claim(
                BountyClaim(
                    external_id="gh:acme/repo#12",
                    platform="github",
                    title="Fix OAuth PKCE flow",
                    url="https://github.com/acme/repo/issues/12",
                    reward_token="USDC",
                    reward_usd=500.0,
                    wallet_network="Base",
                    status="paid",
                )
            )

            msg = FakeMessage("/bounties")
            await bot._handle_bounties(msg)  # type: ignore[arg-type]

            assert len(msg.replies) == 1
            reply_text, reply_kwargs = msg.replies[0]
            assert reply_kwargs.get("disable_web_page_preview") is True
            assert "Баунти-трекер (No-KYC)" in reply_text
            assert "$500" in reply_text
            assert "Fix OAuth PKCE flow" in reply_text
            assert "github" in reply_text
            assert "USDC" in reply_text
        finally:
            if bounty_store is not None:
                bounty_store.close()
            storage.close()

    asyncio.run(_run())


def test_start_command_contains_v3_commands_and_strict_kyc_wall() -> None:
    async def _run() -> None:
        bot, storage = _make_bot()
        try:
            msg = FakeMessage("/start")
            await bot._handle_start(msg)  # type: ignore[arg-type]

            assert len(msg.replies) == 1
            reply_text, reply_kwargs = msg.replies[0]
            assert reply_kwargs.get("disable_web_page_preview") is True
            assert "strict_kyc_wall" in reply_text
            assert "/strictdocs" in reply_text
            assert "/crm" in reply_text
            assert "/bounties" in reply_text
        finally:
            storage.close()

    asyncio.run(_run())


def test_non_admin_ignored_for_v3_commands() -> None:
    async def _run() -> None:
        bot, storage = _make_bot()
        try:
            msg_strict = FakeMessage("/strictdocs off", chat_id=999, user_id=999)
            await bot._handle_strictdocs(msg_strict)  # type: ignore[arg-type]
            assert msg_strict.replies == []
            assert storage.get_setting("strict_platform_wall") is None

            msg_crm = FakeMessage("/crm", chat_id=999, user_id=999)
            await bot._handle_crm(msg_crm)  # type: ignore[arg-type]
            assert msg_crm.replies == []

            msg_bounties = FakeMessage("/bounties", chat_id=999, user_id=999)
            await bot._handle_bounties(msg_bounties)  # type: ignore[arg-type]
            assert msg_bounties.replies == []
        finally:
            storage.close()

    asyncio.run(_run())
