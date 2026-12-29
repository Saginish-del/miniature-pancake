from __future__ import annotations

import json
import unittest

from alert_router import (
    AlertChannel,
    AlertDispatchResult,
    AlertRouter,
    VALID_CHANNEL_KINDS,
    build_alert_payload,
)
from contracts import Lead


def _make_lead(**overrides: object) -> Lead:
    defaults: dict[str, object] = {
        "id": 42,
        "chat_id": "test_channel",
        "message_id": 1001,
        "source_type": "telegram",
        "source_key": "test_channel",
        "chat_title": "Test Orders",
        "msg_link": "https://t.me/test_channel/1001",
        "published_at": "2025-01-15T12:00:00Z",
        "title": "Need Python Telegram Bot",
        "text": "Build a production Telegram bot with aiogram 3 and PostgreSQL.",
        "budget": "$500",
        "budget_usd": 500.0,
        "stack": ["Python", "aiogram", "PostgreSQL"],
        "contact": "@client_user",
        "category": "backend",
        "reason": "Exact stack match",
        "relevance_score": 90,
        "is_crypto_payment": False,
        "is_kzt_payment": False,
        "payment_methods": [],
    }
    defaults.update(overrides)
    return Lead(**defaults)  # type: ignore[arg-type]


class TestBuildAlertPayload(unittest.TestCase):
    def test_webhook_payload_structure(self) -> None:
        lead = _make_lead(
            is_crypto_payment=True,
            payment_methods=["crypto", "USDT"],
        )
        body, headers = build_alert_payload(lead, "webhook")

        self.assertIsInstance(body, bytes)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")

        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["event"], "vip_lead")
        self.assertEqual(data["lead_key"], "id:42")
        self.assertEqual(data["id"], 42)
        self.assertEqual(data["title"], "Need Python Telegram Bot")
        self.assertEqual(data["score"], 90)
        self.assertEqual(data["source_type"], "telegram")
        self.assertEqual(data["source_key"], "test_channel")
        self.assertEqual(data["chat_title"], "Test Orders")
        self.assertEqual(data["url"], "https://t.me/test_channel/1001")
        self.assertEqual(data["budget"], "$500")
        self.assertEqual(data["budget_usd"], 500.0)
        self.assertTrue(data["is_crypto_payment"])
        self.assertFalse(data["is_kzt_payment"])
        self.assertEqual(data["payment_methods"], ["crypto", "USDT"])
        self.assertEqual(data["stack"], ["Python", "aiogram", "PostgreSQL"])
        self.assertEqual(data["contact"], "@client_user")
        self.assertEqual(data["category"], "backend")
        self.assertEqual(data["reason"], "Exact stack match")
        self.assertEqual(data["published_at"], "2025-01-15T12:00:00Z")
        self.assertIn("budget_badge", data)
        self.assertIn("is_kz_local", data)
        self.assertIn("kz_badge", data)
        self.assertIn("text", data)

    def test_discord_payload_structure_and_colors(self) -> None:
        default_lead = _make_lead()
        body, headers = build_alert_payload(default_lead, "discord")
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")

        data = json.loads(body.decode("utf-8"))
        self.assertIn("content", data)
        self.assertIn("[90/100]", data["content"])
        self.assertEqual(len(data["embeds"]), 1)

        embed = data["embeds"][0]
        self.assertEqual(embed["title"], "Need Python Telegram Bot")
        self.assertEqual(embed["color"], 0x3498DB)
        self.assertEqual(embed["url"], "https://t.me/test_channel/1001")
        self.assertEqual(embed["footer"], {"text": "Test Orders"})
        field_names = [f["name"] for f in embed["fields"]]
        self.assertEqual(field_names, ["Score", "Budget", "Payment", "Source", "Contact", "Stack"])

        crypto_body, _ = build_alert_payload(_make_lead(is_crypto_payment=True), "discord")
        self.assertEqual(json.loads(crypto_body.decode("utf-8"))["embeds"][0]["color"], 0x8A2BE2)

        kzt_body, _ = build_alert_payload(_make_lead(is_kzt_payment=True), "discord")
        self.assertEqual(json.loads(kzt_body.decode("utf-8"))["embeds"][0]["color"], 0xF5B301)

    def test_slack_payload_structure(self) -> None:
        lead = _make_lead()
        body, headers = build_alert_payload(lead, "slack")
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")

        data = json.loads(body.decode("utf-8"))
        self.assertIn("[90/100] Need Python Telegram Bot", data["text"])
        self.assertIsInstance(data["blocks"], list)
        self.assertEqual(data["blocks"][0]["type"], "header")
        self.assertEqual(data["blocks"][1]["type"], "section")
        self.assertEqual(len(data["blocks"][1]["fields"]), 6)
        self.assertEqual(data["blocks"][2]["type"], "section")
        self.assertIn("Open post", data["blocks"][2]["text"]["text"])

    def test_ntfy_payload_structure_and_headers(self) -> None:
        lead = _make_lead(relevance_score=95, is_crypto_payment=True)
        body, headers = build_alert_payload(lead, "ntfy")

        self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertEqual(headers["Priority"], "urgent")
        self.assertIn("[95/100]", headers["Title"])
        tags = headers["Tags"].split(",")
        self.assertIn("rocket", tags)
        self.assertIn("coin", tags)

        text = body.decode("utf-8")
        self.assertIn("Need Python Telegram Bot", text)
        self.assertIn("Score: 95/100 | Source: telegram:test_channel", text)
        self.assertIn("Contact: @client_user", text)
        self.assertIn("https://t.me/test_channel/1001", text)

    def test_invalid_channel_kind_raises(self) -> None:
        self.assertEqual(VALID_CHANNEL_KINDS, ("webhook", "discord", "slack", "ntfy"))
        with self.assertRaises(ValueError):
            build_alert_payload(_make_lead(), "telegram")
        with self.assertRaises(ValueError):
            AlertChannel(kind="email", url="https://example.com/hook")
        with self.assertRaises(ValueError):
            AlertChannel(kind="webhook", url="   ")


