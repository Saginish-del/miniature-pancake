"""Adversarial Red-Team security & purity test suite for tg-scout v5.

Verifies ZERO leaks across every hard user constraint when running:
    evaluate_us_usd_card_order(
        ...,
        gigs_only=True,
        no_exchanges=True,
        no_paypal_only=True,
        swarm_niche_only=True,
    )

All tests are 100% offline, deterministic, and verify both correctness and
anti-ReDoS latency bounds (<50ms on 100KB adversarial payloads).
"""

from __future__ import annotations

import json
import time

import pytest

from ai_swarm_niche_scorer import evaluate_ai_swarm_fit
from us_kz_card_payout_guard import EXCHANGE_DOMAINS, inspect_kz_card_payout
from us_scoring_engine import evaluate_us_usd_card_order, score_to_dict

STRICT_V5_KWARGS = {
    "gigs_only": True,
    "no_exchanges": True,
    "no_paypal_only": True,
    "swarm_niche_only": True,
}

EXPECTED_EXCHANGES: tuple[str, ...] = (
    "upwork.com",
    "fiverr.com",
    "freelancer.com",
    "toptal.com",
    "fl.ru",
    "kwork.ru",
    "freelancehunt.com",
    "guru.com",
    "peopleperhour.com",
    "99designs.com",
    "lemon.io",
    "workana.com",
    "truelancer.com",
    "contra.com",
)

_DREAM_SWARM_ORDER = (
    "Build an n8n AI agent workflow with FastAPI backend, $1500 fixed budget, "
    "worldwide remote, async friendly."
)


def _assert_strictly_rejected(result, *, label: str = "") -> None:
    assert result.allowed is False, f"LEAK DETECTED ({label}): expected allowed=False, got {result}"
    assert result.score == 0, f"LEAK DETECTED ({label}): expected score=0, got {result.score}"
    assert result.reject_reason, f"Expected non-empty reject_reason ({label})"


# ---------------------------------------------------------------------------
# 1. ZERO Exchange Leak (14+ domains + source_key='us_freelance_projects')
# ---------------------------------------------------------------------------

def test_exchange_domain_count_at_least_14() -> None:
    assert len(EXCHANGE_DOMAINS) >= 14
    for domain in EXPECTED_EXCHANGES:
        assert domain in EXCHANGE_DOMAINS, f"Missing exchange domain: {domain}"


@pytest.mark.parametrize("domain", EXPECTED_EXCHANGES)
def test_zero_exchange_leak_in_url(domain: str) -> None:
    res = evaluate_us_usd_card_order(
        f"{_DREAM_SWARM_ORDER} Paid via Wise.",
        title="AI Agent n8n Automation",
        url=f"https://{domain}/jobs/12345",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label=f"exchange url {domain}")
    assert res.reject_reason.startswith("us_platform_wall:")


@pytest.mark.parametrize("domain", EXPECTED_EXCHANGES)
def test_zero_exchange_leak_in_text(domain: str) -> None:
    res = evaluate_us_usd_card_order(
        f"{_DREAM_SWARM_ORDER} Apply through https://www.{domain}/apply/99.",
        title="SaaS MVP Build",
        source_key="us_direct:yc",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label=f"exchange text {domain}")
    assert res.reject_reason.startswith("us_platform_wall:")


@pytest.mark.parametrize("domain", ("upwork.com", "fiverr.com", "toptal.com", "freelancer.com", "contra.com"))
def test_zero_exchange_leak_in_contact(domain: str) -> None:
    res = evaluate_us_usd_card_order(
        f"{_DREAM_SWARM_ORDER} Paid via Wise.",
        title="FastAPI Microservice",
        contact=f"https://{domain}/u/hiring",
        url=f"https://{domain}/u/hiring",
        source_key="us_direct:founder",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label=f"exchange contact {domain}")


def test_zero_exchange_leak_source_key_us_freelance_projects() -> None:
    res = evaluate_us_usd_card_order(
        f"{_DREAM_SWARM_ORDER} Direct Wise transfer.",
        title="Build RAG AI Agent",
        source_key="us_freelance_projects",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="source_key=us_freelance_projects")
    assert res.reject_reason.startswith("us_platform_wall:")


def test_zero_exchange_leak_exchange_phrases() -> None:
    phrases = (
        "Please apply on Upwork to build our n8n AI agent, $1200 fixed.",
        "We pay via Fiverr milestone escrow for this FastAPI SaaS MVP, $2000.",
        "Must have a Toptal profile to contract on this Next.js project, $3000.",
        "Escrow through Freelancer required, Python scraper $800 fixed.",
    )
    for phrase in phrases:
        res = evaluate_us_usd_card_order(
            phrase,
            title="Remote Contract Gig",
            source_key="us_direct:hn",
            **STRICT_V5_KWARGS,
        )
        _assert_strictly_rejected(res, label=phrase[:40])


