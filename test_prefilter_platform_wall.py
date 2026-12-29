"""Pytest suite for v3 Anti-Docs / Anti-KYC / Anti-Platform-Wall filtering rules."""

from __future__ import annotations

import pytest

from llm_filter import prefilter_post
from payment_policy import detect_docs_or_kyc_wall, detect_legal_docs_requirement

_CLEAN_BASE_ORDER = (
    "Нужен Python-разработчик для создания Telegram-бота и парсера данных, "
    "прямой заказ, оплата на карту или криптой, пишите в личку."
)


@pytest.mark.parametrize(
    "platform_url",
    [
        "https://kwork.ru/projects/123456",
        "https://www.fl.ru/projects/5432100/python-bot.html",
        "https://freelancehunt.com/project/python-scraper/998877.html",
        "https://intwork.top/orders/42",
        "https://finder.work/vacancies/101",
    ],
)
def test_prefilter_rejects_hidden_platform_urls_via_outbound_urls(platform_url: str) -> None:
    ok, reason = prefilter_post(
        _CLEAN_BASE_ORDER,
        outbound_urls=[platform_url],
        strict_platform_wall=True,
    )
    assert not ok
    assert reason


@pytest.mark.parametrize(
    "platform_url",
    [
        "https://kwork.ru/projects/777",
        "https://fl.ru/projects/888",
        "https://freelancehunt.com/project/test/999.html",
        "https://intwork.top/project/111",
        "https://finder.work/task/222",
    ],
)
def test_prefilter_rejects_platform_urls_via_url_field(platform_url: str) -> None:
    ok, reason = prefilter_post(
        _CLEAN_BASE_ORDER,
        url=platform_url,
        strict_platform_wall=True,
    )
    assert not ok
    assert reason


@pytest.mark.parametrize(
    "platform_contact",
    [
        "https://kwork.ru/user/client123",
        "https://fl.ru/users/client456",
        "https://freelancehunt.com/freelancer/test",
        "https://intwork.top/u/client",
        "https://finder.work/employer/acme",
    ],
)
def test_prefilter_rejects_platform_urls_via_contact_field(platform_contact: str) -> None:
    ok, reason = prefilter_post(
        _CLEAN_BASE_ORDER,
        contact=platform_contact,
        strict_platform_wall=True,
    )
    assert not ok
    assert reason


@pytest.mark.parametrize(
    "source_key",
    [
        "kwork",
        "fl.ru",
        "freelancehunt",
        "intwork",
        "finder.work",
    ],
)
def test_prefilter_rejects_platform_via_source_key(source_key: str) -> None:
    ok, reason = prefilter_post(
        _CLEAN_BASE_ORDER,
        source_key=source_key,
        strict_platform_wall=True,
    )
    assert not ok
    assert reason


@pytest.mark.parametrize(
    "embedded_url",
    [
        "https://kwork.ru/projects/112233",
        "https://fl.ru/projects/445566",
        "https://freelancehunt.com/project/api/778899.html",
        "https://intwork.top/tasks/55",
        "https://finder.work/projects/66",
    ],
)
def test_prefilter_rejects_platform_urls_embedded_in_text(embedded_url: str) -> None:
    text = f"Нужен Python-разработчик для скрипта автоматизации. Подробности и отклик: {embedded_url}"
    ok, reason = prefilter_post(text, strict_platform_wall=True)
    assert not ok
    assert reason


@pytest.mark.parametrize(
    "marker",
    [
        "СБР",
        "через Сейф",
        "Безопасная сделка",
        "через Solar Staff",
        "выплата через Deel",
        "через EasyStaff",
        "через Консоль.Про",
        "чек через Мой налог",
        "оплата по УСН",
        "отчисления в ЕНПФ",
        "уплата ОСМС",
        "оформление СНТ",
        "подписание ЭАВР",
        "нужен скан паспорта",
        "фото удостоверение личности",
    ],
)
def test_prefilter_rejects_docs_escrow_and_kyc_markers(marker: str) -> None:
    text = f"Нужен Python-разработчик для Telegram-бота и парсера, бюджет 150000 тенге, {marker}."
    ok, reason = prefilter_post(text, strict_platform_wall=True)
    assert not ok
    assert reason


