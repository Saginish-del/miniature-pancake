import pytest
from payment_policy import (
    detect_kzt_payment_extended,
    detect_crypto_payment_extended,
)
from budget_intelligence import parse_budget_insight

@pytest.mark.parametrize("text, expected_is_kzt", [
    ("писать в тг", False),
    ("канал в тг", False),
    ("тг бот на python", False),
    ("бот в тг", False),
    ("переходи в тг", False),
    ("150 000 тг", True),
    ("200к тенге", True),
    ("300 000 ₸", True),
    ("KZT", True),
    ("Kaspi Gold", True),
    ("Халык", True),
    ("Freedom Bank", True),
    ("Forte Bank", True),
    ("Jusan", True),
    ("Bereke", True),
    ("BCC", True),
])
def test_kzt_payment_detection(text, expected_is_kzt):
    is_kzt, _ = detect_kzt_payment_extended(text)
    assert is_kzt == expected_is_kzt

@pytest.mark.parametrize("text, expected_is_crypto, expected_methods", [
    ("USDT TRC20", True, ["usdt", "trc20"]),
    ("USDC SPL", True, ["usdc", "spl"]),
    ("USDG", True, ["usdg"]),
    ("500 TON", True, ["ton"]),
    ("10 SOL", True, ["sol"]),
    ("BTC Lightning", True, ["btc", "lightning"]),
    ("ETH", True, ["eth"]),
    ("CryptoBot", True, ["cryptobot"]),
    ("solution", False, []),
    ("button", False, []),
    ("python", False, []),
    ("console", False, []),
    ("tons of money", False, []),
])
def test_crypto_payment_detection(text, expected_is_crypto, expected_methods):
    is_crypto, methods = detect_crypto_payment_extended(text)
    assert is_crypto == expected_is_crypto
    for m in expected_methods:
        assert m in methods

@pytest.mark.parametrize("text, expected_usd, expected_tier", [
    ("$500", 500.0, "high_value"),
    ("150k KZT", 300.0, "high_value"),
    ("100 USDT", 100.0, "standard"),
    ("$5/hr", 5.0, "micro"),
    ("$2000", 2000.0, "high_value"),
    ("$15/hr", 15.0, "standard"),
    ("$1000", 1000.0, "high_value"),
    ("50 тг", 0.1, "micro"),
    ("1000000 тенге", 2000.0, "high_value"),
    ("10 BTC", 650000.0, "high_value"),
    ("0.5 ETH", 1500.0, "high_value"),
])
def test_budget_parsing(text, expected_usd, expected_tier):
    insight = parse_budget_insight(text)
    assert insight.usd_estimate == expected_usd
    assert insight.tier == expected_tier

def test_edge_case_kzt_variants():
    assert detect_kzt_payment_extended("на Kaspi")[0] is True
    assert detect_kzt_payment_extended("скинь на халык")[0] is True
    assert detect_kzt_payment_extended("жду 50000 тг")[0] is True
    assert detect_kzt_payment_extended("оплата в тг")[0] is True