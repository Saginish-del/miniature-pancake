from __future__ import annotations

import unittest

from bot_ui_helpers import (
    format_filters_message,
    build_filters_keyboard,
    parse_filter_callback,
    format_payment_badges,
)
from contracts import Lead


class TestBotUIHelpers(unittest.TestCase):

    def test_format_filters_message(self):
        msg = format_filters_message(
            min_score=80,
            min_budget_usd=50.0,
            min_hourly_usd=20.0,
            crypto_only_external=True,
            no_legal_docs_only=False,
            auto_draft_enabled=True,
        )
        self.assertIn("Настройки фильтров радара", msg)
        self.assertIn("80/100", msg)
        self.assertIn("$50", msg)
        self.assertIn("ВЫКЛ ❌", msg)
        self.assertIn("ВКЛ ✅", msg)

    def test_build_filters_keyboard(self):
        kb = build_filters_keyboard(
            min_score=75,
            min_budget_usd=30.0,
            crypto_only_external=False,
            no_legal_docs_only=True,
        )
        self.assertTrue(kb.inline_keyboard)
        callbacks = [
            btn.callback_data
            for row in kb.inline_keyboard
            for btn in row
        ]
        self.assertIn("flt:nodocs:toggle", callbacks)
        self.assertIn("flt:crypto:toggle", callbacks)
        self.assertIn("flt:score:+5", callbacks)
        self.assertIn("flt:budget:+10", callbacks)

    def test_parse_filter_callback_valid(self):
        self.assertEqual(parse_filter_callback("flt:nodocs:toggle"), ("nodocs", "toggle"))
        self.assertEqual(parse_filter_callback("flt:crypto:toggle"), ("crypto", "toggle"))
        self.assertEqual(parse_filter_callback("flt:score:+5"), ("score", "+5"))
        self.assertEqual(parse_filter_callback("flt:budget:+10"), ("budget", "+10"))

    def test_parse_filter_callback_invalid(self):
        self.assertIsNone(parse_filter_callback(None))
        self.assertIsNone(parse_filter_callback(""))
        self.assertIsNone(parse_filter_callback("invalid:format"))
        self.assertIsNone(parse_filter_callback("flt:unknown:toggle"))
        self.assertIsNone(parse_filter_callback("flt:nodocs:invalidop"))

    def test_format_payment_badges_invariants(self):
        lead_kzt = Lead(
            chat_id="itmankz",
            message_id=1,
            text="test lead",
            is_kzt_payment=True,
            is_crypto_payment=False,
        )
        badges = format_payment_badges(lead_kzt)
        self.assertTrue(badges)
        self.assertIn("🔥 ПРИОРИТЕТ | #оплата_тг", badges[0])

        lead_crypto = Lead(
            chat_id="itmankz",
            message_id=2,
            text="test lead crypto",
            is_kzt_payment=False,
            is_crypto_payment=True,
            payment_methods=["USDT", "BTC"],
        )
        badges_c = format_payment_badges(lead_crypto)
        self.assertTrue(badges_c)
        self.assertFalse(any("оплата_тг" in b for b in badges_c))
        self.assertIn("🪙 CRYPTO", badges_c[0])

        lead_both = Lead(
            chat_id="itmankz",
            message_id=3,
            text="both",
            is_kzt_payment=True,
            is_crypto_payment=True,
        )
        badges_b = format_payment_badges(lead_both)
        self.assertEqual(len(badges_b), 2)
        self.assertIn("🔥 ПРИОРИТЕТ | #оплата_тг", badges_b[0])
        self.assertIn("🪙 CRYPTO", badges_b[1])


if __name__ == "__main__":
    unittest.main()
