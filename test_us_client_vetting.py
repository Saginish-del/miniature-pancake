import unittest
from us_client_vetting import vet_us_client, USClientVetReport

class TestUSClientVetting(unittest.TestCase):
    def test_empty_input(self):
        report = vet_us_client("")
        self.assertEqual(report.trust_score, 40)
        self.assertEqual(report.verdict, "caution_agency")
        self.assertFalse(report.is_scam)

    def test_fake_check_equipment_scam(self):
        text = "We will send you an e-check to purchase your macbook and equipment from our approved vendor."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertIn("fake_check_equipment", report.scam_flags)
        self.assertEqual(report.verdict, "hard_block_scam")

    def test_upfront_fee_scam(self):
        text = "Please pay a refundable security deposit of $100 for background check before onboarding."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertIn("upfront_fee_scam", report.scam_flags)

    def test_fake_hr_messenger_scam(self):
        text = "Contact our hiring manager on telegram for text-only interview and instant $45/hr data entry job."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertIn("fake_hr_messenger_scam", report.scam_flags)

    def test_malicious_repo_drainer(self):
        text = "Run our npm test repo and connect your metamask wallet or paste your private key."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertIn("malicious_repo_drainer", report.scam_flags)

    def test_account_rental_scam(self):
        text = "Looking to rent your Upwork account or share your U.S. profile for 10% commission."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertIn("account_rental_farming", report.scam_flags)

    def test_staffing_mill_robert_half(self):
        text = "Robert Half is looking for a Python developer for a client."
        report = vet_us_client(text)
        self.assertTrue(report.is_staffing_mill)
        self.assertEqual(report.verdict, "caution_agency")
        self.assertFalse(report.is_scam)

    def test_staffing_mill_teksystems(self):
        text = "TekSystems has an opening for a Java engineer."
        report = vet_us_client(text)
        self.assertTrue(report.is_staffing_mill)
        self.assertEqual(report.verdict, "caution_agency")

    def test_staffing_mill_cybercoders(self):
        text = "CyberCoders is hiring a remote software engineer."
        report = vet_us_client(text)
        self.assertTrue(report.is_staffing_mill)

    def test_trusted_direct_yc_founder(self):
        text = "We are a YC W23 backed startup seeking a senior Python and FastAPI engineer. Direct hire, no agencies. Payout via Wise or Stripe. Contact us at founders@mystartup.ai."
        report = vet_us_client(text, author="Alice", company="MyStartup", contact="founders@mystartup.ai")
        self.assertFalse(report.is_scam)
        self.assertFalse(report.is_staffing_mill)
        self.assertEqual(report.verdict, "trusted_direct")
        self.assertIn("yc_or_founder_direct", report.positive_signals)
        self.assertIn("company_domain_email", report.positive_signals)
        self.assertIn("clear_technical_scope", report.positive_signals)

    def test_negation_fake_check(self):
        text = "We never send e-check or require you to purchase equipment from our vendor."
        report = vet_us_client(text)
        self.assertNotIn("fake_check_equipment", report.scam_flags)

    def test_negation_upfront_fee(self):
        text = "There is zero tolerance for upfront fee or registration deposit."
        report = vet_us_client(text)
        self.assertNotIn("upfront_fee_scam", report.scam_flags)

    def test_free_email_no_company(self):
        text = "Looking for someone to build a website. Email me at scammer123@gmail.com."
        report = vet_us_client(text)
        self.assertIn("free_email_no_company_context", report.scam_flags)

    def test_corporate_email_signal(self):
        text = "Hello from engineering team contact@acmecorp.io"
        report = vet_us_client(text)
        self.assertIn("company_domain_email", report.positive_signals)

    def test_github_or_company_url_signal(self):
        text = "Check out our repo at https://github.com/myorg/project and website https://acme.ai"
        report = vet_us_client(text)
        self.assertIn("company_or_github_url", report.positive_signals)

    def test_realistic_usd_range_signal(self):
        text = "We are offering $80 - $120 / hr for this role."
        report = vet_us_client(text)
        self.assertIn("realistic_usd_range", report.positive_signals)

    def test_safe_payout_terms_signal(self):
        text = "Payment via Wise, Payoneer, or direct USD invoice with net 30 terms."
        report = vet_us_client(text)
        self.assertIn("safe_payout_or_milestone_terms", report.positive_signals)

    def test_multiple_scam_flags(self):
        text = "Pay a registration fee of $50 and contact our HR on telegram for the position."
        report = vet_us_client(text)
        self.assertTrue(report.is_scam)
        self.assertGreaterEqual(len(report.scam_flags), 2)
        self.assertEqual(report.verdict, "hard_block_scam")

    def test_bounded_normalization_edge(self):
        long_text = "Python developer " * 1000
        report = vet_us_client(long_text, title="Job", company="TestCo")
        self.assertIsInstance(report, USClientVetReport)

if __name__ == "__main__":
    unittest.main()
