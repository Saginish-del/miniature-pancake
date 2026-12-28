"""Offline unit tests for edge cases in superteam_fetcher.py and tg_web_fetcher.py."""

from __future__ import annotations

from datetime import datetime, timezone
import unittest

from contracts import SOURCE_SUPERTEAM, SOURCE_TG_WEB
from superteam_fetcher import parse_superteam_listings
from tg_web_fetcher import parse_tg_web_html


class SuperteamParserEdgeTests(unittest.TestCase):
    """Edge-case tests for parse_superteam_listings."""

    NOW = datetime(2025, 6, 1, 12, 0, 0, tzinfo=timezone.utc)

    def test_filters_non_dev_contests_and_invalid_states(self) -> None:
        payload = {
            "listings": [
                {
                    "id": "nondev-1",
                    "slug": "tokenpocket-holiday-creator-challenge",
                    "title": "TokenPocket Holiday Creator Challenge",
                    "status": "OPEN",
                    "token": "USDC",
                    "rewardAmount": 1000,
                    "deadline": "2025-06-20T00:00:00Z",
                },
                {
                    "id": "nondev-2",
                    "slug": "video-challenge",
                    "title": "Superteam Ecosystem Video Challenge",
                    "status": "OPEN",
                    "token": "USDC",
                    "rewardAmount": 1500,
                    "deadline": "2025-06-20T00:00:00Z",
                },
                {
                    "id": "nondev-3",
                    "slug": "meme-contest",
                    "title": "Community Meme Contest",
                    "status": "OPEN",
                    "token": "USDC",
                    "rewardAmount": 500,
                    "deadline": "2025-06-20T00:00:00Z",
                },
                {
                    "id": "expired-1",
                    "slug": "expired-dev-bounty",
                    "title": "Build Solana Indexer API",
                    "status": "OPEN",
                    "token": "USDC",
                    "rewardAmount": 2000,
                    "deadline": "2025-05-15T23:59:59Z",
                },
                {
                    "id": "winners-1",
                    "slug": "winners-announced-bounty",
                    "title": "Build Rust CLI Tool",
                    "status": "OPEN",
                    "isWinnersAnnounced": True,
                    "token": "USDC",
                    "rewardAmount": 2500,
                    "deadline": "2025-06-20T00:00:00Z",
                },
                {
                    "id": "closed-1",
                    "slug": "closed-dev-bounty",
                    "title": "Build Python Trading Bot",
                    "status": "CLOSED",
                    "token": "USDC",
                    "rewardAmount": 3000,
                    "deadline": "2025-06-20T00:00:00Z",
                },
                {
                    "id": "micro-1",
                    "slug": "micro-usdc-bounty",
                    "title": "Build TypeScript Webhook Script",
                    "status": "OPEN",
                    "token": "USDC",
                    "rewardAmount": 5,
                    "deadline": "2025-06-20T00:00:00Z",
                },
            ]
        }

        items = parse_superteam_listings(payload, target="bounty", now=self.NOW)
        self.assertEqual(items, [])

    def test_keeps_real_dev_crypto_bounties_with_crypto_hint(self) -> None:
        payload = [
            {
                "id": "dev-1",
                "slug": "multihopper-build-route-challenge",
                "title": "MultiHopper Build & Route Challenge",
                "status": "OPEN",
                "isWinnersAnnounced": False,
                "token": "USDC",
                "rewardAmount": 5000,
                "compensationType": "fixed",
                "deadline": "2025-06-25T18:00:00Z",
                "publishedAt": "2025-05-30T10:00:00Z",
                "sponsor": {"name": "MultiHopper"},
                "_count": {"Submission": 4},
            },
            {
                "id": "dev-2",
                "slug": "build-solana-telegram-bot-sdk",
                "title": "Build Solana Telegram Bot SDK",
                "status": "OPEN",
                "isWinnersAnnounced": False,
                "token": "USDG",
                "rewardAmount": 1000,
                "compensationType": "fixed",
                "deadline": "2025-06-30T18:00:00Z",
                "publishedAt": "2025-05-31T08:00:00Z",
                "sponsor": {"name": "Solana Devs"},
            },
        ]

        items = parse_superteam_listings(payload, target="bounty", now=self.NOW)
        self.assertEqual(len(items), 2)

        first, second = items
        self.assertEqual(first.source_type, SOURCE_SUPERTEAM)
        self.assertEqual(first.title, "MultiHopper Build & Route Challenge")
        self.assertEqual(first.budget_hint, "5000 USDC")
        self.assertTrue(first.is_crypto_hint)
        self.assertEqual(
            first.url,
            "https://earn.superteam.fun/listings/multihopper-build-route-challenge",
        )
        self.assertIn("usdc", first.tags)

        self.assertEqual(second.source_type, SOURCE_SUPERTEAM)
        self.assertEqual(second.title, "Build Solana Telegram Bot SDK")
        self.assertEqual(second.budget_hint, "1000 USDG")
        self.assertTrue(second.is_crypto_hint)
        self.assertIn("usdg", second.tags)


