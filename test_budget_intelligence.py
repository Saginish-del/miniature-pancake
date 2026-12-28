import unittest
from budget_intelligence import parse_budget_insight, format_budget_badge, BudgetInsight

class TestBudgetIntelligence(unittest.TestCase):
    def test_kzt_parsing(self):
        self.assertEqual(parse_budget_insight("150 000 тенге").currency, "KZT")
        self.assertEqual(parse_budget_insight("200к тг").kzt_estimate, 200_000)
        self.assertEqual(parse_budget_insight("₸ 100000").currency, "KZT")

    def test_rub_usd_crypto(self):
        self.assertEqual(parse_budget_insight("50 000 руб").currency, "RUB")
        self.assertEqual(parse_budget_insight("$500").usd_estimate, 500.0)
        self.assertEqual(parse_budget_insight("1000 USDC").usd_estimate, 1000.0)
        self.assertEqual(parse_budget_insight("100 TON").usd_estimate, 550.0)

    def test_hourly(self):
        insight = parse_budget_insight("$25/hr")
        self.assertTrue(insight.is_hourly)
        self.assertEqual(insight.usd_estimate, 25.0)

    def test_traps(self):
        self.assertEqual(parse_budget_insight("бот в тг").tier, "unknown")

    def test_tiering(self):
        # Micro
        self.assertEqual(parse_budget_insight("$5").tier, "micro")
        # Low
        self.assertEqual(parse_budget_insight("$25").tier, "low")
        # Standard
        self.assertEqual(parse_budget_insight("$100").tier, "standard")
        # High Value
        self.assertEqual(parse_budget_insight("$300").tier, "high_value")
        self.assertEqual(parse_budget_insight("$45/hr").tier, "high_value")

    def test_badge_formatting(self):
        i1 = parse_budget_insight("$300")
        self.assertIn("HIGH VALUE", format_budget_badge(i1))
        i2 = parse_budget_insight("$50")
        self.assertIn("~", format_budget_badge(i2))
        self.assertIn("50", format_budget_badge(i2))
        i3 = parse_budget_insight("$5/hr")
        self.assertIn("$5/hr", format_budget_badge(i3))

if __name__ == '__main__':
    unittest.main()