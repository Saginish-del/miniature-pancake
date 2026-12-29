import unittest
from us_kz_card_payout_guard import inspect_kz_card_payout, EXCHANGE_DOMAINS

class TestKZCardPayoutGuard(unittest.TestCase):
    def test_exchange_domains_blocked(self):
        for domain in EXCHANGE_DOMAINS:
            # Test by URL
            v = inspect_kz_card_payout("Pay for project", url=f"https://{domain}/job")
            self.assertFalse(v.allowed, f"Domain {domain} should be blocked")
            
    def test_exchange_source_key_blocked(self):
        v = inspect_kz_card_payout("Task", source_key="us_freelance_projects")
        self.assertFalse(v.allowed)
        self.assertEqual(v.block_category, "exchange_blocked")

    def test_exchange_negation_allowed(self):
        v = inspect_kz_card_payout("No Upwork, direct client only")
        self.assertTrue(v.allowed)

    def test_paypal_only_blocked(self):
        v = inspect_kz_card_payout("Payment via PayPal only")
        self.assertFalse(v.allowed)
        self.assertEqual(v.block_category, "paypal_only_blocked")

    def test_multi_rail_allowed(self):
        v = inspect_kz_card_payout("Payment via PayPal or Wise")
        self.assertTrue(v.allowed)
        self.assertIn("wise", v.kz_compatible_rails)

    def test_negated_paypal_allowed(self):
        v = inspect_kz_card_payout("No PayPal, Wise only")
        self.assertTrue(v.allowed)
        self.assertEqual(v.recommended_pitch_rail, "wise")

    def test_us_domestic_rail_blocked(self):
        v = inspect_kz_card_payout("Payment via Zelle only")
        self.assertFalse(v.allowed)
        self.assertEqual(v.block_category, "us_domestic_rail_blocked")

    def test_stripe_connect_only_blocked(self):
        v = inspect_kz_card_payout("Must use Stripe Connect")
        self.assertFalse(v.allowed)
        self.assertEqual(v.block_category, "stripe_connect_kz_blocked")

    def test_crypto_blocked(self):
        v = inspect_kz_card_payout("Payment in USDT only")
        self.assertFalse(v.allowed)
        self.assertEqual(v.block_category, "crypto_blocked")

    def test_w2_blocked(self):
        v = inspect_kz_card_payout("W-2 contract for US residents")
        self.assertFalse(v.allowed)
        self.assertEqual(v.block_category, "w2_us_only_blocked")

    def test_direct_negotiable_tiers(self):
        # Tier 1: <= 400
        v1 = inspect_kz_card_payout("Pay me", budget_usd=300)
        self.assertTrue(v1.direct_client_negotiable)
        self.assertEqual(v1.recommended_pitch_rail, "paysend")
        
        # Tier 2: 401 - 3000
        v2 = inspect_kz_card_payout("Pay me", budget_usd=1500)
        self.assertEqual(v2.recommended_pitch_rail, "wise")

        # Tier 3: > 3000
        v3 = inspect_kz_card_payout("Pay me", budget_usd=5000)
        self.assertEqual(v3.recommended_pitch_rail, "swift_wire")

    def test_serialization(self):
        from us_kz_card_payout_guard import verdict_to_dict
        v = inspect_kz_card_payout("Test")
        d = verdict_to_dict(v)
        self.assertIsInstance(d, dict)
        self.assertIsInstance(d["matched_blocks"], list)

    def test_large_input_redos(self):
        # Test performance/DoS resistance with large string
        large_input = "payment " * 20000
        v = inspect_kz_card_payout(large_input)
        self.assertTrue(v.allowed)

    def test_fiverr_text_blocked(self):
        v = inspect_kz_card_payout("Must work on fiverr")
        self.assertFalse(v.allowed)

    def test_remitly_accepted(self):
        v = inspect_kz_card_payout("Remitly is fine")
        self.assertIn("remitly", v.kz_compatible_rails)

    def test_visa_direct_accepted(self):
        v = inspect_kz_card_payout("Visa Direct or nothing")
        self.assertIn("visa_direct", v.kz_compatible_rails)

    def test_payoneer_accepted(self):
        v = inspect_kz_card_payout("Please payoneer")
        self.assertIn("payoneer", v.kz_compatible_rails)

    def test_revolut_accepted(self):
        v = inspect_kz_card_payout("Revolut transfer")
        self.assertIn("revolut", v.kz_compatible_rails)

    def test_direct_card_text_accepted(self):
        v = inspect_kz_card_payout("Direct card payout")
        self.assertIn("direct_card", v.kz_compatible_rails)

    def test_case_insensitivity(self):
        v = inspect_kz_card_payout("WISE")
        self.assertIn("wise", v.kz_compatible_rails)

    def test_complex_multi_rail(self):
        v = inspect_kz_card_payout("Accepting Wire, Paysend, or Stripe Connect")
        self.assertIn("swift_wire", v.kz_compatible_rails)
        self.assertIn("paysend", v.kz_compatible_rails)
        self.assertTrue(v.allowed)

    def test_no_blocks_on_empty(self):
        v = inspect_kz_card_payout("")
        self.assertTrue(v.allowed)

    def test_word_boundary_security(self):
        # Should not block 'upworkman'
        v = inspect_kz_card_payout("I am an upworkman")
        self.assertTrue(v.allowed)

    def test_payout_with_no_rails_but_negotiable(self):
        v = inspect_kz_card_payout("Any method works")
        self.assertTrue(v.direct_client_negotiable)

if __name__ == "__main__":
    unittest.main()