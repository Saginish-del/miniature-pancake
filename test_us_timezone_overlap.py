from __future__ import annotations
import unittest
from us_timezone_overlap import analyze_us_timezone_overlap, TimezoneOverlapReport

class TestUsTimezoneOverlap(unittest.TestCase):
    
    def test_default_empty(self):
        report = analyze_us_timezone_overlap("")
        self.assertIsInstance(report, TimezoneOverlapReport)
        self.assertEqual(report.client_tz_label, "US_ANY")

    def test_detect_est_by_city(self):
        report = analyze_us_timezone_overlap("Looking for someone based in New York or Boston.")
        self.assertEqual(report.client_tz_label, "EST")
        self.assertEqual(report.client_utc_offset, -5.0)

    def test_detect_est_with_dst(self):
        report = analyze_us_timezone_overlap("New York office", use_dst=True)
        self.assertEqual(report.client_tz_label, "EST/EDT")
        self.assertEqual(report.client_utc_offset, -4.0)

    def test_detect_cst_by_city(self):
        report = analyze_us_timezone_overlap("Based in Austin, Texas.", location="Chicago")
        self.assertEqual(report.client_tz_label, "CST")
        self.assertEqual(report.client_utc_offset, -6.0)

    def test_detect_mst_by_city(self):
        report = analyze_us_timezone_overlap("Remote from Denver or Phoenix.")
        self.assertEqual(report.client_tz_label, "MST")
        self.assertEqual(report.client_utc_offset, -7.0)

    def test_detect_pst_by_city(self):
        report = analyze_us_timezone_overlap("San Francisco / Seattle tech company.", title="Engineer")
        self.assertEqual(report.client_tz_label, "PST")
        self.assertEqual(report.client_utc_offset, -8.0)

    def test_detect_tz_abbreviation(self):
        report = analyze_us_timezone_overlap("Position is cst timezone.")
        self.assertEqual(report.client_tz_label, "CST")

    def test_async_detection(self):
        report = analyze_us_timezone_overlap("We are completely async and remote-friendly.")
        self.assertTrue(report.is_async)
        self.assertEqual(report.comfort_rating, "great_async")
        self.assertIn("Async", report.badge)

    def test_strict_live_hours_detection(self):
        report = analyze_us_timezone_overlap("Daily standup and core hours required.")
        self.assertTrue(report.strict_live_hours_required)

    def test_overlap_hours_calculation_good(self):
        report = analyze_us_timezone_overlap("Miami office", contractor_utc_offset=0)
        self.assertGreaterEqual(report.overlap_hours_comfortable, 0.0)

    def test_overlap_hours_night_shift(self):
        report = analyze_us_timezone_overlap("San Francisco role", contractor_utc_offset=10)
        self.assertEqual(report.comfort_rating, "night_shift_risk")
        self.assertIn("Night Shift", report.badge)

    def test_custom_contractor_utc_offset(self):
        report = analyze_us_timezone_overlap("Denver", contractor_utc_offset=2)
        self.assertIsInstance(report.overlap_hours_comfortable, float)

    def test_rating_and_badge_great_async(self):
        report = analyze_us_timezone_overlap("timezone agnostic position")
        self.assertEqual(report.comfort_rating, "great_async")
        self.assertEqual(report.badge, "🌏 Async Friendly")

    def test_rating_and_badge_good_overlap(self):
        report2 = analyze_us_timezone_overlap("New York", contractor_utc_offset=2)
        self.assertEqual(report2.comfort_rating, "good_overlap")
        self.assertEqual(report2.badge, "🤝 Good Overlap")

    def test_rating_and_badge_late_evening(self):
        report = analyze_us_timezone_overlap("New York", contractor_utc_offset=6)
        self.assertEqual(report.comfort_rating, "late_evening")
        self.assertEqual(report.badge, "🌙 Evening Shift")

    def test_us_any_fallback(self):
        report = analyze_us_timezone_overlap("Somewhere globally", location="Mars")
        self.assertEqual(report.client_tz_label, "US_ANY")

if __name__ == "__main__":
    unittest.main()
