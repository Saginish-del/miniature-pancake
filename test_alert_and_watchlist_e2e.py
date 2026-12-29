"""End-to-end offline tests for WatchlistStore matching and AlertRouter dispatch."""

from __future__ import annotations

import json
import unittest

from alert_router import AlertChannel, AlertRouter
from contracts import Lead
from watchlist_matcher import (
    WatchlistStore,
    format_watchlist_html,
    parse_watch_expression,
)


class TestAlertAndWatchlistE2E(unittest.TestCase):
    """Verify watchlist rule matching, score boosting, multi-channel routing, and dedup."""

    def setUp(self) -> None:
        self.store = WatchlistStore(":memory:")
        self.kzt_rule = self.store.add_rule(
            parse_watch_expression("python+kaspi min:100 -wordpress")
        )
        self.crypto_rule = self.store.add_rule(
            parse_watch_expression("ton+crypto min:50")
        )
        self.channels = [
            AlertChannel(
                kind="discord",
                url="https://discord.example/api/webhooks/1",
                min_score=85,
                crypto_or_kzt_only=True,
            ),
            AlertChannel(
                kind="ntfy",
                url="https://ntfy.example/vip-leads",
                min_score=85,
                crypto_or_kzt_only=True,
            ),
            AlertChannel(
                kind="webhook",
                url="https://hooks.example/tg-scout",
                min_score=85,
                crypto_or_kzt_only=True,
                headers={"X-Radar-Token": "test-token"},
            ),
        ]
        self.router = AlertRouter(self.channels)

    def tearDown(self) -> None:
        self.store.close()

    def _build_leads(self) -> list[Lead]:
        return [
            # 1) Matches python+kaspi min:100 -wordpress -> boosted 78 + 10 = 88 (VIP KZT -> ALERT)
            Lead(
                id=1,
                chat_id="itmankz",
                chat_title="IT Man KZ",
                message_id=101,
                title="Нужен Python разработчик для Telegram бота",
                text=(
                    "Нужен Python backend скрипт для автоматизации заказов, "
                    "оплата на Kaspi 120 000 тенге, без посредников."
                ),
                budget="120 000 KZT",
                budget_usd=240.0,
                stack=["Python", "aiogram"],
                is_kzt_payment=True,
                is_crypto_payment=False,
                payment_methods=["Kaspi", "KZT"],
                relevance_score=78,
                contact="@kz_client",
                msg_link="https://t.me/itmankz/101",
            ),
            # 2) Matches ton+crypto min:50 -> boosted 80 + 10 = 90 (VIP Crypto -> ALERT)
            Lead(
                id=2,
                chat_id="ton-society/grants-and-bounties",
                chat_title="TON Grants",
                source_type="github",
                source_key="ton-society/grants-and-bounties",
                external_id="gh:202",
                message_id=102,
                title="TON smart contract indexer bounty",
                text="Build a Python/TON indexer service. Reward: 300 USDT / TON.",
                budget="300 USDT",
                budget_usd=300.0,
                stack=["TON", "Python"],
                is_kzt_payment=False,
                is_crypto_payment=True,
                payment_methods=["TON", "USDT"],
                relevance_score=80,
                contact="github.com/ton-society",
                msg_link="https://github.com/ton-society/grants-and-bounties/issues/202",
            ),
            # 3) Excluded by -wordpress -> no boost, stays 79 < 85 (NO ALERT)
            Lead(
                id=3,
                chat_id="itmankz",
                chat_title="IT Man KZ",
                message_id=103,
                title="Python парсер и интеграция с WordPress",
                text="Нужен скрипт на Python для выгрузки в WordPress, оплата Kaspi, бюджет $200.",
                budget="$200",
                budget_usd=200.0,
                stack=["Python", "WordPress"],
                is_kzt_payment=True,
                is_crypto_payment=False,
                payment_methods=["Kaspi"],
                relevance_score=79,
                contact="@wp_client",
                msg_link="https://t.me/itmankz/103",
            ),
            # 4) Matches ton+crypto min:50 -> boosted 70 + 10 = 80 < 85 (NO ALERT)
            Lead(
                id=4,
                chat_id="reddit:Jobs4Bitcoins",
                chat_title="r/Jobs4Bitcoins",
                source_type="reddit",
                source_key="Jobs4Bitcoins",
                external_id="reddit:104",
                message_id=104,
                title="Small TON bot fix",
                text="Fix webhook bug in TON bot. Pay 60 USDC.",
                budget="60 USDC",
                budget_usd=60.0,
                stack=["TON"],
                is_kzt_payment=False,
                is_crypto_payment=True,
                payment_methods=["USDC"],
                relevance_score=70,
                contact="u/dev_client",
                msg_link="https://reddit.com/r/Jobs4Bitcoins/comments/104",
            ),
            # 5) High score 92, no watchlist match, not crypto/KZT -> blocked by payment gate (NO ALERT)
            Lead(
                id=5,
                chat_id="freelance_global",
                chat_title="Global Freelance",
                message_id=105,
                title="Enterprise Go microservice architecture",
                text="Need senior Go developer for high-load API, bank wire SWIFT invoice, budget $5000.",
                budget="$5000",
                budget_usd=5000.0,
                stack=["Go", "PostgreSQL"],
                is_kzt_payment=False,
                is_crypto_payment=False,
                payment_methods=["SWIFT"],
                relevance_score=92,
                contact="@corp_hr",
                msg_link="https://t.me/freelance_global/105",
            ),
        ]

    def test_rules_parsed_and_persisted(self) -> None:
        rules = self.store.list_rules(active_only=True)
        self.assertEqual(len(rules), 2)

        self.assertEqual(self.kzt_rule.include_keywords, ["python"])
        self.assertEqual(self.kzt_rule.exclude_keywords, ["wordpress"])
        self.assertTrue(self.kzt_rule.require_kzt)
        self.assertFalse(self.kzt_rule.require_crypto)
        self.assertEqual(self.kzt_rule.min_budget_usd, 100.0)
        self.assertEqual(self.kzt_rule.score_boost, 10)

        self.assertTrue(self.crypto_rule.require_crypto)
        self.assertFalse(self.crypto_rule.require_kzt)
        self.assertEqual(self.crypto_rule.min_budget_usd, 50.0)
        self.assertEqual(self.crypto_rule.score_boost, 10)

        rendered = format_watchlist_html(rules)
        self.assertIn("Watchlist (2)", rendered)
        self.assertIn("python+kaspi min:100 -wordpress", rendered)
        self.assertIn("ton+crypto min:50", rendered)

    def test_watchlist_boost_and_alert_routing_e2e(self) -> None:
        leads = self._build_leads()
        matched_by_id: dict[int, list[str]] = {}

        for lead in leads:
            matches = self.store.match_lead(lead)
            assert lead.id is not None
            matched_by_id[lead.id] = [m.rule_name for m in matches]
            total_boost = sum(m.score_boost for m in matches)
            lead.relevance_score = min(100, lead.relevance_score + total_boost)

        # Verify watchlist matches and boosted scores
        self.assertEqual(matched_by_id[1], [self.kzt_rule.name])
        self.assertEqual(leads[0].relevance_score, 88)

        self.assertEqual(matched_by_id[2], [self.crypto_rule.name])
        self.assertEqual(leads[1].relevance_score, 90)

        self.assertEqual(matched_by_id[3], [])
        self.assertEqual(leads[2].relevance_score, 79)

        self.assertEqual(matched_by_id[4], [self.crypto_rule.name])
        self.assertEqual(leads[3].relevance_score, 80)

        self.assertEqual(matched_by_id[5], [])
        self.assertEqual(leads[4].relevance_score, 92)

        # Mock synchronous HTTP sender capturing all outbound alerts
        captured: list[tuple[str, bytes, dict[str, str], float]] = []

        def mock_sender(
            url: str,
            body: bytes,
            headers: dict[str, str],
            timeout_sec: float,
        ) -> tuple[int, str]:
            captured.append((url, body, headers, timeout_sec))
            return 200, ""

        # First routing pass: only leads 1 and 2 qualify across 3 channels (6 alerts total)
        first_results = []
        for lead in leads:
            first_results.extend(
                self.router.dispatch_lead(lead, timeout_sec=5.0, sender=mock_sender)
            )

        self.assertEqual(len(first_results), 6)
        self.assertTrue(all(r.sent and r.status_code == 200 and not r.error for r in first_results))
        self.assertEqual(len(captured), 6)

        # Organize captured calls by (channel_url) preserving send order [lead 1, lead 2]
        by_url: dict[str, list[tuple[bytes, dict[str, str]]]] = {}
        for url, body, headers, _timeout in captured:
            by_url.setdefault(url, []).append((body, headers))

        self.assertEqual(set(by_url.keys()), {ch.url for ch in self.channels})
        for ch in self.channels:
            self.assertEqual(len(by_url[ch.url]), 2)

        # Validate generic Webhook payloads
        wh_calls = by_url["https://hooks.example/tg-scout"]
        wh_lead1 = json.loads(wh_calls[0][0].decode("utf-8"))
        wh_lead2 = json.loads(wh_calls[1][0].decode("utf-8"))
        self.assertEqual(wh_calls[0][1].get("X-Radar-Token"), "test-token")
        self.assertIn("application/json", wh_calls[0][1].get("Content-Type", ""))
        self.assertEqual(wh_lead1["event"], "vip_lead")
        self.assertEqual(wh_lead1["id"], 1)
        self.assertEqual(wh_lead1["score"], 88)
        self.assertTrue(wh_lead1["is_kzt_payment"])
        self.assertFalse(wh_lead1["is_crypto_payment"])
        self.assertEqual(wh_lead2["event"], "vip_lead")
        self.assertEqual(wh_lead2["id"], 2)
        self.assertEqual(wh_lead2["score"], 90)
        self.assertTrue(wh_lead2["is_crypto_payment"])
        self.assertFalse(wh_lead2["is_kzt_payment"])
        self.assertEqual({wh_lead1["id"], wh_lead2["id"]}, {1, 2})

        # Validate Discord embed payloads
        discord_calls = by_url["https://discord.example/api/webhooks/1"]
        dc_lead1 = json.loads(discord_calls[0][0].decode("utf-8"))
        dc_lead2 = json.loads(discord_calls[1][0].decode("utf-8"))
        self.assertIn("[88/100]", dc_lead1["content"])
        self.assertEqual(dc_lead1["embeds"][0]["color"], 0xF5B301)
        self.assertEqual(dc_lead1["embeds"][0]["url"], "https://t.me/itmankz/101")
        self.assertTrue(dc_lead1["embeds"][0]["fields"])
        self.assertIn("[90/100]", dc_lead2["content"])
        self.assertEqual(dc_lead2["embeds"][0]["color"], 0x8A2BE2)
        self.assertEqual(
            dc_lead2["embeds"][0]["url"],
            "https://github.com/ton-society/grants-and-bounties/issues/202",
        )

        # Validate ntfy plain-text push payloads and headers
        ntfy_calls = by_url["https://ntfy.example/vip-leads"]
        ntfy_body1, ntfy_headers1 = ntfy_calls[0][0].decode("utf-8"), ntfy_calls[0][1]
        ntfy_body2, ntfy_headers2 = ntfy_calls[1][0].decode("utf-8"), ntfy_calls[1][1]
        self.assertIn("text/plain", ntfy_headers1.get("Content-Type", ""))
        self.assertIn("Score: 88/100", ntfy_body1)
        self.assertEqual(ntfy_headers1.get("Priority"), "high")
        self.assertIn("kz", ntfy_headers1.get("Tags", ""))
        self.assertIn("https://t.me/itmankz/101", ntfy_body1)

        self.assertIn("text/plain", ntfy_headers2.get("Content-Type", ""))
        self.assertIn("Score: 90/100", ntfy_body2)
        self.assertEqual(ntfy_headers2.get("Priority"), "high")
        self.assertIn("coin", ntfy_headers2.get("Tags", ""))
        self.assertIn(
            "https://github.com/ton-society/grants-and-bounties/issues/202",
            ntfy_body2,
        )

        # Second routing pass with the exact same leads must produce zero duplicate alerts
        second_results = []
        for lead in leads:
            second_results.extend(
                self.router.dispatch_lead(lead, timeout_sec=5.0, sender=mock_sender)
            )

        self.assertEqual(second_results, [])
        self.assertEqual(len(captured), 6)


if __name__ == "__main__":
    unittest.main()
