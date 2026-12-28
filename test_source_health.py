import unittest
from source_health import SourceHealthTracker, compute_health_score, SourceHealthMetrics

class TestSourceHealth(unittest.TestCase):
    def setUp(self):
        self.tracker = SourceHealthTracker(":memory:")

    def test_compute_health_score(self):
        # Check reasonable baseline
        self.assertGreaterEqual(compute_health_score(10, 5, 0, 0), 50)
        # Check high error impact
        self.assertEqual(compute_health_score(0, 0, 0, 10), 0)
        # Check high yield benefit
        self.assertGreater(compute_health_score(100, 90, 0, 0), 80)

    def test_tracker_recording(self):
        # Test accumulation of metrics
        self.tracker.record_run("tg", "t1", fetched=10, yielded=5, legal_docs_blocked=1)
        self.tracker.record_run("tg", "t1", fetched=10, yielded=5, legal_docs_blocked=1)
        m = self.tracker.get_metrics("tg", "t1")
        self.assertEqual(m.runs, 2)
        self.assertEqual(m.fetched_total, 20)
        self.assertEqual(m.leads_yielded, 10)
        self.assertEqual(m.legal_docs_blocked, 2)

    def test_error_streak_lifecycle(self):
        self.tracker.record_run("web", "bad", error="timeout")
        self.assertEqual(self.tracker.get_metrics("web", "bad").error_streak, 1)
        self.tracker.record_run("web", "bad", error="timeout")
        self.assertEqual(self.tracker.get_metrics("web", "bad").error_streak, 2)
        # Successful run should reset streak
        self.tracker.record_run("web", "bad")
        self.assertEqual(self.tracker.get_metrics("web", "bad").error_streak, 0)

    def test_queries(self):
        self.tracker.record_run("s", "a", fetched=10, yielded=10)
        self.tracker.record_run("s", "b", error="crit")
        self.tracker.record_run("s", "b", error="crit")
        self.tracker.record_run("s", "b", error="crit")
        
        all_sources = self.tracker.list_all()
        self.assertEqual(len(all_sources), 2)
        
        unhealthy = self.tracker.find_unhealthy_sources(min_runs=2, max_error_streak=2)
        self.assertEqual(len(unhealthy), 1)
        self.assertEqual(unhealthy[0].target, "b")

    def test_html_escaping(self):
        # Ensure tags are escaped in reports
        m = SourceHealthMetrics("tg", "<script>alert(1)</script>", runs=1, health_score=10)
        report = self.tracker.format_health_report_html([m])
        self.assertIn("&lt;script&gt;", report)
        self.assertIn("🔴", report)

if __name__ == "__main__":
    unittest.main()