from __future__ import annotations

from datetime import datetime, timezone
import http.server
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from contracts import (
    BotConfig,
    Lead,
    STATUS_APPLIED,
    STATUS_NEW,
    STATUS_SKIPPED,
    StorageStats,
    normalize_chat_id,
)
from storage import LeadStorage
from scoring import (
    analyze_lead_text,
    enrich_lead,
    generate_draft_reply,
    build_fallback_draft_reply,
)
from scout_service import ScoutService
from tg_bot import (
    format_lead_message,
    format_stats_message,
    build_lead_keyboard,
    parse_lead_callback,
)


class TestStorage(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_leads.db"
        self.storage = LeadStorage(self.db_path)
        self.storage.init_db()

    def tearDown(self):
        self.storage.close()
        self.tmp_dir.cleanup()

    def test_save_lead_new_and_duplicate(self):
        lead1 = Lead(
            chat_id="@ItManKz",
            message_id=123,
            text="Нужен python разработчик для парсера",
            budget="50 000 руб",
            contact="@client_dev",
            stack=["python"],
            relevance_score=80,
        )
        saved1, created1 = self.storage.save_lead(lead1)
        self.assertTrue(created1)
        self.assertIsNotNone(saved1.id)
        self.assertEqual(saved1.chat_id, "itmankz")

        lead2 = Lead(
            chat_id="itmankz",
            message_id=123,
            text="Дубликат заказа",
        )
        saved2, created2 = self.storage.save_lead(lead2)
        self.assertFalse(created2)
        self.assertEqual(saved2.id, saved1.id)

    def test_save_leads_batch(self):
        l1 = Lead(chat_id="chan1", message_id=1, text="Order 1")
        l2 = Lead(chat_id="chan1", message_id=1, text="Order 1 dup")
        l3 = Lead(chat_id="chan1", message_id=2, text="Order 2")
        
        new_leads = self.storage.save_leads([l1, l2, l3])
        self.assertEqual(len(new_leads), 2)
        self.assertEqual({l.message_id for l in new_leads}, {1, 2})

    def test_status_and_stats(self):
        lead = Lead(chat_id="chan", message_id=10, text="Test lead")
        saved, _ = self.storage.save_lead(lead)
        self.assertEqual(saved.status, STATUS_NEW)

        updated = self.storage.update_status(saved.id, STATUS_APPLIED)
        self.assertTrue(updated)
        
        lead_fetched = self.storage.get_lead(saved.id)
        self.assertEqual(lead_fetched.status, STATUS_APPLIED)

        with self.assertRaises(ValueError):
            Lead(chat_id="chan", message_id=11, text="Bad status", status="invalid")

        with self.assertRaises(ValueError):
            self.storage.update_status(saved.id, "invalid")

        self.storage.update_status(saved.id, STATUS_SKIPPED)

        stats = self.storage.get_stats()
        self.assertIsInstance(stats, StorageStats)
        self.assertEqual(stats.total, 1)
        self.assertEqual(stats.skipped, 1)

    def test_draft_and_stack(self):
        lead = Lead(chat_id="chan", message_id=20, text="Test", stack=["python", "aiogram"])
        saved, _ = self.storage.save_lead(lead)
        self.assertEqual(saved.stack, ["python", "aiogram"])

        self.storage.save_draft_reply(saved.id, "Привет, готов сделать задачу!")
        fetched = self.storage.get_lead(saved.id)
        self.assertEqual(fetched.draft_reply, "Привет, готов сделать задачу!")


class TestScoring(unittest.TestCase):
    def test_analyze_relevant_lead(self):
        text = "Всем привет! Ищу разработчика, нужен бот на python с aiogram и парсер. Бюджет 50 000 руб. Пишите в телеграм @client_dev, помощников вроде @some_helper_bot и чат itmankz не беспокоить."
        analysis = analyze_lead_text(text, sender_username="client_dev", chat_username="itmankz")
        self.assertGreaterEqual(analysis.relevance_score, 65)
        self.assertIn("50 000 руб", analysis.budget)
        self.assertIn("python", analysis.stack)
        self.assertTrue("aiogram" in analysis.stack or "telegram-bot" in analysis.stack or any("bot" in s for s in analysis.stack))
        self.assertEqual(analysis.contact, "@client_dev")

    def test_analyze_irrelevant_lead(self):
        text = "Продаю старый шкаф и коробки, самовывоз."
        analysis = analyze_lead_text(text, chat_username="itmankz")
        self.assertLess(analysis.relevance_score, 45)

        text_1c = "Ищу специалиста: нужна настройка 1С и правка лендинга на Tilda."
        analysis_1c = analyze_lead_text(text_1c, chat_username="itmankz")
        self.assertLess(analysis_1c.relevance_score, 45)

    def test_generate_draft_reply_fallback(self):
        lead = Lead(chat_id="itmankz", message_id=1, text="Нужен бот на python", budget="10k", stack=["python"], contact="@dev")
        draft = generate_draft_reply(lead, router_url="http://127.0.0.1:1", timeout_sec=0.5)
        self.assertIsInstance(draft, str)
        self.assertTrue(len(draft) > 0)

    def test_generate_draft_reply_mock_server(self):
        class MockHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                response_data = {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "Тестовый черновик отклика"}
                                ]
                            }
                        }
                    ]
                }
                body = json.dumps(response_data).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), MockHandler)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            router_url = f"http://127.0.0.1:{port}"
            lead = Lead(chat_id="itmankz", message_id=2, text="Нужен парсер на python", budget="30к", stack=["python"], contact="@client")
            draft = generate_draft_reply(lead, router_url=router_url, timeout_sec=2.0)
            self.assertEqual(draft, "Тестовый черновик отклика")
        finally:
            server.shutdown()
            server.server_close()


