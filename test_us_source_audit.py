import unittest
from unittest.mock import patch, MagicMock
from us_source_audit import audit_us_items_for_source, USSourceAuditRow, format_us_audit_table, audit_results_to_json
from contracts import Lead, ExternalItem

class TestUSSourceAudit(unittest.TestCase):

    def test_empty_input(self):
        result = audit_us_items_for_source("test", [], error="None")
        self.assertEqual(result.verdict, "EMPTY_OR_ERROR")
        self.assertEqual(result.error, "None")

    @patch("us_source_audit.inspect_us_usd_order")
    def test_scam_rejection(self, mock_inspect):
        items = [{"title": "scam", "text": "click here for fraud"}]
        result = audit_us_items_for_source("test", items)
        self.assertEqual(result.scam_rejected, 1)
        self.assertEqual(result.allowed_count, 0)

    @patch("us_source_audit.inspect_us_usd_order")
    def test_purge_crypto(self, mock_inspect):
        # 5 items, 2+ rejected for crypto >= 40% (purge threshold reached)
        mock_verdict = MagicMock()
        mock_verdict.allowed = False
        mock_verdict.crypto_rejected = True
        mock_inspect.return_value = mock_verdict

        items = [{"title": "x", "text": "x"} for _ in range(5)]
        result = audit_us_items_for_source("test", items)
        self.assertEqual(result.verdict, "PURGE_CRYPTO")

    @patch("us_source_audit.inspect_us_usd_order")
    def test_purge_w2(self, mock_inspect):
        mock_verdict = MagicMock()
        mock_verdict.allowed = False
        mock_verdict.crypto_rejected = False
        mock_verdict.us_residency_w2_rejected = True
        mock_inspect.return_value = mock_verdict

        items = [{"title": "x", "text": "x"} for _ in range(10)]
        result = audit_us_items_for_source("test", items)
        self.assertEqual(result.verdict, "PURGE_US_ONLY_W2")

    @patch("us_source_audit.parse_us_rate")
    @patch("us_source_audit.inspect_us_usd_order")
    def test_keep_us_gold(self, mock_inspect, mock_rate):
        mock_verdict = MagicMock()
        mock_verdict.allowed = True
        mock_inspect.return_value = mock_verdict

        mock_r = MagicMock()
        mock_r.has_usd_rate = True
        mock_r.min_usd = 100
        mock_r.max_usd = 200
        mock_rate.return_value = mock_r

        items = [{"title": "job", "text": "pay $150", "contact": "@user"}]
        result = audit_us_items_for_source("test", items)
        self.assertEqual(result.verdict, "KEEP_US_GOLD")
        self.assertEqual(result.avg_usd, 150.0)
        self.assertEqual(result.with_usd_rate, 1)
        self.assertEqual(result.with_direct_contact, 1)

    @patch("us_source_audit.inspect_us_usd_order")
    def test_mixed_batch(self, mock_inspect):
        # 3 items: 1 allowed (33.3% < 50%), 1 crypto (33.3% < 40%), 1 w2 (33.3% < 70%)
        mock_inspect.side_effect = [
            MagicMock(allowed=True, crypto_rejected=False, us_residency_w2_rejected=False),
            MagicMock(allowed=False, crypto_rejected=True, us_residency_w2_rejected=False),
            MagicMock(allowed=False, crypto_rejected=False, us_residency_w2_rejected=True),
        ]

        items = [
            {"title": "a", "text": "b"},
            {"title": "c", "text": "crypto web3"},
            {"title": "d", "text": "W-2 US citizen only"},
        ]
        result = audit_us_items_for_source("test", items)
        self.assertEqual(result.allowed_count, 1)
        self.assertEqual(result.crypto_rejected, 1)
        self.assertEqual(result.w2_us_only_rejected, 1)
        self.assertEqual(result.purity_pct, 33.3)
        self.assertEqual(result.verdict, "KEEP_US_MIXED")

    def test_dict_input(self):
        items = [{"title": "t", "text": "v"}]
        with patch("us_source_audit.inspect_us_usd_order", return_value=MagicMock(allowed=True)):
            result = audit_us_items_for_source("dict", items)
            self.assertEqual(result.fetched_count, 1)

    def test_lead_input(self):
        items = [Lead(chat_id="c", message_id=1, text="t", title="ttl")]
        with patch("us_source_audit.inspect_us_usd_order", return_value=MagicMock(allowed=True)):
            result = audit_us_items_for_source("lead", items)
            self.assertEqual(result.fetched_count, 1)

    def test_external_item_input(self):
        items = [ExternalItem(source_type="reddit", source_key="k", external_id="id", title="t", text="t")]
        with patch("us_source_audit.inspect_us_usd_order", return_value=MagicMock(allowed=True)):
            result = audit_us_items_for_source("ext", items)
            self.assertEqual(result.fetched_count, 1)

    def test_audit_table_format(self):
        rows = [USSourceAuditRow("test", 10, 5, 0, 0, 0, 2, 1, 50.0, 50.0, "KEEP_US_GOLD", "")]
        table = format_us_audit_table(rows)
        self.assertIn("KEEP_US_GOLD", table)
        self.assertIn("50.0%", table)

    def test_audit_results_to_json(self):
        rows = [USSourceAuditRow("test", 10, 5, 0, 0, 0, 2, 1, 50.0, 50.0, "KEEP_US_GOLD", "")]
        json_out = audit_results_to_json(rows)
        self.assertIn('"source_key": "test"', json_out)

    def test_purity_calculation(self):
        items = [{"title": "a", "text": "b"}, {"title": "c", "text": "d"}]
        with patch("us_source_audit.inspect_us_usd_order", side_effect=[MagicMock(allowed=True), MagicMock(allowed=False, crypto_rejected=True)]):
            result = audit_us_items_for_source("test", items)
            self.assertEqual(result.purity_pct, 50.0)

    def test_avg_usd_calculation(self):
        items = [{"title": "1", "text": "$10"}, {"title": "2", "text": "$20"}]
        with patch("us_source_audit.inspect_us_usd_order", return_value=MagicMock(allowed=True)):
            with patch("us_source_audit.parse_us_rate", side_effect=[MagicMock(has_usd_rate=True, min_usd=10, max_usd=10), MagicMock(has_usd_rate=True, min_usd=20, max_usd=20)]):
                result = audit_us_items_for_source("test", items)
                self.assertEqual(result.avg_usd, 15.0)

    def test_crypto_rejection_count(self):
        items = [{"title": "1", "text": "1"}, {"title": "2", "text": "2"}]
        with patch("us_source_audit.inspect_us_usd_order", side_effect=[MagicMock(allowed=False, crypto_rejected=True), MagicMock(allowed=False, crypto_rejected=True)]):
            result = audit_us_items_for_source("test", items)
            self.assertEqual(result.crypto_rejected, 2)

    def test_w2_rejection_count(self):
        items = [
            {"title": "1", "text": "W-2 only, US citizen required"},
            {"title": "2", "text": "US resident only, SSN and clearance required"},
        ]
        with patch(
            "us_source_audit.inspect_us_usd_order",
            side_effect=[
                MagicMock(allowed=False, crypto_rejected=False, us_residency_w2_rejected=True),
                MagicMock(allowed=False, crypto_rejected=False, us_residency_w2_rejected=True),
            ],
        ):
            result = audit_us_items_for_source("test", items)
            self.assertEqual(result.crypto_rejected, 0)
            self.assertEqual(result.w2_us_only_rejected, 2)
            self.assertEqual(result.verdict, "PURGE_US_ONLY_W2")

if __name__ == '__main__':
    unittest.main()
