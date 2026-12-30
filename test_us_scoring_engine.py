import unittest
from us_scoring_engine import evaluate_us_usd_card_order, score_to_dict


class TestUSScoringEngine(unittest.TestCase):

    def test_clean_direct_usd_contract(self):
        res = evaluate_us_usd_card_order(
            "Looking for a fullstack developer. Pay 5000 USD/month. Paying via Wise.",
            source_key="us_direct:test",
            budget_hint="5000 USD/month",
        )
        self.assertTrue(res.allowed)
        self.assertGreater(res.score, 60)
        self.assertIsNotNone(res.estimated_net_usd)
        self.assertEqual(res.recommended_rail, "wise")

    def test_hard_block_crypto(self):
        res = evaluate_us_usd_card_order("Paying in USDT crypto only.")
        self.assertFalse(res.allowed)
        self.assertIn("crypto", res.reject_reason)

    def test_hard_block_w2_residency(self):
        res = evaluate_us_usd_card_order("Must have US residency or W2 status.")
        self.assertFalse(res.allowed)
        self.assertIn("w2", res.reject_reason)

    def test_gigs_only_fulltime_job(self):
        res = evaluate_us_usd_card_order(
            "Full-time position, $150k/year, health benefits.",
            gigs_only=True,
        )
        self.assertFalse(res.allowed)
        self.assertIn("fulltime", res.reject_reason)

    def test_no_exchanges_guard(self):
        res = evaluate_us_usd_card_order(
            "Hiring via Upwork",
            source_key="us_freelance_projects",
            no_exchanges=True,
        )
        self.assertFalse(res.allowed)
        self.assertIn("us_platform_wall", res.reject_reason)

    def test_no_paypal_only_guard(self):
        res = evaluate_us_usd_card_order("Payment only via PayPal", no_paypal_only=True)
        self.assertFalse(res.allowed)

    def test_score_to_dict_serialization(self):
        res = evaluate_us_usd_card_order("Contracting for Python development, $5000.")
        data = score_to_dict(res)
        self.assertIsInstance(data, dict)
        self.assertIn("score", data)
        self.assertIn("policy", data)
        self.assertIn("reasons", data)

    def test_lowball_rate_penalty(self):
        res = evaluate_us_usd_card_order("Pay $5/hr for fullstack development.")
        self.assertIn("penalty_lowball_rate", res.reasons)

    def test_direct_founder_contact_boost(self):
        res = evaluate_us_usd_card_order(
            "Direct contact: founder@startup.com",
            author="CEO",
        )
        self.assertIn("direct_founder_or_corp_contact", res.reasons)

    def test_night_shift_penalty(self):
        res = evaluate_us_usd_card_order(
            "Must work core hours in Pacific time with live meetings, standup, and overlap required.",
            location="San Francisco, PST",
        )
        self.assertEqual(res.timezone.comfort_rating, "night_shift_risk")
        self.assertTrue(res.timezone.strict_live_hours_required)
        self.assertIn("penalty_strict_night_shift", res.reasons)

    def test_multiple_scope_tags(self):
        res = evaluate_us_usd_card_order("Looking for React and FastAPI developer.")
        self.assertIn("strong_target_scope", res.reasons)

    def test_unpaid_trap_rejection(self):
        res = evaluate_us_usd_card_order("Equity only, no salary.")
        self.assertFalse(res.allowed)
        self.assertEqual(res.score, 0)
        self.assertTrue(bool(res.reject_reason))

    def test_minimal_input_defaults(self):
        res = evaluate_us_usd_card_order("")
        self.assertIsNotNone(res)
        self.assertIsInstance(res.score, int)

    def test_is_worldwide_eligible_boost(self):
        res = evaluate_us_usd_card_order("Worldwide applicants welcome.")
        self.assertGreaterEqual(res.score, 0)

    def test_recommended_rail_selection_wise(self):
        res = evaluate_us_usd_card_order("Pay via Wise.")
        self.assertEqual(res.recommended_rail, "wise")

    def test_recommended_rail_selection_paysend(self):
        res = evaluate_us_usd_card_order("Pay via Paysend.")
        self.assertEqual(res.recommended_rail, "paysend")

    def test_staffing_mill_penalty(self):
        res = evaluate_us_usd_card_order("Staffing agency recruiter seeking talent.")
        self.assertIn("penalty_staffing_mill", res.reasons)

    def test_valid_score_range(self):
        res = evaluate_us_usd_card_order("Python dev needed, $5000/mo.")
        self.assertTrue(0 <= res.score <= 100)

    def test_async_friendly_boost(self):
        res = evaluate_us_usd_card_order("Async communication, flexible hours.")
        self.assertIn("async_friendly", res.reasons)

    def test_swarm_niche_fit_boost(self):
        res = evaluate_us_usd_card_order("Need an AI LLM RAG agent setup.", swarm_niche_only=False)
        self.assertIn("strong_target_scope", res.reasons)


if __name__ == "__main__":
    unittest.main()
