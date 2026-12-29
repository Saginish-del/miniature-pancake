"""Tests for scoring.analyze_lead_text() and scoring.enrich_lead() with docs_and_kyc_shield v3."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from contracts import Lead, SOURCE_TELEGRAM
from scoring import analyze_lead_text, enrich_lead


def _make_lead(**overrides: Any) -> Lead:
    """Instantiate a Lead with sensible defaults for fields present on contracts.Lead."""
    defaults: dict[str, Any] = {
        "chat_id": "test_orders",
        "message_id": 101,
        "text": "",
        "sender_username": "client_dev",
        "sender_id": 42,
        "source_type": SOURCE_TELEGRAM,
        "source_key": "test_orders",
        "relevance_score": 95,
        "budget": "не указан",
        "contact": "",
        "stack": [],
        "is_kzt_payment": False,
        "is_crypto_payment": False,
        "payment_methods": [],
        "budget_usd": None,
        "language": "ru",
        "date": "2026-01-01T00:00:00+00:00",
        "url": "https://t.me/test_orders/101",
        "title": "",
    }
    valid_fields = {f.name for f in dataclasses.fields(Lead)}
    kwargs = {k: v for k, v in defaults.items() if k in valid_fields}
    for k, v in overrides.items():
        if k in valid_fields:
            kwargs[k] = v
    return Lead(**kwargs)


@pytest.mark.parametrize(
    ("label", "text"),
    [
        (
            "fl.ru",
            "Нужен Python Telegram бот и парсер, работа через https://fl.ru/projects/5123456/",
        ),
        (
            "kwork.ru",
            "Требуется FastAPI backend на Python, оформление заказа через kwork.ru",
        ),
        (
            "freelancehunt.com",
            "Нужен Python скрипт автоматизации, подробности тут https://freelancehunt.com/project/python-bot/12345.html",
        ),
        (
            "upwork.com",
            "Looking for a Python FastAPI developer, contract via upwork.com only",
        ),
        (
            "СБР",
            "Нужен Telegram бот на Python/aiogram, оплата только через СБР",
        ),
        (
            "Безопасная сделка",
            "Ищу Python разработчика для парсера, работаем через безопасная сделка",
        ),
        (
            "Solar Staff",
            "Нужен Go/Python разработчик на API, выплаты через Solar Staff",
        ),
        (
            "Deel",
            "Hiring Python automation engineer, monthly payout via Deel",
        ),
        (
            "Консоль.Про",
            "Нужен разработчик Python + Django, оплата через Консоль.Про",
        ),
        (
            "скан паспорта",
            "Нужен Python бот и парсер, для выплаты понадобится скан паспорта",
        ),
    ],
)
def test_blocked_kyc_wall_and_docs_zeroes_score(label: str, text: str) -> None:
    analysis = analyze_lead_text(text, source_type=SOURCE_TELEGRAM)
    assert analysis.requires_legal_docs is True, f"Expected block for {label}: {text!r}"
    assert analysis.relevance_score == 0, (
        f"Expected relevance_score == 0 for {label}, got {analysis.relevance_score}"
    )
    assert analysis.legal_docs_reason, f"Expected non-empty reason for {label}"


def test_clean_python_fastapi_kaspi_order_keeps_high_score() -> None:
    text = (
        "Нужен разработчик на Python и FastAPI для интеграции API. "
        "Оплата на Kaspi 150 000 тенге, бюджет обсуждаемый. "
        "Писать @client_kz"
    )
    analysis = analyze_lead_text(text, source_type=SOURCE_TELEGRAM)
    assert analysis.requires_legal_docs is False
    assert analysis.is_kzt_payment is True
    assert analysis.contact == "@client_kz"
    assert "python" in analysis.stack
    assert "fastapi" in analysis.stack
    assert analysis.relevance_score >= 70


def test_clean_crypto_order_with_explicit_negations_keeps_high_score() -> None:
    text = (
        "Нужен Python Telegram бот и парсер с API. "
        "Оплата 250 USDT TRC20, без ИП, без СБР, не через kwork. "
        "Контакт @crypto_client"
    )
    analysis = analyze_lead_text(text, source_type=SOURCE_TELEGRAM)
    assert analysis.requires_legal_docs is False
    assert analysis.is_crypto_payment is True
    assert "usdt" in analysis.payment_methods
    assert analysis.relevance_score >= 70


def test_enrich_lead_zeroes_score_on_hidden_kwork_link() -> None:
    lead = _make_lead(
        text=(
            "Нужен Python + FastAPI + Telegram бот, бюджет $500, "
            "оплата криптой USDT. Подробное ТЗ по ссылке: https://kwork.ru/projects/998877"
        ),
        relevance_score=95,
        stack=["python", "fastapi", "telegram-bot"],
    )
    enriched = enrich_lead(lead)
    assert enriched is lead
    assert enriched.relevance_score == 0


def test_enrich_lead_zeroes_score_when_kwork_in_source_key() -> None:
    lead = _make_lead(
        text="Нужен Python + aiogram Telegram бот, бюджет 100 000 тенге, оплата на Kaspi.",
        source_key="kwork.ru/orders",
        relevance_score=90,
    )
    enriched = enrich_lead(lead)
    assert enriched.relevance_score == 0
