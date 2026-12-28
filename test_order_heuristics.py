import unittest
from order_heuristics import detect_disguised_hr, classify_order_niche, analyze_order_heuristics

class TestOrderHeuristics(unittest.TestCase):

    def test_hr_detection(self):
        traps = [
            "испытательный срок 3 месяца", "зарплатная вилка от 1000$",
            "отправьте резюме на почту", "гибридный формат работы",
            "аутстафф на проект", "full-time permanent role", "benefits package 401k"
        ]
        for text in traps:
            is_hr, _ = detect_disguised_hr(text)
            self.assertTrue(is_hr, f"Failed to detect HR trap: {text}")
        
        genuine = "нужен телеграм бот, срочно, оплата на Kaspi"
        is_hr, _ = detect_disguised_hr(genuine)
        self.assertFalse(is_hr, "False positive on genuine order")

    def test_niche_classification(self):
        cases = [
            ("audit security owasp", "appsec_audit"),
            ("telegram web app", "mini_app"),
            ("ai agent with openai", "ai_agent"),
            ("n8n workflow automation", "automation_n8n"),
            ("web scraping with selenium", "parser_scraper"),
            ("python aiogram bot", "telegram_bot"),
            ("flutter mobile app", "android_mobile"),
            ("solidity smart contract", "web3_crypto"),
            ("bash script utility", "cli_tool"),
            ("fastapi backend rest api", "backend_api")
        ]
        for text, expected in cases:
            self.assertEqual(classify_order_niche(text), expected)

    def test_analysis_and_bonus(self):
        # Urgent and specific
        text = "Срочно нужен телеграм бот для парсинга. Есть ТЗ. Лист: - пункт1 - пункт2"
        insight = analyze_order_heuristics(text, stack=["python"], budget_usd=600)
        
        self.assertTrue(insight.is_urgent)
        self.assertEqual(insight.niche, "telegram_bot")
        self.assertGreater(insight.quality_bonus, 0, "Should have positive bonus")

    def test_hr_penalty(self):
        text = "Ищем в штат, полный день, отправьте резюме"
        insight = analyze_order_heuristics(text)
        self.assertTrue(insight.is_disguised_hr)
        self.assertEqual(insight.quality_bonus, -30)

    def test_vague_penalty(self):
        # Short and vague
        text = "Сделай это, подробности в лс"
        insight = analyze_order_heuristics(text)
        self.assertLess(insight.quality_bonus, 0)

if __name__ == "__main__":
    unittest.main()