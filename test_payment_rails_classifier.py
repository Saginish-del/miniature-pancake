"""Comprehensive pytest suite for payment_rails_classifier."""

from __future__ import annotations

import pytest

import payment_rails_classifier as classifier
from payment_rails_classifier import PaymentRailProfile, classify_payment_rail


# ---------------------------------------------------------------------------
# PaymentRailProfile dataclass tests
# ---------------------------------------------------------------------------


def test_payment_rail_profile_fields_and_slots() -> None:
    profile = PaymentRailProfile(
        rail="direct_crypto_nokyc",
        friction_score=0,
        methods=["usdt_trc20"],
        badge="🪙 Crypto No-KYC",
        is_no_docs_friendly=True,
    )
    assert profile.rail == "direct_crypto_nokyc"
    assert profile.friction_score == 0
    assert profile.methods == ["usdt_trc20"]
    assert profile.badge == "🪙 Crypto No-KYC"
    assert profile.is_no_docs_friendly is True
    assert hasattr(profile, "__slots__")
    with pytest.raises(AttributeError):
        profile.extra_field = "not_allowed"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# 1. Direct Crypto No-KYC
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Оплата в USDT TRC20 сразу после сдачи",
        "Bounty payout in USDC SPL",
        "Оплата в TON на кошелек",
        "Pay in SOL directly to wallet",
        "Оплата в BTC без посредников",
        "Payment in ETH",
    ],
)
def test_direct_crypto_nokyc_text(text: str) -> None:
    profile = classify_payment_rail(text)
    assert profile.rail == "direct_crypto_nokyc"
    assert profile.friction_score == 0
    assert profile.badge == "🪙 Crypto No-KYC"
    assert profile.is_no_docs_friendly is True
    assert len(profile.methods) >= 1


def test_direct_crypto_nokyc_via_source_key(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_detect_crypto(body: str, *, source_key: str = "") -> tuple[bool, list[str]]:
        if source_key in ("superteam", "github_bounties"):
            return True, [f"source:{source_key}"]
        return False, []

    monkeypatch.setattr(classifier, "detect_crypto_payment_extended", fake_detect_crypto)
    monkeypatch.setattr(classifier, "detect_kzt_payment_extended", lambda body: (False, []))
    monkeypatch.setattr(classifier, "detect_legal_docs_requirement", lambda body: (False, ""))

    for src in ("superteam", "github_bounties"):
        profile = classify_payment_rail("Build a Solana CLI tool", source_key=src)
        assert profile.rail == "direct_crypto_nokyc"
        assert profile.friction_score == 0
        assert profile.badge == "🪙 Crypto No-KYC"
        assert profile.is_no_docs_friendly is True
        assert profile.methods == [f"source:{src}"]


# ---------------------------------------------------------------------------
# 2. Direct Kazakhstan KZT P2P
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Оплата 50000 тенге сразу на руки",
        "Бюджет 120 000 ₸",
        "Оплата в KZT без договора",
        "Переведу на Kaspi Gold",
        "Оплата на карту Halyk Bank",
        "Перевод на Freedom Bank",
        "Оплата через Forte Bank",
        "Перевод на Jusan",
        "Оплата на карту Bereke",
    ],
)
def test_direct_kzt_kaspi(text: str) -> None:
    profile = classify_payment_rail(text)
    assert profile.rail == "direct_kzt_kaspi"
    assert profile.friction_score == 0
    assert profile.badge == "🔥 Kaspi/KZT (без доков)"
    assert profile.is_no_docs_friendly is True
    assert len(profile.methods) >= 1


# ---------------------------------------------------------------------------
# 3. Hybrid Crypto + KZT
# ---------------------------------------------------------------------------


def test_hybrid_crypto_and_kzt_in_text() -> None:
    profile = classify_payment_rail("Оплата в USDT TRC20 или на Kaspi Gold в тенге")
    assert profile.rail == "direct_crypto_nokyc"
    assert profile.friction_score == 0
    assert profile.badge == "🪙 Crypto No-KYC"
    assert profile.is_no_docs_friendly is True
    assert len(profile.methods) >= 2
    assert len(profile.methods) == len(set(profile.methods))


def test_hybrid_crypto_source_key_with_kzt_text_prefers_kzt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_detect_crypto(body: str, *, source_key: str = "") -> tuple[bool, list[str]]:
        if source_key == "superteam":
            return True, ["source_crypto"]
        return False, []

    monkeypatch.setattr(classifier, "detect_crypto_payment_extended", fake_detect_crypto)
    monkeypatch.setattr(classifier, "detect_kzt_payment_extended", lambda body: (True, ["kaspi"]))
    monkeypatch.setattr(classifier, "detect_legal_docs_requirement", lambda body: (False, ""))

    profile = classify_payment_rail("Оплата на Kaspi", source_key="superteam")
    assert profile.rail == "direct_kzt_kaspi"
    assert profile.friction_score == 0
    assert profile.badge == "🔥 Kaspi/KZT (без доков)"
    assert profile.is_no_docs_friendly is True
    assert profile.methods == ["source_crypto", "kaspi"]


