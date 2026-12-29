from __future__ import annotations

import unittest

from us_scoring_engine import evaluate_us_usd_card_order, score_to_dict


class TestUSIntScoringEngine(unittest.TestCase):
    def test_crypto_only_rejected(self):
        text = "We are looking for a Senior React Developer. Paid strictly in USDT or Solana bounty. Superteam bounty platform."
        res = evaluate_us_usd_card_order(text, title="Senior React Dev", source_key="superteam")
        self.assertFalse(res.allowed)
        self.assertEqual(res.score, 0)
        self.assertIn("crypto", res.reject_reason.lower())
        d = score_to_dict(res)
        self.assertFalse(d["allowed"])
        self.assertEqual(d["score"], 0)

    def test_w2_residency_wall_rejected(self):
        text = "Looking for US citizen only. Must reside in USA, W-2 contract only, SSN and W-9 required. No international."
        res = evaluate_us_usd_card_order(text, title="Backend Engineer", location="United States")
        self.assertFalse(res.allowed)
        self.assertEqual(res.score, 0)
        self.assertIn("us_w2_residency_wall", res.reject_reason)

    def test_scam_vetting_rejected(self):
        # Use a string that guarantees a scam flag in a realistic environment
        text = "Wire transfer prohibited. Send your bank details and social security number to our secret telegram @bad_actor for check cashing."
        res = evaluate_us_usd_card_order(text, title="Check Cashing", author="@bad_actor")
        self.assertFalse(res.allowed)
        self.assertEqual(res.score, 0)

    def test_unpaid_equity_trap_rejected(self):
        # Text explicitly mentioning unpaid trap to avoid numeric rate confusion
        text = "Looking for co-founder, unpaid position, no cash, equity only."
        res = evaluate_us_usd_card_order(text, title="Co-founder equity")
        self.assertFalse(res.allowed)
        self.assertEqual(res.score, 0)
        self.assertIn("us_unpaid_trap", res.reject_reason)

    def test_platform_wall_upwork_rejected(self):
        text = "Hire us on Upwork to build our next gen SaaS platform in USD."
        res = evaluate_us_usd_card_order(text, title="SaaS Dev", url="https://upwork.com/jobs/~123")
        self.assertFalse(res.allowed)
        self.assertEqual(res.score, 0)
        self.assertIn("us_platform_wall", res.reject_reason)

    def test_non_usd_cis_rub_rejected(self):
        text = "Ищем разработчика, оплата в рублях на Сбербанк."
        res = evaluate_us_usd_card_order(text, title="Разработчик")
        self.assertFalse(res.allowed)
        self.assertEqual(res.score, 0)
        self.assertTrue("us_non_usd" in res.reject_reason or "us_platform_wall" in res.reject_reason)

    def test_high_score_strong_us_async_founder(self):
        text = (
            "We are a US tech startup based in San Francisco, looking for a senior Python FastAPI developer. "
            "Remote worldwide, async friendly. Budget is $120/hr paid via Wise or Paysend. "
            "Contact founder@techstartup.us directly."
        )
        res = evaluate_us_usd_card_order(
            text,
            title="Senior Python FastAPI",
            company="TechStartup Inc",
            budget_hint="$120/hr",
            tags=["python", "fastapi"],
        )
        self.assertTrue(res.allowed)
        self.assertGreaterEqual(res.score, 75)
        self.assertIsNotNone(res.estimated_net_usd)

    def test_staffing_mill_penalty(self):
        text = ("Global staffing agency hiring 500+ React developers. US client, $50/hr paid via Wise.")
        res = evaluate_us_usd_card_order(
            text,
            title="React Dev",
            company="Global Staffing Solutions Corp",
        )
        self.assertTrue(res.allowed)
        self.assertIn("penalty_staffing_mill", res.reasons)

    def test_lowball_rate_penalty(self):
        text = "US client needs developer. Budget is $5/hr paid via Wise."
        res = evaluate_us_usd_card_order(
            text,
            title="Python Dev",
            budget_hint="$5/hr",
        )
        self.assertTrue(res.allowed)
        self.assertIn("penalty_lowball_rate", res.reasons)

    def test_below_min_hourly_penalty(self):
        text = "US client needs dev. Budget is $18/hr paid via Wise."
        res = evaluate_us_usd_card_order(
            text,
            title="Dev",
            budget_hint="$18/hr",
            min_hourly_usd=20.0,
        )
        self.assertTrue(res.allowed)
        self.assertTrue(any("lowball" in r or "below_min_hourly" in r for r in res.reasons))

    def test_below_min_fixed_penalty(self):
        text = "US client needs quick fix. Fixed budget $100 paid via Wise."
        res = evaluate_us_usd_card_order(
            text,
            title="Fix",
            budget_hint="$100 fixed",
            min_fixed_usd=150.0,
        )
        self.assertTrue(res.allowed)
        self.assertTrue(any("lowball" in r or "below_min_fixed" in r for r in res.reasons))

    def test_strict_night_shift_penalty(self):
        async_res = evaluate_us_usd_card_order(
            "US startup hiring async worldwide contractor, $60/hr via Wise.",
            title="Async Dev",
            budget_hint="$60/hr",
        )
        night_res = evaluate_us_usd_card_order(
            "US client requires must work 9-5 PST live hours strictly, $60/hr via Wise.",
            title="PST Dev",
            location="San Francisco, CA",
            budget_hint="$60/hr",
        )
        self.assertTrue(night_res.allowed)
        self.assertLess(night_res.score, async_res.score)

    def test_estimated_net_usd_and_kzt(self):
        text = "US startup looking for backend. $5,000 fixed project, paid via Paysend."
        res = evaluate_us_usd_card_order(
            text,
            title="Backend",
            budget_hint="$5,000",
            usd_kzt_rate=500.0,
        )
        self.assertTrue(res.allowed)
        self.assertIsNotNone(res.estimated_net_usd)
        self.assertEqual(res.estimated_net_kzt, round(res.estimated_net_usd * 500.0, 0))

    def test_score_to_dict_serialization(self):
        text = "US client looking for React developer. $50/hr via Wise."
        res = evaluate_us_usd_card_order(text, title="React Dev", tags=["react"])
        d = score_to_dict(res)
        self.assertIsInstance(d, dict)
        self.assertIn("allowed", d)

    def test_card_rails_preference(self):
        text = "US client looking for Go developer. Paid via Paysend or Wise. $75/hr."
        res = evaluate_us_usd_card_order(
            text,
            title="Go Backend",
            budget_hint="$75/hr",
        )
        self.assertTrue(res.allowed)
        self.assertIn(res.recommended_rail, ("paysend", "wise"))

    def test_worldwide_eligible_bonus(self):
        text = "US company hiring remote developers worldwide. $90/hr paid via Wise."
        res = evaluate_us_usd_card_order(
            text,
            title="Remote Dev",
            budget_hint="$90/hr",
        )
        self.assertTrue(res.allowed)
        self.assertIn("worldwide_eligible", res.reasons)

    def test_direct_contact_bonus(self):
        text = "US startup looking for engineer. Email us at help@generic.com. $80/hr via Wise."
        res = evaluate_us_usd_card_order(
            text,
            title="Engineer",
            budget_hint="$80/hr",
        )
        self.assertTrue(res.allowed)
        self.assertIn("direct_contact", res.reasons)

    def test_scope_keywords_bonus(self):
        text = "US client needs Python and FastAPI. $100/hr via Wise."
        res = evaluate_us_usd_card_order(
            text,
            title="Backend Dev",
            budget_hint="$100/hr",
            tags=["python", "fastapi"],
        )
        self.assertTrue(res.allowed)
        self.assertIn("strong_target_scope", res.reasons)

    def test_trusted_direct_client_bonus(self):
        text = "YC backed startup looking for dev. $110/hr via Wise. Contact founder@startup.com"
        res = evaluate_us_usd_card_order(
            text,
            title="Dev",
            company="YCStartup",
            budget_hint="$110/hr",
        )
        self.assertTrue(res.allowed)
        self.assertIn("direct_founder_or_corp_contact", res.reasons)

    def test_missing_explicit_usd_when_required(self):
        text = "Looking for software engineer for our project."
        res = evaluate_us_usd_card_order(
            text,
            title="Software Engineer",
            require_explicit_usd=True,
        )
        self.assertFalse(res.allowed)
        self.assertEqual(res.score, 0)
        self.assertIn("missing_explicit_usd_fiat", res.reject_reason)

    def test_edge_case_empty_input(self):
        # Empty input results in no USD signal and potential policy rejection
        res = evaluate_us_usd_card_order("", require_explicit_usd=True)
        self.assertFalse(res.allowed)
        self.assertEqual(res.score, 0)


if __name__ == "__main__":
    unittest.main()