@pytest.mark.parametrize(
    "clean_text",
    [
        "Нужен Python-разработчик для парсера, без ИП и без СБР, не через kwork, оплата Kaspi 150 000 тенге, пишите @client_kz",
        "Need a Python Telegram bot and API integration. Paying $400 USDC no KYC, DM @web3_founder",
    ],
)
def test_prefilter_allows_clean_direct_orders(clean_text: str) -> None:
    ok, reason = prefilter_post(clean_text, strict_platform_wall=True)
    assert ok, f"Expected clean order to pass, got rejected: {reason}"
    assert reason == "ok"


def test_strict_platform_wall_false_allows_platform_urls() -> None:
    ok, reason = prefilter_post(
        _CLEAN_BASE_ORDER,
        url="https://kwork.ru/projects/12345",
        outbound_urls=["https://fl.ru/projects/99999"],
        strict_platform_wall=False,
    )
    assert ok, f"Expected strict_platform_wall=False to allow platform URLs, got: {reason}"
    assert reason == "ok"


@pytest.mark.parametrize(
    "legal_marker",
    [
        "требуется ИП",
        "оплата только на ТОО",
        "оформление по договор ГПХ",
    ],
)
def test_strict_platform_wall_false_still_blocks_legal_entities(legal_marker: str) -> None:
    text = f"Нужен backend разработчик на Go, проект на 2 недели, {legal_marker}, бюджет обсуждается."
    ok, reason = prefilter_post(text, strict_platform_wall=False)
    assert not ok
    assert reason


@pytest.mark.parametrize(
    "blocked_kwargs",
    [
        {"text": "Нужен Python-разработчик для бота, оплата по безналу на ИП с ЭСФ и АВР."},
        {"text": "Need Go backend developer, W-2 or LLC required with formal tax invoice."},
        {"text": "Нужен парсер на Python, оплата через СБР или через Solar Staff."},
        {"text": _CLEAN_BASE_ORDER, "outbound_urls": ["https://kwork.ru/projects/12345"]},
        {"text": _CLEAN_BASE_ORDER, "url": "https://freelancehunt.com/project/test/1.html"},
    ],
)
def test_detect_docs_or_kyc_wall_blocks_disallowed_inputs(blocked_kwargs: dict) -> None:
    blocked, category, reason = detect_docs_or_kyc_wall(**blocked_kwargs)
    assert blocked is True
    assert isinstance(category, str) and category and category != "clean"
    assert isinstance(reason, str) and reason


@pytest.mark.parametrize(
    "clean_text",
    [
        "Нужен Python-разработчик для парсера, без ИП и без СБР, не через kwork, оплата Kaspi 150 000 тенге, пишите @client_kz",
        "Need a Python automation script. Paying $400 USDC no KYC, DM @web3_founder",
    ],
)
def test_detect_docs_or_kyc_wall_allows_clean_orders(clean_text: str) -> None:
    blocked, category, reason = detect_docs_or_kyc_wall(clean_text)
    assert blocked is False
    assert category == "clean"
    assert reason == ""


@pytest.mark.parametrize(
    "text,expected_blocked",
    [
        ("Нужен разработчик, оплата на ИП по УСН и ЭАВР.", True),
        ("Оплата через СБР или по договору ГПХ, скан паспорта обязателен.", True),
        ("Требуется ТОО с БИН, выставить счёт и СНТ.", True),
        ("Без ИП и без договора, оплата на Kaspi 120 000 тенге.", False),
        ("No KYC, no contract, paying 300 USDT directly.", False),
    ],
)
def test_detect_legal_docs_requirement_v3_rules(text: str, expected_blocked: bool) -> None:
    blocked, reason = detect_legal_docs_requirement(text)
    assert blocked is expected_blocked
    if expected_blocked:
        assert reason
    else:
        assert reason == ""
