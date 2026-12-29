"""End-to-end offline integration tests for the v5 Direct AI-Swarm US USD-to-Card pipeline."""

from __future__ import annotations

import dataclasses
import json
import tempfile
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from contracts import ExternalItem, SOURCE_RSS, SOURCE_GITHUB
import source_presets
import us_bot_commands
from us_dashboard_routes import USDashboardHandler
from us_payout_tracker import USPayoutStore
import us_pipeline_runner
from us_pipeline_runner import (
    USScanReport,
    filter_and_rank_us_items,
    format_us_scan_cli_report,
    run_us_usd_card_scan,
)
from us_source_aggregator import DEFAULT_US_DIRECT_SWARM_SOURCES

_FORBIDDEN_EXCHANGE_TOKENS = (
    "upwork",
    "fiverr",
    "freelancer.com",
    "toptal",
    "peopleperhour",
    "guru.com",
    "workana",
    "kwork",
    "fl.ru",
    "freelancehunt",
)

_NOW_ISO = datetime.now(timezone.utc).isoformat()


def _make_item(
    *,
    source_key: str = "discourse_direct",
    source_type: str = SOURCE_RSS,
    external_id: str,
    title: str,
    text: str,
    url: str,
    author: str = "DirectFounder",
    contact: str = "founder@acme-saas.example",
    budget_hint: str = "$1,200 USD",
    tags: tuple[str, ...] | list[str] = (),
) -> ExternalItem:
    """Construct an ``ExternalItem`` compatible with the repo's dataclass schema."""
    valid_fields = {f.name for f in dataclasses.fields(ExternalItem)}
    payload: dict[str, Any] = {
        "source_type": source_type,
        "source_key": source_key,
        "external_id": external_id,
        "title": title,
        "text": text,
        "body": text,
        "url": url,
        "author": author,
        "chat_title": source_key,
        "published_at": _NOW_ISO,
        "contact": contact,
        "budget_hint": budget_hint,
        "tags": list(tags),
    }
    filtered = {k: v for k, v in payload.items() if k in valid_fields}
    return ExternalItem(**filtered)


def _build_genuine_direct_items() -> list[ExternalItem]:
    """Return four high-fit direct-client USD-to-KZ-card AI-swarm orders."""
    return [
        _make_item(
            source_key="discourse_direct",
            external_id="disc-ai-001",
            title="Need AI RAG Agent + FastAPI Backend ($1,500 fixed)",
            text=(
                "We are a US B2B SaaS startup looking to hire a direct remote contractor "
                "worldwide to build a Python FastAPI AI RAG agent using OpenAI and pgvector. "
                "Fixed budget $1,500 USD. Paid directly via Wise invoice to your bank card. "
                "No agency, email founder@ragstartup.example to start."
            ),
            url="https://community.n8n.io/t/need-ai-rag-agent-fastapi/10001",
            author="AlexFounder",
            contact="founder@ragstartup.example",
            budget_hint="$1,500 USD",
            tags=("python", "ai", "rag", "fastapi", "openai"),
        ),
        _make_item(
            source_key="discourse_direct",
            external_id="disc-n8n-002",
            title="Build n8n Lead Automation & CRM Workflow ($800 USD)",
            text=(
                "Small US marketing team needs a freelance automation engineer (remote worldwide) "
                "to build an n8n workflow connecting HubSpot, Slack, and OpenAI webhooks. "
                "Fixed price $800 USD. Direct contractor payment via Wise or Paysend to card. "
                "Contact ops@growthshop.example."
            ),
            url="https://community.n8n.io/t/build-n8n-lead-automation/10002",
            author="GrowthOps",
            contact="ops@growthshop.example",
            budget_hint="$800 USD",
            tags=("n8n", "automation", "webhook", "hubspot"),
        ),
        _make_item(
            source_key="hn_contract",
            external_id="hn-saas-003",
            title="SEEKING FREELANCER: Build SaaS MVP Dashboard in Next.js ($2,500)",
            text=(
                "SEEKING FREELANCER (remote worldwide, async OK). Build a clean SaaS MVP analytics "
                "dashboard using Next.js, TypeScript, and PostgreSQL. Budget $2,500 USD fixed. "
                "Direct independent contractor invoice paid via Wise wire transfer to your card. "
                "Email cto@metricmvp.example."
            ),
            url="https://news.ycombinator.com/item?id=41000003",
            author="MetricCTO",
            contact="cto@metricmvp.example",
            budget_hint="$2,500 USD",
            tags=("nextjs", "typescript", "saas", "mvp", "dashboard"),
        ),
        _make_item(
            source_key="github_fiat",
            source_type=SOURCE_GITHUB,
            external_id="gh-3d-004",
            title="Paid $1,200 USD: Interactive Three.js 3D Product Configurator",
            text=(
                "Open paid issue for a remote worldwide contractor. Build an interactive "
                "Three.js WebGL 3D product configurator widget embedded in our Shopify storefront. "
                "Reward: $1,200 USD fiat paid directly via Wise or Visa Direct on completion. "
                "Contact dev@studio3d.example."
            ),
            url="https://github.com/acme-3d/configurator/issues/42",
            author="Studio3D",
            contact="dev@studio3d.example",
            budget_hint="$1,200 USD",
            tags=("threejs", "webgl", "3d", "javascript"),
        ),
    ]


