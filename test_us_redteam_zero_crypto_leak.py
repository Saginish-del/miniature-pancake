import unittest
from us_usd_policy import inspect_us_usd_order
from us_scoring_engine import evaluate_us_usd_card_order

class TestUSRedTeamCryptoLeak(unittest.TestCase):
    def assert_crypto_rejected(self, text):
        verdict = inspect_us_usd_order(text, title="Job")
        self.assertFalse(verdict.allowed, f"Should reject crypto text: {text}")
        self.assertTrue(verdict.crypto_rejected, f"Should flag crypto_rejected: {text}")
        
        score = evaluate_us_usd_card_order(text, title="Job")
        self.assertFalse(score.allowed, f"Scoring engine should reject: {text}")
        self.assertEqual(score.score, 0, f"Scoring engine should return 0: {text}")
        self.assertTrue(score.policy.crypto_rejected)

    def test_disguised_crypto_bounties(self):
        cases = [
            "$500 paid in USDC on Solana",
            "US$1,000 USDT TRC20",
            "200 TON bounty (~$1,000)",
            "Superteam Earn $5,000 USDG",
            "MetaMask wallet payout $800",
            "Web3 token grant + airdrop",
            "crypto only $750",
            "Phantom wallet SOL payout",
            "paid in ETH or BTC equivalent to $2,000",
            "USD payment via Tether",
            "Payout in Tron",
            "Reward in Binance Pay",
            "Token bounty for bug fix",
            "Equity-only role",
            "Send your ETH address for $1000",
            "Solana blockchain bounty $500",
            "BTC salary $3000",
            "LTC payment",
            "USDC stablecoin grant",
            "Web3 career bounty",
            "crypto payment via Lightning Network"
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assert_crypto_rejected(case)

    def test_false_positive_fiat_protection(self):
        # Verify that legitimate USD fiat orders are NOT rejected
        text = "Fintech company hiring remote Python dev, $70/hr USD fiat via Wise, NO crypto, not USDC/USDT"
        verdict = inspect_us_usd_order(text, title="Remote Python Dev")
        self.assertTrue(verdict.allowed, "Legitimate USD/Wise order was wrongly rejected")
        self.assertFalse(verdict.crypto_rejected)

        score = evaluate_us_usd_card_order(text, title="Remote Python Dev")
        self.assertTrue(score.allowed, "Scoring engine rejected legitimate USD order")
        self.assertGreater(score.score, 0, "Legitimate order score should be > 0")

if __name__ == "__main__":
    unittest.main()