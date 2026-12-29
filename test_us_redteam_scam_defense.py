"""Adversarial red-team test suite for us_client_vetting and us_scoring_engine."""

from __future__ import annotations

import unittest

from us_client_vetting import vet_us_client, USClientVetReport
from us_scoring_engine import evaluate_us_usd_card_order, score_to_dict


class TestUSRedTeamScamDefense(unittest.TestCase):

    def test_fake_check_equipment_basic(self) -> None:
        text = "We will mail you a cashier's check for $3,000 to buy a MacBook and office equipment from our approved vendor."
        report = vet_us_client(text, title="Remote Data Entry Clerk")
        self.assertTrue(report.is_scam)
        self.assertEqual(report.verdict, "hard_block_scam")
        self.assertIn("fake_check_equipment", report.scam_flags)

    def test_fake_check_mobile_deposit(self) -> None:
        text = "Mobile deposit check for equipment purchase and home office hardware setup."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertIn("fake_check_equipment", report.scam_flags)

    def test_upfront_registration_fee(self) -> None:
        text = "Please send a $49 refundable registration and background check fee to unlock your payout."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertEqual(report.verdict, "hard_block_scam")
        self.assertIn("upfront_fee_scam", report.scam_flags)

    def test_upfront_onboarding_deposit(self) -> None:
        text = "Security deposit is required before you can start, onboard, and withdraw your first weekly salary."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertIn("upfront_fee_scam", report.scam_flags)

    def test_fake_hr_telegram_messenger(self) -> None:
        text = "Message our hiring manager on Telegram for an instant text-only interview and data entry job."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertEqual(report.verdict, "hard_block_scam")
        self.assertIn("fake_hr_messenger_scam", report.scam_flags)

    def test_fake_hr_whatsapp_data_entry(self) -> None:
        text = "Data entry job paying $75/hr. Contact via WhatsApp to complete immediate onboarding and chat interview."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertIn("fake_hr_messenger_scam", report.scam_flags)

    def test_malicious_repo_drainer_metamask(self) -> None:
        text = "Run our npm test repository and connect your MetaMask wallet or paste your seed phrase to verify developer status."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertEqual(report.verdict, "hard_block_scam")
        self.assertIn("malicious_repo_drainer", report.scam_flags)

    def test_malicious_repo_drainer_phantom(self) -> None:
        text = "Execute this python script in the assessment codebase. Phantom wallet and private key required."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertIn("malicious_repo_drainer", report.scam_flags)

    def test_account_rental_upwork(self) -> None:
        text = "Looking to rent your Upwork account profile for a 20% partnership split."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertEqual(report.verdict, "hard_block_scam")
        self.assertIn("account_rental_farming", report.scam_flags)

    def test_account_rental_ssn(self) -> None:
        text = "Share your US identity and SSN to create a verified Upwork freelancer account."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertIn("account_rental_farming", report.scam_flags)

    def test_staffing_mill_robert_half(self) -> None:
        text = "Robert Half technology staffing agency has an opening for a senior python software engineer."
        report = vet_us_client(text)
        self.assertTrue(report.is_staffing_mill)
        self.assertFalse(report.is_scam)
        self.assertEqual(report.verdict, "caution_agency")

    def test_staffing_mill_tek_systems(self) -> None:
        text = "TekSystems and CyberCoders recruiting firm seeking fullstack developers for US clients."
        report = vet_us_client(text)
        self.assertTrue(report.is_staffing_mill)
        self.assertEqual(report.verdict, "caution_agency")

    def test_unpaid_equity_only_trap(self) -> None:
        text = "Startup looking for senior fullstack python developer. No salary, just share of future revenue."
        score = evaluate_us_usd_card_order(
            text,
            title="Senior Python Developer",
            url="https://github.com/startup/repo",
        )
        self.assertFalse(score.allowed)
        self.assertEqual(score.score, 0)
        self.assertTrue(score.reject_reason in ("us_unpaid_trap", "us_crypto_excluded: Equity-only"))

    def test_scoring_engine_hard_block_scam(self) -> None:
        text = "We will mail you a check for $5,000 to buy equipment from our vendor. Send deposit."
        score = evaluate_us_usd_card_order(text, title="Remote Job", url="https://company.com")
        self.assertFalse(score.allowed)
        self.assertEqual(score.score, 0)
        self.assertIn("us_scam_blocked", score.reject_reason)

    def test_scoring_engine_staffing_mill_penalty(self) -> None:
        text = "Robert Half staffing agency is hiring a Python engineer. Pay $65/hr via Wise."
        score = evaluate_us_usd_card_order(text, title="Python Engineer", url="https://roberthalf.com")
        self.assertIn("penalty_staffing_mill", score.reasons)
        self.assertTrue(score.vetting.is_staffing_mill)

    def test_scoring_engine_trusted_direct(self) -> None:
        text = "We are hiring a Senior Python and FastAPI developer for our US SaaS startup. Direct hire, no agencies. Pay $80/hr via Wise or Stripe. Contact team@startup.ai"
        score = evaluate_us_usd_card_order(
            text,
            title="Senior Python FastAPI Developer",
            url="https://startup.ai",
            company="Startup AI",
        )
        self.assertTrue(score.allowed)
        self.assertGreaterEqual(score.score, 60)
        self.assertEqual(score.vetting.verdict, "trusted_direct")

    def test_negated_scam_phrase(self) -> None:
        text = "We have zero tolerance for upfront fees and never require any equipment purchase checks."
        report = vet_us_client(text)
        self.assertFalse(report.is_scam)
        self.assertEqual(len(report.scam_flags), 0)

    def test_empty_or_malformed_input(self) -> None:
        report = vet_us_client("")
        self.assertEqual(report.trust_score, 40)
        self.assertEqual(report.verdict, "caution_agency")
        self.assertFalse(report.is_scam)

    def test_scoring_engine_lowball_rate_penalty(self) -> None:
        text = "Looking for fullstack developer. Pay $8/hr via PayPal. Python and React."
        score = evaluate_us_usd_card_order(text, title="Developer", url="https://example.com")
        self.assertIn("penalty_lowball_rate", score.reasons)

    def test_scoring_engine_json_safe_summary(self) -> None:
        text = "Looking for Python developer, $70/hr via Wise. Direct client team@company.com"
        score = evaluate_us_usd_card_order(text, title="Python Developer", url="https://company.com")
        d = score_to_dict(score)
        self.assertIsInstance(d, dict)
        self.assertIn("allowed", d)
        self.assertIn("score", d)
        self.assertIn("vetting", d)


if __name__ == "__main__":
    unittest.main()