"""Comprehensive pytest suite for docs_and_kyc_shield.py."""

from __future__ import annotations

import time

import pytest

from docs_and_kyc_shield import (
    BLOCKED_KYC_PLATFORMS,
    DocsShieldVerdict,
    format_docs_shield_badge,
    inspect_docs_and_kyc,
)


# ---------------------------------------------------------------------------
# 1. Public exports & dataclass defaults
# ---------------------------------------------------------------------------


def test_public_constants_and_verdict_defaults() -> None:
    assert isinstance(BLOCKED_KYC_PLATFORMS, tuple)
    assert len(BLOCKED_KYC_PLATFORMS) >= 40
    for expected in (
        "fl.ru",
        "kwork.ru",
        "upwork.com",
        "hh.ru",
        "hh.kz",
        "deel.com",
        "solarstaff",
        "konsol.pro",
    ):
        assert expected in BLOCKED_KYC_PLATFORMS

    verdict = DocsShieldVerdict(blocked=False, category="clean", reason="OK")
    assert verdict.blocked is False
    assert verdict.category == "clean"
    assert verdict.reason == "OK"
    assert verdict.matched_signals == []
    assert verdict.docs_free_score == 85
    assert verdict.is_verified_no_docs is False


# ---------------------------------------------------------------------------
# 2. Blocked KYC platforms across url / outbound_urls / contact / source_key / text
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "platform",
    [
        "fl.ru",
        "kwork.ru",
        "freelancehunt.com",
        "freelance.ru",
        "freelance.habr.com",
        "upwork.com",
        "fiverr.com",
        "hh.ru",
        "hh.kz",
        "deel.com",
        "solarstaff",
        "easystaff",
        "konsol.pro",
        "intwork.top",
        "finder.work",
        "jobss.ru",
        "leadradar",
    ],
)
def test_blocked_platforms_in_metadata_and_embedded_urls(platform: str) -> None:
    # In url
    v_url = inspect_docs_and_kyc("Нужен разработчик", url=f"https://{platform}/job/123")
    assert v_url.blocked is True
    assert v_url.category == "platform_kyc_wall"
    assert platform in v_url.matched_signals
    assert v_url.docs_free_score == 0

    # In outbound_urls
    v_out = inspect_docs_and_kyc(
        "Нужен разработчик",
        outbound_urls=[f"https://{platform}/apply"],
    )
    assert v_out.blocked is True
    assert v_out.category == "platform_kyc_wall"
    assert platform in v_out.matched_signals

    # In contact
    v_contact = inspect_docs_and_kyc("Отклик", contact=f"https://{platform}/u/client")
    assert v_contact.blocked is True
    assert v_contact.category == "platform_kyc_wall"
    assert platform in v_contact.matched_signals

    # In source_key
    v_src = inspect_docs_and_kyc("Отклик", source_key=f"src_{platform}_feed")
    assert v_src.blocked is True
    assert v_src.category == "platform_kyc_wall"
    assert platform in v_src.matched_signals

    # Embedded URL in body text
    v_text = inspect_docs_and_kyc(f"Подробности по ссылке https://{platform}/task/42")
    assert v_text.blocked is True
    assert v_text.category == "platform_kyc_wall"
    assert platform in v_text.matched_signals


# ---------------------------------------------------------------------------
# 3. Prose platform traps
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "phrase",
    [
        "Работаем через СБР",
        "Оплата строго через сейф",
        "Только безопасная сделка",
        "Оформим заказ через kwork",
        "Отклик через fl.ru",
        "Выплата через Solar Staff",
        "Контракт через Deel",
        "Выплаты через Консоль.Про",
        "Регистрация в Мой налог обязательна",
    ],
)
def test_prose_platform_traps_blocked(phrase: str) -> None:
    verdict = inspect_docs_and_kyc(phrase)
    assert verdict.blocked is True
    assert verdict.category == "platform_kyc_wall"
    assert verdict.docs_free_score == 0
    assert verdict.is_verified_no_docs is False
    assert len(verdict.matched_signals) >= 1


# ---------------------------------------------------------------------------
# 4. strict_platform_wall=False behavior
# ---------------------------------------------------------------------------


def test_strict_platform_wall_false_allows_platform_urls_only() -> None:
    v_clean = inspect_docs_and_kyc(
        "Нужен Telegram-бот на Python, оплата напрямую",
        url="https://kwork.ru/projects/999",
        outbound_urls=["https://upwork.com/jobs/1"],
        strict_platform_wall=False,
    )
    assert v_clean.blocked is False
    assert v_clean.category == "clean"
    assert v_clean.docs_free_score == 85

    v_legal = inspect_docs_and_kyc(
        "Требуется ИП или ТОО для оплаты",
        url="https://fl.ru/projects/1",
        strict_platform_wall=False,
    )
    assert v_legal.blocked is True
    assert v_legal.category == "legal_entity_or_tax_docs"

    v_kyc = inspect_docs_and_kyc(
        "Обязателен KYC и скан паспорта",
        url="https://upwork.com/jobs/2",
        strict_platform_wall=False,
    )
    assert v_kyc.blocked is True
    assert v_kyc.category in {"contract_or_hr_docs", "global_kyc_tax_docs"}


# ---------------------------------------------------------------------------
# 5. RU/KZ/UA legal entities & tax docs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Работаем только с ИП",
        "Оплата на ТОО",
        "Нужно ООО с НДС",
        "Ищем разработчика с ФОП",
        "Только ФЛП 3 группы",
        "Нужен статус СЗ",
        "Работа по НПД",
        "Налог по УСН",
        "Отчисления в ЕНПФ и ОСМС",
        "Выставить ЭСФ и АВР",
        "Подписание ЭАВР и СНТ",
        "Предоставить БИН компании",
        "Нужен ИИН для договора и оплаты",
        "Укажите ИНН и КПП",
        "Закрытие по УПД через ЭДО",
        "Оплата безнал на р/с",
    ],
)
def test_ru_kz_ua_legal_entity_and_tax_docs_blocked(text: str) -> None:
    verdict = inspect_docs_and_kyc(text)
    assert verdict.blocked is True
    assert verdict.category == "legal_entity_or_tax_docs"
    assert verdict.docs_free_score == 0
    assert len(verdict.matched_signals) >= 1


