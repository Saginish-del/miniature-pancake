"""Comprehensive unit test suite for ``us_usd_policy.py`` and ``us_usd_policy_rules.json``."""

from __future__ import annotations

import json
from pathlib import Path
import time
import unittest

from us_usd_policy import (
    USPolicyVerdict,
    detect_card_payout_rails,
    detect_crypto_only_payment,
    detect_us_client_signals,
    detect_us_residency_or_w2_wall,
    detect_usd_fiat_signals,
    format_us_usd_badge,
    inspect_us_usd_order,
)

RULES_PATH = Path(__file__).with_name("us_usd_policy_rules.json")


class TestRulebookSchema(unittest.TestCase):
    """Validate ``us_usd_policy_rules.json`` structure and required keys."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.rules = json.loads(RULES_PATH.read_text(encoding="utf-8"))

    def test_top_level_schema_and_required_keys(self) -> None:
        required = {
            "version",
            "schema",
            "us_client_signals",
            "crypto_only_block",
            "us_residency_w2_walls",
            "worldwide_friendly_signals",
            "card_payout_rails",
            "negation_phrases",
            "usd_rate_tiers",
        }
        self.assertTrue(required.issubset(self.rules.keys()))
        self.assertEqual(self.rules["schema"], "tg-scout.us-usd-card-policy.v1")
        self.assertIsInstance(self.rules["version"], str)

    def test_nested_sections_non_empty(self) -> None:
        us_sig = self.rules["us_client_signals"]
        for key in ("keywords", "timezones", "cities_states"):
            self.assertIsInstance(us_sig[key], list)
            self.assertGreater(len(us_sig[key]), 0)

        crypto = self.rules["crypto_only_block"]
        for key in ("tokens", "platforms", "chains", "phrases"):
            self.assertIsInstance(crypto[key], list)
            self.assertGreater(len(crypto[key]), 0)

        walls = self.rules["us_residency_w2_walls"]
        for key in (
            "w2_and_employment",
            "residency_and_work_auth",
            "us_tax_and_identity",
            "clearance_and_onsite",
        ):
            self.assertIsInstance(walls[key], list)
            self.assertGreater(len(walls[key]), 0)

        self.assertGreater(len(self.rules["worldwide_friendly_signals"]), 0)
        self.assertGreater(len(self.rules["negation_phrases"]), 0)

    def test_card_payout_rails_entries_valid(self) -> None:
        rails = self.rules["card_payout_rails"]
        expected_rails = {
            "wise",
            "payoneer",
            "paysend",
            "remitly",
            "visa_direct",
            "mastercard_send",
            "swift_wire",
            "revolut",
            "paypal_to_card",
            "stripe_direct",
            "direct_usd_invoice",
        }
        self.assertTrue(expected_rails.issubset(rails.keys()))
        entry_keys = {
            "display_name",
            "supports_kz_card",
            "typical_fee_pct",
            "fixed_fee_usd",
            "eta_hours_min",
            "eta_hours_max",
            "docs_friction",
            "keywords",
        }
        for name, cfg in rails.items():
            self.assertTrue(entry_keys.issubset(cfg.keys()), f"Missing keys in {name}")
            self.assertIsInstance(cfg["supports_kz_card"], bool)
            self.assertIsInstance(cfg["keywords"], list)
            self.assertGreater(len(cfg["keywords"]), 0)

    def test_usd_rate_tiers_ordered(self) -> None:
        tiers = self.rules["usd_rate_tiers"]
        for name in ("lowball", "fair", "strong", "premium"):
            self.assertIn(name, tiers)
        self.assertLessEqual(tiers["lowball"]["max_hourly_usd"], tiers["fair"]["min_hourly_usd"])
        self.assertLessEqual(tiers["fair"]["max_hourly_usd"], tiers["strong"]["min_hourly_usd"])
        self.assertLessEqual(tiers["strong"]["max_hourly_usd"], tiers["premium"]["min_hourly_usd"])


class TestUSClientAndUSDFiatSignals(unittest.TestCase):
    """Test US client detection and fiat USD amount parsing."""

    def test_us_client_signals_from_city_state_and_timezone(self) -> None:
        ok, sigs = detect_us_client_signals(
            "US startup in Austin, Texas hiring remote engineer, EST overlap."
        )
        self.assertTrue(ok)
        low = {s.lower() for s in sigs}
        self.assertIn("austin", low)
        self.assertIn("texas", low)
        self.assertIn("est", low)

    def test_us_client_signals_from_source_and_url(self) -> None:
        ok, sigs = detect_us_client_signals(
            "Backend contract role",
            source_key="weworkremotely",
            url="https://weworkremotely.com/remote-jobs/example",
        )
        self.assertTrue(ok)
        self.assertTrue(any(s.startswith("source:") for s in sigs))
        self.assertIn("url:us_board", sigs)

    def test_us_client_signals_negative_case(self) -> None:
        ok, sigs = detect_us_client_signals("Simple landing page redesign, remote.")
        self.assertFalse(ok)
        self.assertEqual(sigs, ())

    def test_usd_fiat_detects_dollar_amounts_and_prose(self) -> None:
        for sample in (
            "Budget: $2,500 fixed",
            "Rate US$65/hr for 3 months",
            "Pay is 1500 USD via Wise",
            "Compensation: USD 3,000/mo",
            "Paid in fiat USD only",
        ):
            with self.subTest(sample=sample):
                ok, sigs = detect_usd_fiat_signals(sample)
                self.assertTrue(ok, f"Expected USD fiat for: {sample}")
                self.assertGreater(len(sigs), 0)

    def test_usd_fiat_rejects_non_usd_dollar_currencies(self) -> None:
        samples = [
            "Budget: CA$1,200 fixed",
            "Rate: $85 CAD per hour",
            "Compensation: AU$90,000",
            "Budget $1,500 AUD",
            "Fee: NZ$750",
            "Budget $750 NZD",
            "Salary: SG$5,000/mo",
            "Budget $5,000 SGD",
            "Payout: HK$12,000",
            "Budget $12,000 HKD",
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                ok, sigs = detect_usd_fiat_signals(sample)
                self.assertFalse(ok, f"Should reject non-USD currency: {sample} (got {sigs})")

    def test_usd_fiat_rejects_dollar_stablecoin_suffix(self) -> None:
        for sample in ("Bounty: $500 USDT", "Reward $1,000 USDC"):
            with self.subTest(sample=sample):
                ok, sigs = detect_usd_fiat_signals(sample)
                self.assertFalse(ok, f"Should reject stablecoin suffix: {sample} (got {sigs})")


class TestCryptoRejectionAndNegation(unittest.TestCase):
    """Test crypto-only / Web3 bounty detection and negation protection."""

    def test_crypto_rejects_stablecoins_usdt_usdc(self) -> None:
        for sample in (
            "Paid 500 USDT TRC20 on completion",
            "Compensation: 1200 USDC via wallet",
        ):
            with self.subTest(sample=sample):
                rejected, matches = detect_crypto_only_payment(sample)
                self.assertTrue(rejected)
                self.assertGreater(len(matches), 0)

    def test_crypto_rejects_ton_sol_eth_btc(self) -> None:
        for sample in (
            "Payout in TON wallet, 50 TON reward",
            "Bounty: 10 SOL for Rust CLI",
            "We pay 0.5 ETH on mainnet",
            "Contract paid in BTC / Bitcoin",
        ):
            with self.subTest(sample=sample):
                rejected, matches = detect_crypto_only_payment(sample)
                self.assertTrue(rejected, f"Expected crypto rejection for: {sample}")
                self.assertGreater(len(matches), 0)

    def test_crypto_rejects_superteam_dework_airdrop_metamask(self) -> None:
        rejected, matches = detect_crypto_only_payment("Superteam bounty for design")
        self.assertTrue(rejected)
        self.assertGreater(len(matches), 0)

        rejected, matches = detect_crypto_only_payment(
            "Build docs site", source_key="dework", url="https://app.dework.xyz/task/123"
        )
        self.assertTrue(rejected)
        self.assertTrue(any("dework" in m.lower() for m in matches))

        rejected, matches = detect_crypto_only_payment("Contributor reward via airdrop")
        self.assertTrue(rejected)
        self.assertGreater(len(matches), 0)

        rejected, matches = detect_crypto_only_payment("Paid via MetaMask payout upon PR merge")
        self.assertTrue(rejected)
        self.assertGreater(len(matches), 0)

    def test_crypto_negation_protects_fiat_usd_orders(self) -> None:
        for sample in (
            "No crypto, USD fiat via Wise only. $2,000 budget.",
            "Not crypto, paid in real USD via Payoneer.",
            "USD fiat only, no USDT/USDC payments.",
        ):
            with self.subTest(sample=sample):
                rejected, matches = detect_crypto_only_payment(sample)
                self.assertFalse(rejected, f"False positive crypto reject: {sample} ({matches})")

    def test_lowercase_sol_and_bare_ton_words_do_not_false_trigger(self) -> None:
        rejected, matches = detect_crypto_only_payment(
            "Looking for a solid engineer to build a solution with a ton of impact, $3,000 USD."
        )
        self.assertFalse(rejected, f"Unexpected crypto match: {matches}")


class TestUSResidencyAndW2Walls(unittest.TestCase):
    """Test W-2, residency, tax, clearance, and on-site US wall detection."""

    def test_w2_only_rejected(self) -> None:
        blocked, cat, matches = detect_us_residency_or_w2_wall(
            "W-2 only contract, no C2C, $70/hr."
        )
        self.assertTrue(blocked)
        self.assertEqual(cat, "w2_employment")
        self.assertGreater(len(matches), 0)

    def test_us_citizens_and_residents_only_rejected(self) -> None:
        for sample in (
            "US citizens only for this role.",
            "US residents only, remote.",
            "Must reside in the United States.",
        ):
            with self.subTest(sample=sample):
                blocked, cat, matches = detect_us_residency_or_w2_wall(sample)
                self.assertTrue(blocked)
                self.assertEqual(cat, "us_residency_only")
                self.assertGreater(len(matches), 0)

    def test_green_card_rejected(self) -> None:
        blocked, cat, matches = detect_us_residency_or_w2_wall(
            "Green Card required, no visa sponsorship."
        )
        self.assertTrue(blocked)
        self.assertIn(cat, ("w2_employment", "us_residency_only"))
        self.assertGreater(len(matches), 0)

    def test_ssn_and_w9_rejected(self) -> None:
        for sample in ("SSN required for onboarding", "Form W-9 required for payouts"):
            with self.subTest(sample=sample):
                blocked, cat, matches = detect_us_residency_or_w2_wall(sample)
                self.assertTrue(blocked)
                self.assertEqual(cat, "us_tax_ssn_w9")
                self.assertGreater(len(matches), 0)

    def test_security_clearance_and_onsite_nyc_rejected(self) -> None:
        blocked, cat, matches = detect_us_residency_or_w2_wall(
            "Active security clearance (TS/SCI) required."
        )
        self.assertTrue(blocked)
        self.assertEqual(cat, "us_clearance_onsite")
        self.assertGreater(len(matches), 0)

        blocked, cat, matches = detect_us_residency_or_w2_wall(
            "On-site in NYC 3 days per week, $150k."
        )
        self.assertTrue(blocked)
        self.assertEqual(cat, "us_clearance_onsite")
        self.assertGreater(len(matches), 0)

    def test_location_us_only_field_rejected(self) -> None:
        blocked, cat, _ = detect_us_residency_or_w2_wall(
            "Python backend developer, $50/hr",
            location="Remote (US only)",
        )
        self.assertTrue(blocked)
        self.assertEqual(cat, "us_residency_only")

    def test_w2_and_us_only_negation_protected(self) -> None:
        for sample in (
            "No W-2 needed, worldwide async contractor, not US-only.",
            "No SSN required; open to international contractors.",
            "W-2 not required, no location restrictions.",
        ):
            with self.subTest(sample=sample):
                blocked, cat, matches = detect_us_residency_or_w2_wall(sample)
                self.assertFalse(blocked, f"False positive wall ({cat}): {sample} ({matches})")


class TestCardPayoutRails(unittest.TestCase):
    """Test card and international USD payout rail detection."""

    def test_detects_major_rails(self) -> None:
        cases = [
            ("Paid via Wise transfer", "wise"),
            ("We send via Paysend to your card", "paysend"),
            ("Monthly Payoneer payout", "payoneer"),
            ("Instant Remitly payout", "remitly"),
            ("Visa Direct card push", "visa_direct"),
            ("International SWIFT wire transfer", "swift_wire"),
        ]
        for text, expected in cases:
            with self.subTest(rail=expected):
                rails = detect_card_payout_rails(text)
                self.assertIn(expected, rails)

    def test_detects_multiple_rails_deduplicated(self) -> None:
        rails = detect_card_payout_rails(
            "Pay via Wise or Payoneer; Wise transfer preferred.",
            title="USD payout via SWIFT",
        )
        self.assertEqual(rails.count("wise"), 1)
        self.assertIn("payoneer", rails)
        self.assertIn("swift_wire", rails)

    def test_no_rails_returns_empty_tuple(self) -> None:
        self.assertEqual(detect_card_payout_rails("Looking for a React developer."), ())


class TestInspectOrderAndBadge(unittest.TestCase):
    """Test end-to-end ``inspect_us_usd_order`` and ``format_us_usd_badge``."""

    def test_allows_legit_worldwide_us_usd_order_with_rails(self) -> None:
        verdict = inspect_us_usd_order(
            "US startup in San Francisco needs Python contractor. "
            "No crypto, USD fiat via Wise or Payoneer only. "
            "No W-2 needed, worldwide async contractor, not US-only. Budget $3,000 USD."
        )
        self.assertIsInstance(verdict, USPolicyVerdict)
        self.assertTrue(verdict.allowed)
        self.assertTrue(verdict.is_us_client)
        self.assertTrue(verdict.is_usd_fiat)
        self.assertTrue(verdict.is_card_payout_compatible)
        self.assertTrue(verdict.is_worldwide_eligible)
        self.assertFalse(verdict.crypto_rejected)
        self.assertFalse(verdict.us_residency_w2_rejected)
        self.assertEqual(verdict.reject_reason, "")
        self.assertIn("wise", verdict.detected_card_rails)
        self.assertIn("payoneer", verdict.detected_card_rails)
        self.assertGreaterEqual(verdict.confidence, 0.9)

        badge = format_us_usd_badge(verdict)
        self.assertEqual(badge, "🇺🇸 USD→CARD [Wise/Payoneer]")

    def test_allowed_badge_without_explicit_rail(self) -> None:
        verdict = inspect_us_usd_order("Remote design task, budget $800 USD, worldwide.")
        self.assertTrue(verdict.allowed)
        self.assertEqual(format_us_usd_badge(verdict), "🇺🇸 USD→CARD")

    def test_rejects_crypto_order_and_formats_badge(self) -> None:
        verdict = inspect_us_usd_order("Smart contract audit, $2,000 paid in USDC on Solana.")
        self.assertFalse(verdict.allowed)
        self.assertTrue(verdict.crypto_rejected)
        self.assertTrue(verdict.reject_reason.startswith("us_crypto_excluded:"))
        self.assertEqual(format_us_usd_badge(verdict), "⛔ CRYPTO_EXCLUDED")

    def test_rejects_w2_wall_order_and_formats_badge(self) -> None:
        verdict = inspect_us_usd_order("Senior engineer, $80/hr, W-2 only, US citizens only.")
        self.assertFalse(verdict.allowed)
        self.assertTrue(verdict.us_residency_w2_rejected)
        self.assertTrue(verdict.reject_reason.startswith("us_w2_residency_wall:"))
        self.assertEqual(format_us_usd_badge(verdict), "⛔ US_ONLY_W2")

    def test_rejects_platform_wall_and_formats_badge(self) -> None:
        verdict = inspect_us_usd_order(
            "Hiring Python dev, $2,000 USD",
            url="https://www.upwork.com/jobs/12345",
        )
        self.assertFalse(verdict.allowed)
        self.assertTrue(verdict.reject_reason.startswith("us_platform_wall:"))
        self.assertEqual(format_us_usd_badge(verdict), "⛔ PLATFORM_WALL")

    def test_rejects_cis_rub_non_usd_and_formats_badge(self) -> None:
        verdict = inspect_us_usd_order("Нужен разработчик, оплата 50000 руб на Сбербанк.")
        self.assertFalse(verdict.allowed)
        self.assertIn("cis_or_rub_signal", verdict.reject_reason)
        self.assertEqual(format_us_usd_badge(verdict), "⛔ NON_USD")

    def test_rejects_missing_explicit_usd_when_required(self) -> None:
        verdict = inspect_us_usd_order("US client needs React contractor worldwide.")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.reject_reason, "us_non_usd: missing_explicit_usd_fiat")
        self.assertEqual(format_us_usd_badge(verdict), "⛔ NON_USD")

    def test_allows_missing_usd_when_flag_disabled(self) -> None:
        verdict = inspect_us_usd_order(
            "US startup in Seattle needs React contractor worldwide.",
            require_explicit_usd=False,
        )
        self.assertTrue(verdict.allowed)

    def test_require_us_signal_flag_enforced(self) -> None:
        verdict = inspect_us_usd_order(
            "Need logo designer, $500 USD via Wise.",
            require_us_signal=True,
        )
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.reject_reason, "us_non_usd: missing_us_client_signal")

    def test_empty_input_is_safe(self) -> None:
        verdict = inspect_us_usd_order("")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.reject_reason, "us_non_usd: missing_explicit_usd_fiat")

    def test_redos_safety_on_large_input(self) -> None:
        adversarial = ("no " * 10000) + "USD 1000 " + ("TON " * 10000)
        start = time.perf_counter()
        verdict = inspect_us_usd_order(adversarial)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        self.assertIsInstance(verdict, USPolicyVerdict)
        self.assertLess(elapsed_ms, 500.0, f"Policy scan too slow: {elapsed_ms:.1f}ms")


if __name__ == "__main__":
    unittest.main()
