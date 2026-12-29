"""End-to-end integration test across LeadStorage, LeadCRMStore, analytics_engine, and web_dashboard."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request

from analytics_engine import compute_snapshot_from_storage, format_analytics_ascii, format_analytics_html
from contracts import Lead, SOURCE_GITHUB, SOURCE_SUPERTEAM, SOURCE_TG_WEB
from lead_crm import LeadCRMStore
from storage import LeadStorage
from web_dashboard import create_dashboard_server


class TestCrmAnalyticsDashboardE2E(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "e2e_leads.db"
        self.storage = LeadStorage(self.db_path)
        self.crm = LeadCRMStore(self.db_path)

        self.saved = self.storage.save_leads(
            [
                Lead(
                    chat_id="tg_web:kzfreelance",
                    message_id=101,
                    source_type=SOURCE_TG_WEB,
                    source_key="tg_web:kzfreelance",
                    title="Telegram бот на Python aiogram для Алматы",
                    text="Нужен Telegram-бот на Python aiogram, оплата 200 000 тенге на Kaspi без ИП",
                    budget="200 000 ₸",
                    budget_usd=400.0,
                    is_kzt_payment=True,
                    payment_methods=["kzt", "kaspi"],
                    stack=["python", "aiogram"],
                    contact="@kz_client",
                    relevance_score=92,
                ),
                Lead(
                    chat_id="superteam:bounty",
                    message_id=102,
                    source_type=SOURCE_SUPERTEAM,
                    source_key="superteam:bounty",
                    title="Solana Router SDK Bounty",
                    text="Build a Solana router SDK in Rust/TypeScript. Reward: 1000 USDC no KYC.",
                    budget="1000 USDC",
                    budget_usd=1000.0,
                    is_crypto_payment=True,
                    payment_methods=["usdc", "sol"],
                    stack=["rust", "solana", "typescript"],
                    contact="@MultiHopper",
                    relevance_score=95,
                ),
                Lead(
                    chat_id="github:ton-society/grants-and-bounties",
                    message_id=103,
                    source_type=SOURCE_GITHUB,
                    source_key="github:ton-society/grants-and-bounties",
                    title="TON Tolk Compiler MCP Server",
                    text="Build MCP server for TON Tolk compiler in Python. Reward 100 TON.",
                    budget="100 TON",
                    budget_usd=550.0,
                    is_crypto_payment=True,
                    payment_methods=["ton"],
                    stack=["python", "ton", "mcp"],
                    contact="@Claraxyb",
                    relevance_score=90,
                ),
                Lead(
                    chat_id="tg_web:it_zakazy",
                    message_id=104,
                    source_type=SOURCE_TG_WEB,
                    source_key="tg_web:it_zakazy",
                    title="FastAPI Backend API",
                    text="Нужен FastAPI бэкенд и парсер на Playwright, бюджет 60 000 руб.",
                    budget="60 000 ₽",
                    budget_usd=667.0,
                    stack=["python", "fastapi", "playwright"],
                    contact="@ru_client",
                    relevance_score=84,
                ),
            ]
        )

    def tearDown(self) -> None:
        self.crm.close()
        self.storage.close()
        self._tmp.cleanup()

    def test_full_crm_analytics_and_web_dashboard_flow(self) -> None:
        self.assertEqual(len(self.saved), 4)
        kzt_lead = next(l for l in self.saved if l.is_kzt_payment)
        crypto_lead = next(l for l in self.saved if l.source_type == SOURCE_SUPERTEAM)

        # 1. CRM deal progression
        self.crm.upsert_deal(kzt_lead.id, stage="applied", agreed_kzt=200_000, payment_rail="kaspi")
        self.crm.advance_stage(kzt_lead.id, "won", notes="Paid via Kaspi Gold")
        self.crm.upsert_deal(crypto_lead.id, stage="applied", agreed_usd=1000.0, payment_rail="usdc")
        self.crm.advance_stage(crypto_lead.id, "won", notes="Paid USDC TRC20")

        summary = self.crm.get_pipeline_summary()
        self.assertEqual(summary.counts_by_stage.get("won"), 2)
        self.assertAlmostEqual(summary.won_total_usd, 1000.0)
        self.assertEqual(summary.won_total_kzt, 200_000)

        # 2. Analytics snapshot
        snap = compute_snapshot_from_storage(self.storage)
        self.assertEqual(snap.total_leads, 4)
        self.assertGreater(snap.crypto_share_pct, 0.0)
        self.assertGreater(snap.kzt_share_pct, 0.0)
        self.assertTrue(snap.top_niches)
        self.assertIn("Market Analytics", format_analytics_ascii(snap))
        self.assertIn("<b>", format_analytics_html(snap))

        # 3. Web Dashboard live HTTP API against same DB
        srv = create_dashboard_server(self.storage, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"
            with urllib.request.urlopen(f"{base}/api/leads?payment=kzt") as resp:
                self.assertEqual(resp.status, 200)
                kzt_rows = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(kzt_rows), 1)
                self.assertEqual(kzt_rows[0]["id"], kzt_lead.id)

            with urllib.request.urlopen(f"{base}/api/leads/{kzt_lead.id}/pitch") as resp:
                self.assertEqual(resp.status, 200)
                pitch = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(pitch["language"], "ru")
                self.assertLessEqual(len(pitch["short_dm"]), 235)

            req = urllib.request.Request(
                f"{base}/api/leads/{kzt_lead.id}/status",
                data=json.dumps({"status": "applied"}).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req) as resp:
                self.assertEqual(resp.status, 200)
            refreshed = self.storage.get_lead(kzt_lead.id)
            self.assertIsNotNone(refreshed)
            self.assertEqual(refreshed.status, "applied")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
