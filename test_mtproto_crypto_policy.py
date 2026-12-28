#!/usr/bin/env python3
"""Unit tests for mtproto_scout.is_real_client_order and extract_budget."""

from __future__ import annotations

import unittest

from mtproto_scout import extract_budget, is_real_client_order


class TestMtprotoCryptoPolicy(unittest.TestCase):
    """Verify crypto/KZT/scam/legal-docs filtering and budget extraction."""

    def test_is_real_client_order_returns_bool(self) -> None:
        passing = (
            "Нужен Python-разработчик для создания Telegram-бота и парсера, "
            "бюджет 300 USDT TRC20, оплата криптой"
        )
        failing = "Криптосигналы VIP заработок 1000 USDT в день"
        self.assertIs(is_real_client_order(passing), True)
        self.assertIs(is_real_client_order(failing), False)
        self.assertIs(is_real_client_order(""), False)

    def test_legitimate_crypto_orders_pass(self) -> None:
        cases = [
            (
                "Нужен Python-разработчик для создания Telegram-бота и парсера, "
                "бюджет 300 USDT TRC20, оплата криптой"
            ),
            "Ищу бэкендера на FastAPI, оплата в TON или USDC без KYC",
            "Нужен скрипт автоматизации на Python, оплата криптой 200$",
        ]
        for text in cases:
            with self.subTest(text=text):
                self.assertTrue(is_real_client_order(text))

    def test_legitimate_kzt_order_passes(self) -> None:
        text = (
            "Нужен разработчик Telegram-бота на Python aiogram, "
            "оплата 200 000 тенге на Kaspi Gold, без ИП"
        )
        self.assertTrue(is_real_client_order(text))

    def test_crypto_scam_arbitrage_signals_blocked(self) -> None:
        cases = [
            "Криптосигналы VIP заработок 1000 USDT в день",
            "P2P арбитраж крипты связки",
            "Нужен бот для P2P арбитраж крипты, бюджет 500 USDT, оплата сразу",
        ]
        for text in cases:
            with self.subTest(text=text):
                self.assertFalse(is_real_client_order(text))

    def test_legal_docs_orders_blocked(self) -> None:
        cases = [
            "Нужен Python разработчик, обязателен ИП или ТОО, выставление ЭСФ и АВР",
            "Разработка API, оплата безналом на р/с по договору ГПХ",
        ]
        for text in cases:
            with self.subTest(text=text):
                self.assertFalse(is_real_client_order(text))

    def test_negations_are_not_blocked(self) -> None:
        cases = [
            (
                "Нужен разработчик Telegram-бота на Python aiogram, "
                "оплата 200 000 тенге на Kaspi Gold, без ИП"
            ),
            "Нужен разработчик Telegram-бота, без ТОО и договора, оплата 150 000 тенге",
        ]
        for text in cases:
            with self.subTest(text=text):
                self.assertTrue(is_real_client_order(text))

    def test_extract_budget(self) -> None:
        self.assertEqual(
            extract_budget("Нужен скрипт автоматизации на Python, оплачу криптой 200$"),
            "200$",
        )
        self.assertEqual(
            extract_budget(
                "Нужен Python-разработчик для создания Telegram-бота и парсера, "
                "бюджет 300 USDT TRC20, оплата криптой"
            ),
            "300 USD",
        )
        self.assertEqual(
            extract_budget(
                "Нужен разработчик Telegram-бота на Python aiogram, "
                "оплата 200 000 тенге на Kaspi Gold, без ИП"
            ),
            "200 000 тенге",
        )
        self.assertEqual(
            extract_budget("Ищу бэкендера на FastAPI, оплата в TON или USDC без KYC"),
            "не указан",
        )


if __name__ == "__main__":
    unittest.main()
