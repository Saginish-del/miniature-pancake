import unittest
import tempfile
import time
from pathlib import Path
from http_cache import PersistentHttpCache

class TestHttpCache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_persistence_and_validators(self):
        url = "https://example.com"
        with PersistentHttpCache(self.db_path) as cache:
            cache.save_validators(url, etag="v1", last_modified="Mon, 01 Jan")
        
        with PersistentHttpCache(self.db_path) as cache:
            headers = cache.get_conditional_headers(url)
            self.assertEqual(headers, {"If-None-Match": "v1", "If-Modified-Since": "Mon, 01 Jan"})

    def test_rate_limit_backoff(self):
        url = "https://api.test"
        with PersistentHttpCache(self.db_path) as cache:
            # Test exponential growth
            wait1 = cache.record_rate_limit(url, base_backoff_sec=10)
            self.assertGreaterEqual(wait1, 10)
            wait2 = cache.record_rate_limit(url, base_backoff_sec=10)
            self.assertGreaterEqual(wait2, 20)
            
            # Test explicit retry_after override
            wait3 = cache.record_rate_limit(url, retry_after_sec=100)
            self.assertEqual(wait3, 100)
            
            self.assertGreater(cache.remaining_cooldown(url), 0)

    def test_reset_on_save(self):
        url = "https://reset.test"
        with PersistentHttpCache(self.db_path) as cache:
            cache.record_rate_limit(url)
            self.assertGreater(cache.remaining_cooldown(url), 0)
            cache.save_validators(url, etag="new")
            self.assertEqual(cache.remaining_cooldown(url), 0)
            entry = cache.get_entry(url)
            self.assertEqual(entry.consecutive_429, 0)

    def test_prune_stale(self):
        url = "https://old.test"
        with PersistentHttpCache(self.db_path) as cache:
            cache.save_validators(url, etag="v1")
            # Prune with 0 days should remove it
            removed = cache.prune_stale(older_than_days=0)
            self.assertEqual(removed, 1)
            self.assertIsNone(cache.get_entry(url))

    def test_remaining_cooldown(self):
        url = "https://cooldown.test"
        with PersistentHttpCache(self.db_path) as cache:
            cache.record_rate_limit(url, base_backoff_sec=1)
            # Mock time check: remaining should be > 0
            self.assertTrue(cache.remaining_cooldown(url) > 0)
            # Force past by checking with future timestamp
            self.assertEqual(cache.remaining_cooldown(url, now=time.time() + 100), 0)

if __name__ == "__main__":
    unittest.main()