class TestAlertRouter(unittest.TestCase):
    def test_should_alert_enforces_min_score(self) -> None:
        channel = AlertChannel(kind="webhook", url="https://example.com/hook", min_score=85)
        router = AlertRouter([channel])

        self.assertFalse(router.should_alert(_make_lead(relevance_score=84), channel))
        self.assertTrue(router.should_alert(_make_lead(relevance_score=85), channel))
        self.assertTrue(router.should_alert(_make_lead(relevance_score=95), channel))

    def test_should_alert_enforces_crypto_or_kzt_only(self) -> None:
        channel = AlertChannel(
            kind="discord",
            url="https://discord.com/api/webhooks/123/abc",
            min_score=70,
            crypto_or_kzt_only=True,
        )
        router = AlertRouter([channel])

        plain_lead = _make_lead(
            title="Build React Dashboard",
            text="Need a frontend developer for an internal analytics dashboard.",
            source_key="general_dev",
            chat_id="general_dev",
            relevance_score=90,
            is_crypto_payment=False,
            is_kzt_payment=False,
        )
        crypto_lead = _make_lead(id=43, relevance_score=90, is_crypto_payment=True)
        kzt_lead = _make_lead(id=44, relevance_score=90, is_kzt_payment=True)

        self.assertFalse(router.should_alert(plain_lead, channel))
        self.assertTrue(router.should_alert(crypto_lead, channel))
        self.assertTrue(router.should_alert(kzt_lead, channel))

    def test_dispatch_lead_sends_once_and_deduplicates(self) -> None:
        channel = AlertChannel(
            kind="webhook",
            url="https://example.com/hook",
            min_score=80,
            headers={"X-Custom-Token": "secret"},
        )
        router = AlertRouter([channel])
        calls: list[tuple[str, bytes, dict[str, str], float]] = []

        def fake_sender(
            url: str,
            body: bytes,
            headers: dict[str, str],
            timeout_sec: float,
        ) -> tuple[int, str]:
            calls.append((url, body, headers, timeout_sec))
            return 200, ""

        lead = _make_lead(id=101, relevance_score=90)

        first_results = router.dispatch_lead(lead, timeout_sec=5.0, sender=fake_sender)
        self.assertEqual(len(first_results), 1)
        self.assertEqual(
            first_results[0],
            AlertDispatchResult(
                channel_kind="webhook",
                url="https://example.com/hook",
                sent=True,
                status_code=200,
                error="",
            ),
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "https://example.com/hook")
        self.assertEqual(calls[0][2]["X-Custom-Token"], "secret")
        self.assertEqual(calls[0][3], 5.0)

        second_results = router.dispatch_lead(lead, timeout_sec=5.0, sender=fake_sender)
        self.assertEqual(second_results, [])
        self.assertEqual(len(calls), 1)

    def test_dispatch_lead_captures_sender_exception(self) -> None:
        channel = AlertChannel(kind="slack", url="https://hooks.slack.com/services/T/B/X", min_score=80)
        router = AlertRouter([channel])

        def failing_sender(
            url: str,
            body: bytes,
            headers: dict[str, str],
            timeout_sec: float,
        ) -> tuple[int, str]:
            raise RuntimeError("connection timed out")

        lead = _make_lead(id=202, relevance_score=92)
        results = router.dispatch_lead(lead, sender=failing_sender)

        self.assertEqual(len(results), 1)
        self.assertFalse(results[0].sent)
        self.assertEqual(results[0].status_code, 0)
        self.assertIn("connection timed out", results[0].error)
        self.assertTrue(router.should_alert(lead, channel))


if __name__ == "__main__":
    unittest.main()