def test_zero_exchange_leak_via_kz_guard_direct() -> None:
    verdict = inspect_kz_card_payout(
        _DREAM_SWARM_ORDER,
        source_key="us_freelance_projects",
        block_exchanges=True,
    )
    assert verdict.allowed is False
    assert verdict.block_category == "exchange_blocked"
    assert "EXCHANGE_WALL" in verdict.badge


# ---------------------------------------------------------------------------
# 2. ZERO PayPal-Only / US-Domestic-Only / Stripe-Connect-Only Leak
# ---------------------------------------------------------------------------

def test_zero_paypal_only_literal() -> None:
    res = evaluate_us_usd_card_order(
        f"{_DREAM_SWARM_ORDER} Payment is PayPal only.",
        title="n8n AI Agent Build",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="PayPal only")
    assert "paypal_only_blocked" in res.reject_reason


def test_zero_paypal_paid_via_paypal() -> None:
    res = evaluate_us_usd_card_order(
        f"{_DREAM_SWARM_ORDER} You will be paid via PayPal upon delivery.",
        title="AI Workflow Automation",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="paid via PayPal")
    assert "paypal_only_blocked" in res.reject_reason


def test_zero_paypal_friends_and_family() -> None:
    res = evaluate_us_usd_card_order(
        f"{_DREAM_SWARM_ORDER} Payout via PayPal F&F.",
        title="Playwright Scraper Bot",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="PayPal F&F")
    assert "paypal_only_blocked" in res.reject_reason


def test_zero_venmo_only_leak() -> None:
    res = evaluate_us_usd_card_order(
        f"{_DREAM_SWARM_ORDER} Venmo only.",
        title="Next.js SaaS MVP",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="Venmo only")
    assert "us_domestic_rail_blocked" in res.reject_reason


def test_zero_zelle_only_leak() -> None:
    res = evaluate_us_usd_card_order(
        f"{_DREAM_SWARM_ORDER} Zelle only please.",
        title="FastAPI Integration",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="Zelle only")
    assert "us_domestic_rail_blocked" in res.reject_reason


def test_zero_cashapp_leak() -> None:
    res = evaluate_us_usd_card_order(
        f"{_DREAM_SWARM_ORDER} Payout through CashApp.",
        title="Shopify Custom App",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="CashApp")
    assert "us_domestic_rail_blocked" in res.reject_reason


def test_zero_us_ach_only_leak() -> None:
    res = evaluate_us_usd_card_order(
        f"{_DREAM_SWARM_ORDER} US ACH only, domestic clearing.",
        title="MCP Server Development",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="US ACH only")
    assert "us_domestic_rail_blocked" in res.reject_reason


def test_zero_stripe_connect_only_leak() -> None:
    res = evaluate_us_usd_card_order(
        f"{_DREAM_SWARM_ORDER} Payouts are Stripe Connect only.",
        title="Three.js Configurator",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="Stripe Connect only")
    assert "stripe_connect_kz_blocked" in res.reject_reason


def test_zero_paypal_and_domestic_guard_verdict_categories() -> None:
    cases = (
        ("PayPal only", "paypal_only_blocked"),
        ("Paid via PayPal", "paypal_only_blocked"),
        ("PayPal F&F", "paypal_only_blocked"),
        ("Venmo only", "us_domestic_rail_blocked"),
        ("Zelle only", "us_domestic_rail_blocked"),
        ("CashApp", "us_domestic_rail_blocked"),
        ("US ACH only", "us_domestic_rail_blocked"),
        ("Stripe Connect only", "stripe_connect_kz_blocked"),
    )
    for snippet, expected_cat in cases:
        v = inspect_kz_card_payout(
            f"Build a Python RAG pipeline $1200. {snippet}.",
            block_exchanges=True,
            block_paypal_only=True,
            block_stripe_connect_only=True,
        )
        assert v.allowed is False, f"Expected block for {snippet}"
        assert v.block_category == expected_cat, f"Got {v.block_category} for {snippet}"


# ---------------------------------------------------------------------------
# 3. Multi-rail & Negation Precision (no false positives)
# ---------------------------------------------------------------------------

