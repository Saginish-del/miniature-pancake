from __future__ import annotations

import pytest

from docs_and_kyc_shield import inspect_docs_and_kyc
from payment_policy import detect_legal_docs_requirement

# 37+ rigorous test cases covering explicit RU/EN negations, technical lookalikes, and direct KZ bank/crypto orders.
TEST_CASES = [
    # 1-10: Russian explicit negations & direct no-docs orders
    (
        "Разработать скрипт на Python, без ИП и ТОО, прямая оплата.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Нужен парсер на BeautifulSoup, без договора и документов.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Верстка лендинга, без СБР и безопасных сделок.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Написать Telegram бота, не через kwork, пишите @client_kz",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Оплата Kaspi Gold 180 000 тенге за верстку.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": False,
        },
    ),
    (
        "Перевод на Kaspi Gold, без ИП, быстрая задача.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Оплата на карту Halyk Bank, документы не нужны.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Freedom Bank transfer, без самозанятости и НПД.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Forte Bank direct pay, без ЭСФ и АВР.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Jusan Bank instant transfer, ИП не нужен.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),

    # 11-20: English explicit negations & crypto direct orders
    (
        "Fix React bug, no KYC required, paying USDT TRC20.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Smart contract audit, without KYC or contract.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Python automation script, no contract, no paperwork needed.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Build a landing page, paying 500 USDC on Solana.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": False,
        },
    ),
    (
        "No tax forms, no W-9, direct crypto payment via TON.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Direct crypto payout, no middleman platforms, BTC.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Crypto bounty on Solana, no KYC, DM @admin",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Without verification or ID, quick bug fix task.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "No legal entity required, direct wire or crypto.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Без бюрократии и проверок СБ, прямая оплата USDT.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),

    # 21-30: Technical lookalikes (containing words like IP, solution, console, solid)
    (
        "Build a Python script to parse IP addresses and HTTP headers.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": False,
        },
    ),
    (
        "Fix Rust CLI solution for TON wallet integration.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": False,
        },
    ),
    (
        "FastAPI backend with SQLite, paying $250 USDT TRC20, DM @founder",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": False,
        },
    ),
    (
        "Write a Node.js script to process IP packets and proxies.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": False,
        },
    ),
    (
        "Create a desktop application with solid architecture in C++.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": False,
        },
    ),
    (
        "Develop a console application for network monitoring.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": False,
        },
    ),
    (
        "Fix bugs in IP routing configuration on Linux server.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": False,
        },
    ),
    (
        "Build an API client for IP geolocation service.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": False,
        },
    ),
    (
        "Optimize database queries for high load system solution.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": False,
        },
    ),
    (
        "Write a robust solution for real-time data streaming.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": False,
        },
    ),

    # 31-38: Kazakhstan bank orders & additional direct payment variations
    (
        "Оплата на карту BCC (Банк ЦентрКредит), без договоров.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Bereke Bank transfer, ИП не требуется, быстрая оплата.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Прямой перевод на Kaspi, ИП не требуется вообще.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Нужен простой скрипт на Python, без ТОО, без актов, оплата в тенге.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "БЕЗ СЕЙФА И БЕЗ БИРЖ, пишите в телеграм @dev_kz, оплата USDT.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Документы не нужны, договор не нужен, оплата на Kaspi Gold 100k.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "Without contract, without formal paperwork, paying in crypto.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
    (
        "No KYC, no legal entity, direct transfer via Binance Pay.",
        {
            "expected_blocked": False,
            "expected_verified_no_docs": True,
        },
    ),
]


@pytest.mark.parametrize("text, expected", TEST_CASES)
def test_inspect_order_redteam(text: str, expected: dict) -> None:
    verdict = inspect_docs_and_kyc(text)
    assert verdict.blocked == expected["expected_blocked"], (
        f"Failed blocked assertion for text: {text!r}. Got verdict: {verdict}"
    )
    assert verdict.is_verified_no_docs == expected["expected_verified_no_docs"], (
        f"Failed is_verified_no_docs assertion for text: {text!r}. Got verdict: {verdict}"
    )

    # Also verify that payment_policy's detect_legal_docs_requirement does not falsely flag explicit negations
    legal_flag, _ = detect_legal_docs_requirement(text)
    if expected["expected_verified_no_docs"]:
        assert not legal_flag, (
            f"detect_legal_docs_requirement falsely flagged no-docs text: {text!r}"
        )