class TgWebParserEdgeTests(unittest.TestCase):
    """Edge-case tests for parse_tg_web_html."""

    @staticmethod
    def _wrap_message(channel: str, msg_id: int, body_html: str, dt: str = "2025-06-01T10:00:00+00:00") -> str:
        return (
            f'<div class="tgme_widget_message_wrap">'
            f'<div class="tgme_widget_message" data-post="{channel}/{msg_id}">'
            f'<div class="tgme_widget_message_text" dir="auto">{body_html}</div>'
            f'<div class="tgme_widget_message_footer">'
            f'<time datetime="{dt}"></time>'
            f"</div></div></div>"
        )

    def test_script_word_boundary_regression_and_real_crypto_detection(self) -> None:
        html_doc = (
            '<div class="tgme_channel_info_header_title"><span>IT Orders</span></div>'
            + self._wrap_message(
                "it_zakazy",
                101,
                "Требуются Скрипты на Python для автоматизации отчетов, связь @client_one",
            )
            + self._wrap_message(
                "it_zakazy",
                102,
                "Нужен парсер маркетплейса. Оплата 300 USDT TRC20, писать @client_two",
            )
        )

        items = parse_tg_web_html(html_doc, channel="it_zakazy", limit=25)
        self.assertEqual(len(items), 2)

        by_id = {item.external_id: item for item in items}
        non_crypto = by_id["it_zakazy/101"]
        crypto = by_id["it_zakazy/102"]

        self.assertEqual(non_crypto.source_type, SOURCE_TG_WEB)
        self.assertIn("Скрипты на Python", non_crypto.text)
        self.assertFalse(non_crypto.is_crypto_hint)

        self.assertEqual(crypto.source_type, SOURCE_TG_WEB)
        self.assertIn("Оплата 300 USDT TRC20", crypto.text)
        self.assertTrue(crypto.is_crypto_hint)

    def test_html_entities_and_empty_html_handling(self) -> None:
        self.assertEqual(parse_tg_web_html("", channel="it_zakazy"), [])
        self.assertEqual(parse_tg_web_html("   \n\t  ", channel="it_zakazy"), [])
        self.assertEqual(
            parse_tg_web_html("<html><body><div>No posts</div></body></html>", channel="it_zakazy"),
            [],
        )

        entity_html = self._wrap_message(
            "it_zakazy",
            205,
            "Разработка &amp; поддержка &lt;Telegram&gt; &quot;бота&quot;<br>Бюджет: 500&#36; &mdash; пишите @dev_lead",
        )
        items = parse_tg_web_html(entity_html, channel="@it_zakazy", limit=10)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item.external_id, "it_zakazy/205")
        self.assertEqual(item.contact, "@dev_lead")
        self.assertIn('Разработка & поддержка <Telegram> "бота"', item.text)
        self.assertIn("Бюджет: 500$ — пишите @dev_lead", item.text)
        self.assertFalse(item.is_crypto_hint)


if __name__ == "__main__":
    unittest.main()
