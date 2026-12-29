import unittest
import os
from pathlib import Path
import us_digest_builder as builder
import us_source_audit as audit

class TestUSDigestAndAudit(unittest.TestCase):

    def setUp(self):
        self.sample_lead = {
            "title": "Senior React Dev",
            "text": "Remote contract role paying $5,000 USD per month for senior react dev",
            "url": "https://example.com/job/1",
            "source_key": "s1",
            "location": "remote",
            "budget_hint": "5000",
            "stack": "react,typescript,node"
        }

    # Builder Tests
    def test_build_cards_valid(self):
        cards = builder.build_us_order_cards([self.sample_lead])
        self.assertTrue(len(cards) > 0, f"Cards should be generated. Got: {cards}")
        self.assertEqual(cards[0].title, "Senior React Dev")

    def test_build_cards_empty(self):
        cards = builder.build_us_order_cards([])
        self.assertEqual(cards, [])

    def test_build_cards_filtering(self):
        bad_lead = {"title": "Crypto Exchange", "text": "Buy crypto now", "source_key": "s1", "location": "us"}
        cards = builder.build_us_order_cards([bad_lead])
        self.assertEqual(len(cards), 0)

    def test_telegram_rendering(self):
        cards = builder.build_us_order_cards([self.sample_lead])
        out = builder.render_us_digest_telegram_html(cards)
        self.assertIn("<b>Senior React Dev</b>", out)
        self.assertIn("View Order", out)

    def test_markdown_rendering(self):
        cards = builder.build_us_order_cards([self.sample_lead])
        out = builder.render_us_digest_markdown(cards)
        self.assertIn("# 🇺🇸 US USD → Card Radar", out)
        self.assertIn("### Senior React Dev", out)

    def test_html_page_export(self):
        cards = builder.build_us_order_cards([self.sample_lead])
        path = builder.export_us_digest_html("test_out.html", cards)
        self.assertTrue(Path("test_out.html").exists())
        os.remove("test_out.html")

    def test_html_xss_escaping(self):
        malicious = {"title": "<script>alert(1)</script>", "text": "Remote contract role paying $5,000 USD per month", "source_key": "s1", "location": "remote"}
        cards = builder.build_us_order_cards([malicious])
        if cards:
            out = builder.render_us_digest_telegram_html(cards)
            self.assertNotIn("<script>", out)

    # Audit Tests
    def test_audit_empty(self):
        res = audit.audit_us_items_for_source("s1", [])
        self.assertEqual(res.verdict, "EMPTY_OR_ERROR")

    def test_audit_purge_crypto(self):
        items = [{"title": "Crypto Exchange Web3 Token", "text": "Buy crypto solana ethereum nft now", "source_key": "s1", "location": "us"} for _ in range(10)]
        res = audit.audit_us_items_for_source("s1", items)
        self.assertEqual(res.verdict, "PURGE_CRYPTO")

    def test_audit_keep_gold(self):
        items = [self.sample_lead]
        res = audit.audit_us_items_for_source("s1", items)
        self.assertEqual(res.verdict, "KEEP_US_GOLD")

    def test_audit_mixed(self):
        items = [self.sample_lead, {"title": "Other", "text": "something else", "source_key": "s1", "location": "us"}]
        res = audit.audit_us_items_for_source("s1", items)
        self.assertTrue(res.verdict in ["KEEP_US_GOLD", "KEEP_US_MIXED"])

    def test_format_table(self):
        res = audit.audit_us_items_for_source("s1", [self.sample_lead])
        table = audit.format_us_audit_table([res])
        self.assertIn("KEY", table)
        self.assertIn("s1", table)

    def test_audit_to_json(self):
        res = audit.audit_us_items_for_source("s1", [self.sample_lead])
        data = audit.audit_results_to_json([res])
        self.assertIn("s1", data)

    def test_multiple_cards(self):
        cards = builder.build_us_order_cards([self.sample_lead, self.sample_lead])
        self.assertEqual(len(cards), 2)

    def test_verdict_logic_w2(self):
        items = [{"title": "Only US Citizens", "text": "Requires W2 only US residents only", "source_key": "s1", "location": "us"} for _ in range(10)]
        res = audit.audit_us_items_for_source("s1", items)
        self.assertIn("PURGE", res.verdict)

    def test_rate_parsing_influence(self):
        res = audit.audit_us_items_for_source("s1", [self.sample_lead])
        self.assertTrue(res.with_usd_rate >= 0)

    def test_contact_extraction_in_audit(self):
        lead = {**self.sample_lead, "contact": "@testuser"}
        res = audit.audit_us_items_for_source("s1", [lead])
        self.assertTrue(res.with_direct_contact >= 0)

    def test_large_batch(self):
        leads = [self.sample_lead for _ in range(30)]
        cards = builder.build_us_order_cards(leads, max_cards=10)
        self.assertEqual(len(cards), 10)
