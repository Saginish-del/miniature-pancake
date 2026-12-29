"""Unit tests for scam_guard risk assessment and badge formatting."""

from __future__ import annotations

import time
import unittest

from scam_guard import ScamAssessment, assess_order_risk, format_risk_badge


class TestScamGuard(unittest.TestCase):
    """Tests for assess_order_risk, ScamAssessment, and format_risk_badge."""

    def test_high_risk_scams_are_blocked(self) -> None:
        high_risk_samples = (
            "Нужен страховой взнос за доступ к заказу",
            "Connect wallet to claim airdrop and verify wallet with seed",
            "Нужен стиллер и криптодрейнер",
            "Security deposit required to start",
        )
        for sample in high_risk_samples:
            with self.subTest(sample=sample):
                assessment = assess_order_risk(sample)
                self.assertIsInstance(assessment, ScamAssessment)
                self.assertEqual(assessment.risk_level, "high")
                self.assertTrue(assessment.should_block)
                self.assertTrue(assessment.flags)
                self.assertGreater(assessment.risk_score, 0)
                self.assertTrue(format_risk_badge(assessment))

    def test_medium_risk_traps_score_and_flags(self) -> None:
        medium_risk_samples = (
            "оплата с первой прибыли после запуска",
            "бесплатное тестовое — сделайте рабочий прототип бесплатно перед оплатой",
        )
        for sample in medium_risk_samples:
            with self.subTest(sample=sample):
                assessment = assess_order_risk(sample)
                self.assertIsInstance(assessment, ScamAssessment)
                self.assertGreaterEqual(assessment.risk_score, 40)
                self.assertTrue(assessment.flags)

    def test_genuine_crypto_and_kzt_orders_are_low_risk(self) -> None:
        genuine_orders = (
            "Нужен Telegram-бот на aiogram, бюджет 200 000 тенге на Kaspi без ИП",
            "Build Python SDK for TON API, reward 500 USDC",
        )
        for sample in genuine_orders:
            with self.subTest(sample=sample):
                assessment = assess_order_risk(sample)
                self.assertIsInstance(assessment, ScamAssessment)
                self.assertEqual(assessment.risk_level, "low")
                self.assertFalse(assessment.should_block)
                self.assertEqual(format_risk_badge(assessment), "")

    def test_assess_order_risk_accepts_optional_metadata(self) -> None:
        assessment = assess_order_risk(
            "Build Python SDK for TON API, reward 500 USDC",
            title="Python TON SDK",
            budget_usd=500.0,
            url="https://example.com/orders/123",
        )
        self.assertEqual(assessment.risk_level, "low")
        self.assertFalse(assessment.should_block)
        self.assertEqual(format_risk_badge(assessment), "")

    def test_redos_safety_on_20k_adversarial_input(self) -> None:
        adversarial_inputs = (
            "a" * 20_000,
            "security " * 2_222 + "!",
            ("оплата " + " " * 10) * 1_176 + "?",
            ("connect wallet " + "x" * 5) * 1_000,
        )
        for payload in adversarial_inputs:
            padded = payload[:20_000].ljust(20_000, "x")
            with self.subTest(prefix=padded[:24]):
                start = time.perf_counter()
                assessment = assess_order_risk(padded, title=padded[:120])
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                self.assertIsInstance(assessment, ScamAssessment)
                self.assertLess(
                    elapsed_ms,
                    50.0,
                    f"assess_order_risk took {elapsed_ms:.2f}ms on 20k input (limit: 50ms)",
                )


if __name__ == "__main__":
    unittest.main()
