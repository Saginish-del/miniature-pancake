import csv
import io
import json
from pathlib import Path
import tempfile
import unittest

from contracts import (
    Lead,
    SOURCE_RSS,
    SOURCE_TELEGRAM,
    SOURCE_TG_WEB,
    STATUS_APPLIED,
    STATUS_NEW,
)
from dedup_engine import (
    compute_order_similarity,
    compute_shingle_set,
    deduplicate_leads,
    pick_richer_lead,
)
from lead_exporter import (
    export_leads_csv,
    export_leads_json,
    export_leads_markdown,
    write_leads_export,
)


class TestDedupEngineEdgeCases(unittest.TestCase):
    def test_empty_leads_list(self) -> None:
        unique, removed = deduplicate_leads([])
        self.assertEqual(unique, [])
        self.assertEqual(removed, 0)

    def test_cross_source_duplicate_keeps_richer_and_merges_flags(self) -> None:
        rss_copy = Lead(
            chat_id="rss:fl_ru",
            message_id=101,
            source_type=SOURCE_RSS,
            title="[HIRING] Telegram bot for restaurant booking",
            text=(
                "Need a developer to build a Telegram bot for restaurant booking "
                "with admin panel, table reservation calendar, and PostgreSQL database. "
                "https://www.fl.ru/projects/99991"
            ),
            contact="не указан",
            budget="не указан",
            budget_usd=None,
            stack=["python", "PostgreSQL"],
            relevance_score=72,
            is_kzt_payment=False,
            is_crypto_payment=False,
            payment_methods=[],
        )
        tg_web_copy = Lead(
            chat_id="it_zakazy",
            message_id=202,
            source_type=SOURCE_TG_WEB,
            title="Telegram bot for restaurant booking",
            text=(
                "Need a developer to build a Telegram bot for restaurant booking "
                "with admin panel, table reservation calendar, and PostgreSQL database. "
                "https://t.me/it_zakazy/202"
            ),
            contact="@rest_owner",
            budget="150 000 KZT",
            budget_usd=320.0,
            stack=["aiogram", "postgresql"],
            relevance_score=91,
            is_kzt_payment=True,
            is_crypto_payment=True,
            payment_methods=["Kaspi", "USDT"],
            draft_reply="Hello! I can build this booking bot in aiogram + PostgreSQL.",
            sender_username="rest_owner",
        )

        unique, removed = deduplicate_leads([rss_copy, tg_web_copy])
        self.assertEqual(removed, 1)
        self.assertEqual(len(unique), 1)

        kept = unique[0]
        self.assertEqual(kept.source_type, SOURCE_TG_WEB)
        self.assertEqual(kept.contact, "@rest_owner")
        self.assertEqual(kept.budget, "150 000 KZT")
        self.assertEqual(kept.budget_usd, 320.0)
        self.assertTrue(kept.is_kzt_payment)
        self.assertTrue(kept.is_crypto_payment)
        self.assertEqual(kept.relevance_score, 91)
        self.assertEqual(kept.payment_methods, ["Kaspi", "USDT"])
        self.assertIn("aiogram", kept.stack)
        self.assertIn("python", kept.stack)
        self.assertEqual(len([s for s in kept.stack if s.lower() == "postgresql"]), 1)
        self.assertIn("booking bot", kept.draft_reply)

    def test_duplicate_merges_missing_flags_from_secondary(self) -> None:
        first = Lead(
            chat_id="chan_a",
            message_id=1,
            source_type=SOURCE_TELEGRAM,
            title="Python Telegram bot",
            text="Looking for an experienced developer to build a Python Telegram bot for automated invoice reminders and PDF export.",
            contact="@client_direct",
            budget="не указан",
            budget_usd=None,
            is_kzt_payment=True,
            is_crypto_payment=False,
            payment_methods=["Kaspi"],
            stack=["python"],
            relevance_score=80,
        )
        second = Lead(
            chat_id="rss:freelancehunt",
            message_id=2,
            source_type=SOURCE_RSS,
            title="Python Telegram bot",
            text="Looking for an experienced developer to build a Python Telegram bot for automated invoice reminders and PDF export.",
            contact="не указан",
            budget="$250",
            budget_usd=250.0,
            is_kzt_payment=False,
            is_crypto_payment=True,
            payment_methods=["USDT", "kaspi"],
            stack=["reportlab", "Python"],
            relevance_score=85,
        )

        unique, removed = deduplicate_leads([first, second])
        self.assertEqual(removed, 1)
        self.assertEqual(len(unique), 1)
        kept = unique[0]
        self.assertEqual(kept.contact, "@client_direct")
        self.assertEqual(kept.budget, "$250")
        self.assertEqual(kept.budget_usd, 250.0)
        self.assertTrue(kept.is_kzt_payment)
        self.assertTrue(kept.is_crypto_payment)
        self.assertEqual(kept.payment_methods, ["Kaspi", "USDT"])
        self.assertEqual(kept.stack, ["python", "reportlab"])
        self.assertEqual(kept.relevance_score, 85)

    def test_preserves_distinct_orders_with_similar_domain_words(self) -> None:
        crm_bot = Lead(
            chat_id="it_zakazy",
            message_id=10,
            source_type=SOURCE_TELEGRAM,
            title="Telegram bot for CRM integration",
            text=(
                "Need a Python Telegram bot for AmoCRM and Bitrix24 integration "
                "to sync customer leads, update deal pipeline stages, assign sales managers, "
                "export weekly spreadsheets to Google Sheets, and send manager notifications."
            ),
            contact="@crm_buyer",
            budget="$400",
            relevance_score=88,
        )
        crypto_bot = Lead(
            chat_id="crypto_jobs",
            message_id=11,
            source_type=SOURCE_TG_WEB,
            title="Telegram bot for crypto alerts",
            text=(
                "Need a Python Telegram bot for crypto alerts using Binance WebSocket "
                "and Solana DEX pools to track whale wallet swaps, compute RSI divergence, "
                "calculate portfolio PnL, and mirror notifications to Discord."
            ),
            contact="@defi_founder",
            budget="500 USDT",
            is_crypto_payment=True,
            relevance_score=90,
        )

        sim = compute_order_similarity(crm_bot.text, crypto_bot.text)
        self.assertLess(sim, 0.68)

        unique, removed = deduplicate_leads([crm_bot, crypto_bot])
        self.assertEqual(removed, 0)
        self.assertEqual(len(unique), 2)
        self.assertEqual({lead.contact for lead in unique}, {"@crm_buyer", "@defi_founder"})

    def test_short_and_empty_texts_handled_safely(self) -> None:
        leads = [
            Lead(chat_id="c1", message_id=1, text="", title=""),
            Lead(chat_id="c2", message_id=2, text="Hi", title=""),
            Lead(chat_id="c3", message_id=3, text="!!!", title="..."),
            Lead(chat_id="c4", message_id=4, text="OK", title="Task"),
        ]
        unique, removed = deduplicate_leads(leads)
        self.assertGreaterEqual(len(unique), 1)
        self.assertEqual(len(unique) + removed, len(leads))

    def test_compute_shingle_set_and_similarity_edge_cases(self) -> None:
        self.assertEqual(compute_shingle_set(""), frozenset())
        self.assertEqual(compute_shingle_set("a b"), frozenset())
        self.assertEqual(compute_shingle_set("python bot", k=3), frozenset({"python bot"}))
        self.assertEqual(compute_shingle_set("python bot", k=0), frozenset({"python", "bot"}))
        self.assertEqual(compute_order_similarity("", "something"), 0.0)
        self.assertEqual(compute_order_similarity("something", ""), 0.0)
        self.assertEqual(
            compute_order_similarity(
                "[HIRING] Build FastAPI service https://t.me/abc/1",
                "Build FastAPI service https://example.com/job",
            ),
            1.0,
        )

    def test_pick_richer_lead_prefers_direct_contact_over_placeholder(self) -> None:
        sparse = Lead(
            chat_id="rss:test",
            message_id=1,
            text="Build scraper",
            contact="не указан",
            budget="не указан",
            relevance_score=60,
        )
        rich = Lead(
            chat_id="tg:test",
            message_id=2,
            text="Build scraper",
            contact="@buyer_ok",
            budget="$100",
            budget_usd=100.0,
            relevance_score=55,
        )
        picked = pick_richer_lead(sparse, rich)
        self.assertEqual(picked.contact, "@buyer_ok")
        self.assertEqual(picked.budget, "$100")
        self.assertEqual(picked.relevance_score, 60)


