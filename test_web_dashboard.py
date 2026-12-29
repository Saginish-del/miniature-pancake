"""Integration tests for the zero-dependency local web_dashboard HTTP server."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from contracts import (
    Lead,
    SOURCE_GITHUB,
    SOURCE_RSS,
    SOURCE_TELEGRAM,
    STATUS_APPLIED,
    STATUS_NEW,
    STATUS_SKIPPED,
)
from storage import LeadStorage
from web_dashboard import create_dashboard_server


class TestWebDashboard(unittest.TestCase):
    """End-to-end tests against a live ephemeral DashboardHTTPServer instance."""

    def setUp(self) -> None:
        self.storage = LeadStorage(":memory:")

        self.kzt_lead, _ = self.storage.save_lead(
            Lead(
                chat_id="itmankz",
                message_id=101,
                chat_title="IT Kazakhstan",
                title="Нужен Telegram бот с оплатой Kaspi",
                text="Бюджет 250000 тенге, Python aiogram 3, оплата на Kaspi Pay.",
                msg_link="https://t.me/itmankz/101",
                contact="@kz_client",
                budget="250000 KZT",
                budget_usd=500.0,
                stack=["python", "aiogram"],
                relevance_score=92,
                status=STATUS_NEW,
                source_type=SOURCE_TELEGRAM,
                source_key="itmankz",
                is_kzt_payment=True,
                is_crypto_payment=False,
                payment_methods=["kzt", "kaspi"],
            )
        )
        self.crypto_lead, _ = self.storage.save_lead(
            Lead(
                chat_id="github:bounty",
                message_id=202,
                chat_title="TON Bounties",
                title="Build Python indexer bounty",
                text="Reward 600 USDT for a FastAPI indexer with tests on TON.",
                msg_link="https://github.com/ton-society/grants-and-bounties/issues/202",
                contact="https://github.com/ton-society",
                budget="600 USDT",
                budget_usd=600.0,
                stack=["python", "fastapi", "ton"],
                relevance_score=88,
                status=STATUS_NEW,
                source_type=SOURCE_GITHUB,
                source_key="ton-society/grants-and-bounties",
                external_id="gh-202",
                is_kzt_payment=False,
                is_crypto_payment=True,
                payment_methods=["usdt", "crypto"],
            )
        )
        self.plain_lead, _ = self.storage.save_lead(
            Lead(
                chat_id="rss:weworkremotely",
                message_id=303,
                chat_title="WeWorkRemotely",
                title="Senior Go backend contractor",
                text="Looking for Golang developer for REST API maintenance.",
                msg_link="https://weworkremotely.com/jobs/303",
                contact="jobs@example.com",
                budget="$1200",
                budget_usd=1200.0,
                stack=["go", "postgres"],
                relevance_score=70,
                status=STATUS_SKIPPED,
                source_type=SOURCE_RSS,
                source_key="weworkremotely.com",
                external_id="rss-303",
                is_kzt_payment=False,
                is_crypto_payment=False,
                payment_methods=["wire"],
            )
        )

        self.server = create_dashboard_server(self.storage, host="127.0.0.1", port=0)
        host, port = self.server.server_address[:2]
        self.base_url = f"http://{host}:{port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()
        self.storage.close()

    def _get(self, path: str) -> tuple[int, str, bytes]:
        url = f"{self.base_url}{path}"
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    def _get_json(self, path: str) -> tuple[int, Any]:
        status, content_type, body = self._get(path)
        self.assertIn("application/json", content_type)
        return status, json.loads(body.decode("utf-8"))

    def _post_json(self, path: str, payload: dict[str, Any]) -> tuple[int, Any]:
        url = f"{self.base_url}{path}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_index_returns_dashboard_html(self) -> None:
        status, content_type, body = self._get("/")
        html = body.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn("text/html", content_type)
        self.assertIn("tg-scout Radar", html)
        self.assertIn("/api/leads", html)
        self.assertIn("/api/stats", html)
        self.assertIn("filterPills", html)
        self.assertIn("pitchModal", html)

    def test_health_endpoint(self) -> None:
        status, data = self._get_json("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(
            data,
            {
                "status": "ok",
                "total_leads": 3,
                "crypto_leads": 1,
                "kzt_leads": 1,
            },
        )

    def test_stats_endpoint(self) -> None:
        status, data = self._get_json("/api/stats")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["new"], 2)
        self.assertEqual(data["applied"], 0)
        self.assertEqual(data["skipped"], 1)
        self.assertEqual(data["crypto_leads"], 1)
        self.assertEqual(data["kzt_leads"], 1)
        self.assertEqual(
            data["by_source"],
            {
                SOURCE_TELEGRAM: 1,
                SOURCE_GITHUB: 1,
                SOURCE_RSS: 1,
            },
        )
        self.assertIsInstance(data["by_niche"], dict)
        self.assertEqual(sum(data["by_niche"].values()), 3)

    def test_leads_list_and_filters(self) -> None:
        status, all_leads = self._get_json("/api/leads")
        self.assertEqual(status, 200)
        self.assertEqual(len(all_leads), 3)
        self.assertEqual(
            {lead["id"] for lead in all_leads},
            {self.kzt_lead.id, self.crypto_lead.id, self.plain_lead.id},
        )
        sample = all_leads[0]
        for key in (
            "id",
            "chat_id",
            "message_id",
            "title",
            "text",
            "budget",
            "budget_usd",
            "budget_tier",
            "budget_badge",
            "stack",
            "relevance_score",
            "status",
            "niche",
            "source_type",
            "source_key",
            "is_kzt_payment",
            "is_crypto_payment",
            "is_kz_local",
            "kz_badge",
            "payment_methods",
            "language",
            "short_dm",
        ):
            self.assertIn(key, sample)

        status, kzt_leads = self._get_json("/api/leads?payment=kzt")
        self.assertEqual(status, 200)
        self.assertEqual([lead["id"] for lead in kzt_leads], [self.kzt_lead.id])
        self.assertTrue(kzt_leads[0]["is_kzt_payment"])
        self.assertTrue(kzt_leads[0]["kz_badge"])

        status, crypto_leads = self._get_json("/api/leads?payment=crypto")
        self.assertEqual(status, 200)
        self.assertEqual([lead["id"] for lead in crypto_leads], [self.crypto_lead.id])
        self.assertTrue(crypto_leads[0]["is_crypto_payment"])

        q = urllib.parse.urlencode({"q": "FastAPI"})
        status, searched = self._get_json(f"/api/leads?{q}")
        self.assertEqual(status, 200)
        self.assertEqual([lead["id"] for lead in searched], [self.crypto_lead.id])

        status, high_score = self._get_json("/api/leads?min_score=90")
        self.assertEqual(status, 200)
        self.assertEqual([lead["id"] for lead in high_score], [self.kzt_lead.id])

        status, skipped_only = self._get_json("/api/leads?status=skipped")
        self.assertEqual(status, 200)
        self.assertEqual([lead["id"] for lead in skipped_only], [self.plain_lead.id])

    def test_leads_invalid_filters_return_400(self) -> None:
        status, err = self._get_json("/api/leads?payment=invalid")
        self.assertEqual(status, 400)
        self.assertIn("error", err)

        status, err = self._get_json("/api/leads?status=bogus")
        self.assertEqual(status, 400)
        self.assertIn("error", err)

    def test_update_lead_status_endpoint(self) -> None:
        assert self.crypto_lead.id is not None
        status, data = self._post_json(
            f"/api/leads/{self.crypto_lead.id}/status",
            {"status": STATUS_APPLIED},
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            data,
            {"ok": True, "id": self.crypto_lead.id, "status": STATUS_APPLIED},
        )

        refreshed = self.storage.get_lead(self.crypto_lead.id)
        self.assertIsNotNone(refreshed)
        assert refreshed is not None
        self.assertEqual(refreshed.status, STATUS_APPLIED)

        status, stats = self._get_json("/api/stats")
        self.assertEqual(status, 200)
        self.assertEqual(stats["applied"], 1)
        self.assertEqual(stats["new"], 1)

        bad_status, bad_data = self._post_json(
            f"/api/leads/{self.crypto_lead.id}/status",
            {"status": "unknown"},
        )
        self.assertEqual(bad_status, 400)
        self.assertIn("error", bad_data)

        missing_status, missing_data = self._post_json(
            "/api/leads/999999/status",
            {"status": STATUS_APPLIED},
        )
        self.assertEqual(missing_status, 404)
        self.assertIn("error", missing_data)

    def test_pitch_endpoint(self) -> None:
        assert self.crypto_lead.id is not None
        status, pack = self._get_json(f"/api/leads/{self.crypto_lead.id}/pitch")
        self.assertEqual(status, 200)
        self.assertEqual(pack["lead_id"], self.crypto_lead.id)
        for key in (
            "short_dm",
            "detailed_bid",
            "github_claim",
            "language",
            "niche",
            "payment_hook",
        ):
            self.assertIn(key, pack)
        self.assertTrue(pack["short_dm"])
        self.assertTrue(pack["detailed_bid"])
        self.assertTrue(pack["github_claim"])

        missing_status, missing_data = self._get_json("/api/leads/999999/pitch")
        self.assertEqual(missing_status, 404)
        self.assertIn("error", missing_data)

    def test_unknown_route_returns_404(self) -> None:
        status, data = self._get_json("/api/does-not-exist")
        self.assertEqual(status, 404)
        self.assertEqual(data, {"error": "Not found"})


if __name__ == "__main__":
    unittest.main()
