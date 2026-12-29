"""Tests for mtproto_scout.is_real_client_order() with docs_and_kyc_shield v3."""

from __future__ import annotations

import pytest

from docs_and_kyc_shield import inspect_docs_and_kyc
from mtproto_scout import is_real_client_order


@pytest.mark.parametrize(
    "text",
    [
        "Нужен разработчик для telegram бота на Python, задача и ТЗ по ссылке https://fl.ru/projects/12345/",
        "Ищем программиста написать парсер на Python, бюджет 50000 руб, отклик на https://kwork.ru/projects/54321",
        "Требуется разработчик сайта на React, задача в описании: https://freelancehunt.com/project/98765.html",
        "Нужен Python backend разработчик для API интеграции, оплата и детали на https://www.upwork.com/jobs/~01abc",
        "Ищем разработчика для автоматизации на n8n, бюджет обсуждаемый, ссылка https://intwork.top/order/42",
        "Нужен программист доработать скрипт парсинга, ТЗ и отклик тут: https://finder.work/vacancies/777",
    ],
)
def test_blocks_kyc_platform_links(text: str) -> None:
    verdict = inspect_docs_and_kyc(text, strict_platform_wall=True)
    assert verdict.blocked is True
    assert verdict.category == "platform_kyc_wall"
    assert is_real_client_order(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "Нужен разработчик написать Telegram бота на Python, оплата только СБР, бюджет 40 000 руб.",
        "Ищем программиста создать парсер на Python, задача на неделю, оплата через Безопасная сделка.",
        "Требуется разработчик сайта на WordPress, бюджет 60 000 руб, работа только через Сейф.",
        "Нужен Python разработчик для интеграции CRM, бюджет 1500$, выплаты строго через Solar Staff.",
        "Ищем backend разработчика для FastAPI проекта, оплата 2000 USD через Deel.",
        "Нужен программист для автоматизации n8n, задача по ТЗ, оплата через EasyStaff.",
        "Требуется разработчик для доработки скрипта на Python, оплата 80 000 руб через Консоль.Про.",
    ],
)
def test_blocks_escrow_and_eor_platforms(text: str) -> None:
    verdict = inspect_docs_and_kyc(text, strict_platform_wall=True)
    assert verdict.blocked is True
    assert verdict.category == "platform_kyc_wall"
    assert is_real_client_order(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "Нужен разработчик написать бота на Python, бюджет 100 000 руб, обязательно наличие ИП.",
        "Ищем программиста для разработки сайта в Алматы, бюджет 500 000 тенге, работаем только с ТОО.",
        "Требуется разработчик для интеграции 1С и API, бюджет 250 000 руб, нужно ООО.",
        "Нужен Python разработчик создать парсер, оплата 45 000 руб, обязательна самозанятость.",
        "Ищем разработчика доработать CRM на Python, бюджет 300 000 тенге, нужны закрывающие ЭСФ.",
        "Нужен программист автоматизировать отчёты, бюджет 200 000 тенге, оплата после подписания АВР.",
        "Требуется разработчик написать скрипт на Python, бюджет 70 000 руб, для доступа нужен скан паспорта.",
        "Ищем разработчика Telegram бота, бюджет 180 000 тенге, обязательно удостоверение личности РК.",
        "Нужен backend разработчик для проекта на Django, оплата 150 000 руб, оформление по ГПХ.",
    ],
)
def test_blocks_legal_entity_tax_contract_and_hr_docs(text: str) -> None:
    verdict = inspect_docs_and_kyc(text, strict_platform_wall=True)
    assert verdict.blocked is True
    assert is_real_client_order(text) is False


def test_blocks_hidden_kwork_link_with_explicit_order() -> None:
    text = (
        "нужен python бот для уведомлений в канал, задача простая, "
        "бюджет 25 000 руб, подробности тут https://kwork.ru/projects/999"
    )
    verdict = inspect_docs_and_kyc(text, strict_platform_wall=True)
    assert verdict.blocked is True
    assert verdict.category == "platform_kyc_wall"
    assert "kwork.ru" in verdict.matched_signals
    assert is_real_client_order(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "Нужен Telegram бот на Python aiogram, бюджет 150 000 тенге на Kaspi Gold, без ИП и договора, пишите @client_kz",
        "Ищем разработчика написать парсер на Python, оплата 300 USDT TRC20 без СБР и бирж, писать @direct_buyer",
    ],
)
def test_allows_real_direct_contact_orders_without_docs(text: str) -> None:
    verdict = inspect_docs_and_kyc(text, strict_platform_wall=True)
    assert verdict.blocked is False
    assert verdict.is_verified_no_docs is True
    assert is_real_client_order(text) is True