def _build_exchange_trap_items() -> list[ExternalItem]:
    return [
        _make_item(
            source_key="discourse_direct",
            external_id="trap-upwork",
            title="AI Chatbot Automation ($1,000 USD) - Apply via Upwork",
            text=(
                "Need an AI chatbot and n8n automation. Budget $1,000 USD. "
                "Please submit your proposal and accept payment exclusively on Upwork."
            ),
            url="https://www.upwork.com/jobs/~01999999",
            budget_hint="$1,000 USD",
            tags=("ai", "n8n"),
        ),
        _make_item(
            source_key="discourse_direct",
            external_id="trap-fiverr",
            title="Build SaaS Landing Page ($600 USD) via Fiverr Pro",
            text=(
                "Looking for a developer to build a SaaS MVP dashboard. $600 USD fixed. "
                "We only hire and pay through Fiverr Pro escrow."
            ),
            url="https://www.fiverr.com/requests/12345",
            budget_hint="$600 USD",
            tags=("saas", "nextjs"),
        ),
        _make_item(
            source_key="discourse_direct",
            external_id="trap-freelancer",
            title="Python Scraper & Automation Bot ($750 USD) on Freelancer.com",
            text=(
                "Remote worldwide contractor needed for Python automation bot. "
                "$750 USD milestone released on freelancer.com only."
            ),
            url="https://www.freelancer.com/projects/python/bot-12345",
            budget_hint="$750 USD",
            tags=("python", "automation"),
        ),
    ]


def _build_payment_trap_items() -> list[ExternalItem]:
    return [
        _make_item(
            source_key="discourse_direct",
            external_id="trap-paypal-only",
            title="n8n AI Agent Integration ($900 USD) - PayPal only",
            text=(
                "Need an n8n AI workflow automation developer worldwide. $900 USD fixed. "
                "Payment via PayPal only, no Wise, no wire transfer, no alternatives."
            ),
            url="https://community.n8n.io/t/paypal-only-n8n-gig/20001",
            budget_hint="$900 USD",
            tags=("n8n", "ai"),
        ),
        _make_item(
            source_key="discourse_direct",
            external_id="trap-venmo-only",
            title="Build FastAPI Backend ($700 USD) - Venmo only",
            text=(
                "US startup needs Python FastAPI backend automation. $700 USD. "
                "We pay via Venmo only."
            ),
            url="https://community.n8n.io/t/venmo-only-fastapi/20002",
            budget_hint="$700 USD",
            tags=("python", "fastapi"),
        ),
        _make_item(
            source_key="discourse_direct",
            external_id="trap-zelle-only",
            title="SaaS Dashboard Fix ($650 USD) - Zelle only",
            text=(
                "Quick Next.js SaaS dashboard contract. $650 USD fixed. "
                "Payment is strictly Zelle only."
            ),
            url="https://community.n8n.io/t/zelle-only-saas/20003",
            budget_hint="$650 USD",
            tags=("saas", "nextjs"),
        ),
        _make_item(
            source_key="discourse_direct",
            external_id="trap-stripe-connect",
            title="Three.js Widget ($1,100 USD) - Stripe Connect only",
            text=(
                "Build a Three.js 3D configurator for our SaaS. $1,100 USD fixed. "
                "Payout strictly via Stripe Connect only."
            ),
            url="https://discourse.threejs.org/t/stripe-connect-only/20004",
            budget_hint="$1,100 USD",
            tags=("threejs", "3d"),
        ),
    ]


