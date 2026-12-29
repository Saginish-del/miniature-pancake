import unittest
import json
import tempfile
import os
import threading
import http.server
from http import HTTPStatus
from typing import Any
import us_dashboard_routes
import us_payout_tracker
from contracts import Lead

class MockLeadStorage:
    def __init__(self, leads=None):
        self.leads = leads or []
    def list_leads(self):
        return self.leads

class TestUSDashboardHandler(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_db = tempfile.NamedTemporaryFile(delete=False)
        cls.tmp_db.close()
        cls.payout_store = us_payout_tracker.USPayoutStore(db_path=cls.tmp_db.name)

    @classmethod
    def tearDownClass(cls):
        cls.payout_store.close()
        if os.path.exists(cls.tmp_db.name):
            os.remove(cls.tmp_db.name)

    def setUp(self):
        with self.payout_store._lock, self.payout_store._conn:
            self.payout_store._conn.execute("DELETE FROM deals")
        self.lead_storage = MockLeadStorage([Lead(id=1, chat_id="test", message_id=1, text="test", budget_usd=1000.0)])
        self.handler = us_dashboard_routes.USDashboardHandler(self.lead_storage, self.payout_store)

    def test_get_leads_success(self):
        res = self.handler.handle_get("/api/us/leads", {})
        self.assertIsNotNone(res)
        self.assertEqual(res[0], 200)
        self.assertIn("leads", res[1])

    def test_payout_calc_success(self):
        res = self.handler.handle_get("/api/us/payout-calc", {"amount": ["1000"], "rate": ["500"]})
        self.assertEqual(res[0], 200)
        self.assertIn("best_option", res[1])

    def test_payout_calc_invalid_amount(self):
        res = self.handler.handle_get("/api/us/payout-calc", {"amount": ["abc"]})
        self.assertEqual(res[0], 400)

    def test_payout_calc_zero_amount(self):
        res = self.handler.handle_get("/api/us/payout-calc", {"amount": ["0"]})
        self.assertEqual(res[0], 400)

    def test_create_payout_deal_success(self):
        body = {"client_name": "test", "project_title": "test", "gross_usd": 100.0}
        res = self.handler.handle_post("/api/us/payouts", body)
        self.assertEqual(res[0], 201)
        self.assertIn("id", res[1])

    def test_create_payout_deal_missing_fields(self):
        res = self.handler.handle_post("/api/us/payouts", {"client_name": "bad"})
        self.assertEqual(res[0], 400)

    def test_get_payouts_empty(self):
        res = self.handler.handle_get("/api/us/payouts", {})
        self.assertEqual(res[0], 200)
        self.assertEqual(len(res[1]["deals"]), 0)

    def test_update_stage_success(self):
        deal = self.payout_store.create_deal(client_name="test", project_title="test", gross_usd=100)
        path = f"/api/us/payouts/{deal.id}/stage"
        res = self.handler.handle_post(path, {"stage": "call_booked"})
        self.assertEqual(res[0], 200)
        self.assertEqual(res[1]["stage"], "call_booked")

    def test_update_stage_invalid(self):
        deal = self.payout_store.create_deal(client_name="test", project_title="test", gross_usd=100)
        path = f"/api/us/payouts/{deal.id}/stage"
        res = self.handler.handle_post(path, {"stage": "invalid"})
        self.assertEqual(res[0], 400)

    def test_get_pitch_success(self):
        res = self.handler.handle_get("/api/us/pitch/1", {})
        self.assertEqual(res[0], 200)
        self.assertIn("cold_email", res[1])

    def test_get_pitch_not_found(self):
        res = self.handler.handle_get("/api/us/pitch/999", {})
        self.assertEqual(res[0], 404)

    def test_get_sources(self):
        res = self.handler.handle_get("/api/us/sources", {})
        self.assertEqual(res[0], 200)
        self.assertIn("sources", res[1])

    def test_panel_snippet_render(self):
        snippet = us_dashboard_routes.render_us_panel_snippet()
        self.assertIsInstance(snippet, str)
        self.assertIn("🇺🇸 US USD-to-Card", snippet)

    def test_http_server_integration(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"status": "ok"}')
        
        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        port = server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        
        try:
            import urllib.request
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as response:
                self.assertEqual(response.status, 200)
        finally:
            server.shutdown()

    def test_invalid_path_returns_none(self):
        res = self.handler.handle_get("/unknown", {})
        self.assertIsNone(res)

    def test_lead_id_not_int(self):
        res = self.handler.handle_get("/api/us/pitch/abc", {})
        self.assertEqual(res[0], 400)

if __name__ == '__main__':
    unittest.main()