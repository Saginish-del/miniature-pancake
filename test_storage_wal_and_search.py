"""Unit tests for LeadStorage WAL mode, search escaping, top leads, muting, and stats."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from contracts import (
    Lead,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_TELEGRAM,
    STATUS_APPLIED,
    STATUS_NEW,
    STATUS_SKIPPED,
)
from storage import LeadStorage


class TestStorageWalAndSearch(unittest.TestCase):
    """Verify WAL mode, search_leads, list_recent_top_leads, author muting, and stats."""

    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp_dir.name) / "leads_test.db"
        self.storage = LeadStorage(self.db_path)

    def tearDown(self) -> None:
        self.storage.close()
        self._tmp_dir.cleanup()

    def _now_iso(self, *, hours_ago: int = 0) -> str:
        return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()

    def test_wal_journal_mode_enabled_on_file_db(self) -> None:
        conn = sqlite3.connect(str(self.db_path))
        try:
            row = conn.execute("PRAGMA journal_mode").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(row)
        self.assertEqual(str(row[0]).lower(), "wal")

    def test_search_leads_matches_fields_and_filters_payment(self) -> None:
        lead_title, _ = self.storage.save_lead(
            Lead(
                chat_id="chan_a",
                message_id=1,
                title="Rust Trading Bot",
                text="Simple order description",
                stack=["asyncio"],
                budget="$100",
                contact="@alice_dev",
                relevance_score=70,
                source_type=SOURCE_TELEGRAM,
                source_key="chan_a",
                is_crypto_payment=False,
                is_kzt_payment=False,
            )
        )
        lead_text, _ = self.storage.save_lead(
            Lead(
                chat_id="chan_b",
                message_id=2,
                title="Backend Task",
                text="Need expert in Kubernetes cluster autoscaling",
                stack=["docker"],
                budget="500 USD",
                relevance_score=80,
                source_type=SOURCE_GITHUB,
                source_key="org/k8s-repo",
                is_crypto_payment=True,
                is_kzt_payment=False,
            )
        )
        lead_stack, _ = self.storage.save_lead(
            Lead(
                chat_id="chan_c",
                message_id=3,
                title="Mobile App",
                text="Cross-platform mobile client",
                stack=["Flutter", "Dart"],
                budget="200000 KZT",
                relevance_score=85,
                source_type=SOURCE_TELEGRAM,
                source_key="kz_jobs",
                is_crypto_payment=False,
                is_kzt_payment=True,
            )
        )
        lead_budget, _ = self.storage.save_lead(
            Lead(
                chat_id="reddit:forhire",
                message_id=4,
                title="Scraper",
                text="Build scraper",
                stack=["python"],
                budget="777 USDC",
                relevance_score=75,
                source_type=SOURCE_REDDIT,
                source_key="reddit:forhire",
                is_crypto_payment=True,
            )
        )

        self.assertEqual([l.id for l in self.storage.search_leads("rust")], [lead_title.id])
        self.assertEqual([l.id for l in self.storage.search_leads("KUBERNETES")], [lead_text.id])
        self.assertEqual([l.id for l in self.storage.search_leads("flutter")], [lead_stack.id])
        self.assertEqual([l.id for l in self.storage.search_leads("777 USDC")], [lead_budget.id])
        self.assertEqual([l.id for l in self.storage.search_leads("org/k8s-repo")], [lead_text.id])

        self.assertEqual(self.storage.search_leads("   "), [])

        crypto_or_kzt = self.storage.search_leads("a", crypto_or_kzt_only=True)
        self.assertNotIn(lead_title.id, [l.id for l in crypto_or_kzt])
        for lead in crypto_or_kzt:
            self.assertTrue(lead.is_crypto_payment or lead.is_kzt_payment)

    def test_search_leads_escapes_wildcards_and_sql_injection(self) -> None:
        literal_pct, _ = self.storage.save_lead(
            Lead(
                chat_id="chan_esc",
                message_id=10,
                title="100% remote job",
                text="Full commission model",
                relevance_score=80,
            )
        )
        literal_underscore, _ = self.storage.save_lead(
            Lead(
                chat_id="chan_esc",
                message_id=11,
                title="Task foo_bar",
                text="Fix snake case helper",
                relevance_score=80,
            )
        )
        literal_backslash, _ = self.storage.save_lead(
            Lead(
                chat_id="chan_esc",
                message_id=12,
                title=r"Windows path C:\tools",
                text="Build CLI utility",
                relevance_score=80,
            )
        )
        unrelated, _ = self.storage.save_lead(
            Lead(
                chat_id="chan_esc",
                message_id=13,
                title="Task fooxbar",
                text="Completely unrelated item",
                relevance_score=90,
            )
        )

        pct_results = self.storage.search_leads("100%")
        self.assertEqual([l.id for l in pct_results], [literal_pct.id])

        only_pct_results = self.storage.search_leads("%")
        self.assertEqual([l.id for l in only_pct_results], [literal_pct.id])

        underscore_results = self.storage.search_leads("foo_bar")
        self.assertEqual([l.id for l in underscore_results], [literal_underscore.id])
        self.assertNotIn(unrelated.id, [l.id for l in underscore_results])

        backslash_results = self.storage.search_leads(r"C:\tools")
        self.assertEqual([l.id for l in backslash_results], [literal_backslash.id])

        sqli_results = self.storage.search_leads("' OR 1=1 --")
        self.assertEqual(sqli_results, [])

    def test_list_recent_top_leads_orders_and_respects_limit(self) -> None:
        old_lead, _ = self.storage.save_lead(
            Lead(
                chat_id="top_chan",
                message_id=1,
                title="Old High Score",
                text="Expired lead",
                relevance_score=99,
                created_at=self._now_iso(hours_ago=48),
            )
        )
        low, _ = self.storage.save_lead(
            Lead(
                chat_id="top_chan",
                message_id=2,
                title="Low",
                text="Recent low",
                relevance_score=60,
                created_at=self._now_iso(hours_ago=1),
            )
        )
        mid, _ = self.storage.save_lead(
            Lead(
                chat_id="top_chan",
                message_id=3,
                title="Mid",
                text="Recent mid",
                relevance_score=75,
                created_at=self._now_iso(hours_ago=1),
            )
        )
        high, _ = self.storage.save_lead(
            Lead(
                chat_id="top_chan",
                message_id=4,
                title="High",
                text="Recent high",
                relevance_score=95,
                status=STATUS_APPLIED,
                created_at=self._now_iso(hours_ago=1),
            )
        )

        top_all = self.storage.list_recent_top_leads(hours=24, limit=10)
        self.assertEqual([l.id for l in top_all], [high.id, mid.id, low.id])
        self.assertNotIn(old_lead.id, [l.id for l in top_all])

        top_limited = self.storage.list_recent_top_leads(hours=24, limit=2)
        self.assertEqual([l.id for l in top_limited], [high.id, mid.id])

        top_new_only = self.storage.list_recent_top_leads(hours=24, limit=10, status=STATUS_NEW)
        self.assertEqual([l.id for l in top_new_only], [mid.id, low.id])

    def test_mute_unmute_author_and_stats(self) -> None:
        self.assertFalse(self.storage.is_author_muted("u/SpammerOne", source_type=SOURCE_REDDIT))
        self.assertTrue(self.storage.mute_author("u/SpammerOne", reason="spam"))
        self.assertTrue(self.storage.is_author_muted("spammerone"))
        self.assertTrue(self.storage.is_author_muted("u/spammerone", source_type=SOURCE_REDDIT))
        self.assertIn("spammerone", self.storage.list_muted_authors())

        self.assertTrue(self.storage.mute_author("reddit:CrossPoster", reason="dup"))
        self.assertTrue(self.storage.is_author_muted("CrossPoster", source_type=SOURCE_REDDIT))
        self.assertFalse(self.storage.is_author_muted("CrossPoster", source_type=SOURCE_GITHUB))

        self.assertTrue(self.storage.unmute_author("u/SpammerOne"))
        self.assertFalse(self.storage.is_author_muted("spammerone"))
        self.assertFalse(self.storage.unmute_author("nonexistent_user"))

        self.storage.save_lead(
            Lead(
                chat_id="c1",
                message_id=1,
                text="TG KZT order",
                status=STATUS_NEW,
                source_type=SOURCE_TELEGRAM,
                is_kzt_payment=True,
                is_crypto_payment=False,
            )
        )
        self.storage.save_lead(
            Lead(
                chat_id="c2",
                message_id=2,
                text="Reddit crypto task",
                status=STATUS_APPLIED,
                source_type=SOURCE_REDDIT,
                is_kzt_payment=False,
                is_crypto_payment=True,
            )
        )
        self.storage.save_lead(
            Lead(
                chat_id="c3",
                message_id=3,
                text="GitHub crypto bounty",
                status=STATUS_SKIPPED,
                source_type=SOURCE_GITHUB,
                is_kzt_payment=True,
                is_crypto_payment=True,
            )
        )

        stats = self.storage.get_stats()
        self.assertEqual(stats.total, 3)
        self.assertEqual(stats.new, 1)
        self.assertEqual(stats.applied, 1)
        self.assertEqual(stats.skipped, 1)
        self.assertEqual(stats.crypto_leads, 2)
        self.assertEqual(stats.kzt_leads, 2)
        self.assertEqual(
            stats.by_source,
            {
                SOURCE_TELEGRAM: 1,
                SOURCE_REDDIT: 1,
                SOURCE_GITHUB: 1,
            },
        )


if __name__ == "__main__":
    unittest.main()