# ---------------------------------------------------------------------------
# 4. CIS/RU Direct Card P2P
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_method"),
    [
        ("Оплата переводом на карту физлица", "card_transfer"),
        ("Перевод на карту РФ после проверки", "card_transfer"),
        ("Оплата по СБП без лишних формальностей", "sbp"),
        ("Переведу на Сбербанк", "sber"),
        ("Оплата на Тинькофф", "tbank"),
        ("Перевод на Т-Банк", "tbank"),
        ("Оплата на Альфа-Банк", "alfa"),
        ("Перевод на ВТБ", "vtb"),
        ("Оплата на ЮMoney", "yoomoney"),
        ("Оплата на QIWI кошелек", "qiwi"),
        ("Перевод на WebMoney", "webmoney"),
        ("Оплата через p2p", "p2p"),
        ("Прямой перевод исполнителю", "direct_transfer"),
    ],
)
def test_direct_cis_p2p(text: str, expected_method: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # Ensure "без договора" / other keywords are evaluated cleanly against CIS P2P rules
    monkeypatch.setattr(classifier, "detect_legal_docs_requirement", lambda body: (False, ""))
    profile = classify_payment_rail(text)
    assert profile.rail == "direct_cis_p2p"
    assert profile.friction_score == 20
    assert profile.badge == "⚡ Прямой перевод"
    assert profile.is_no_docs_friendly is True
    assert expected_method in profile.methods


# ---------------------------------------------------------------------------
# 5. Direct Global Freelance Rails
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_method"),
    [
        ("Pay via PayPal", "paypal"),
        ("Payout to Payoneer", "payoneer"),
        ("Transfer via Wise", "wise"),
        ("Send via TransferWise", "wise"),
        ("Payment to Revolut", "revolut"),
        ("Direct Stripe payout", "stripe"),
        ("Pay via Skrill", "skrill"),
        ("Tip on Ko-fi", "ko_fi"),
        ("Buy me a coffee", "buymeacoffee"),
        ("GitHub Sponsors", "github_sponsors"),
        ("Support on Patreon", "patreon"),
        ("Checkout via polar.sh", "polar"),
        ("Sold on Gumroad", "gumroad"),
        ("Paid via LemonSqueezy", "lemonsqueezy"),
        ("Pay via Venmo", "venmo"),
        ("Send with Zelle", "zelle"),
        ("Cash App transfer", "cashapp"),
    ],
)
def test_direct_global_freelance(text: str, expected_method: str) -> None:
    profile = classify_payment_rail(text)
    assert profile.rail == "direct_global_freelance"
    assert profile.friction_score == 30
    assert profile.badge == "🌍 Direct Global"
    assert profile.is_no_docs_friendly is True
    assert expected_method in profile.methods


# ---------------------------------------------------------------------------
# 6. Blocked KYC-walled / Legal-docs / EOR / Escrow Rails
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_method"),
    [
        ("Работаем только через СБР", "sbr"),
        ("Оплата через безопасную сделку", "safe_deal"),
        ("Бюджет зарезервирован в сейфе", "safe_escrow"),
        ("Выплата через Solar Staff", "solarstaff"),
        ("Оформление через solarstaff.com", "solarstaff"),
        ("Контракт на deel.com", "deel.com"),
        ("Выплаты через easystaff.io", "easystaff"),
        ("Оформление через konsol.pro", "konsol.pro"),
        ("Заказ размещен на upwork.com", "upwork.com"),
        ("Работа на kwork.ru", "kwork.ru"),
        ("Проект на fl.ru", "fl.ru"),
        ("Заказ на fiverr.com", "fiverr.com"),
        ("Проект на freelancehunt.com", "freelancehunt.com"),
    ],
)
def test_platform_wall_and_escrow_text(text: str, expected_method: str) -> None:
    profile = classify_payment_rail(text)
    assert profile.rail == "platform_escrow_kyc"
    assert profile.friction_score == 85
    assert profile.badge == "🚫 Биржа/KYC"
    assert profile.is_no_docs_friendly is False
    assert expected_method in profile.methods


