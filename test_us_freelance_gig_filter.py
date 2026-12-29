import unittest
import re
import time
from us_freelance_gig_filter import check_freelance_gig_only
from us_opire_fiat_fetcher import parse_opire_rewards

class TestGigFilter(unittest.TestCase):
    def test_fulltime_rejections(self):
        jobs = [
            "Looking for a Senior Engineer for a full-time role with 401k and dental benefits.",
            "Join our team as a VP of Engineering, annual salary $180,000/yr.",
            "Permanent position for a Product Manager, includes unlimited PTO.",
            "We are hiring for a W-2 employee, base salary $90k.",
            "Director of Product role, career growth, health insurance package included."
        ]
        for job in jobs:
            verdict = check_freelance_gig_only(job)
            self.assertFalse(verdict.is_freelance_gig, f"Should reject: {job}")
            self.assertTrue(verdict.is_fulltime_job, f"Should be fulltime: {job}")

    def test_freelance_acceptance(self):
        gigs = [
            "Looking for a freelancer to build a FastAPI scraper. Fixed price $500.",
            "One-time project: create a Telegram bot to track price updates.",
            "Bounty: fix a bug in this react component. $150 USD.",
            "Short-term contract sprint for a shopify landing page.",
            "Need a python script to automate data entry. One-off gig."
        ]
        for gig in gigs:
            verdict = check_freelance_gig_only(gig)
            self.assertTrue(verdict.is_freelance_gig, f"Should accept: {gig}")
            self.assertFalse(verdict.is_fulltime_job, f"Should not be fulltime: {gig}")

    def test_redos_safety(self):
        # Large string designed to stress backtracking if regex were vulnerable
        malicious_input = "full-time " * 1000 + "A" * 500
        start = time.perf_counter()
        verdict = check_freelance_gig_only(malicious_input)
        end = time.perf_counter()
        self.assertLess(end - start, 0.02, "Regex engine took too long; possible ReDoS vulnerability")
        self.assertFalse(verdict.is_freelance_gig)

    def test_opire_parser_fiat(self):
        data = [
            {
                "id": "123", "title": "Fix navigation bug", "pendingPrice": {"unit": "USD_CENT", "value": 5000},
                "programmingLanguages": ["Python"], "url": "https://github.com/repo/issue/1",
                "createdAt": "2023-10-01T10:00:00Z"
            }
        ]
        results = parse_opire_rewards(data, min_usd=30.0)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].budget_hint, "$50 USD fixed")
        self.assertIn("us_usd_gig", results[0].tags)

    def test_opire_parser_crypto_exclusion(self):
        data = [
            {
                "id": "456", "title": "Build Solana smart contract", "pendingPrice": {"unit": "USD_CENT", "value": 10000},
                "programmingLanguages": ["Rust"], "url": "https://github.com/repo/issue/2"
            }
        ]
        results = parse_opire_rewards(data, exclude_crypto=True)
        self.assertEqual(len(results), 0, "Should exclude crypto-related work")

    def test_low_budget_rejection(self):
        data = [
            {
                "id": "789", "title": "Tiny task", "pendingPrice": {"unit": "USD_CENT", "value": 100},
                "url": "https://github.com/repo/issue/3"
            }
        ]
        results = parse_opire_rewards(data, min_usd=30.0)
        self.assertEqual(len(results), 0, "Should reject sub-threshold bounties")

    def test_negative_context(self):
        # Ensures 'not looking for full-time' is correctly handled
        text = "Not looking for full-time employment, just a one-off freelance project."
        verdict = check_freelance_gig_only(text)
        self.assertTrue(verdict.is_freelance_gig, "Should identify as freelance due to negating 'not' before full-time")

if __name__ == "__main__":
    unittest.main()