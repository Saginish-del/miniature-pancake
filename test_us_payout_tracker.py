from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
import threading

from us_payout_tracker import USPayoutStore, VALID_DEAL_STAGES


class TestUSPayoutTracker(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_payouts.db"
        self.store = USPayoutStore(self.db_path)
        self._init_lock = threading.Lock()

    def tearDown(self) -> None:
        self.store.close()
        self.tmp_dir.cleanup()

    def test_create_deal_default_rail(self) -> None:
        deal = self.store.create_deal(
            client_name="Acme Corp",
            project_title="Backend Migration",
            gross_usd=1500.0,
        )
        self.assertIsNotNone(deal.id)
        self.assertEqual(deal.client_name, "Acme Corp")
        self.assertEqual(deal.project_title, "Backend Migration")
        self.assertEqual(deal.gross_usd, 1500.0)
        self.assertTrue(bool(deal.payout_rail))
        self.assertGreater(deal.net_usd, 0.0)
        self.assertEqual(deal.stage, "pitched")

    def test_create_deal_explicit_rail(self) -> None:
        deal = self.store.create_deal(
            client_name="Beta LLC",
            project_title="Frontend App",
            gross_usd=2500.0,
            payout_rail="swift",
            kz_bank="Jusan Bank",
            contact="beta@example.com",
            source_key="upwork",
            lead_id=123,
            milestone_split="100%",
            notes="Priority task",
        )
        self.assertEqual(deal.payout_rail, "swift_wire")
        self.assertEqual(deal.kz_bank, "Jusan Bank")
        self.assertEqual(deal.contact, "beta@example.com")
        self.assertEqual(deal.source_key, "upwork")
        self.assertEqual(deal.lead_id, 123)
        self.assertEqual(deal.milestone_split, "100%")
        self.assertEqual(deal.notes, "Priority task")

    def test_get_deal_found(self) -> None:
        created = self.store.create_deal(
            client_name="Gamma Inc",
            project_title="API Integration",
            gross_usd=1000.0,
        )
        fetched = self.store.get_deal(created.id)
        self.assertIsNotNone(fetched)
        assert fetched is not None
        self.assertEqual(fetched.id, created.id)
        self.assertEqual(fetched.client_name, "Gamma Inc")

    def test_get_deal_not_found(self) -> None:
        fetched = self.store.get_deal(99999)
        self.assertIsNone(fetched)

    def test_update_stage_valid(self) -> None:
        deal = self.store.create_deal(
            client_name="Delta Co",
            project_title="Consulting",
            gross_usd=500.0,
        )
        self.assertEqual(deal.stage, "pitched")
        updated = self.store.update_stage(deal.id, "call_booked", notes="Call scheduled")
        self.assertEqual(updated.stage, "call_booked")
        self.assertEqual(updated.notes, "Call scheduled")
        self.assertTrue(bool(updated.updated_at))

    def test_update_stage_invalid(self) -> None:
        deal = self.store.create_deal(
            client_name="Epsilon",
            project_title="Audit",
            gross_usd=800.0,
        )
        with self.assertRaises(ValueError):
            self.store.update_stage(deal.id, "invalid_stage_name")

    def test_update_stage_paid_at_timestamp(self) -> None:
        deal = self.store.create_deal(
            client_name="Zeta",
            project_title="Design",
            gross_usd=1200.0,
        )
        self.assertEqual(deal.paid_at, "")
        updated = self.store.update_stage(deal.id, "paid_to_card")
        self.assertEqual(updated.stage, "paid_to_card")
        self.assertTrue(bool(updated.paid_at))

    def test_list_deals_all(self) -> None:
        self.store.create_deal(client_name="C1", project_title="P1", gross_usd=100.0)
        self.store.create_deal(client_name="C2", project_title="P2", gross_usd=200.0)
        deals = self.store.list_deals()
        self.assertEqual(len(deals), 2)

    def test_list_deals_by_stage(self) -> None:
        d1 = self.store.create_deal(client_name="C1", project_title="P1", gross_usd=100.0)
        d2 = self.store.create_deal(client_name="C2", project_title="P2", gross_usd=200.0)
        self.store.update_stage(d1.id, "deposit_sent")

        pitched_deals = self.store.list_deals(stage="pitched")
        self.assertEqual(len(pitched_deals), 1)
        self.assertEqual(pitched_deals[0].client_name, "C2")

        deposit_deals = self.store.list_deals(stage="deposit_sent")
        self.assertEqual(len(deposit_deals), 1)
        self.assertEqual(deposit_deals[0].client_name, "C1")

    def test_list_deals_limit(self) -> None:
        for i in range(5):
            self.store.create_deal(client_name=f"Client {i}", project_title=f"Proj {i}", gross_usd=100.0)
        deals = self.store.list_deals(limit=3)
        self.assertEqual(len(deals), 3)

    def test_delete_deal(self) -> None:
        deal = self.store.create_deal(client_name="Temp", project_title="Temp", gross_usd=300.0)
        self.assertIsNotNone(self.store.get_deal(deal.id))
        success = self.store.delete_deal(deal.id)
        self.assertTrue(success)
        self.assertIsNone(self.store.get_deal(deal.id))

    def test_delete_deal_nonexistent(self) -> None:
        success = self.store.delete_deal(99999)
        self.assertFalse(success)

    def test_summarize_pipeline_and_paid(self) -> None:
        d1 = self.store.create_deal(client_name="C1", project_title="P1", gross_usd=1000.0)
        d2 = self.store.create_deal(client_name="C2", project_title="P2", gross_usd=2000.0)
        self.store.update_stage(d1.id, "paid_to_card")
        self.store.update_stage(d2.id, "lost")

        summary = self.store.summarize()
        self.assertEqual(summary.total_deals, 2)
        self.assertEqual(summary.active_pipeline_usd, 1000.0)
        self.assertEqual(summary.paid_gross_usd, 1000.0)
        self.assertGreater(summary.paid_net_usd, 0.0)
        self.assertGreater(summary.paid_net_kzt, 0.0)
        self.assertGreater(summary.total_fees_usd, 0.0)

    def test_summarize_counts_by_stage(self) -> None:
        d1 = self.store.create_deal(client_name="C1", project_title="P1", gross_usd=100.0)
        d2 = self.store.create_deal(client_name="C2", project_title="P2", gross_usd=200.0)
        self.store.update_stage(d1.id, "in_progress")

        summary = self.store.summarize()
        self.assertEqual(summary.counts_by_stage["pitched"], 1)
        self.assertEqual(summary.counts_by_stage["in_progress"], 1)
        self.assertEqual(summary.counts_by_stage["call_booked"], 0)

    def test_summarize_by_rail(self) -> None:
        self.store.create_deal(client_name="C1", project_title="P1", gross_usd=1000.0, payout_rail="swift")
        self.store.create_deal(client_name="C2", project_title="P2", gross_usd=500.0, payout_rail="swift")
        summary = self.store.summarize()
        self.assertIn("swift_wire", summary.by_rail)
        self.assertEqual(summary.by_rail["swift_wire"], 1500.0)

    def test_format_summary_html(self) -> None:
        self.store.create_deal(client_name="HTML Client", project_title="HTML Proj", gross_usd=1000.0)
        html_str = self.store.format_summary_html()
        self.assertIn("🇺🇸 US Freelance Payout Tracker Summary", html_str)
        self.assertIn("Total Deals:", html_str)
        self.assertIn("Active Pipeline:", html_str)

    def test_multithread_sqlite_safety(self) -> None:
        errors: list[Exception] = []

        def worker(idx: int) -> None:
            try:
                with self._init_lock:
                    store = USPayoutStore(self.db_path)
                try:
                    deal = store.create_deal(
                        client_name=f"ThreadClient {idx}",
                        project_title=f"Proj {idx}",
                        gross_usd=float(100 * idx),
                    )
                    store.update_stage(deal.id, "call_booked")
                    store.get_deal(deal.id)
                finally:
                    store.close()
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(1, 11)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0)
        summary = self.store.summarize()
        self.assertEqual(summary.total_deals, 10)

    def test_invalid_gross_usd(self) -> None:
        with self.assertRaises(Exception):
            self.store.create_deal(
                client_name="Bad Gross",
                project_title="Bad",
                gross_usd=-50.0,
            )


if __name__ == "__main__":
    unittest.main()