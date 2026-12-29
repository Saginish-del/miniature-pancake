"""Schema and consistency tests for docs_policy_rules.json vs docs_and_kyc_shield.py."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from docs_and_kyc_shield import BLOCKED_KYC_PLATFORMS, inspect_docs_and_kyc

RULES_PATH = Path(__file__).resolve().parent / "docs_policy_rules.json"

REQUIRED_TOP_LEVEL_KEYS = (
    "version",
    "allowed_payment_rails",
    "blocked_kyc_exchanges",
    "blocked_eor_and_payroll",
    "blocked_cis_kz_legal_docs",
    "blocked_global_kyc_tax",
    "explicit_no_docs_negations",
)

LIST_KEYS = (
    "blocked_kyc_exchanges",
    "blocked_eor_and_payroll",
    "blocked_cis_kz_legal_docs",
    "blocked_global_kyc_tax",
    "explicit_no_docs_negations",
)

KEY_EOR_PLATFORM_TOKENS = (
    "deel.com",
    "remote.com",
    "rippling.com",
    "solarstaff",
    "easystaff",
    "konsol.pro",
    "jump.finance",
    "qugo.ru",
)

REQUIRED_PAYMENT_RAILS_TOKENS = ("USDT", "USDC", "TON", "KZT", "Kaspi")


@pytest.fixture(scope="module")
def policy_rules() -> dict[str, Any]:
    """Load and parse docs_policy_rules.json."""
    assert RULES_PATH.is_file(), f"Missing policy rules file: {RULES_PATH}"
    raw = RULES_PATH.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert isinstance(data, dict), "Top-level JSON structure must be an object"
    return data


def test_required_top_level_keys_present(policy_rules: dict[str, Any]) -> None:
    """Policy JSON must contain all required top-level keys."""
    missing = [key for key in REQUIRED_TOP_LEVEL_KEYS if key not in policy_rules]
    assert not missing, f"Missing required top-level keys: {missing}"


def test_version_and_allowed_payment_rails_types(policy_rules: dict[str, Any]) -> None:
    """Version and allowed_payment_rails must be non-empty strings."""
    assert isinstance(policy_rules["version"], str)
    assert policy_rules["version"].strip()
    assert isinstance(policy_rules["allowed_payment_rails"], str)
    assert policy_rules["allowed_payment_rails"].strip()


@pytest.mark.parametrize("key", LIST_KEYS)
def test_policy_lists_non_empty_and_unique(policy_rules: dict[str, Any], key: str) -> None:
    """Every rule list must be non-empty, contain non-empty strings, and have no duplicates."""
    entries = policy_rules[key]
    assert isinstance(entries, list), f"{key} must be a list"
    assert len(entries) > 0, f"{key} must not be empty"

    seen_normalized: set[str] = set()
    duplicates: list[str] = []
    for entry in entries:
        assert isinstance(entry, str), f"{key} entry must be a string: {entry!r}"
        assert entry.strip(), f"{key} must not contain blank strings"
        normalized = entry.strip().lower()
        if normalized in seen_normalized:
            duplicates.append(entry)
        seen_normalized.add(normalized)

    assert not duplicates, f"{key} contains duplicate entries: {duplicates}"


def test_allowed_payment_rails_contains_required_tokens(policy_rules: dict[str, Any]) -> None:
    """allowed_payment_rails must mention USDT, USDC, TON, KZT, and Kaspi."""
    rails = policy_rules["allowed_payment_rails"]
    for token in REQUIRED_PAYMENT_RAILS_TOKENS:
        assert token in rails, f"Expected '{token}' in allowed_payment_rails: {rails!r}"


def test_all_blocked_kyc_exchanges_are_blocked_by_shield(policy_rules: dict[str, Any]) -> None:
    """Every domain/platform in blocked_kyc_exchanges must be blocked by inspect_docs_and_kyc."""
    exchanges: list[str] = policy_rules["blocked_kyc_exchanges"]
    for domain in exchanges:
        verdict = inspect_docs_and_kyc("", url=f"https://{domain}/task/1")
        assert verdict.blocked is True, f"Expected {domain} to be blocked, got {verdict!r}"
        assert verdict.category == "platform_kyc_wall", (
            f"Expected platform_kyc_wall for {domain}, got {verdict.category!r}"
        )
        assert verdict.docs_free_score == 0


@pytest.mark.parametrize("domain", ("hh.ru", "hh.kz"))
def test_known_job_boards_in_shield_are_blocked(domain: str) -> None:
    """Known KYC-walled job boards referenced by the shield must be blocked."""
    assert domain in BLOCKED_KYC_PLATFORMS
    verdict = inspect_docs_and_kyc("", url=f"https://{domain}/task/1")
    assert verdict.blocked is True
    assert verdict.category == "platform_kyc_wall"


def test_key_blocked_eor_and_payroll_entries_are_blocked(policy_rules: dict[str, Any]) -> None:
    """Key blocked_eor_and_payroll entries must be blocked by inspect_docs_and_kyc."""
    eor_entries: list[str] = policy_rules["blocked_eor_and_payroll"]
    eor_lower = {item.lower() for item in eor_entries}

    for token in KEY_EOR_PLATFORM_TOKENS:
        assert token in eor_lower, f"Expected {token} in blocked_eor_and_payroll"
        verdict = inspect_docs_and_kyc("", url=f"https://{token}/task/1")
        assert verdict.blocked is True, f"Expected EOR {token} to be blocked, got {verdict!r}"
        assert verdict.category == "platform_kyc_wall", (
            f"Expected platform_kyc_wall for {token}, got {verdict.category!r}"
        )

    if "moy_nalog" in eor_lower:
        prose_verdict = inspect_docs_and_kyc("Оплата через мой налог")
        assert prose_verdict.blocked is True
        assert prose_verdict.category == "platform_kyc_wall"


def test_explicit_no_docs_negations_are_verified_not_blocked(policy_rules: dict[str, Any]) -> None:
    """Every explicit_no_docs_negations phrase must pass as verified_no_docs."""
    negations: list[str] = policy_rules["explicit_no_docs_negations"]
    for phrase in negations:
        verdict = inspect_docs_and_kyc(f"Нужен бот, {phrase}")
        assert verdict.blocked is False, f"Negation {phrase!r} was unexpectedly blocked: {verdict!r}"
        assert verdict.is_verified_no_docs is True, (
            f"Expected is_verified_no_docs=True for {phrase!r}, got {verdict!r}"
        )
        assert verdict.category == "verified_no_docs"
