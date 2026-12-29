"""Comprehensive pytest suite for client_quality_scorer."""

from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

import client_quality_scorer as scorer
from client_quality_scorer import (
    QualityBreakdown,
    format_quality_summary,
    score_lead_quality,
)
from contracts import Lead, SOURCE_TG_WEB


def _make_lead(**overrides: Any) -> Lead:
    defaults: dict[str, Any] = {
        "chat_id": 1001,
        "message_id": 1,
        "text": "Нужен Python backend разработчик для API сервиса.",
        "title": "",
        "contact": "",
        "budget": "",
        "budget_usd": None,
        "stack": [],
        "relevance_score": 0,
        "is_kzt_payment": False,
        "is_crypto_payment": False,
        "source_type": "telegram",
        "source_key": "",
        "msg_link": "",
    }
    defaults.update(overrides)
    return Lead(**defaults)


def _install_fake_docs_shield(monkeypatch: pytest.MonkeyPatch, fn: Any) -> None:
    mod = ModuleType("docs_and_kyc_shield")
    mod.inspect_docs_and_kyc = fn  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "docs_and_kyc_shield", mod)


def _install_fake_contact_verifier(
    monkeypatch: pytest.MonkeyPatch,
    fn: Any,
    attr_name: str = "verify_direct_contact",
) -> None:
    mod = ModuleType("direct_contact_verifier")
    setattr(mod, attr_name, fn)
    monkeypatch.setitem(sys.modules, "direct_contact_verifier", mod)


def test_quality_breakdown_fields_and_default_reasons() -> None:
    qb = QualityBreakdown(
        final_score=75,
        blocked=False,
        block_reason="",
        docs_free_score=12,
        reachability_score=10,
        payment_bonus=15,
        niche_bonus=6,
        risk_penalty=0,
        niche="backend",
    )
    assert qb.final_score == 75
    assert qb.blocked is False
    assert qb.block_reason == ""
    assert qb.docs_free_score == 12
    assert qb.reachability_score == 10
    assert qb.payment_bonus == 15
    assert qb.niche_bonus == 6
    assert qb.risk_penalty == 0
    assert qb.niche == "backend"
    assert qb.reasons == []


def test_high_quality_no_docs_crypto_kzt_order_scores_top_tier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_docs_shield(
        monkeypatch,
        lambda *a, **kw: SimpleNamespace(
            blocked=False,
            block_reason="",
            verified_no_docs=True,
            docs_free_score=12,
        ),
    )
    _install_fake_contact_verifier(monkeypatch, lambda *a, **kw: True)

    lead = _make_lead(
        title="Нужен Telegram бот и FastAPI backend",
        text=(
            "Разработка Telegram бота на aiogram + FastAPI + PostgreSQL. "
            "Без ИП и договора, оплата USDT или Kaspi. Пишите @client_dev"
        ),
        budget="2000 USDT",
        budget_usd=2000,
        stack=["python", "fastapi", "aiogram", "postgresql"],
        relevance_score=60,
        is_kzt_payment=True,
        is_crypto_payment=True,
        contact="@client_dev",
    )

    qb = score_lead_quality(lead)

    assert qb.blocked is False
    assert qb.block_reason == ""
    assert qb.docs_free_score == 12
    assert qb.reachability_score == 10
    assert qb.payment_bonus >= 27  # KZT (+15) + crypto (+12)
    assert qb.final_score >= 90
    assert qb.final_score <= 100
    assert "verified_no_docs (+12)" in qb.reasons
    assert "direct_contact (+10)" in qb.reasons
    assert "kzt_kaspi (+15)" in qb.reasons
    assert "crypto (+12)" in qb.reasons


def test_verified_no_docs_bonus_and_raw_score_clamping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_contact_verifier(monkeypatch, lambda *a, **kw: True)

    # Case 1: verified_no_docs gives exact +12 bonus
    _install_fake_docs_shield(
        monkeypatch,
        lambda *a, **kw: SimpleNamespace(
            blocked=False,
            verified_no_docs=True,
            docs_free_score=3,
        ),
    )
    lead = _make_lead(
        text="Без ИП и договора, оплата USDT/Kaspi, пишите @client_ok",
        contact="@client_ok",
        relevance_score=50,
    )
    qb_verified = score_lead_quality(lead)
    assert qb_verified.blocked is False
    assert qb_verified.docs_free_score == 12
    assert "verified_no_docs (+12)" in qb_verified.reasons

    # Case 2: unverified docs_free_score is clamped to [0, 12]
    _install_fake_docs_shield(
        monkeypatch,
        lambda *a, **kw: SimpleNamespace(
            blocked=False,
            verified_no_docs=False,
            docs_free_score=25,
        ),
    )
    qb_clamped_high = score_lead_quality(lead)
    assert qb_clamped_high.docs_free_score == 12
    assert "docs_free (+12)" in qb_clamped_high.reasons

    _install_fake_docs_shield(
        monkeypatch,
        lambda *a, **kw: SimpleNamespace(
            blocked=False,
            verified_no_docs=False,
            docs_free_score=-5,
        ),
    )
    qb_clamped_low = score_lead_quality(lead)
    assert qb_clamped_low.docs_free_score == 0


