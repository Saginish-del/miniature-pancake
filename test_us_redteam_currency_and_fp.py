import unittest
from us_rate_normalizer import parse_us_rate, format_us_rate_badge
from us_usd_policy import inspect_us_usd_order, format_us_usd_badge
from usd_card_payout_calculator import compare_usd_card_payouts, calculate_rail_payout


class TestUSRedTeamCurrencyAndFP(unittest.TestCase):
    def test_cad_currency_rejection(self):
        insight = parse_us_rate("We pay CAD $5,000 / month for senior engineers.")
        self.assertFalse(insight.has_usd_rate)
        self.assertIn("non_usd_currency:CAD", insight.currency_warning)

    def test_aud_currency_rejection(self):
        insight = parse_us_rate("Salary: AUD $80,000 per year.")
        self.assertFalse(insight.has_usd_rate)
        self.assertIn("non_usd_currency:AUD", insight.currency_warning)

    def test_nzd_currency_rejection(self):
        insight = parse_us_rate("Rate is NZD 45/hr.")
        self.assertFalse(insight.has_usd_rate)
        self.assertIn("non_usd_currency:NZD", insight.currency_warning)

    def test_sgd_currency_rejection(self):
        insight = parse_us_rate("Budget: SGD $6,000 fixed price.")
        self.assertFalse(insight.has_usd_rate)
        self.assertIn("non_usd_currency:SGD", insight.currency_warning)

    def test_hkd_currency_rejection(self):
        insight = parse_us_rate("HKD $30,000 project fee.")
        self.assertFalse(insight.has_usd_rate)
        self.assertIn("non_usd_currency:HKD", insight.currency_warning)

    def test_mxn_currency_rejection(self):
        insight = parse_us_rate("MXN $25,000 monthly retainer.")
        self.assertFalse(insight.has_usd_rate)
        self.assertIn("non_usd_currency:MXN", insight.currency_warning)

    def test_crypto_usdt_blocked_in_policy(self):
        verdict = inspect_us_usd_order("We are seeking a developer. Paid in USDT only on Solana.")
        self.assertFalse(verdict.allowed)
        self.assertTrue(verdict.crypto_rejected)

    def test_us_residency_w2_wall_blocked(self):
        verdict = inspect_us_usd_order("US citizens only. W-2 employment required. Must reside in Austin.")
        self.assertFalse(verdict.allowed)
        self.assertTrue(verdict.us_residency_w2_rejected)

    def test_false_positive_negated_crypto(self):
        text = "US SaaS client. USD fiat paid via Wise. No crypto, no USDT/USDC accepted."
        verdict = inspect_us_usd_order(text)
        self.assertTrue(verdict.allowed)
        self.assertTrue(verdict.is_usd_fiat)

    def test_false_positive_negated_onsite(self):
        text = "Remote worldwide contract. $90/hr USD. Not onsite, no W-2, 1099 or international contractor welcome."
        verdict = inspect_us_usd_order(text, title="Senior React Dev")
        self.assertTrue(verdict.allowed)

    def test_false_positive_negated_sponsorship(self):
        text = "US startup. Pay $75/hr via Wise. Visa sponsorship not required because international 1099 contractors are welcome."
        verdict = inspect_us_usd_order(text, budget_hint="$75/hr")
        self.assertTrue(verdict.allowed)

    def test_clean_contractor_paysend_rail(self):
        text = "US company hiring remote contractor. $1,500 fixed budget paid via Paysend to Visa/Mastercard."
        verdict = inspect_us_usd_order(text, budget_hint="$1,500")
        self.assertTrue(verdict.allowed)
        self.assertIn("paysend", verdict.detected_card_rails)

    def test_clean_contractor_wise_rail(self):
        text = "US tech firm. $80/hr, payout via Wise or SWIFT wire."
        verdict = inspect_us_usd_order(text, budget_hint="$80/hr")
        self.assertTrue(verdict.allowed)
        self.assertIn("wise", verdict.detected_card_rails)

    def test_clean_contractor_visa_direct_rail(self):
        text = "Remote Python engineer for US client. $4,000/mo, paid via Visa Direct."
        verdict = inspect_us_usd_order(text, budget_hint="$4,000/mo")
        self.assertTrue(verdict.allowed)
        self.assertIn("visa_direct", verdict.detected_card_rails)

    def test_clean_contractor_payoneer_rail(self):
        text = "US startup project. $2,500 budget, Payoneer payout supported."
        verdict = inspect_us_usd_order(text, budget_hint="$2,500")
        self.assertTrue(verdict.allowed)
        self.assertIn("payoneer", verdict.detected_card_rails)

    def test_clean_contractor_swift_wire(self):
        text = "US enterprise contract. $10,000 milestone, SWIFT bank wire."
        verdict = inspect_us_usd_order(text, budget_hint="$10,000")
        self.assertTrue(verdict.allowed)
        self.assertIn("swift_wire", verdict.detected_card_rails)

    def test_card_payout_calculator_integration(self):
        report = compare_usd_card_payouts(1000.0, target_currency="USD_CARD")
        self.assertEqual(report.gross_usd, 1000.0)
        self.assertGreater(report.best_option.net_usd, 0.0)
        self.assertIn("paysend", [opt.rail_id for opt in report.options])

    def test_format_badges(self):
        insight = parse_us_rate("US startup paying $100/hr USD.")
        badge = format_us_rate_badge(insight)
        self.assertIn("$100", badge)

        verdict = inspect_us_usd_order("US client paying $50/hr via Wise.", budget_hint="$50/hr")
        v_badge = format_us_usd_badge(verdict)
        self.assertIn("USD→CARD", v_badge)

    def test_redos_safety_bounded_scan(self):
        pathological = "US dollar $ " + ("1 " * 5000) + " USD"
        insight = parse_us_rate(pathological)
        self.assertIsNotNone(insight)


if __name__ == "__main__":
    unittest.main()