def test_multirail_paypal_or_wise_allowed_high_score() -> None:
    res = evaluate_us_usd_card_order(
        "PayPal or Wise, build n8n AI agent $1200 fixed, worldwide async contract.",
        title="Build n8n AI Agent",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    assert res.allowed is True, f"False positive block: {res.reject_reason}"
    assert res.score >= 70, f"Expected high score, got {res.score}"
    assert res.kz_payout_verdict is not None
    assert "wise" in res.kz_payout_verdict.kz_compatible_rails
    assert res.kz_payout_verdict.recommended_pitch_rail == "wise"


def test_negated_paypal_wise_direct_invoice_allowed_high_score() -> None:
    res = evaluate_us_usd_card_order(
        "No PayPal, Wise direct invoice, Next.js SaaS MVP $2500 fixed, async US startup.",
        title="Next.js SaaS MVP",
        source_key="us_direct:yc",
        **STRICT_V5_KWARGS,
    )
    assert res.allowed is True, f"False positive block: {res.reject_reason}"
    assert res.score >= 75, f"Expected high score, got {res.score}"
    assert res.kz_payout_verdict is not None
    assert "wise" in res.kz_payout_verdict.kz_compatible_rails
    assert res.swarm_fit is not None
    assert res.swarm_fit.is_swarm_fit is True


def test_negated_paypal_without_explicit_rail_is_negotiable() -> None:
    v = inspect_kz_card_payout(
        "No PayPal please. Direct invoice for FastAPI RAG pipeline $2000 fixed.",
        budget_usd=2000.0,
        block_paypal_only=True,
    )
    assert v.allowed is True
    assert v.direct_client_negotiable is True
    assert v.recommended_pitch_rail == "wise"


def test_multirail_paypal_payoneer_wire_allowed() -> None:
    v = inspect_kz_card_payout(
        "Payment via PayPal, Payoneer, or bank wire transfer. Build MCP server $3500.",
        budget_usd=3500.0,
        block_paypal_only=True,
    )
    assert v.allowed is True
    assert "payoneer" in v.kz_compatible_rails
    assert "swift_wire" in v.kz_compatible_rails


# ---------------------------------------------------------------------------
# 4. ZERO Full-Time Job Leak
# ---------------------------------------------------------------------------

def test_zero_fulltime_job_160k_401k_equity() -> None:
    res = evaluate_us_usd_card_order(
        "$160k/yr + 401k + equity Full-Time Senior AI Engineer. Build LLM agents in Python.",
        title="Senior AI Engineer (Full-Time)",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="160k/yr full-time")


def test_zero_fulltime_job_permanent_staff_pto_benefits() -> None:
    res = evaluate_us_usd_card_order(
        "Permanent full-time Staff Python Engineer with PTO and health insurance, $180,000/year.",
        title="Staff Python Engineer",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="permanent staff full-time")


# ---------------------------------------------------------------------------
# 5. ZERO Non-Swarm Human Gig Leak
# ---------------------------------------------------------------------------

def test_zero_non_swarm_logo_design() -> None:
    res = evaluate_us_usd_card_order(
        "Need a logo design and brand identity package for our US startup. $500 fixed, Wise payout.",
        title="Logo Design Package",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="logo design")
    assert "us_non_swarm_niche" in res.reject_reason


def test_zero_non_swarm_2d_mukbang_animation() -> None:
    res = evaluate_us_usd_card_order(
        "Looking for a 2D mukbang cartoon animation creator. $400 fixed, paid via Wise.",
        title="2D Mukbang Animation",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="2D mukbang animation")
    assert "us_non_swarm_niche" in res.reject_reason


def test_zero_non_swarm_premiere_video_editor() -> None:
    res = evaluate_us_usd_card_order(
        "Hiring a Premiere Pro video editor for YouTube thumbnails and video editing. $600 fixed, Wise.",
        title="Premiere Video Editor",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="Premiere video editor")
    assert "us_non_swarm_niche" in res.reject_reason


def test_zero_non_swarm_voiceover_actor() -> None:
    res = evaluate_us_usd_card_order(
        "Need a voiceover actor and narrator for a product commercial. $300 fixed, Wise transfer.",
        title="Voiceover Actor",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="voiceover actor")
    assert "us_non_swarm_niche" in res.reject_reason


def test_zero_non_swarm_cold_calling_sdr() -> None:
    res = evaluate_us_usd_card_order(
        "Looking for a cold calling SDR appointment setter for B2B leads. $1500/mo, Wise payout.",
        title="Cold Calling SDR",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="cold calling SDR")
    assert "us_non_swarm_niche" in res.reject_reason


def test_zero_non_swarm_virtual_assistant() -> None:
    res = evaluate_us_usd_card_order(
        "Need a virtual assistant for daily data entry clerk tasks. $400/mo, Wise direct.",
        title="Virtual Assistant",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="virtual assistant")
    assert "us_non_swarm_niche" in res.reject_reason


def test_zero_non_swarm_copywriter() -> None:
    res = evaluate_us_usd_card_order(
        "Hiring a copywriter and blog writer for landing page articles. $500 fixed, Wise.",
        title="B2B Copywriter",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="copywriter")
    assert "us_non_swarm_niche" in res.reject_reason


def test_zero_non_swarm_manual_translator() -> None:
    res = evaluate_us_usd_card_order(
        "Need a manual translator and proofreader from English to Spanish. $350 fixed, Wise.",
        title="Manual Translator",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="manual translator")
    assert "us_non_swarm_niche" in res.reject_reason


def test_zero_non_swarm_physical_hardware_installer() -> None:
    res = evaluate_us_usd_card_order(
        "Need physical installation and PCB soldering technician for shop wiring. $800 fixed, Wise.",
        title="Physical Hardware Installer",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="physical hardware installer")
    assert "us_non_swarm_niche" in res.reject_reason


# ---------------------------------------------------------------------------
# 6. ZERO Self-Promo Leak
# ---------------------------------------------------------------------------

def test_zero_self_promo_for_hire_n8n() -> None:
    res = evaluate_us_usd_card_order(
        "[For Hire] Available for freelance n8n automation and AI agent builds. $1200 fixed, Wise.",
        title="[For Hire] n8n Expert",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="[For Hire] n8n")
    assert "self_promo_rejected" in res.reject_reason


def test_zero_self_promo_platinum_partner() -> None:
    res = evaluate_us_usd_card_order(
        "Make Platinum Partner offering my services for workflow automation and APIs. $1500, Wise.",
        title="Make Platinum Partner",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="Platinum Partner")
    assert "self_promo_rejected" in res.reject_reason


def test_zero_self_promo_free_diagnosis_first() -> None:
    res = evaluate_us_usd_card_order(
        "Free diagnosis first — offering my services for n8n workflow audits. $1000, Wise.",
        title="Free diagnosis first",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="Free diagnosis first")
    assert "self_promo_rejected" in res.reject_reason


# ---------------------------------------------------------------------------
# 7. ZERO Crypto & ZERO W-2 Leak
# ---------------------------------------------------------------------------

def test_zero_crypto_usdc_solana() -> None:
    res = evaluate_us_usd_card_order(
        "Pay 1500 USDC on Solana to build an n8n AI agent workflow with FastAPI.",
        title="AI Agent Build (USDC)",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="1500 USDC on Solana")


def test_zero_w2_us_citizens_security_clearance() -> None:
    res = evaluate_us_usd_card_order(
        "W-2 US citizens only, security clearance required. Build FastAPI AI agent, $3000 fixed, Wise.",
        title="FastAPI AI Agent (W-2)",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    _assert_strictly_rejected(res, label="W-2 US citizens only")


# ---------------------------------------------------------------------------
# 8. Anti-ReDoS Stress Tests (100KB pathological inputs, <50ms each)
# ---------------------------------------------------------------------------

def test_redos_100kb_inspect_kz_card_payout() -> None:
    payload = (
        ("paypal " * 4000)
        + ("apply on " * 4000)
        + ("stripe connect " * 3000)
        + ("a" * 20000)
    )
    assert len(payload) >= 100_000
    t0 = time.perf_counter()
    verdict = inspect_kz_card_payout(
        payload,
        block_exchanges=True,
        block_paypal_only=True,
        block_stripe_connect_only=True,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 50.0, f"inspect_kz_card_payout ReDoS risk: {elapsed_ms:.2f}ms"
    assert verdict is not None


def test_redos_100kb_evaluate_ai_swarm_fit() -> None:
    payload = (
        ("build a full-stack saas mvp " * 2000)
        + ("logo design video editing " * 2000)
        + ("x" * 20000)
    )
    assert len(payload) >= 100_000
    t0 = time.perf_counter()
    report = evaluate_ai_swarm_fit(payload, title="Stress Test", budget_usd=2000.0)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 50.0, f"evaluate_ai_swarm_fit ReDoS risk: {elapsed_ms:.2f}ms"
    assert report is not None


def test_redos_100kb_evaluate_us_usd_card_order() -> None:
    payload = (
        ("paid exclusively via paypal " * 2000)
        + ("upwork fiverr toptal " * 2000)
        + ("n8n ai agent " * 2000)
        + ("z" * 20000)
    )
    assert len(payload) >= 100_000
    t0 = time.perf_counter()
    res = evaluate_us_usd_card_order(
        payload,
        title="ReDoS Stress Test",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 50.0, f"evaluate_us_usd_card_order ReDoS risk: {elapsed_ms:.2f}ms"
    assert res is not None


def test_strict_verdict_json_serialization() -> None:
    res = evaluate_us_usd_card_order(
        "PayPal or Wise, build n8n AI agent $1200 fixed, worldwide async contract.",
        title="Build n8n AI Agent",
        source_key="us_direct:hn",
        **STRICT_V5_KWARGS,
    )
    serialized = json.dumps(score_to_dict(res))
    loaded = json.loads(serialized)
    assert loaded["allowed"] is True
    assert loaded["kz_payout_verdict"]["allowed"] is True
    assert loaded["swarm_fit"]["is_swarm_fit"] is True