class TestFormattingAndScout(unittest.TestCase):
    def test_format_lead_message_escaping(self):
        lead = Lead(
            chat_id="itmankz",
            message_id=999,
            text="Test <script>&</script>",
            chat_title="IT Man <Kz>",
            msg_link="https://t.me/itmankz/999",
            budget="100$",
            stack=["python"],
            contact="@test_dev",
            relevance_score=85,
        )
        msg = format_lead_message(lead)
        self.assertNotIn("<script>", msg)
        self.assertIn("&lt;script&gt;", msg)
        self.assertIn("100$", msg)
        self.assertIn("python", msg)
        self.assertIn("@test_dev", msg)
        self.assertIn("85", msg)
        self.assertIn("https://t.me/itmankz/999", msg)

    def test_stats_and_keyboard(self):
        stats = StorageStats(total=10, new=5, applied=3, skipped=2)
        stat_msg = format_stats_message(stats, paused=False, channels=("itmankz",), poll_interval_sec=300)
        self.assertIn("10", stat_msg)
        self.assertIn("itmankz", stat_msg)

        kb = build_lead_keyboard(77)
        self.assertIsNotNone(kb)
        buttons = [btn for row in kb.inline_keyboard for btn in row]
        texts = [b.text for b in buttons]
        self.assertTrue(any("Черновик" in t for t in texts))
        self.assertTrue(any("В работу" in t or "Применить" in t or "Приня" in t for t in texts))
        self.assertTrue(any("Скип" in t or "Пропустить" in t for t in texts))

        action, lead_id = parse_lead_callback(buttons[0].callback_data)
        self.assertIsNotNone(action)
        self.assertIsInstance(lead_id, int)

    def test_scout_service_convert_dump(self):
        now_iso = datetime.now(timezone.utc).isoformat()
        dump_payload = {
            "chats": [
                {
                    "username": "itmankz",
                    "status": "ok",
                    "messages": [
                        {
                            "id": 1,
                            "date": now_iso,
                            "sender_username": "client_order",
                            "sender_id": 12345,
                            "msg_link": "https://t.me/itmankz/1",
                            "direct_contacts": ["@client_order"],
                            "text": "Всем привет! Нужен python-разработчик для написания бота с aiogram и парсера. Бюджет 60 000 руб. Пишите @client_order",
                        },
                        {
                            "id": 2,
                            "date": now_iso,
                            "sender_username": "dev_resume",
                            "sender_id": 54321,
                            "msg_link": "https://t.me/itmankz/2",
                            "direct_contacts": [],
                            "text": "Ищу работу, я Python-разработчик, моё портфолио и опыт работы. Оказываю услуги под ключ.",
                        },
                    ],
                }
            ]
        }
        cfg = BotConfig(tg_api_id=12345, tg_api_hash="test_hash")
        storage = LeadStorage(":memory:")
        self.addCleanup(storage.close)
        service = ScoutService(config=cfg, storage=storage)
        leads = service.convert_dump_to_leads(dump_payload, days=14)
        self.assertEqual(len(leads), 1)
        lead = leads[0]
        self.assertEqual(lead.message_id, 1)
        self.assertGreaterEqual(lead.relevance_score, 50)


class TestScoutServiceAsync(unittest.IsolatedAsyncioTestCase):
    async def test_scan_once_deduplicates_across_runs(self):
        now_iso = datetime.now(timezone.utc).isoformat()
        fake_dump = {
            "chats": [
                {
                    "username": "itmankz",
                    "title": "IT Man KZ",
                    "status": "ok",
                    "fetched_count": 2,
                    "messages": [
                        {
                            "id": 501,
                            "date": now_iso,
                            "sender_username": "customer_kz",
                            "sender_id": 999,
                            "msg_link": "https://t.me/itmankz/501",
                            "direct_contacts": ["@customer_kz"],
                            "text": "Нужен разработчик для создания Telegram-бота на Python (aiogram) и автоматизации заявок по ТЗ. Бюджет 150 000 ₸.",
                        }
                    ],
                }
            ]
        }

        class DummyClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

        class StubFilter:
            async def analyze_posts_batch_async(self, posts, **kwargs):
                from contracts import PostFilterResult
                return [
                    PostFilterResult(
                        is_order=True,
                        relevance_score=90,
                        category="bots",
                        title="Telegram-бот на Python (aiogram)",
                        budget="150 000 ₸",
                        stack=["python", "aiogram"],
                        contact="@customer_kz",
                        reason="clear client order",
                        used_llm=True,
                    )
                    for _ in posts
                ]

        cfg = BotConfig(tg_api_id=12345, tg_api_hash="test_hash")
        storage = LeadStorage(":memory:")
        self.addCleanup(storage.close)
        service = ScoutService(
            config=cfg,
            storage=storage,
            client_factory=DummyClient,
            post_filter=StubFilter(),
        )

        with patch("scout_service.dump_candidates", new=AsyncMock(return_value=fake_dump)):
            report1 = await service.scan_once()
            self.assertEqual(report1.scanned_chats, 1)
            self.assertEqual(report1.matched_orders, 1)
            self.assertEqual(len(report1.new_leads), 1)
            self.assertIsNotNone(report1.new_leads[0].id)

            report2 = await service.scan_once()
            self.assertEqual(report2.matched_orders, 1)
            self.assertEqual(len(report2.new_leads), 0)


if __name__ == '__main__':
    unittest.main()
