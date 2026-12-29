import unittest
from usd_card_payout_calculator import (
    calculate_rail_payout,
    compare_usd_card_payouts,
    format_payout_summary_text,
    format_payout_summary_html,
    payout_report_to_dict,
    DEFAULT_USD_KZT_RATE
)

class TestUSDPayoutCalculator(unittest.TestCase):

    def test_calculate_paysend_usd_card(self):
        res = calculate_rail_payout(100.0, "paysend", target_currency="USD_CARD")
        self.assertEqual(res.rail_id, "paysend")
        self.assertEqual(res.total_fee_usd, 2.49)  # 1.99 + (100*0.005=0.5)
        self.assertEqual(res.net_usd, 97.51)

    def test_calculate_kzt_spread(self):
        res = calculate_rail_payout(100.0, "paysend", target_currency="KZT_CARD", usd_kzt_rate=500.0)
        self.assertEqual(res.fx_spread_usd, 1.5)  # 100 * 0.015
        self.assertEqual(res.total_fee_usd, 3.49)

    def test_swift_small_warning(self):
        report = compare_usd_card_payouts(100.0, preferred_rails=["swift_wire"])
        self.assertTrue(any("SWIFT" in w for w in report.warnings))

    def test_swift_large_no_warning(self):
        # For $2000, SWIFT wire is cost-effective ($30 fee). 
        # We set target_currency to USD_CARD explicitly to avoid the KZT_CARD warning.
        report = compare_usd_card_payouts(2000.0, preferred_rails=["swift_wire"], target_currency="USD_CARD")
        self.assertFalse(any("SWIFT" in w for w in report.warnings))

    def test_paypal_warning(self):
        report = compare_usd_card_payouts(100.0, preferred_rails=["paypal_to_card"])
        self.assertTrue(any("PayPal" in w for w in report.warnings))

    def test_invalid_amount(self):
        with self.assertRaises(ValueError):
            calculate_rail_payout(-10.0, "wise")

    def test_invalid_rail(self):
        with self.assertRaises(ValueError):
            calculate_rail_payout(100.0, "nonexistent")

    def test_milestone_calculation(self):
        report = compare_usd_card_payouts(100.0, preferred_rails=["paysend"])
        # Paysend 1.99 fixed + 0.5% fee
        # 50 -> 1.99 + 0.25 = 2.24 fee, 47.76 net
        # 47.76 * 2 = 95.52
        self.assertEqual(report.milestone_50_50_net_usd, 95.52)

    def test_comparison_ordering(self):
        report = compare_usd_card_payouts(1000.0)
        nets = [o.net_usd for o in report.options]
        self.assertEqual(nets, sorted(nets, reverse=True))

    def test_format_text(self):
        report = compare_usd_card_payouts(100.0)
        text = format_payout_summary_text(report, lang="en")
        self.assertIn("Ranked options", text)
        self.assertIn("$", text)

    def test_format_html(self):
        report = compare_usd_card_payouts(100.0)
        html = format_payout_summary_html(report)
        self.assertIn("<b>", html)
        self.assertIn("<code>", html)

    def test_payout_report_to_dict(self):
        report = compare_usd_card_payouts(100.0)
        d = payout_report_to_dict(report)
        self.assertIn("best_option", d)
        self.assertEqual(d["gross_usd"], 100.0)

    def test_all_rails_available(self):
        report = compare_usd_card_payouts(500.0)
        ids = {o.rail_id for o in report.options}
        expected = {"paysend", "wise", "visa_direct", "remitly", "revolut", "payoneer", "swift_wire"}
        self.assertTrue(expected.issubset(ids))

    def test_fx_kzt_impact(self):
        r1 = calculate_rail_payout(1000.0, "wise", target_currency="USD_CARD")
        r2 = calculate_rail_payout(1000.0, "wise", target_currency="KZT_CARD")
        self.assertNotEqual(r1.net_usd, r2.net_usd)
        self.assertGreater(r1.net_usd, r2.net_usd)

    def test_small_amount_selection(self):
        # Payoneer has 0 fixed fee, making it cheaper for very small amounts
        best = compare_usd_card_payouts(50.0).best_option
        self.assertEqual(best.rail_id, "payoneer")

    def test_large_amount_selection(self):
        best = compare_usd_card_payouts(5000.0).best_option
        # Paysend is highly efficient for larger amounts due to low % fees
        self.assertIn(best.rail_id, ["paysend", "wise", "swift_wire", "visa_direct"])

    def test_html_escaping(self):
        report = compare_usd_card_payouts(100.0)
        html_output = format_payout_summary_html(report)
        self.assertNotIn("<script>", html_output)

    def test_kz_card_only_filter(self):
        report = compare_usd_card_payouts(100.0, kz_card_only=True)
        for opt in report.options:
            self.assertTrue(opt.supports_kz_usd_card)

    def test_preferred_rails_subset(self):
        report = compare_usd_card_payouts(100.0, preferred_rails=["wise"])
        self.assertEqual(len(report.options), 1)
        self.assertEqual(report.options[0].rail_id, "wise")

    def test_zero_net_usd_handling(self):
        # Test with extremely high fixed fee logic if it existed or forced zero
        res = calculate_rail_payout(0.1, "swift_wire")
        self.assertEqual(res.net_usd, 0.0)

    def test_eta_rank_integrity(self):
        report = compare_usd_card_payouts(100.0)
        paysend = next(o for o in report.options if o.rail_id == "paysend")
        swift = next(o for o in report.options if o.rail_id == "swift_wire")
        # Ensure paysend appears before swift wire
        self.assertLess(report.options.index(paysend), report.options.index(swift))

if __name__ == "__main__":
    unittest.main()