# ---------------------------------------------------------------------------
# 6. Contracts & HR checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Оформление по ГПХ",
        "Трудоустройство по ТК РФ",
        "Оформление согласно ТК РК",
        "Нужен скан паспорта перед стартом",
        "Предоставьте удостоверение личности",
        "Кандидат проходит проверка СБ",
    ],
)
def test_contracts_and_hr_checks_blocked(text: str) -> None:
    verdict = inspect_docs_and_kyc(text)
    assert verdict.blocked is True
    assert verdict.category == "contract_or_hr_docs"
    assert verdict.docs_free_score == 0
    assert len(verdict.matched_signals) >= 1


# ---------------------------------------------------------------------------
# 7. Global KYC / tax forms
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Mandatory KYC before onboarding",
        "Company KYB check required",
        "Must pass AML verification",
        "Form W-2 employee only",
        "Submit W-9 tax form",
        "Fill out W-8BEN form",
        "US 1099 contractor",
        "Payout via Stripe Connect",
        "Requires Payoneer KYC",
    ],
)
def test_global_kyc_and_tax_blocked(text: str) -> None:
    verdict = inspect_docs_and_kyc(text)
    assert verdict.blocked is True
    assert verdict.category == "global_kyc_tax_docs"
    assert verdict.docs_free_score == 0
    assert len(verdict.matched_signals) >= 1


# ---------------------------------------------------------------------------
# 8. Compound traps & clause boundaries
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected_category",
    [
        ("без договора, но нужен скан паспорта", "contract_or_hr_docs"),
        ("без ИП, но нужна оплата по ЭСФ", "legal_entity_or_tax_docs"),
        ("Без договора. Нужен ИП.", "legal_entity_or_tax_docs"),
        ("без KYC, но оформление через Upwork", "platform_kyc_wall"),
    ],
)
def test_compound_traps_must_block(text: str, expected_category: str) -> None:
    verdict = inspect_docs_and_kyc(text)
    assert verdict.blocked is True
    assert verdict.category == expected_category
    assert verdict.is_verified_no_docs is False
    assert verdict.docs_free_score == 0


# ---------------------------------------------------------------------------
# 9. Explicit negations & verified no-docs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "без ИП и договора, оплата сразу",
        "ИП не нужен, договор не требуется",
        "no KYC, direct crypto payout",
        "без бирж, напрямую на Kaspi",
        "без документов и без оформления",
    ],
)
def test_explicit_negations_verified_no_docs(text: str) -> None:
    verdict = inspect_docs_and_kyc(text)
    assert verdict.blocked is False
    assert verdict.category == "verified_no_docs"
    assert verdict.is_verified_no_docs is True
    assert verdict.docs_free_score == 100
    assert len(verdict.matched_signals) >= 1


def test_negation_in_title_and_clean_crypto_order() -> None:
    v_title = inspect_docs_and_kyc(
        "Сделать парсер сайта",
        title="Парсинг (без ИП, no KYC)",
    )
    assert v_title.blocked is False
    assert v_title.is_verified_no_docs is True
    assert v_title.docs_free_score == 100

    v_usdt = inspect_docs_and_kyc("Нужен лендинг, оплата USDT на кошелёк")
    assert v_usdt.blocked is False
    assert v_usdt.category == "clean"
    assert v_usdt.docs_free_score == 85


# ---------------------------------------------------------------------------
# 10. Clean direct orders
# ---------------------------------------------------------------------------


def test_clean_direct_order() -> None:
    verdict = inspect_docs_and_kyc(
        "Нужно сверстать лендинг на HTML/CSS/JS, бюджет 50000 тенге, пишите в Telegram @client",
        title="Вёрстка лендинга",
    )
    assert verdict.blocked is False
    assert verdict.category == "clean"
    assert verdict.docs_free_score == 85
    assert verdict.is_verified_no_docs is False
    assert verdict.matched_signals == []


# ---------------------------------------------------------------------------
# 11. format_docs_shield_badge
# ---------------------------------------------------------------------------


def test_format_docs_shield_badge_all_states() -> None:
    blocked_v = inspect_docs_and_kyc("Требуется ИП и ЭСФ")
    assert format_docs_shield_badge(blocked_v) == f"🚫 {blocked_v.reason}"

    verified_v = inspect_docs_and_kyc("без ИП и договора")
    assert format_docs_shield_badge(verified_v) == "🛡️ Без доков (подтверждено)"

    clean_v = inspect_docs_and_kyc("Сверстать страницу за 2 дня")
    assert format_docs_shield_badge(clean_v) == "✅ Без доков"


# ---------------------------------------------------------------------------
# 12. Performance on 15000-char pathological input
# ---------------------------------------------------------------------------


def test_performance_pathological_15000_chars() -> None:
    chunk = "без договора, но аааа бббб вввв гггг дддд ееее жжжж зззз, "
    pathological = (chunk * 300)[:15000]
    assert len(pathological) == 15000

    start = time.perf_counter()
    verdict = inspect_docs_and_kyc(pathological)
    elapsed = time.perf_counter() - start

    assert elapsed < 0.1
    assert verdict.blocked is False
    assert verdict.is_verified_no_docs is True
    assert verdict.docs_free_score == 100
