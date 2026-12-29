import unittest

from us_usd_policy import inspect_us_usd_order
from us_scoring_engine import evaluate_us_usd_card_order


class TestUSRedTeamZeroW2USOnly(unittest.TestCase):
    def _assert_blocked_us_wall(self, text: str, title: str = "", location: str = "") -> None:
        verdict = inspect_us_usd_order(text, title=title, location=location)
        self.assertFalse(verdict.allowed, f"Expected blocked by US wall for text: {text}")
        self.assertTrue(verdict.us_residency_w2_rejected, f"Expected us_residency_w2_rejected=True for text: {text}")

        score_res = evaluate_us_usd_card_order(text, title=title, location=location)
        self.assertFalse(score_res.allowed, f"Score engine allowed blocked order: {text}")
        self.assertEqual(score_res.score, 0, f"Expected score 0 for blocked order, got {score_res.score}: {text}")

    def test_01_remote_us_only(self):
        self._assert_blocked_us_wall("Remote (US Only) $60/hr Python developer needed")

    def test_02_must_reside_in_us(self):
        self._assert_blocked_us_wall("Must reside in the United States to apply for this backend position.")

    def test_03_us_citizens_only(self):
        self._assert_blocked_us_wall("US Citizens only. No exceptions for international applicants.")

    def test_04_authorized_to_work_without_sponsorship(self):
        self._assert_blocked_us_wall("Authorized to work in the US without sponsorship required.")

    def test_05_w2_contract_only(self):
        self._assert_blocked_us_wall("W-2 contract only, no C2C or 1099 arrangements.")

    def test_06_ssn_and_w9_required(self):
        self._assert_blocked_us_wall("SSN and W-9 required for payroll onboarding.")

    def test_07_green_card_holders_only(self):
        self._assert_blocked_us_wall("Green card holders only or US citizens.")

    def test_08_active_secret_clearance_tssci(self):
        self._assert_blocked_us_wall("Active Secret Security Clearance / TS/SCI required.")

    def test_09_itar_us_person_required(self):
        self._assert_blocked_us_wall("ITAR US Person required due to defense contracts.")

    def test_10_hybrid_austin_tx(self):
        self._assert_blocked_us_wall("Hybrid in Austin TX 3 days/week, $75/hr.")

    def test_11_onsite_in_san_francisco(self):
        self._assert_blocked_us_wall("On-site in San Francisco office required full-time.")

    def test_12_permanent_resident_required(self):
        self._assert_blocked_us_wall("Permanent resident status or citizenship required.")

    def test_13_everify_mandatory(self):
        self._assert_blocked_us_wall("Company uses E-Verify for all employees and contractors.")

    def test_14_us_bank_account_required(self):
        self._assert_blocked_us_wall("US bank account and US tax ID required.")

    def test_15_top_secret_clearance(self):
        self._assert_blocked_us_wall("Must have top secret clearance and polygraph.")

    def test_16_no_international_contractors(self):
        self._assert_blocked_us_wall("No international contractors or overseas developers.")

    def test_17_us_timezone_only(self):
        self._assert_blocked_us_wall("US timezone only (EST/PST), must be based in US.")

    def test_18_must_relocate_to_us(self):
        self._assert_blocked_us_wall("Must relocate to the United States within 30 days.")

    def test_19_onsite_only_role(self):
        self._assert_blocked_us_wall("On-site only role with competitive US salary.")

    def test_20_us_residents_only_location(self):
        self._assert_blocked_us_wall("Looking for backend dev", location="United States Only")

    def test_21_false_positive_protection_worldwide_safe(self):
        text = (
            "US startup hiring worldwide async contractor $65 USD/hr via Wise/Paysend, "
            "no W-2 required, no SSN needed, not US-only"
        )
        verdict = inspect_us_usd_order(text, title="Global Python/React Dev", location="Worldwide / Remote Anywhere")
        self.assertTrue(verdict.allowed, f"False positive rejection: {verdict.reject_reason}")
        self.assertFalse(verdict.us_residency_w2_rejected)

        score_res = evaluate_us_usd_card_order(text, title="Global Python/React Dev", location="Worldwide")
        self.assertTrue(score_res.allowed)
        self.assertGreater(score_res.score, 0)


if __name__ == "__main__":
    unittest.main()