@pytest.mark.parametrize(
    "text,url,reason",
    [
        ("Заказ на FL.ru, оплата только через СБР", "https://www.fl.ru/projects/1", "platform_wall:fl.ru"),
        ("Нужен кворк на Kwork с безопасной сделкой", "https://kwork.ru/projects/2", "platform_wall:kwork.ru"),
        ("Оплата только по безналу на ИП или ТОО с актами", "", "legal_docs:ip_too"),
        ("Контракт через Deel, нужен KYC и паспорт", "", "kyc_required:deel"),
    ],
)
def test_kyc_walled_or_legal_docs_order_is_blocked_zero(
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    url: str,
    reason: str,
) -> None:
    _install_fake_docs_shield(
        monkeypatch,
        lambda *a, **kw: SimpleNamespace(
            blocked=True,
            block_reason=reason,
            verified_no_docs=False,
            docs_free_score=0,
        ),
    )
    lead = _make_lead(text=text, msg_link=url, relevance_score=85, is_crypto_payment=True)
    qb = score_lead_quality(lead)

    assert qb.blocked is True
    assert qb.final_score == 0
    assert qb.block_reason == reason
    assert qb.docs_free_score == 0
    assert qb.reachability_score == 0
    assert qb.payment_bonus == 0
    assert qb.niche_bonus == 0
    assert qb.risk_penalty == 0
    assert qb.reasons == [f"blocked: {reason}"]


def test_docs_shield_fallback_reason_from_flags_and_alt_attrs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_docs_shield(
        monkeypatch,
        lambda *a, **kw: SimpleNamespace(
            should_block=True,
            reason="",
            flags=["ip_required", "nda"],
        ),
    )
    qb = score_lead_quality(_make_lead(text="Только по ИП и NDA"))
    assert qb.blocked is True
    assert qb.final_score == 0
    assert qb.block_reason == "ip_required, nda"


