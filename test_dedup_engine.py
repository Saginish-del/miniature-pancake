import unittest
from dedup_engine import (
    compute_shingle_set,
    compute_order_similarity,
    pick_richer_lead,
    deduplicate_leads,
)
from contracts import Lead, SOURCE_TELEGRAM

class TestDedupEngine(unittest.TestCase):
    def test_shingles(self):
        text = "python developer needed for project"
        shingles = compute_shingle_set(text)
        self.assertGreater(len(shingles), 0)
        self.assertIn("python developer needed", shingles)

    def test_similarity(self):
        text_a = "Full-stack Python dev needed for project"
        text_b = "Full-stack Python dev needed for project"
        text_c = "Different task entirely"
        self.assertEqual(compute_order_similarity(text_a, text_b), 1.0)
        self.assertLess(compute_order_similarity(text_a, text_c), 0.3)

    def test_pick_richer_lead(self):
        l1 = Lead(
            chat_id="c1", message_id=1, text="dev needed",
            contact="", budget="не указан", is_crypto_payment=False
        )
        l2 = Lead(
            chat_id="c2", message_id=2, text="dev needed",
            contact="@dev_tg", budget="$1000", is_crypto_payment=True
        )
        result = pick_richer_lead(l1, l2)
        self.assertEqual(result.contact, "@dev_tg")
        self.assertEqual(result.budget, "$1000")
        self.assertTrue(result.is_crypto_payment)

    def test_deduplicate_leads(self):
        l1 = Lead("c1", 1, "Нужен Python разработчик для Telegram бота на aiogram, бюджет 150000 тенге", contact="@a")
        l2 = Lead("c2", 2, "Нужен Python разработчик для Telegram бота на aiogram, бюджет 150000 тенге срочно", contact="@a")
        l3 = Lead("c3", 3, "Нужен дизайнер логотипа для кофейни в Figma", contact="@b")

        leads = [l1, l2, l3]
        unique, removed = deduplicate_leads(leads, threshold=0.65)
        self.assertEqual(len(unique), 2)
        self.assertEqual(removed, 1)

        texts = [l.text for l in unique]
        self.assertTrue(any("aiogram" in t for t in texts))
        self.assertTrue(any("Figma" in t for t in texts))

if __name__ == "__main__":
    unittest.main()