def _build_job_crypto_w2_nonswarm_items() -> list[ExternalItem]:
    return [
        _make_item(
            source_key="hn_contract",
            external_id="trap-fulltime-salary",
            title="Senior AI Engineer - Full-Time ($150k/yr + benefits)",
            text=(
                "We are hiring a full-time Senior AI Engineer, $150,000/yr ($150k/yr) salary, "
                "health insurance, 401k, equity, PTO. Long-term employee role."
            ),
            url="https://news.ycombinator.com/item?id=42000001",
            budget_hint="$150k/yr",
            tags=("ai", "python"),
        ),
        _make_item(
            source_key="github_fiat",
            source_type=SOURCE_GITHUB,
            external_id="trap-crypto-usdt",
            title="Build AI Bot - Bounty 1,000 USDT / 5 SOL",
            text=(
                "Web3 crypto bounty! Build an AI Discord bot. Reward paid in 1,000 USDT "
                "or 5 SOL on Solana mainnet. No fiat."
            ),
            url="https://github.com/crypto-org/bot/issues/99",
            budget_hint="1000 USDT",
            tags=("ai", "crypto", "solana"),
        ),
        _make_item(
            source_key="hn_contract",
            external_id="trap-w2-us-only",
            title="AI Automation Contractor - W-2 US Citizen Only",
            text=(
                "Direct contract for AI workflow engineer. $1,800 USD/week. "
                "Must be a US citizen with active SSN and security clearance. W-2 only, US only."
            ),
            url="https://news.ycombinator.com/item?id=42000002",
            budget_hint="$1,800 USD",
            tags=("ai", "automation"),
        ),
        _make_item(
            source_key="discourse_direct",
            external_id="trap-nonswarm-mukbang",
            title="Need Mukbang Food Video Host ($500 USD)",
            text=(
                "Direct US client looking for a creator to film mukbang eating videos "
                "on camera. $500 USD fixed via Wise."
            ),
            url="https://community.n8n.io/t/mukbang-video-host/30001",
            budget_hint="$500 USD",
            tags=("video", "mukbang"),
        ),
        _make_item(
            source_key="discourse_direct",
            external_id="trap-nonswarm-logo",
            title="Hand-drawn Minimalist Logo Design ($400 USD)",
            text=(
                "US startup needs a freelance graphic designer for minimalist logo design "
                "and brand identity sketches. $400 USD paid via Wise."
            ),
            url="https://community.n8n.io/t/logo-design-gig/30002",
            budget_hint="$400 USD",
            tags=("logo", "design"),
        ),
        _make_item(
            source_key="discourse_direct",
            external_id="trap-nonswarm-coldcall",
            title="B2B Cold Calling Appointment Setter ($600 USD)",
            text=(
                "Direct remote contractor needed for outbound cold calling US dentists "
                "during EST business hours. $600 USD via Wise."
            ),
            url="https://community.n8n.io/t/cold-calling-setter/30003",
            budget_hint="$600 USD",
            tags=("sales", "cold-calling"),
        ),
    ]


class _FakeLeadStorage:
    def __init__(self, leads: list[dict[str, Any]]) -> None:
        self._leads = leads

    def list_leads(self) -> list[dict[str, Any]]:
        return list(self._leads)

    def get_lead(self, lead_id: int) -> dict[str, Any] | None:
        for lead in self._leads:
            if lead.get("id") == lead_id:
                return lead
        return None


