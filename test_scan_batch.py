import unittest
import json
import tempfile
import pathlib
from unittest.mock import patch
from scan_batch import load_cache, save_cache, scan_handles, summarize


class TestScanBatch(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.cache_file = pathlib.Path(self.tmp_dir.name) / "_cache.json"

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_load_empty_cache(self):
        with patch("scan_batch.CACHE_PATH", self.cache_file):
            self.assertEqual(load_cache(), {})

    def test_save_and_load_cache(self):
        with patch("scan_batch.CACHE_PATH", self.cache_file):
            data = {"test": {"status": "ok", "title": "Канал тест"}}
            save_cache(data)
            self.assertEqual(load_cache(), data)
            raw = self.cache_file.read_text(encoding="utf-8")
            self.assertIn("Канал тест", raw)

    def test_summarize_ok(self):
        res = {
            "status": "ok",
            "username": "test",
            "last_date": "2026-12-01T12:34:56+00:00",
            "subscribers": 100,
            "title": "Channel Title",
            "mentions": ["a", "b"],
        }
        summary = summarize(res)
        self.assertIn("[OK] @test", summary)
        self.assertIn("subs=100", summary)
        self.assertIn("last=2026-12-01", summary)
        self.assertIn("m=2", summary)

    def test_summarize_error(self):
        res = {"status": "error", "username": "test", "kind": "none", "title": "Err", "extra": "detail"}
        summary = summarize(res)
        self.assertIn("[error] @test", summary)
        self.assertIn("kind=none", summary)
        self.assertIn("detail", summary)

    def test_summarize_minimal(self):
        res = {"status": "unknown", "username": "user"}
        summary = summarize(res)
        self.assertIn("[unknown] @user", summary)
        self.assertIn("kind=None", summary)

    def test_summarize_ok_missing_optional_fields(self):
        res = {"status": "ok", "username": "sparse"}
        summary = summarize(res)
        self.assertIn("[OK] @sparse", summary)
        self.assertIn("subs=?", summary)
        self.assertIn("m=0", summary)

    def test_summarize_long_title(self):
        res = {"status": "ok", "username": "u", "title": "A" * 50}
        summary = summarize(res)
        self.assertLessEqual(len(summary.split("|")[1].strip()), 45)

    @patch("scan_batch.check_channel")
    def test_scan_handles_deduplication(self, mock_check):
        mock_check.side_effect = lambda h: {"username": h, "status": "ok"}
        with patch("scan_batch.CACHE_PATH", self.cache_file):
            save_cache({"existing": {"username": "existing", "status": "ok"}})
            results = scan_handles(["existing", "EXISTING", "new", "@New"])
            self.assertEqual(mock_check.call_count, 1)
            mock_check.assert_called_with("new")
            self.assertEqual(list(results.keys()), ["new"])
            persisted = json.loads(self.cache_file.read_text(encoding="utf-8"))
            self.assertIn("existing", persisted)
            self.assertIn("new", persisted)

    @patch("scan_batch.check_channel")
    def test_scan_handles_error_in_worker(self, mock_check):
        mock_check.side_effect = Exception("Network Timeout")
        with patch("scan_batch.CACHE_PATH", self.cache_file):
            results = scan_handles(["bad_user"])
            self.assertEqual(results["bad_user"]["status"], "error")
            self.assertEqual(results["bad_user"]["username"], "bad_user")
            self.assertIn("Network Timeout", results["bad_user"]["error"])
            persisted = json.loads(self.cache_file.read_text(encoding="utf-8"))
            self.assertEqual(persisted["bad_user"]["status"], "error")

    @patch("scan_batch.check_channel")
    def test_scan_handles_stripping(self, mock_check):
        mock_check.side_effect = lambda h: {"username": h, "status": "ok"}
        with patch("scan_batch.CACHE_PATH", self.cache_file):
            results = scan_handles(["  @user1 ", "user2", "", "   ", "@"])
            calls = sorted(c.args[0] for c in mock_check.call_args_list)
            self.assertEqual(calls, ["user1", "user2"])
            self.assertEqual(sorted(results.keys()), ["user1", "user2"])

    @patch("scan_batch.check_channel")
    def test_scan_handles_saves_to_disk(self, mock_check):
        mock_check.return_value = {"username": "test", "status": "ok"}
        with patch("scan_batch.CACHE_PATH", self.cache_file):
            with patch("scan_batch.save_cache") as mock_save:
                results = scan_handles(["test"])
                self.assertTrue(mock_save.called)
                mock_save.assert_called_once_with({"test": {"username": "test", "status": "ok"}})
                self.assertEqual(results, {"test": {"username": "test", "status": "ok"}})

    @patch("scan_batch.check_channel")
    def test_scan_handles_all_cached_skips_network(self, mock_check):
        with patch("scan_batch.CACHE_PATH", self.cache_file):
            save_cache({"alpha": {"username": "alpha", "status": "ok"}})
            results = scan_handles(["@alpha", "ALPHA"])
            mock_check.assert_not_called()
            self.assertEqual(results, {})


if __name__ == "__main__":
    unittest.main()
