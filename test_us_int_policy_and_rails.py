from __future__ import annotations

import unittest

from payment_policy import (
    detect_us_usd_fiat_payment,
    detect_crypto_only_exclusion,
    is_us_usd_card_payable,
    is_crypto_or_kzt_payable,
)
from payment_rails_classifier import (
    classify_us_card_rail,
    classify_payment_rail,
)
from us_usd_policy import (
    inspect_us_usd_order,
    format_us_usd_badge,
)


class TestUSIntPolicyAndRails(unittest.TestCase):

    def test_valid_usd_fiat_payment_basic(self):
        text = "We are looking for a Python engineer. Budget is $5,000 USD paid via Wise."
        is_fiat, signals = detect_us_usd_fiat_payment(text)
        self.assertTrue(is_fiat)
        self.assertIn("5,000 USD", signals)

    def test_valid_usd_fiat_payment_with_budget_hint(self):
        text = "Remote backend developer needed for US startup."
        is_fiat, signals = detect_us_usd_fiat_payment(text, budget_hint="$120/hr USD")
        self.assertTrue(is_fiat)

    def test_crypto_only_exclusion_detects_usdt(self):
        text = "Looking for solidity dev. Compensation is 2000 USDT via Polygon."
        rejected, reason = detect_crypto_only_exclusion(text)
        self.assertTrue(rejected)
        self.assertIn("crypto_only_excluded", reason)

    def test_crypto_only_exclusion_detects_web3_bounty(self):
        text = "Superteam bounty platform project. Reward paid in SOL."
        rejected, reason = detect_crypto_only_exclusion(text, source_key="superteam")
        self.assertTrue(rejected)
        self.assertIn("crypto_only_excluded", reason)

    def test_crypto_fiat_protection_override(self):
        text = "Crypto fintech startup hiring backend dev. Paid in fiat USD via Wise, no crypto or USDT."
        rejected, reason = detect_crypto_only_exclusion(text)
        self.assertFalse(rejected)

    def test_is_us_usd_card_payable_clean_order(self):
        text = "US startup seeking remote contractor. Paid $4,000 USD monthly via Wise or Payoneer."
        allowed, reason = is_us_usd_card_payable(text, title="Python Remote", location="Worldwide")
        self.assertTrue(allowed)
        self.assertEqual(reason, "")

    def test_is_us_usd_card_payable_blocked_by_kyc(self):
        text = "Please apply through Upwork escrow with ID verification and legal entity KYC."
        allowed, reason = is_us_usd_card_payable(text, title="Upwork Job")
        self.assertFalse(allowed)
        self.assertIn("docs_kyc_wall", reason)

    def test_classify_us_card_rail_direct(self):
        text = "Looking for remote engineer in US. Paid $100/hr via Paysend or Visa Direct."
        profile = classify_us_card_rail(text, title="Engineer", estimated_usd=3000)
        self.assertEqual(profile.rail_category, "us_usd_card_direct")
        self.assertFalse(profile.blocked)

    def test_classify_us_card_rail_remittance(self):
        text = "Remote Python role at US company. Monthly salary paid via Wise or Payoneer."
        profile = classify_us_card_rail(text, title="Python Dev", estimated_usd=5000)
        self.assertEqual(profile.rail_category, "us_usd_remittance")
        self.assertFalse(profile.blocked)

    def test_classify_us_card_rail_bank_wire(self):
        text = "US software firm hiring developer. SWIFT wire transfer in USD."
        profile = classify_us_card_rail(text, title="Backend", estimated_usd=10000)
        self.assertEqual(profile.rail_category, "us_usd_bank_wire")
        self.assertFalse(profile.blocked)

    def test_classify_us_card_rail_crypto_blocked(self):
        text = "Web3 protocol looking for Rust dev. Bounty paid in USDC only."
        profile = classify_us_card_rail(text, title="Rust Bounty")
        self.assertEqual(profile.rail_category, "crypto_only_excluded")
        self.assertTrue(profile.blocked)

    def test_classify_us_card_rail_w2_blocked(self):
        text = "US citizens only. W-2 employment with SSN and US bank account required."
        profile = classify_us_card_rail(text, title="US Role")
        self.assertEqual(profile.rail_category, "us_w2_us_only_wall")
        self.assertTrue(profile.blocked)

    def test_inspect_us_usd_order_us_residency_wall(self):
        text = "Must be a US citizen living in California. Green card required."
        verdict = inspect_us_usd_order(text, title="US Job")
        self.assertFalse(verdict.allowed)
        self.assertTrue(verdict.us_residency_w2_rejected)

    def test_inspect_us_usd_order_ssn_w9_wall(self):
        text = "Form W-9 and SSN required for onboarding."
        verdict = inspect_us_usd_order(text, title="Tax Form Job")
        self.assertFalse(verdict.allowed)
        self.assertTrue(verdict.us_residency_w2_rejected)

    def test_inspect_us_usd_order_platform_wall(self):
        text = "Apply on upwork.com or fiverr.com for this project."
        verdict = inspect_us_usd_order(text, title="Upwork Project")
        self.assertFalse(verdict.allowed)
        self.assertIn("us_platform_wall", verdict.reject_reason)

    def test_inspect_us_usd_order_worldwide_eligible(self):
        text = "Remote worldwide engineering role at US startup. Paid $6,000 USD via Wise."
        verdict = inspect_us_usd_order(text, title="Global Remote", location="Worldwide")
        self.assertTrue(verdict.allowed)
        self.assertTrue(verdict.is_worldwide_eligible)
        badge = format_us_usd_badge(verdict)
        self.assertIn("USD→CARD", badge)

    def test_payment_policy_crypto_or_kzt_payable(self):
        text = "Оплата в тг на Kaspi Gold или USDT TRC20."
        payable = is_crypto_or_kzt_payable(text)
        self.assertTrue(payable)

    def test_payment_rails_classifier_general_rail(self):
        text = "Оплата на Kaspi Gold для разработчика."
        profile = classify_payment_rail(text)
        self.assertEqual(profile.rail, "direct_kzt_kaspi")
        self.assertEqual(profile.friction_score, 0)

    def test_negation_handling_no_w2_no_citizenship(self):
        text = "No US citizenship required, no W-2, international contractors welcome. Paid via Wise $4,000 USD."
        verdict = inspect_us_usd_order(text, title="International Welcome")
        self.assertTrue(verdict.allowed)

    def test_empty_and_malformed_inputs(self):
        self.assertFalse(detect_us_usd_fiat_payment("")[0])
        self.assertFalse(detect_crypto_only_exclusion("")[0])
        self.assertFalse(is_us_usd_card_payable("")[0])
        profile = classify_us_card_rail("")
        self.assertFalse(profile.blocked)
        verdict = inspect_us_usd_order("")
        self.assertFalse(verdict.allowed)


if __name__ == "__main__":
    unittest.main()
