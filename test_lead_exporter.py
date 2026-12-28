import unittest
import json
import tempfile
from pathlib import Path
from contracts import Lead, SOURCE_TELEGRAM
from lead_exporter import export_leads_json, export_leads_csv, export_leads_markdown, write_leads_export

class TestLeadExporter(unittest.TestCase):
    def setUp(self):
        self.lead = Lead(
            chat_id="test",
            message_id=1,
            text="Sample",
            status="new",
            source_type=SOURCE_TELEGRAM,
            is_kzt_payment=True,
            is_crypto_payment=True,
            budget_usd=100.0
        )
        self.leads = [self.lead]

    def test_json_roundtrip(self):
        json_str = export_leads_json(self.leads)
        data = json.loads(json_str)
        self.assertEqual(data[0]["budget_usd"], 100.0)
        self.assertTrue(data[0]["is_kzt_payment"])

    def test_csv_bom(self):
        csv_with_bom = export_leads_csv(self.leads, include_bom=True)
        self.assertTrue(csv_with_bom.startswith("\ufeff"))
        csv_no_bom = export_leads_csv(self.leads, include_bom=False)
        self.assertFalse(csv_no_bom.startswith("\ufeff"))

    def test_markdown_badges(self):
        md = export_leads_markdown(self.leads)
        self.assertIn("🔥KZT", md)
        self.assertIn("🪙CRYPTO", md)

    def test_write_file_formats(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            for fmt in ["json", "csv", "md"]:
                path = write_leads_export(self.leads, base / f"test.{fmt}", fmt=fmt)
                self.assertTrue(path.exists())
                self.assertTrue(path.stat().st_size > 0)

    def test_invalid_format(self):
        with self.assertRaises(ValueError):
            write_leads_export(self.leads, "test.txt", fmt="xml")

if __name__ == "__main__":
    unittest.main()