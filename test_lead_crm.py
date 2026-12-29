"""Unit tests for lead_crm.LeadCRMStore."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import sqlite3
import unittest

from lead_crm import CRM_STAGES, LeadCRMStore, PipelineSummary


class TestLeadCRMStore(unittest.TestCase):
    def setUp(self) -> None:
        self.store = LeadCRMStore(":memory:")

    def tearDown(self) -> None:
        self.store.close()

    def test_full_deal_lifecycle(self) -> None:
        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        created = self.store.upsert_deal(
            101,
            stage="applied",
            agreed_usd=1250.556,
            agreed_kzt=600000,
            payment_rail="  wire  ",
            notes="Initial proposal sent",
            follow_up_at=now_iso,
        )
        self.assertEqual(created.lead_id, 101)
        self.assertEqual(created.stage, "applied")
        self.assertEqual(created.agreed_usd, 1250.56)
        self.assertEqual(created.agreed_kzt, 600000)
        self.assertEqual(created.payment_rail, "wire")
        self.assertEqual(created.notes, "Initial proposal sent")
        self.assertEqual(created.follow_up_at, now_iso)
        self.assertTrue(created.updated_at)

        fetched = self.store.get_deal(101)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched, created)
        self.assertEqual(self.store.list_deals(stage="applied"), [created])

        # Advance: applied -> replied (preserving notes when notes is None)
        replied = self.store.advance_stage(101, "replied")
        self.assertEqual(replied.stage, "replied")
        self.assertEqual(replied.notes, "Initial proposal sent")
        self.assertEqual(replied.agreed_usd, 1250.56)
        self.assertEqual(replied.agreed_kzt, 600000)
        self.assertEqual(replied.payment_rail, "wire")
        self.assertEqual(replied.follow_up_at, now_iso)
        self.assertEqual(self.store.list_deals(stage="applied"), [])
        self.assertEqual([d.lead_id for d in self.store.list_deals(stage="replied")], [101])

        # Advance: replied -> negotiation (updating notes)
        negotiation = self.store.advance_stage(
            101,
            "negotiation",
            notes="Discussing milestones",
        )
        self.assertEqual(negotiation.stage, "negotiation")
        self.assertEqual(negotiation.notes, "Discussing milestones")
        self.assertEqual(self.store.get_deal(101), negotiation)
        self.assertEqual(
            [d.lead_id for d in self.store.list_deals(stage="negotiation")],
            [101],
        )

        # Advance: negotiation -> won
        won = self.store.advance_stage(101, "won", notes="Signed contract")
        self.assertEqual(won.stage, "won")
        self.assertEqual(won.notes, "Signed contract")
        self.assertEqual(won.agreed_usd, 1250.56)
        self.assertEqual(won.agreed_kzt, 600000)
        self.assertEqual(self.store.get_deal(101), won)
        self.assertEqual(self.store.list_deals(stage="negotiation"), [])
        self.assertEqual([d.lead_id for d in self.store.list_deals(stage="won")], [101])

    def test_advance_stage_creates_deal_if_absent(self) -> None:
        deal = self.store.advance_stage(202, "REPLIED", notes="Inbound message")
        self.assertEqual(deal.lead_id, 202)
        self.assertEqual(deal.stage, "replied")
        self.assertEqual(deal.notes, "Inbound message")
        self.assertIsNone(deal.agreed_usd)
        self.assertIsNone(deal.agreed_kzt)
        self.assertEqual(self.store.get_deal(202), deal)

    def test_get_deal_missing_returns_none(self) -> None:
        self.assertIsNone(self.store.get_deal(9999))

    def test_upsert_deal_overwrites_existing(self) -> None:
        self.store.upsert_deal(10, stage="applied", agreed_usd=500.0, notes="v1")
        updated = self.store.upsert_deal(
            10,
            stage="negotiation",
            agreed_usd=750.0,
            agreed_kzt=350000,
            payment_rail="crypto",
            notes="v2",
        )
        fetched = self.store.get_deal(10)
        self.assertEqual(fetched, updated)
        self.assertEqual(len(self.store.list_deals()), 1)

    def test_invalid_stage_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            self.store.upsert_deal(1, stage="invalid_stage")
        with self.assertRaises(ValueError):
            self.store.advance_stage(1, "pending")
        with self.assertRaises(ValueError):
            self.store.list_deals(stage="closed")

    def test_invalid_amounts_raise_value_error(self) -> None:
        with self.assertRaises(ValueError):
            self.store.upsert_deal(1, stage="applied", agreed_usd=-1.0)
        with self.assertRaises(ValueError):
            self.store.upsert_deal(1, stage="applied", agreed_usd=float("nan"))
        with self.assertRaises(ValueError):
            self.store.upsert_deal(1, stage="applied", agreed_kzt=-100)

    def test_list_due_followups(self) -> None:
        now = datetime.now(timezone.utc).replace(microsecond=0)
        past_2h = (now - timedelta(hours=2)).isoformat()
        past_1h = (now - timedelta(hours=1)).isoformat()
        exact_now = now.isoformat()
        future_1h = (now + timedelta(hours=1)).isoformat()

        self.store.upsert_deal(1, stage="applied", follow_up_at=past_1h)
        self.store.upsert_deal(2, stage="replied", follow_up_at=past_2h)
        self.store.upsert_deal(3, stage="negotiation", follow_up_at=exact_now)
        self.store.upsert_deal(4, stage="applied", follow_up_at=future_1h)
        self.store.upsert_deal(5, stage="applied", follow_up_at="")
        # Terminal stages should be excluded even when follow_up_at is in the past.
        self.store.upsert_deal(6, stage="won", follow_up_at=past_2h)
        self.store.upsert_deal(7, stage="lost", follow_up_at=past_2h)
        self.store.upsert_deal(8, stage="skipped", follow_up_at=past_2h)

        due = self.store.list_due_followups(now_iso=now.isoformat())
        self.assertEqual([d.lead_id for d in due], [2, 1, 3])

        # Invalid now_iso raises ValueError.
        with self.assertRaises(ValueError):
            self.store.list_due_followups(now_iso="not-a-timestamp")

    def test_pipeline_summary_and_format_html(self) -> None:
        now = datetime.now(timezone.utc).replace(microsecond=0)
        past = (now - timedelta(hours=3)).isoformat()
        future = (now + timedelta(days=1)).isoformat()

        # Non-funnel stages (excluded from conversion denominator)
        self.store.upsert_deal(1, stage="new", follow_up_at=past)
        self.store.upsert_deal(2, stage="skipped", follow_up_at=past)

        # Funnel stages: 1 applied, 1 replied, 0 negotiation, 2 won, 1 lost -> total 5
        self.store.upsert_deal(3, stage="applied", follow_up_at=past)
        self.store.upsert_deal(4, stage="replied", follow_up_at=future)
        self.store.upsert_deal(5, stage="won", agreed_usd=1000.25, agreed_kzt=480000)
        self.store.upsert_deal(6, stage="won", agreed_usd=500.75, agreed_kzt=220000)
        self.store.upsert_deal(7, stage="lost", agreed_usd=9999.0, agreed_kzt=9999999)

        summary = self.store.get_pipeline_summary(now_iso=now.isoformat())
        self.assertIsInstance(summary, PipelineSummary)

        expected_counts = {stage: 0 for stage in CRM_STAGES}
        expected_counts.update(
            {
                "new": 1,
                "applied": 1,
                "replied": 1,
                "negotiation": 0,
                "won": 2,
                "lost": 1,
                "skipped": 1,
            }
        )
        self.assertEqual(summary.counts_by_stage, expected_counts)
        self.assertEqual(summary.won_total_usd, 1501.0)
        self.assertEqual(summary.won_total_kzt, 700000)
        # 2 won / 5 funnel deals = 40.0%
        self.assertEqual(summary.conversion_rate_pct, 40.0)
        # Active past-due follow-ups: lead_id 1 (new) and lead_id 3 (applied)
        self.assertEqual(summary.due_followups, 2)

        rendered = LeadCRMStore.format_pipeline_html(summary)
        self.assertIn("<b>CRM Pipeline</b>", rendered)
        self.assertIn("Total deals: <code>7</code>", rendered)
        self.assertIn("• New: <code>1</code>", rendered)
        self.assertIn("• Applied: <code>1</code>", rendered)
        self.assertIn("• Replied: <code>1</code>", rendered)
        self.assertIn("• Negotiation: <code>0</code>", rendered)
        self.assertIn("• Won: <code>2</code>", rendered)
        self.assertIn("• Lost: <code>1</code>", rendered)
        self.assertIn("• Skipped: <code>1</code>", rendered)
        self.assertIn("Won (USD): <code>$1,501.00</code>", rendered)
        self.assertIn("Won (KZT): <code>700,000 KZT</code>", rendered)
        self.assertIn("Conversion: <code>40.00%</code>", rendered)
        self.assertIn("Due follow-ups: <code>2</code>", rendered)

    def test_format_pipeline_html_escapes_stage_label(self) -> None:
        custom_summary = PipelineSummary(
            counts_by_stage={stage: 0 for stage in CRM_STAGES},
            won_total_usd=0.0,
            won_total_kzt=0,
            conversion_rate_pct=0.0,
            due_followups=0,
        )
        rendered = LeadCRMStore.format_pipeline_html(custom_summary)
        self.assertIn("<b>CRM Pipeline</b>", rendered)
        self.assertIn("Total deals: <code>0</code>", rendered)
        self.assertIn("Conversion: <code>0.00%</code>", rendered)

    def test_shared_sqlite_connection_not_closed(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            store = LeadCRMStore(conn)
            store.upsert_deal(42, stage="applied")
            store.close()
            # Connection remains open after closing store that does not own it.
            row = conn.execute("SELECT lead_id, stage FROM lead_crm WHERE lead_id = 42").fetchone()
            self.assertEqual(row, (42, "applied"))
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