def test_scam_risk_block_returns_zero_score(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_docs_shield(monkeypatch, lambda *a, **kw: None)
    monkeypatch.setattr(
        scorer,
        "assess_order_risk",
        lambda *a, **kw: SimpleNamespace(
            should_block=True,
            flags=["prepayment_scam"],
            risk_score=95,
            risk_level="critical",
        ),
    )
    qb = score_lead_quality(_make_lead(text="Сомнительная схема быстрого заработка"))
    assert qb.blocked is True
    assert qb.final_score == 0
    assert qb.block_reason == "prepayment_scam"
    assert qb.risk_penalty == 95
    assert qb.reasons == ["blocked: prepayment_scam"]


def test_missing_contact_penalty_on_tg_web_vs_telegram(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_docs_shield(monkeypatch, lambda *a, **kw: None)
    _install_fake_contact_verifier(monkeypatch, lambda *a, **kw: False)

    tg_web_lead = _make_lead(
        text="Нужен простой скрипт на Python без контактов",
        source_type=SOURCE_TG_WEB,
        contact="",
        relevance_score=50,
    )
    tg_lead = _make_lead(
        text="Нужен простой скрипт на Python без контактов",
        source_type="telegram",
        contact="",
        relevance_score=50,
    )

    qb_web = score_lead_quality(tg_web_lead)
    qb_tg = score_lead_quality(tg_lead)

    assert qb_web.reachability_score == -15
    assert "no_direct_contact_tg_web (-15)" in qb_web.reasons
    assert qb_tg.reachability_score == 0
    assert qb_web.final_score == qb_tg.final_score - 15


@pytest.mark.parametrize(
    "lead_kwargs,expected_reachable",
    [
        ({"sender_username": "alice_dev"}, True),
        ({"contact": "@bob_hr"}, True),
        ({"text": "Пишите в личку @charlie_pm"}, True),
        ({"text": "Отправьте резюме на team@example.com"}, True),
        ({"text": "Звоните +7 701 123 45 67"}, True),
        ({"contact": "не указан", "text": "Нет контактов здесь"}, False),
        ({"contact": "unknown", "text": "Нет контактов здесь"}, False),
        ({"contact": "none", "text": "Нет контактов здесь"}, False),
        ({"contact": "-", "text": "Нет контактов здесь"}, False),
        ({"contact": "n/a", "text": "Нет контактов здесь"}, False),
    ],
)
def test_fallback_direct_contact_detection(
    monkeypatch: pytest.MonkeyPatch,
    lead_kwargs: dict[str, Any],
    expected_reachable: bool,
) -> None:
    monkeypatch.setitem(sys.modules, "direct_contact_verifier", None)  # force ImportError
    _install_fake_docs_shield(monkeypatch, lambda *a, **kw: None)

    lead = _make_lead(source_type=SOURCE_TG_WEB, **lead_kwargs)
    qb = score_lead_quality(lead)
    if expected_reachable:
        assert qb.reachability_score == 10
    else:
        assert qb.reachability_score == -15


def test_direct_contact_verifier_object_return_and_alt_fn_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_docs_shield(monkeypatch, lambda *a, **kw: None)
    _install_fake_contact_verifier(
        monkeypatch,
        lambda *a, **kw: SimpleNamespace(has_direct_contact=True),
        attr_name="assess_direct_contact",
    )
    qb = score_lead_quality(_make_lead(source_type=SOURCE_TG_WEB, contact=""))
    assert qb.reachability_score == 10


def test_budget_and_stack_scoring_comparison(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_docs_shield(monkeypatch, lambda *a, **kw: None)
    _install_fake_contact_verifier(monkeypatch, lambda *a, **kw: True)

    strong_lead = _make_lead(
        title="Backend API на FastAPI",
        text="Нужно разработать REST API и Telegram бота, Docker, PostgreSQL, тесты.",
        budget="1500 USD",
        budget_usd=1500,
        stack=["python", "fastapi", "postgresql", "docker"],
        relevance_score=50,
    )
    tiny_lead = _make_lead(
        title="Мелкая правка",
        text="Поправить пару строк в скрипте, бюджет минимальный.",
        budget="15 USD",
        budget_usd=15,
        stack=[],
        relevance_score=50,
    )

    qb_strong = score_lead_quality(strong_lead)
    qb_tiny = score_lead_quality(tiny_lead)

    assert qb_strong.niche_bonus > qb_tiny.niche_bonus
    assert qb_strong.final_score > qb_tiny.final_score


def test_outbound_urls_and_strict_platform_wall_forwarded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_docs(text: str, **kwargs: Any) -> Any:
        captured["docs"] = kwargs
        return SimpleNamespace(blocked=False, verified_no_docs=False, docs_free_score=0)

    def fake_contact(text: str, **kwargs: Any) -> bool:
        captured["contact"] = kwargs
        return True

    _install_fake_docs_shield(monkeypatch, fake_docs)
    _install_fake_contact_verifier(monkeypatch, fake_contact)

    lead = _make_lead(msg_link="https://t.me/channel/42")
    score_lead_quality(lead, outbound_urls=["https://example.org/spec"], strict_platform_wall=False)

    assert captured["docs"]["outbound_urls"] == ["https://example.org/spec"]
    assert captured["docs"]["strict_platform_wall"] is False
    assert captured["contact"]["outbound_urls"] == ["https://example.org/spec"]
    assert captured["contact"]["strict_platform_wall"] is False

    # Defaults to [lead.msg_link] when outbound_urls is omitted
    score_lead_quality(lead)
    assert captured["docs"]["outbound_urls"] == ["https://t.me/channel/42"]


def test_base_score_defaults_to_50_when_relevance_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_docs_shield(monkeypatch, lambda *a, **kw: None)
    _install_fake_contact_verifier(monkeypatch, lambda *a, **kw: False)

    qb = score_lead_quality(_make_lead(relevance_score=0, source_type="telegram"))
    assert "base (50)" in qb.reasons


def test_ranking_multiple_leads(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_docs(text: str, **kwargs: Any) -> Any:
        low = text.lower()
        if "без ип" in low:
            return SimpleNamespace(blocked=False, verified_no_docs=True, docs_free_score=12)
        if "ип" in low or "fl.ru" in low:
            return SimpleNamespace(blocked=True, block_reason="legal_docs")
        return SimpleNamespace(blocked=False, verified_no_docs=False, docs_free_score=0)

    def fake_contact(text: str, **kwargs: Any) -> bool:
        return "@" in text or bool(kwargs.get("contact"))

    _install_fake_docs_shield(monkeypatch, fake_docs)
    _install_fake_contact_verifier(monkeypatch, fake_contact)

    top_lead = _make_lead(
        message_id=1,
        title="Python FastAPI + Telegram бот",
        text="Без ИП и договора, оплата 1200 USDT или Kaspi, пишите @top_client",
        budget="1200 USDT",
        budget_usd=1200,
        is_crypto_payment=True,
        is_kzt_payment=True,
        stack=["python", "fastapi"],
        relevance_score=55,
        contact="@top_client",
    )
    mid_lead = _make_lead(
        message_id=2,
        text="Нужен простой скрипт на Python, бюджет не указан",
        source_type=SOURCE_TG_WEB,
        relevance_score=50,
    )
    blocked_lead = _make_lead(
        message_id=3,
        text="Проект на FL.ru, оплата только на ИП по договору",
        relevance_score=90,
    )

    scored = [(lead.message_id, score_lead_quality(lead)) for lead in (mid_lead, blocked_lead, top_lead)]
    ranked = sorted(scored, key=lambda item: (not item[1].blocked, item[1].final_score), reverse=True)

    assert [item[0] for item in ranked] == [1, 2, 3]
    assert ranked[0][1].final_score > ranked[1][1].final_score
    assert ranked[2][1].blocked is True
    assert ranked[2][1].final_score == 0


def test_score_clamped_to_0_100_range(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_docs_shield(
        monkeypatch,
        lambda *a, **kw: SimpleNamespace(blocked=False, verified_no_docs=True, docs_free_score=12),
    )
    _install_fake_contact_verifier(monkeypatch, lambda *a, **kw: True)

    high = _make_lead(
        text="FastAPI backend, оплата USDT и Kaspi, пишите @vip",
        budget="5000 USDT",
        budget_usd=5000,
        is_crypto_payment=True,
        is_kzt_payment=True,
        relevance_score=95,
        contact="@vip",
    )
    assert score_lead_quality(high).final_score == 100

    _install_fake_docs_shield(monkeypatch, lambda *a, **kw: None)
    _install_fake_contact_verifier(monkeypatch, lambda *a, **kw: False)
    monkeypatch.setattr(
        scorer,
        "assess_order_risk",
        lambda *a, **kw: SimpleNamespace(
            should_block=False,
            flags=["suspicious"],
            risk_score=60,
            risk_level="high",
        ),
    )
    low = _make_lead(
        text="Скрипт",
        source_type=SOURCE_TG_WEB,
        relevance_score=5,
    )
    assert score_lead_quality(low).final_score == 0


def test_format_quality_summary_variants() -> None:
    blocked = QualityBreakdown(
        final_score=0,
        blocked=True,
        block_reason="kyc_required",
        docs_free_score=0,
        reachability_score=0,
        payment_bonus=0,
        niche_bonus=0,
        risk_penalty=0,
        niche="backend",
    )
    blocked_text = format_quality_summary(blocked)
    assert blocked_text == "🚫 Заблокировано (kyc_required) · Score: 0/100"

    blocked_default = QualityBreakdown(
        final_score=0,
        blocked=True,
        block_reason="",
        docs_free_score=0,
        reachability_score=0,
        payment_bonus=0,
        niche_bonus=0,
        risk_penalty=0,
        niche="",
    )
    assert format_quality_summary(blocked_default) == "🚫 Заблокировано (policy_block) · Score: 0/100"

    rich = QualityBreakdown(
        final_score=88,
        blocked=False,
        block_reason="",
        docs_free_score=12,
        reachability_score=10,
        payment_bonus=27,
        niche_bonus=6,
        risk_penalty=5,
        niche="telegram_bot",
    )
    summary = format_quality_summary(rich)
    assert "⭐ 88/100" in summary
    assert "[telegram_bot]" in summary
    assert "no-docs +12" in summary
    assert "contact +10" in summary
    assert "pay +27" in summary
    assert "fit +6" in summary
    assert "risk -5" in summary

    negative_deltas = QualityBreakdown(
        final_score=30,
        blocked=False,
        block_reason="",
        docs_free_score=0,
        reachability_score=-15,
        payment_bonus=0,
        niche_bonus=-5,
        risk_penalty=0,
        niche="general_dev",
    )
    neg_summary = format_quality_summary(negative_deltas)
    assert "contact -15" in neg_summary
    assert "fit -5" in neg_summary

    plain = QualityBreakdown(
        final_score=50,
        blocked=False,
        block_reason="",
        docs_free_score=0,
        reachability_score=0,
        payment_bonus=0,
        niche_bonus=0,
        risk_penalty=0,
        niche="general_dev",
    )
    assert format_quality_summary(plain) == "⭐ 50/100 [general_dev]"
