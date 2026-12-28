from __future__ import annotations

import unittest

from contracts import Lead, SOURCE_GITHUB, SOURCE_SUPERTEAM, SOURCE_REDDIT
from reply_composer import compose_smart_reply, sanitize_reply, MAX_REPLY_LEN


class TestReplyComposer(unittest.TestCase):
    def test_sanitize_reply_basic(self) -> None:
        raw = '   "Hello, world!«»`“”‘’"   '
        cleaned = sanitize_reply(raw, 50)
        self.assertNotIn('"', cleaned)
        self.assertNotIn('«', cleaned)
        self.assertEqual(cleaned, "Hello, world!")

    def test_sanitize_reply_length_cap(self) -> None:
        long_text = "This is a very long sentence that exceeds the maximum allowed length limit easily and needs truncation."
        cleaned = sanitize_reply(long_text, 30)
        self.assertLessEqual(len(cleaned), 30)
        self.assertTrue(cleaned.endswith("…"))

    def test_ru_kzt_lead(self) -> None:
        lead = Lead(
            chat_id="itmankz",
            message_id=1,
            text="Нужен бот на aiogram с оплатой через kaspi. Бюджет 50000 тг.",
            language="ru",
            is_kzt_payment=True,
        )
        reply = compose_smart_reply(lead)
        self.assertLessEqual(len(reply), MAX_REPLY_LEN)
        self.assertTrue(reply.startswith("Привет!"))
        self.assertIn("Kaspi", reply)
        self.assertNotIn('"', reply)

    def test_ru_crypto_lead(self) -> None:
        lead = Lead(
            chat_id="zakazy_it",
            message_id=2,
            text="Ищем разработчика для Mini App в Telegram. Оплата в USDT.",
            language="ru",
            is_crypto_payment=True,
        )
        reply = compose_smart_reply(lead)
        self.assertLessEqual(len(reply), MAX_REPLY_LEN)
        self.assertTrue(reply.startswith("Привет!"))
        self.assertIn("USDT", reply)
        self.assertNotIn('"', reply)

    def test_en_github_bounty(self) -> None:
        lead = Lead(
            chat_id="github:org/repo",
            message_id=3,
            text="Fix bug in python backend api and add test",
            language="en",
            source_type=SOURCE_GITHUB,
        )
        reply = compose_smart_reply(lead)
        self.assertLessEqual(len(reply), MAX_REPLY_LEN)
        self.assertTrue(reply.startswith("Hi!"))
        self.assertIn("PR", reply)
        self.assertNotIn('"', reply)

    def test_en_superteam_earn(self) -> None:
        lead = Lead(
            chat_id="superteam:bounty",
            message_id=4,
            text="Solana smart contract audit and UI integration",
            language="en",
            source_type=SOURCE_SUPERTEAM,
        )
        reply = compose_smart_reply(lead)
        self.assertLessEqual(len(reply), MAX_REPLY_LEN)
        self.assertTrue(reply.startswith("Hi!"))
        self.assertIn("demo", reply)
        self.assertNotIn('"', reply)

    def test_en_reddit_lead(self) -> None:
        lead = Lead(
            chat_id="reddit:forhire",
            message_id=5,
            text="[For Hire] Looking for python scraper developer",
            language="en",
            source_type=SOURCE_REDDIT,
        )
        reply = compose_smart_reply(lead)
        self.assertLessEqual(len(reply), MAX_REPLY_LEN)
        self.assertTrue(reply.startswith("Hi!"))
        self.assertIn("scrapers", reply)
        self.assertNotIn('"', reply)


if __name__ == "__main__":
    unittest.main()
