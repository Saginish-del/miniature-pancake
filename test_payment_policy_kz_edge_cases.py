"""Edge-case unit tests for payment_policy.py (Kazakhstan freelancer policy)."""

from __future__ import annotations

import unittest

from payment_policy import (
    detect_bounty_trap,
    detect_crypto_payment_extended,
    detect_kzt_payment_bool,
    detect_kzt_payment_extended,
    detect_legal_docs_requirement,
    is_crypto_or_kzt_payable,
)


class TestPaymentPolicyKZEdgeCases(unittest.TestCase):
    """Tests for bounty traps, legal-doc negations/blocks, and crypto/KZT false positives."""

    def test_non_dev_readme_docs_translation_bounties_blocked(self) -> None:
        titles = (
            "Rust SDK README Indonesian translation",
            "Indonesian API setup guides documentation bounty",
            "Translate README to Chinese",
        )
        for title in titles:
            with self.subTest(title=title):
                is_trap, reason = detect_bounty_trap(title)
                self.assertTrue(is_trap)
                self.assertEqual(reason, "non_bounty_noise")

    def test_mirror_aggregator_repos_blocked(self) -> None:
        repos = (
            "user/bounty-board",
            "org/cve-archive",
            "Tarsnap/tarsnap",
        )
        for repo_slug in repos:
            with self.subTest(repo_slug=repo_slug):
                is_trap, reason = detect_bounty_trap(
                    "Fix edge case in parser $150",
                    repo_slug=repo_slug,
                )
                self.assertTrue(is_trap)
                self.assertEqual(reason, "mirror_aggregator_repo")

    def test_real_coding_bounty_passes(self) -> None:
        is_trap, reason = detect_bounty_trap(
            "Benchmark-ingest micro-benchmarks implementation $250",
            repo_slug="bad-antics/lateralus-lang",
        )
        self.assertFalse(is_trap)
        self.assertEqual(reason, "")

    def test_legal_docs_negations_allowed(self) -> None:
        cases = (
            "Нужен бот, оплата на Kaspi без ИП и без договора",
            "Оплата в USDT, без ТОО и ЭСФ",
            "Contract dev, no KYC required",
        )
        for text in cases:
            with self.subTest(text=text):
                blocked, reason = detect_legal_docs_requirement(text)
                self.assertFalse(blocked)
                self.assertEqual(reason, "")

    def test_legal_docs_requirements_blocked(self) -> None:
        cases = (
            ("Обязательно ИП или ТОО, закрывающие ЭСФ/АВР", "legal_entity"),
            ("Только безнал на р/с по договору ГПХ", "accounting_docs"),
            ("W-2 / US citizens only", "tax_form_or_invoice"),
        )
        for text, expected_reason in cases:
            with self.subTest(text=text):
                blocked, reason = detect_legal_docs_requirement(text)
                self.assertTrue(blocked)
                self.assertEqual(reason, expected_reason)

    def test_false_positive_traps_never_trigger_crypto_or_kzt(self) -> None:
        cases = (
            "прямой эфир",
            "a ton of work",
            "good solution",
            "нужен бот в тг",
        )
        for text in cases:
            with self.subTest(text=text):
                is_crypto, crypto_methods = detect_crypto_payment_extended(text)
                self.assertFalse(is_crypto)
                self.assertEqual(crypto_methods, [])

                is_kzt, kzt_methods = detect_kzt_payment_extended(text)
                self.assertFalse(is_kzt)
                self.assertEqual(kzt_methods, [])
                self.assertFalse(detect_kzt_payment_bool(text))

                self.assertFalse(is_crypto_or_kzt_payable(text))


if __name__ == "__main__":
    unittest.main()
