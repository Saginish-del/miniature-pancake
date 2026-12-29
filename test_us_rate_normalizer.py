import unittest
from us_rate_normalizer import parse_us_rate, format_us_rate_badge

class TestUSRateNormalizer(unittest.TestCase):

    def test_hourly_ranges(self):
        insight = parse_us_rate("$50-$85/hr")
        self.assertTrue(insight.has_usd_rate)
        self.assertEqual(insight.min_usd, 50.0)
        self.assertEqual(insight.max_usd, 85.0)
        self.assertEqual(insight.billing_type, "hourly")
        self.assertEqual(insight.rate_tier, "strong")

    def test_single_hourly(self):
        insight = parse_us_rate("$60/h")
        self.assertEqual(insight.billing_type, "hourly")
        self.assertEqual(insight.min_usd, 60.0)

    def test_daily_rate(self):
        insight = parse_us_rate("$400/day")
        self.assertEqual(insight.billing_type, "daily")
        self.assertEqual(insight.min_usd, 400.0)

    def test_fixed_rate(self):
        insight = parse_us_rate("$3,500 fixed")
        self.assertEqual(insight.billing_type, "fixed")
        self.assertEqual(insight.min_usd, 3500.0)

    def test_k_scaling(self):
        insight = parse_us_rate("$2.5k project")
        self.assertEqual(insight.min_usd, 2500.0)

    def test_monthly_range(self):
        insight = parse_us_rate("$4k-$6k/mo")
        self.assertEqual(insight.billing_type, "monthly")
        self.assertEqual(insight.min_usd, 4000.0)
        self.assertEqual(insight.max_usd, 6000.0)

    def test_annual_range(self):
        insight = parse_us_rate("$120k-$150k/yr")
        self.assertEqual(insight.billing_type, "annual")
        self.assertEqual(insight.min_usd, 120000.0)

    def test_lowball_detection(self):
        insight = parse_us_rate("$10/hr")
        self.assertEqual(insight.rate_tier, "lowball")
        self.assertTrue(insight.is_lowball)

    def test_premium_detection(self):
        insight = parse_us_rate("$150/hr")
        self.assertEqual(insight.rate_tier, "premium")

    def test_non_usd_currency_ignored(self):
        insight = parse_us_rate("5000 CAD")
        self.assertFalse(insight.has_usd_rate)
        self.assertIn("non_usd_currency", insight.currency_warning)

    def test_crypto_ignored(self):
        insight = parse_us_rate("1000 USDC")
        self.assertFalse(insight.has_usd_rate)
        self.assertEqual(insight.currency_warning, "crypto_unit_ignored")

    def test_unpaid_trap(self):
        insight = parse_us_rate("this is an unpaid internship")
        self.assertTrue(insight.is_unpaid_or_equity_only)
        self.assertEqual(insight.rate_tier, "unpaid_trap")

    def test_equity_only_trap(self):
        insight = parse_us_rate("we offer equity-only compensation")
        self.assertTrue(insight.is_unpaid_or_equity_only)

    def test_commission_only_trap(self):
        insight = parse_us_rate("commission-only sales role")
        self.assertTrue(insight.is_unpaid_or_equity_only)

    def test_empty_input(self):
        insight = parse_us_rate("")
        self.assertFalse(insight.has_usd_rate)
        self.assertEqual(insight.rate_tier, "unknown")

    def test_garbage_input(self):
        insight = parse_us_rate("looking for developers no budget defined")
        self.assertFalse(insight.has_usd_rate)

    def test_badge_formatting_fair(self):
        insight = parse_us_rate("$35/hr")
        badge = format_us_rate_badge(insight)
        self.assertIn("🟡", badge)
        self.assertIn("$35/hr", badge)

    def test_badge_formatting_unpaid(self):
        insight = parse_us_rate("unpaid position")
        badge = format_us_rate_badge(insight)
        self.assertEqual(badge, "⛔ UNPAID/EQUITY")

    def test_badge_formatting_lowball(self):
        insight = parse_us_rate("$5/hr")
        badge = format_us_rate_badge(insight)
        self.assertIn("🟠", badge)

    def test_budget_hint_priority(self):
        # Ensure the budget_hint parameter takes priority over the text body
        insight = parse_us_rate("pay is negotiable", budget_hint="$100k/year")
        self.assertEqual(insight.min_usd, 100000.0)
        self.assertEqual(insight.billing_type, "annual")

    def test_complex_range_with_currency(self):
        # Test detection of explicit USD suffix
        insight = parse_us_rate("100 - 150 USD per hour")
        self.assertTrue(insight.has_usd_rate)
        self.assertEqual(insight.min_usd, 100.0)
        self.assertEqual(insight.max_usd, 150.0)

if __name__ == '__main__':
    unittest.main()