@pytest.mark.parametrize(
    ("url", "outbound_urls", "expected_method"),
    [
        ("https://app.upwork.com/jobs/123", (), "upwork.com"),
        ("https://kwork.ru/projects/456", (), "kwork.ru"),
        ("https://www.fl.ru/projects/789", (), "fl.ru"),
        ("", ["https://my.solarstaff.com/task/1"], "solarstaff"),
        ("", ["https://app.easystaff.io/offer"], "easystaff"),
        ("", ["https://konsol.pro/invite/abc"], "konsol.pro"),
        ("deel.com/contracts/1", (), "deel.com"),
    ],
)
def test_platform_wall_urls_and_outbound_urls(
    url: str,
    outbound_urls: tuple[str, ...],
    expected_method: str,
) -> None:
    profile = classify_payment_rail("Нужен разработчик", url=url, outbound_urls=outbound_urls)
    assert profile.rail == "platform_escrow_kyc"
    assert profile.friction_score == 85
    assert profile.badge == "🚫 Биржа/KYC"
    assert profile.is_no_docs_friendly is False
    assert expected_method in profile.methods


def test_legal_docs_b2b_real_ip_contract() -> None:
    profile = classify_payment_rail("Оплата только на ИП по договору и акту")
    assert profile.rail == "legal_invoice_b2b"
    assert profile.friction_score == 100
    assert profile.badge == "🚫 ИП/Документы"
    assert profile.is_no_docs_friendly is False
    assert len(profile.methods) >= 1


@pytest.mark.parametrize(
    ("legal_reason", "expected_methods"),
    [
        ("ip_ooo_contract", ["ip_ooo_contract"]),
        ("too_esf_avr", ["too_esf_avr"]),
        ("w8ben_tax_form", ["w8ben_tax_form"]),
        ("", ["legal_docs"]),
    ],
)
def test_legal_docs_b2b_branches(
    legal_reason: str,
    expected_methods: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        classifier,
        "detect_legal_docs_requirement",
        lambda body: (True, legal_reason),
    )
    profile = classify_payment_rail("Нужен ИП / ТОО / ЭСФ / АВР / W-8BEN")
    assert profile.rail == "legal_invoice_b2b"
    assert profile.friction_score == 100
    assert profile.badge == "🚫 ИП/Документы"
    assert profile.is_no_docs_friendly is False
    assert profile.methods == expected_methods


def test_kyc_required_branch_overrides_global_stripe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        classifier,
        "detect_legal_docs_requirement",
        lambda body: (True, "kyc_required"),
    )
    profile = classify_payment_rail("Stripe Connect KYC verification required")
    assert profile.rail == "platform_escrow_kyc"
    assert profile.friction_score == 85
    assert profile.badge == "🚫 Биржа/KYC"
    assert profile.is_no_docs_friendly is False
    assert profile.methods == ["kyc_required"]


# ---------------------------------------------------------------------------
# 7. Unspecified / Unknown Rail & Edge Cases
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "Нужно сверстать лендинг на HTML/CSS, бюджет 15000",
    ],
)
def test_unknown_payment_rail(text: str) -> None:
    profile = classify_payment_rail(text)
    assert profile.rail == "unknown"
    assert profile.friction_score == 50
    assert profile.methods == []
    assert profile.badge == "❓ Не указано"
    assert profile.is_no_docs_friendly is False


def test_malformed_urls_do_not_crash() -> None:
    profile = classify_payment_rail(
        "Оплата в USDT TRC20",
        url="http://[::1",
        outbound_urls=["", "   ", "not a valid url"],
    )
    assert profile.rail == "direct_crypto_nokyc"
    assert profile.friction_score == 0


# ---------------------------------------------------------------------------
# 8. Priority Ordering & Deduplication
# ---------------------------------------------------------------------------


def test_priority_legal_overrides_platform_and_crypto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        classifier,
        "detect_legal_docs_requirement",
        lambda body: (True, "ip_required"),
    )
    profile = classify_payment_rail(
        "ИП договор, работа на upwork.com, оплата USDT TRC20 и PayPal",
        url="https://upwork.com/jobs/1",
    )
    assert profile.rail == "legal_invoice_b2b"
    assert profile.friction_score == 100


def test_priority_platform_overrides_crypto_and_kzt() -> None:
    profile = classify_payment_rail(
        "Безопасная сделка, возможна оплата USDT TRC20 или Kaspi Gold",
        url="https://kwork.ru/projects/1",
    )
    assert profile.rail == "platform_escrow_kyc"
    assert profile.friction_score == 85
    assert "kwork.ru" in profile.methods
    assert "safe_deal" in profile.methods


def test_priority_cis_p2p_overrides_global() -> None:
    profile = classify_payment_rail("Оплата на карту РФ или PayPal")
    assert profile.rail == "direct_cis_p2p"
    assert profile.friction_score == 20
    assert "card_transfer" in profile.methods


def test_platform_methods_are_deduplicated() -> None:
    profile = classify_payment_rail(
        "Проект на upwork.com",
        url="https://upwork.com/jobs/1",
        outbound_urls=["https://www.upwork.com/jobs/2"],
    )
    assert profile.methods.count("upwork.com") == 1
