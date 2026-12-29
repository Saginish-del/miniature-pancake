"""Unit tests for the v2 zero-token prefilter pipeline in llm_filter.prefilter_post."""

from __future__ import annotations

import unittest

from contracts import SOURCE_SUPERTEAM, SOURCE_TELEGRAM
from llm_filter import LLMPostFilter, prefilter_post


class TestPrefilterV2Pipeline(unittest.TestCase):
    """Verify non-dev noise, scams, and genuine dev orders at 0 LLM tokens."""

    def test_non_dev_noise_rejected(self) -> None:
        cases = [
            ("КОМАНДАҒА SMM керек, 300 000 тг", SOURCE_TELEGRAM, "non_dev:"),
            ("Видеомонтажёр для YouTube-канала", SOURCE_TELEGRAM, "non_dev:"),
            ("Таргетолог для рекламы в Facebook и Instagram", SOURCE_TELEGRAM, "non_dev:"),
            ("СРОЧНО ИЩУ ГОТОВЫЙ ОТДЕЛ ПРОДАЖ", SOURCE_TELEGRAM, "non_dev:"),
            ("🔥 Свежие заказы с бюджетом · 13:00", SOURCE_TELEGRAM, "non_dev:editorial_news_or_digest"),
            ("Superteam UK Internships with Startups", SOURCE_SUPERTEAM, "stop_word:corporate_non_dev_role"),
        ]
        for text, source_type, expected_prefix in cases:
            with self.subTest(text=text, source_type=source_type):
                ok, reason = prefilter_post(text, source_type=source_type)
                self.assertFalse(ok, f"Expected rejection for {text!r}, got ({ok}, {reason!r})")
                self.assertTrue(
                    reason.startswith(expected_prefix),
                    f"Expected reason starting with {expected_prefix!r} for {text!r}, got {reason!r}",
                )

    def test_high_risk_scams_rejected_by_scam_guard(self) -> None:
        cases = [
            (
                "Требуется страховой взнос за доступ к заказу на разработку бота",
                "scam_guard:upfront_fee_scam",
            ),
            (
                "Connect wallet to claim airdrop and verify wallet with seed",
                "scam_guard:wallet_drainer_phish",
            ),
            (
                "Нужен стиллер и криптодрейнер на Python",
                "scam_guard:fake_carding_illegal",
            ),
        ]
        for text, expected_reason in cases:
            with self.subTest(text=text):
                ok, reason = prefilter_post(text)
                self.assertFalse(ok, f"Expected scam rejection for {text!r}, got ({ok}, {reason!r})")
                self.assertEqual(reason, expected_reason)

    def test_real_dev_orders_pass(self) -> None:
        cases = [
            "Нужен Telegram-бот на Python aiogram для отдела продаж, 200 000 тенге на Kaspi без ИП",
            "Скрипт парсинга карточек Wildberries на Playwright + FastAPI, 250 USDT",
            "MultiHopper Build & Route Challenge 5000 USDC",
            "TON Tolk Compiler MCP Server 100 TON",
        ]
        for text in cases:
            with self.subTest(text=text):
                ok, reason = prefilter_post(text)
                self.assertTrue(ok, f"Expected dev order to pass for {text!r}, got ({ok}, {reason!r})")
                self.assertEqual(reason, "ok")

    def test_rejected_posts_consume_zero_llm_tokens(self) -> None:
        flt = LLMPostFilter(enabled=True)
        rejected_samples = [
            ("КОМАНДАҒА SMM керек, 300 000 тг", SOURCE_TELEGRAM, "non_dev:"),
            ("🔥 Свежие заказы с бюджетом · 13:00", SOURCE_TELEGRAM, "non_dev:"),
            ("Superteam UK Internships with Startups", SOURCE_SUPERTEAM, "stop_word:"),
            ("Нужен стиллер и криптодрейнер на Python", SOURCE_TELEGRAM, "scam_guard:"),
        ]
        for text, source_type, expected_prefix in rejected_samples:
            with self.subTest(text=text):
                result = flt.analyze_post(text, source_type=source_type)
                self.assertFalse(result.is_order)
                self.assertTrue(result.rejected_by_prefilter)
                self.assertFalse(result.used_llm)
                self.assertEqual(result.estimated_tokens, 0)
                self.assertTrue(result.reason.startswith(expected_prefix))


if __name__ == "__main__":
    unittest.main()