class TestLeadExporterEdgeCases(unittest.TestCase):
    def _make_tricky_leads(self) -> list[Lead]:
        return [
            Lead(
                chat_id="it_zakazy",
                message_id=1,
                source_type=SOURCE_TG_WEB,
                status=STATUS_NEW,
                title='Python | Django | "Async" bot with super long title that exceeds fifty chars',
                chat_title='Orders, "VIP"\nChannel',
                text="Body text",
                contact="@buyer_one",
                budget="200 000 KZT",
                budget_usd=430.0,
                stack=["python", "django", "aiogram"],
                payment_methods=["Kaspi", "USDT"],
                is_kzt_payment=True,
                is_crypto_payment=True,
                relevance_score=92,
                msg_link="https://t.me/it_zakazy/1",
                draft_reply='Привет, готов!\nЦена: "200,000 KZT"',
            ),
            Lead(
                chat_id="rss:fl",
                message_id=2,
                source_type=SOURCE_RSS,
                status=STATUS_APPLIED,
                title="Simple API | fix",
                chat_title="FL.ru",
                text="Fix API",
                contact="не указан",
                budget="не указан",
                stack=[],
                payment_methods=[],
                is_kzt_payment=False,
                is_crypto_payment=False,
                relevance_score=75,
                msg_link="",
                draft_reply="",
            ),
        ]

    def test_export_leads_csv_bom_and_rfc4180_quoting(self) -> None:
        leads = self._make_tricky_leads()

        csv_with_bom = export_leads_csv(leads, include_bom=True)
        self.assertTrue(csv_with_bom.startswith("\ufeff"))

        rows = list(csv.DictReader(io.StringIO(csv_with_bom.lstrip("\ufeff"))))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["title"], leads[0].title)
        self.assertEqual(rows[0]["chat_title"], 'Orders, "VIP"\nChannel')
        self.assertEqual(rows[0]["draft_reply"], 'Привет, готов!\nЦена: "200,000 KZT"')
        self.assertEqual(rows[0]["stack"], "python, django, aiogram")
        self.assertEqual(rows[0]["payment_methods"], "Kaspi, USDT")
        self.assertEqual(rows[1]["status"], STATUS_APPLIED)

        csv_no_bom = export_leads_csv(leads, include_bom=False)
        self.assertFalse(csv_no_bom.startswith("\ufeff"))
        rows_no_bom = list(csv.DictReader(io.StringIO(csv_no_bom)))
        self.assertEqual(len(rows_no_bom), 2)

    def test_export_leads_csv_empty(self) -> None:
        csv_text = export_leads_csv([], include_bom=True)
        self.assertTrue(csv_text.startswith("\ufeff"))
        self.assertEqual(export_leads_csv([], include_bom=False).strip(), "")

    def test_export_leads_markdown_escapes_pipes_and_badges(self) -> None:
        leads = self._make_tricky_leads()
        md = export_leads_markdown(leads, title="Custom Radar Export")
        lines = md.splitlines()
        self.assertEqual(lines[0], "# Custom Radar Export")
        self.assertIn("| Status | Source | Score | Payment | Title | Contact | Link |", md)

        row_one = lines[4]
        row_two = lines[5]
        self.assertIn("🔥KZT 🪙CRYPTO", row_one)
        self.assertIn("Python - Django - \"Async\" bot with super long titl", row_one)
        self.assertIn("[Link](https://t.me/it_zakazy/1)", row_one)
        self.assertEqual(row_one.count("|"), 8)

        self.assertIn("Simple API - fix", row_two)
        self.assertTrue(row_two.endswith("| - |"))
        self.assertEqual(row_two.count("|"), 8)

    def test_export_leads_json_round_trip_unicode(self) -> None:
        leads = self._make_tricky_leads()
        raw_json = export_leads_json(leads)
        self.assertIn("Привет, готов!", raw_json)
        parsed = json.loads(raw_json)
        self.assertIsInstance(parsed, list)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["title"], leads[0].title)
        self.assertEqual(parsed[0]["chat_title"], leads[0].chat_title)
        self.assertEqual(parsed[0]["draft_reply"], leads[0].draft_reply)
        self.assertEqual(parsed[0]["stack"], ["python", "django", "aiogram"])
        self.assertEqual(parsed[0]["budget_usd"], 430.0)
        self.assertTrue(parsed[0]["is_kzt_payment"])
        self.assertTrue(parsed[0]["is_crypto_payment"])
        self.assertIsNone(parsed[1]["budget_usd"])

    def test_write_leads_export_all_formats_utf8(self) -> None:
        leads = self._make_tricky_leads()
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            json_path = write_leads_export(leads, base / "leads.json", fmt="json")
            csv_path = write_leads_export(leads, base / "leads.csv", fmt="csv")
            md_path = write_leads_export(leads, base / "leads.md", fmt="md")

            self.assertEqual(json_path, base / "leads.json")
            self.assertEqual(csv_path, base / "leads.csv")
            self.assertEqual(md_path, base / "leads.md")

            parsed_json = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(len(parsed_json), 2)

            csv_content = csv_path.read_text(encoding="utf-8")
            self.assertTrue(csv_content.startswith("\ufeff"))
            self.assertIn("Привет, готов!", csv_content)

            md_content = md_path.read_text(encoding="utf-8")
            self.assertIn("🔥KZT", md_content)
            self.assertIn("Simple API - fix", md_content)

    def test_write_leads_export_unsupported_format_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with self.assertRaises(ValueError):
                write_leads_export([], Path(tmpdir) / "leads.xml", fmt="xml")


if __name__ == "__main__":
    unittest.main()