class TestDirectSwarmSourceDefaults(unittest.IsolatedAsyncioTestCase):
    """Tests default source selection and async pipeline execution."""

    def test_default_direct_swarm_sources_have_zero_exchanges(self) -> None:
        sources = list(DEFAULT_US_DIRECT_SWARM_SOURCES)
        self.assertIn("discourse_direct", sources)
        self.assertIn("hn_contract", sources)
        self.assertIn("github_fiat", sources)
        self.assertEqual(set(sources), {"discourse_direct", "hn_contract", "github_fiat"})
        joined = " ".join(sources).lower()
        for token in _FORBIDDEN_EXCHANGE_TOKENS:
            self.assertNotIn(token, joined)

    async def test_run_scan_direct_swarm_mode_defaults_to_direct_sources(self) -> None:
        fake_agg_report = types.SimpleNamespace(
            items=[],
            results_by_source={s: [] for s in DEFAULT_US_DIRECT_SWARM_SOURCES},
            total_fetched=0,
            deduped_count=0,
            errors_by_source={},
        )
        with patch.object(
            us_pipeline_runner.USSourceAggregator,
            "fetch_all",
            new=AsyncMock(return_value=fake_agg_report),
        ) as mock_fetch:
            report = await run_us_usd_card_scan(direct_swarm_mode=True)

        mock_fetch.assert_awaited_once()
        kwargs = mock_fetch.call_args.kwargs
        self.assertEqual(kwargs.get("sources"), DEFAULT_US_DIRECT_SWARM_SOURCES)
        self.assertTrue(kwargs.get("worldwide_only"))
        self.assertTrue(kwargs.get("exclude_crypto"))
        self.assertEqual(report.sources_scanned, len(DEFAULT_US_DIRECT_SWARM_SOURCES))

    async def test_run_scan_direct_swarm_mode_filters_and_attaches_blueprint(self) -> None:
        items = (
            _build_genuine_direct_items()[:1]
            + _build_exchange_trap_items()[:1]
            + _build_payment_trap_items()[:1]
        )
        fake_agg_report = types.SimpleNamespace(
            items=items,
            results_by_source={"discourse_direct": items},
            total_fetched=len(items),
            deduped_count=0,
            errors_by_source={},
        )
        with patch.object(
            us_pipeline_runner.USSourceAggregator,
            "fetch_all",
            new=AsyncMock(return_value=fake_agg_report),
        ):
            report = await run_us_usd_card_scan(
                direct_swarm_mode=True,
                min_score=1,
                min_budget_usd=100.0,
            )

        self.assertEqual(len(report.matched), 1)
        order = report.matched[0]
        self.assertEqual(order.item.external_id, "disc-ai-001")
        self.assertIsNotNone(order.swarm_fit)
        self.assertIsNotNone(order.blueprint)
        plan = order.blueprint.to_swarm_plan_dict()
        self.assertIsInstance(plan, dict)
        self.assertTrue(plan)

    async def test_run_scan_exports_html_and_json_reports(self) -> None:
        items = _build_genuine_direct_items()[:1]
        fake_agg_report = types.SimpleNamespace(
            items=items,
            results_by_source={"discourse_direct": items},
            total_fetched=1,
            deduped_count=0,
            errors_by_source={},
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            html_path = Path(tmpdir) / "digest.html"
            json_path = Path(tmpdir) / "digest.json"
            with patch.object(
                us_pipeline_runner.USSourceAggregator,
                "fetch_all",
                new=AsyncMock(return_value=fake_agg_report),
            ):
                await run_us_usd_card_scan(
                    direct_swarm_mode=True,
                    min_score=1,
                    min_budget_usd=100.0,
                    export_html_path=html_path,
                    export_json_path=json_path,
                )
            self.assertTrue(html_path.exists())
            self.assertTrue(json_path.exists())
            self.assertIn("<html", html_path.read_text(encoding="utf-8").lower())
            data = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertIsInstance(data, (dict, list))


class TestFilterAndRankDirectSwarmBatch(unittest.TestCase):
    """Tests mixed-batch filtering with direct swarm guards enabled."""

    def _run_filter(self, items: list[ExternalItem]) -> USScanReport:
        return filter_and_rank_us_items(
            items,
            min_score=1,
            min_budget_usd=100.0,
            gigs_only=True,
            no_exchanges=True,
            no_paypal_only=True,
            swarm_niche_only=True,
        )

    def test_keeps_genuine_direct_ai_n8n_saas_3d_orders(self) -> None:
        items = _build_genuine_direct_items()
        report = self._run_filter(items)
        kept_ids = {m.item.external_id for m in report.matched}
        expected_ids = {item.external_id for item in items}
        self.assertEqual(kept_ids, expected_ids)
        for order in report.matched:
            self.assertIsNotNone(order.swarm_fit)
            self.assertTrue(order.swarm_fit.is_swarm_fit)
            self.assertIsNotNone(order.blueprint)
            plan = order.blueprint.to_swarm_plan_dict()
            self.assertIsInstance(plan, dict)
            self.assertTrue(plan)

    def test_drops_freelance_exchanges(self) -> None:
        report = self._run_filter(_build_exchange_trap_items())
        self.assertEqual(report.matched, [])

    def test_drops_paypal_only_traps(self) -> None:
        paypal_item = _build_payment_trap_items()[0]
        report = self._run_filter([paypal_item])
        self.assertEqual(report.matched, [])

    def test_drops_venmo_and_zelle_only(self) -> None:
        venmo_zelle = _build_payment_trap_items()[1:3]
        report = self._run_filter(venmo_zelle)
        self.assertEqual(report.matched, [])

    def test_drops_stripe_connect_only(self) -> None:
        stripe_item = _build_payment_trap_items()[3]
        report = self._run_filter([stripe_item])
        self.assertEqual(report.matched, [])

    def test_drops_full_time_annual_salary_jobs(self) -> None:
        ft_job = _build_job_crypto_w2_nonswarm_items()[0]
        report = self._run_filter([ft_job])
        self.assertEqual(report.matched, [])

    def test_drops_crypto_usdt_sol_bounties(self) -> None:
        crypto_item = _build_job_crypto_w2_nonswarm_items()[1]
        report = self._run_filter([crypto_item])
        self.assertEqual(report.matched, [])
        self.assertGreaterEqual(report.crypto_rejected, 1)

    def test_drops_w2_us_citizen_only(self) -> None:
        w2_item = _build_job_crypto_w2_nonswarm_items()[2]
        report = self._run_filter([w2_item])
        self.assertEqual(report.matched, [])
        self.assertGreaterEqual(report.w2_us_only_rejected, 1)

    def test_drops_non_swarm_gigs_mukbang_logo_cold_calling(self) -> None:
        non_swarm = _build_job_crypto_w2_nonswarm_items()[3:]
        report = self._run_filter(non_swarm)
        self.assertEqual(report.matched, [])

    def test_mixed_full_batch_end_to_end(self) -> None:
        genuine = _build_genuine_direct_items()
        traps = (
            _build_exchange_trap_items()
            + _build_payment_trap_items()
            + _build_job_crypto_w2_nonswarm_items()
        )
        report = self._run_filter(genuine + traps)
        kept_ids = {m.item.external_id for m in report.matched}
        expected_ids = {item.external_id for item in genuine}
        self.assertEqual(kept_ids, expected_ids)
        self.assertGreaterEqual(report.crypto_rejected, 1)
        self.assertGreaterEqual(report.w2_us_only_rejected, 1)
        for order in report.matched:
            self.assertIsNotNone(order.swarm_fit)
            self.assertIsNotNone(order.blueprint)
            plan = order.blueprint.to_swarm_plan_dict()
            self.assertIsInstance(plan, dict)
            self.assertIn("tasks", plan) if "tasks" in plan else self.assertTrue(len(plan) > 0)


class TestCliReportFormatting(unittest.TestCase):
    """Tests CLI formatting of matched AI-swarm orders."""

    def test_cli_report_displays_swarm_badge_agents_quote_rail_and_net(self) -> None:
        report = filter_and_rank_us_items(
            _build_genuine_direct_items()[:1],
            min_score=1,
            min_budget_usd=100.0,
            gigs_only=True,
            no_exchanges=True,
            no_paypal_only=True,
            swarm_niche_only=True,
        )
        self.assertEqual(len(report.matched), 1)
        order = report.matched[0]
        output = format_us_scan_cli_report(report)

        self.assertIn(order.swarm_fit.badge, output)
        self.assertIn(f"{order.blueprint.total_agents} agents", output)
        self.assertIn(f"Quote: ${order.blueprint.recommended_quote_usd:,.0f}", output)
        self.assertIn(order.blueprint.recommended_rail, output)
        self.assertIn(f"net ${order.blueprint.net_usd_on_card:,.0f}", output)
        self.assertIn(f"{order.blueprint.net_kzt_on_card:,.0f} KZT", output)


class TestBotCommandsDirectSwarm(unittest.IsolatedAsyncioTestCase):
    """Tests Telegram bot commands for direct AI-swarm scanning and blueprints."""

    async def test_handle_swarmscan_command_with_matches(self) -> None:
        report = filter_and_rank_us_items(
            _build_genuine_direct_items()[:2],
            min_score=1,
            min_budget_usd=100.0,
            gigs_only=True,
            no_exchanges=True,
            no_paypal_only=True,
            swarm_niche_only=True,
        )
        with patch.object(
            us_pipeline_runner,
            "run_us_usd_card_scan",
            new=AsyncMock(return_value=report),
        ):
            html_out = await us_bot_commands.handle_swarmscan_command("5")

        self.assertIn("AI-Swarm Direct Scan", html_out)
        self.assertIn("агентов", html_out)
        self.assertIn("₸", html_out)
        self.assertIn("https://community.n8n.io", html_out)

    async def test_handle_swarmscan_command_empty_report(self) -> None:
        empty_report = USScanReport(sources_scanned=3, total_fetched=10, matched=[])
        with patch.object(
            us_pipeline_runner,
            "run_us_usd_card_scan",
            new=AsyncMock(return_value=empty_report),
        ):
            html_out = await us_bot_commands.handle_swarmscan_command("")

        self.assertIn("AI-Swarm Direct Scan", html_out)
        self.assertIn("Просканировано источников: 3", html_out)

    async def test_handle_swarmscan_command_handles_exception(self) -> None:
        with patch.object(
            us_pipeline_runner,
            "run_us_usd_card_scan",
            new=AsyncMock(side_effect=RuntimeError("network <down>")),
        ):
            html_out = await us_bot_commands.handle_swarmscan_command("")

        self.assertIn("Swarm scan error:", html_out)
        self.assertIn("&lt;down&gt;", html_out)

    def test_handle_blueprint_command_escaped_wise_paysend_no_paypal_or_exchange(self) -> None:
        lead = {
            "title": "AI RAG Agent <script>alert(1)</script>",
            "text": (
                "Build a FastAPI + OpenAI RAG agent for our US SaaS team. "
                "Direct contractor invoice paid in USD via Wise or Paysend."
            ),
            "budget_usd": 1500.0,
            "author": "DirectCo",
            "msg_link": "https://community.n8n.io/t/rag-agent/9001",
        }
        out = us_bot_commands.handle_blueprint_command(lead)
        self.assertIn("&lt;script&gt;", out)
        self.assertNotIn("<script>", out)
        low = out.lower()
        self.assertTrue("wise" in low or "paysend" in low)
        self.assertNotIn("paypal", low)
        for token in _FORBIDDEN_EXCHANGE_TOKENS:
            self.assertNotIn(token, low)


class TestDashboardRoutesDirectSwarm(unittest.TestCase):
    """Tests US dashboard API routes for direct swarm mode."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self.tmpdir.name) / "payouts.db"
        self.payout_store = USPayoutStore(db_path=db_path)
        self.leads = [
            {
                "id": 1,
                "title": "Build n8n AI RAG Automation ($1,200 USD)",
                "text": (
                    "Direct US client looking for remote worldwide contractor to build "
                    "n8n AI RAG workflow automation. $1,200 USD via Wise to card."
                ),
                "source_key": "discourse_direct",
                "budget_usd": 1200.0,
                "relevance_score": 90,
                "author": "DirectSaaS",
                "msg_link": "https://community.n8n.io/t/n8n-ai-rag/40001",
            },
            {
                "id": 2,
                "title": "AI Bot Automation ($1,000 USD) on Upwork",
                "text": "Submit proposal and pay exclusively via Upwork escrow.",
                "source_key": "discourse_direct",
                "budget_usd": 1000.0,
                "relevance_score": 80,
                "author": "ExchangeBuyer",
                "msg_link": "https://www.upwork.com/jobs/~018888",
            },
            {
                "id": 3,
                "title": "n8n Automation ($900 USD) - PayPal only",
                "text": "Build n8n workflow. $900 USD fixed. PayPal only, no Wise.",
                "source_key": "discourse_direct",
                "budget_usd": 900.0,
                "relevance_score": 75,
                "author": "PayPalBuyer",
                "msg_link": "https://community.n8n.io/t/paypal-only/40003",
            },
            {
                "id": 4,
                "title": "Mukbang Video Host & Logo Sketch ($500 USD)",
                "text": "Film mukbang food eating video and draw a logo. $500 USD via Wise.",
                "source_key": "discourse_direct",
                "budget_usd": 500.0,
                "relevance_score": 60,
                "author": "FoodChannel",
                "msg_link": "https://community.n8n.io/t/mukbang-logo/40004",
            },
        ]
        self.handler = USDashboardHandler(
            lead_storage=_FakeLeadStorage(self.leads),
            payout_store=self.payout_store,
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_get_api_us_sources_returns_only_direct_zero_exchange_sources(self) -> None:
        result = self.handler.handle_get("/api/us/sources", {})
        self.assertIsNotNone(result)
        status, payload = result  # type: ignore[misc]
        self.assertEqual(status, 200)
        sources = payload.get("sources", [])
        keys = {s["key"] for s in sources}
        self.assertEqual(keys, {"discourse_direct", "hn_contract", "github_fiat"})
        for src in sources:
            self.assertTrue(src.get("zero_exchange"))
            joined = f"{src.get('key', '')} {src.get('name', '')}".lower()
            for token in _FORBIDDEN_EXCHANGE_TOKENS:
                self.assertNotIn(token, joined)

    def test_get_api_us_swarm_leads_filters_and_enriches(self) -> None:
        result = self.handler.handle_get("/api/us/swarm-leads", {})
        self.assertIsNotNone(result)
        status, payload = result  # type: ignore[misc]
        self.assertEqual(status, 200)
        self.assertEqual(payload.get("status"), "success")
        returned = payload.get("leads", [])
        self.assertEqual([lead["id"] for lead in returned], [1])
        lead = returned[0]
        self.assertIn("swarm_fit", lead)
        self.assertIn("kz_payout", lead)
        self.assertTrue(lead["swarm_fit"].get("is_swarm_fit"))
        self.assertTrue(lead["kz_payout"].get("allowed"))

    def test_get_api_us_blueprint_200_404_400(self) -> None:
        ok_res = self.handler.handle_get("/api/us/blueprint/1", {})
        self.assertIsNotNone(ok_res)
        ok_status, ok_payload = ok_res  # type: ignore[misc]
        self.assertEqual(ok_status, 200)
        self.assertEqual(ok_payload.get("lead_id"), 1)
        self.assertIn("blueprint", ok_payload)
        self.assertIn("swarm_plan", ok_payload)
        self.assertIsInstance(ok_payload["blueprint"], dict)
        self.assertIsInstance(ok_payload["swarm_plan"], dict)

        not_found_res = self.handler.handle_get("/api/us/blueprint/9999", {})
        self.assertIsNotNone(not_found_res)
        nf_status, _ = not_found_res  # type: ignore[misc]
        self.assertEqual(nf_status, 404)

        bad_res = self.handler.handle_get("/api/us/blueprint/not-an-int", {})
        self.assertIsNotNone(bad_res)
        bad_status, _ = bad_res  # type: ignore[misc]
        self.assertEqual(bad_status, 400)


class TestSourcePresetsDirectSwarm(unittest.TestCase):
    """Tests the us_ai_swarm_direct preset configuration."""

    def test_us_ai_swarm_direct_preset_and_flag(self) -> None:
        self.assertTrue(source_presets.is_us_usd_card_preset("us_ai_swarm_direct"))
        preset = source_presets.get_preset("us_ai_swarm_direct")
        self.assertIsNotNone(preset)

        if dataclasses.is_dataclass(preset):
            preset_dict = dataclasses.asdict(preset)
        elif isinstance(preset, dict):
            preset_dict = preset
        else:
            preset_dict = vars(preset)

        blob = json.dumps(preset_dict, ensure_ascii=False, default=str).lower()
        self.assertIn("hn", blob)
        self.assertIn("discourse", blob)

        discourse_boards = (
            preset_dict.get("discourse_boards")
            or preset_dict.get("discourse_sources")
            or preset_dict.get("boards")
            or preset_dict.get("forums")
            or preset_dict.get("urls")
        )
        if isinstance(discourse_boards, (list, tuple, set)):
            self.assertGreaterEqual(len(discourse_boards), 15)
        else:
            sources_list = preset_dict.get("sources") or preset_dict.get("source_keys") or []
            if isinstance(sources_list, (list, tuple, set)):
                self.assertGreaterEqual(len(sources_list), 1)
            self.assertIn("15", blob)


if __name__ == "__main__":
    unittest.main()
