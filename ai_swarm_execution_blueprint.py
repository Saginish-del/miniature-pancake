"""20-Agent AI Swarm Execution Blueprint & Direct-Client USD-to-KZ-Card Pitch Generator.

Generates a multi-wave parallel execution plan compatible with ``tools/swarm/swarm.py``,
KZ-card USD payout economics via ``usd_card_payout_calculator``, and native US-English
direct outreach copy for matched client opportunities.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any

try:
    from usd_card_payout_calculator import (
        DEFAULT_USD_KZT_RATE,
        calculate_rail_payout,
    )

    _HAS_PAYOUT_CALC = True
except Exception:  # pragma: no cover - safe standalone fallback
    DEFAULT_USD_KZT_RATE = 505.0
    _HAS_PAYOUT_CALC = False

VALID_NICHES: tuple[str, ...] = (
    "ai_agents_automation",
    "fullstack_saas_mvp",
    "scrapers_etl_apis",
    "plugins_integrations",
    "webgl_3d_apps",
    "codebase_refactor_qa",
    "devtools_cli_mcp",
)

_MODEL_HELIUM = "gemini-helium"
_MODEL_FLASH_LITE = "gemini-3.5-flash-lite"
_DEFAULT_NICHE = "fullstack_saas_mvp"
_MIN_AGENTS = 4
_MAX_AGENTS = 20
_MAX_SUBJECT_LEN = 78

_FALLBACK_BUDGETS: dict[str, float] = {
    "ai_agents_automation": 1500.0,
    "fullstack_saas_mvp": 2400.0,
    "scrapers_etl_apis": 850.0,
    "plugins_integrations": 750.0,
    "webgl_3d_apps": 1800.0,
    "codebase_refactor_qa": 1200.0,
    "devtools_cli_mcp": 1100.0,
}

_DEFAULT_AGENT_COUNTS: dict[str, int] = {
    "ai_agents_automation": 10,
    "fullstack_saas_mvp": 14,
    "scrapers_etl_apis": 8,
    "plugins_integrations": 8,
    "webgl_3d_apps": 10,
    "codebase_refactor_qa": 12,
    "devtools_cli_mcp": 8,
}

_NICHE_LABELS: dict[str, str] = {
    "ai_agents_automation": "AI Agents & Workflow Automation",
    "fullstack_saas_mvp": "Full-Stack SaaS MVP",
    "scrapers_etl_apis": "Scrapers, ETL & Data APIs",
    "plugins_integrations": "Plugins & Third-Party Integrations",
    "webgl_3d_apps": "WebGL / 3D Interactive Web App",
    "codebase_refactor_qa": "Codebase Refactor, Tests & QA",
    "devtools_cli_mcp": "DevTools, CLI & MCP Server",
}

# Fast, ReDoS-safe keyword tuples for fallback niche detection.
_NICHE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "ai_agents_automation": (
        "agent",
        "llm",
        "openai",
        "anthropic",
        "claude",
        "gemini",
        "rag",
        "langchain",
        "langgraph",
        "crewai",
        "n8n",
        "zapier",
        "automation",
        "workflow",
        "chatbot",
        "copilot",
        "prompt",
    ),
    "scrapers_etl_apis": (
        "scraper",
        "scraping",
        "scrape",
        "crawler",
        "crawl",
        "playwright",
        "puppeteer",
        "selenium",
        "beautifulsoup",
        "etl",
        "pipeline",
        "parquet",
        "bigquery",
        "snowflake",
        "csv",
        "data extraction",
        "webhook api",
    ),
    "plugins_integrations": (
        "plugin",
        "extension",
        "chrome extension",
        "shopify",
        "wordpress",
        "woocommerce",
        "hubspot",
        "salesforce",
        "notion",
        "slack bot",
        "discord bot",
        "telegram bot",
        "stripe",
        "webhook",
        "integration",
        "zap",
        "airtable",
    ),
    "webgl_3d_apps": (
        "webgl",
        "three.js",
        "threejs",
        "shader",
        "glsl",
        "babylon",
        "r3f",
        "react three",
        "3d",
        "canvas",
        "blender",
        "gltf",
        "splat",
        "interactive map",
    ),
    "codebase_refactor_qa": (
        "refactor",
        "migration",
        "migrate",
        "legacy",
        "upgrade",
        "bug fix",
        "bugfix",
        "test suite",
        "unit test",
        "e2e",
        "cypress",
        "pytest",
        "audit",
        "security audit",
        "performance",
        "tech debt",
        "qa",
    ),
    "devtools_cli_mcp": (
        "cli",
        "mcp",
        "model context protocol",
        "sdk",
        "devtool",
        "linter",
        "formatter",
        "github action",
        "ci/cd",
        "terraform",
        "docker",
        "compiler",
        "parser",
        "vs code",
        "vscode",
        "terminal",
    ),
    "fullstack_saas_mvp": (
        "saas",
        "mvp",
        "dashboard",
        "portal",
        "full-stack",
        "fullstack",
        "next.js",
        "nextjs",
        "react",
        "fastapi",
        "django",
        "postgres",
        "supabase",
        "web app",
        "admin panel",
        "billing",
    ),
}

# Fallback fee specs mirroring usd_card_payout_calculator (KZ-card rails only).
_FALLBACK_RAIL_SPECS: dict[str, tuple[float, float]] = {
    "paysend": (1.99, 0.005),
    "wise": (4.14, 0.0065),
    "swift_wire": (30.00, 0.0),
}

_RAIL_DISPLAY_NAMES: dict[str, str] = {
    "paysend": "Paysend",
    "wise": "Wise",
    "swift_wire": "SWIFT Wire",
}


@dataclass(slots=True, frozen=True)
class _NicheBlueprintSpec:
    wave1: tuple[tuple[str, str, str], ...]  # (output_file, role, description)
    wave2: tuple[tuple[str, str, str], ...]  # 15 distinct parallel module specs
    wave3: tuple[tuple[str, str, str], ...]  # 3 distinct QA/test/security specs


_NICHE_SPECS: dict[str, _NicheBlueprintSpec] = {
    "ai_agents_automation": _NicheBlueprintSpec(
        wave1=(
            ("src/contracts.py", "core_contracts", "Typed schemas, state models, tool interfaces, and error hierarchy."),
            ("src/config.py", "runtime_config", "Environment-backed settings, provider routing, retry policies, and limits."),
        ),
        wave2=(
            ("src/llm_router.py", "llm_router", "Multi-provider LLM adapter with timeouts, fallback, and token accounting."),
            ("src/tool_registry.py", "tool_registry", "Declarative tool registration, argument validation, and sandboxing."),
            ("src/orchestrator.py", "orchestrator", "Deterministic state-machine agent loop with budget and step caps."),
            ("src/memory_store.py", "memory_store", "Session and semantic memory persistence with TTL pruning."),
            ("src/prompt_templates.py", "prompt_templates", "Versioned system/user prompt builders with strict input escaping."),
            ("src/workflow_runner.py", "workflow_runner", "DAG step runner for multi-stage automation pipelines."),
            ("src/webhook_handler.py", "webhook_handler", "Signature-verified inbound webhook parser and dispatcher."),
            ("src/queue_worker.py", "queue_worker", "Idempotent background job processor with exponential backoff."),
            ("src/guardrails.py", "guardrails", "Output schema validation, PII redaction, and policy checks."),
            ("src/eval_harness.py", "eval_harness", "Offline prompt/agent evaluation runner with golden-case scoring."),
            ("src/telemetry.py", "telemetry", "Structured JSON logging, latency spans, and cost metrics."),
            ("src/api_server.py", "api_server", "HTTP API endpoints for runs, status polling, and artifacts."),
            ("src/connectors.py", "connectors", "External SaaS/API connectors with rate-limit handling."),
            ("src/scheduler.py", "scheduler", "Cron/interval trigger definitions and run deduplication."),
            ("src/cli.py", "cli_entry", "Operator CLI for dry-runs, replay, and diagnostics."),
        ),
        wave3=(
            ("tests/test_orchestrator.py", "qa_core", "Unit and integration tests covering agent loops, retries, and edge cases."),
            ("tests/test_guardrails_security.py", "qa_security", "Security, prompt-injection, webhook-signature, and redaction tests."),
            ("docs/RUNBOOK.md", "docs_runbook", "Deployment guide, environment checklist, and operational runbook."),
        ),
    ),
    "fullstack_saas_mvp": _NicheBlueprintSpec(
        wave1=(
            ("src/schema.py", "db_contracts", "Database schema, Pydantic/DTO contracts, and shared domain types."),
            ("src/settings.py", "app_config", "Environment configuration, CORS, auth secrets, and feature flags."),
        ),
        wave2=(
            ("src/auth.py", "auth_service", "JWT/session auth, password hashing, and role-based access control."),
            ("src/repository.py", "data_repo", "Parameterized database repository with pagination and transactions."),
            ("src/billing.py", "billing_service", "Subscription tier checks, invoice records, and webhook reconciliation."),
            ("src/users_api.py", "users_api", "User profile, workspace membership, and invite endpoints."),
            ("src/core_api.py", "core_api", "Primary CRUD and business workflow REST endpoints."),
            ("src/notifications.py", "notifications", "Transactional email and webhook notification templates/dispatcher."),
            ("src/background_jobs.py", "bg_jobs", "Async job queue for exports, digests, and sync tasks."),
            ("src/frontend_types.ts", "ui_types", "TypeScript API client types synced to backend contracts."),
            ("src/frontend_client.ts", "ui_client", "Typed fetch wrapper with token refresh and error mapping."),
            ("src/components/Dashboard.tsx", "ui_dashboard", "Responsive overview dashboard with metrics cards and activity feed."),
            ("src/components/DataTable.tsx", "ui_table", "Filterable, sortable table component with empty/loading states."),
            ("src/components/SettingsView.tsx", "ui_settings", "Workspace, billing status, and team management view."),
            ("src/audit_log.py", "audit_log", "Immutable action audit trail for compliance and debugging."),
            ("src/migrations/001_init.sql", "db_migration", "Initial normalized SQL migration with indexes and constraints."),
            ("src/app.py", "app_entry", "Application entrypoint wiring routers, middleware, and health checks."),
        ),
        wave3=(
            ("tests/test_api_flows.py", "qa_integration", "End-to-end API tests for auth, CRUD, and billing flows."),
            ("tests/test_security.py", "qa_security", "RBAC, injection, rate-limit, and input validation test suite."),
            ("docs/DEPLOY.md", "docs_deploy", "Local setup, Docker/cloud deploy steps, and smoke-test checklist."),
        ),
    ),
    "scrapers_etl_apis": _NicheBlueprintSpec(
        wave1=(
            ("src/models.py", "etl_contracts", "Canonical record dataclasses, dedupe keys, and pipeline config types."),
            ("src/config.py", "etl_config", "Rate limits, proxy/header settings, storage paths, and schedules."),
        ),
        wave2=(
            ("src/http_fetcher.py", "http_fetcher", "Polite async/sync HTTP client with retries, backoff, and robots checks."),
            ("src/browser_fetcher.py", "browser_fetcher", "Headless browser fallback adapter for JS-rendered pages."),
            ("src/parsers.py", "html_parsers", "Deterministic CSS/JSON-LD extractors with schema validation."),
            ("src/normalizer.py", "normalizer", "Unit, currency, date, and text normalization functions."),
            ("src/deduplicator.py", "deduplicator", "Stable content hashing and incremental state deduplication."),
            ("src/checkpoint_store.py", "checkpoint_store", "SQLite/JSONL resume checkpoints for fault-tolerant crawls."),
            ("src/exporters.py", "exporters", "CSV, JSONL, Parquet, and database batch exporters."),
            ("src/api_service.py", "api_service", "FastAPI/JSON query layer serving normalized records with filters."),
            ("src/quality_checks.py", "data_qa", "Null-rate, freshness, and anomaly assertions per batch."),
            ("src/rate_limiter.py", "rate_limiter", "Per-domain token-bucket limiter and concurrency guards."),
            ("src/diff_tracker.py", "diff_tracker", "Change-detection engine emitting added/updated/removed events."),
            ("src/alerting.py", "alerting", "Structured failure and schema-drift notifications."),
            ("src/scheduler.py", "scheduler", "Cron/interval pipeline runner with overlap locking."),
            ("src/pipeline.py", "pipeline_core", "Orchestrated extract-transform-load runner with dry-run mode."),
            ("src/cli.py", "cli_entry", "CLI for backfill, incremental sync, and export inspection."),
        ),
        wave3=(
            ("tests/test_parsers_etl.py", "qa_etl", "Fixture-based parser, normalizer, and dedupe accuracy tests."),
            ("tests/test_resilience.py", "qa_resilience", "Retry, rate-limit, checkpoint resume, and malformed-HTML tests."),
            ("docs/DATA_SCHEMA.md", "docs_schema", "Output schema dictionary, runbook, and cron schedule guide."),
        ),
    ),
    "plugins_integrations": _NicheBlueprintSpec(
        wave1=(
            ("src/interfaces.py", "plugin_contracts", "Webhook event schemas, connector protocol, and typed settings."),
            ("src/config.py", "plugin_config", "OAuth/API key settings, retry windows, and mapping defaults."),
        ),
        wave2=(
            ("src/auth_client.py", "auth_client", "OAuth2/API-key token lifecycle, refresh, and secret handling."),
            ("src/upstream_client.py", "upstream_client", "Typed client for the source platform with pagination and backoff."),
            ("src/downstream_client.py", "downstream_client", "Typed client for the destination platform with idempotent writes."),
            ("src/field_mapper.py", "field_mapper", "Declarative field mapping and type coercion engine."),
            ("src/webhook_verify.py", "webhook_verify", "HMAC signature validation and replay protection."),
            ("src/sync_engine.py", "sync_engine", "Bidirectional/one-way sync with conflict resolution."),
            ("src/retry_queue.py", "retry_queue", "Dead-letter queue and exponential backoff worker."),
            ("src/state_store.py", "state_store", "Cursor/sync-token persistence with atomic writes."),
            ("src/manifest.json", "plugin_manifest", "Extension/plugin manifest with minimal least-privilege scopes."),
            ("src/admin_endpoints.py", "admin_api", "Health, manual resync, and mapping preview endpoints."),
            ("src/rate_guard.py", "rate_guard", "Adaptive throttling from response headers."),
            ("src/event_router.py", "event_router", "Event filtering, deduplication, and handler dispatch."),
            ("src/error_reporter.py", "error_reporter", "Actionable error classification and structured logs."),
            ("src/formatter.py", "payload_fmt", "Outbound payload serialization and truncation guards."),
            ("src/plugin_entry.py", "plugin_entry", "Main plugin registration and lifecycle entrypoint."),
        ),
        wave3=(
            ("tests/test_sync_mapping.py", "qa_sync", "Contract tests for field mapping, pagination, and sync idempotency."),
            ("tests/test_webhook_security.py", "qa_security", "HMAC verification, replay rejection, and token-refresh tests."),
            ("docs/INSTALL.md", "docs_install", "Step-by-step installation, OAuth setup, and troubleshooting guide."),
        ),
    ),
    "webgl_3d_apps": _NicheBlueprintSpec(
        wave1=(
            ("src/scene_contracts.ts", "scene_contracts", "Shared scene graph types, camera presets, and state store contracts."),
            ("src/config.ts", "render_config", "Renderer quality tiers, DPR caps, lighting, and asset manifest paths."),
        ),
        wave2=(
            ("src/engine/renderer.ts", "renderer_core", "WebGL renderer setup, resize observer, and WebGL context recovery."),
            ("src/engine/camera.ts", "camera_rig", "Smooth orbit/pan/zoom camera controller with clamped bounds."),
            ("src/engine/lighting.ts", "lighting_rig", "Key/fill/rim lighting rig and environment map loader."),
            ("src/engine/assets.ts", "asset_loader", "GLTF/texture loader with caching, progress callbacks, and disposal."),
            ("src/engine/shaders.ts", "shaders", "Custom GLSL vertex/fragment shaders with safe precision fallbacks."),
            ("src/engine/picking.ts", "raycasting", "Pointer raycasting for hover, selection, and tooltip anchors."),
            ("src/engine/animation.ts", "animation_loop", "Fixed-timestep animation controller and reduced-motion mode."),
            ("src/engine/particles.ts", "particles", "Instanced GPU particle/point system with LOD scaling."),
            ("src/engine/postfx.ts", "post_processing", "Lightweight bloom/tone-mapping pass toggled by quality tier."),
            ("src/engine/geometry.ts", "procedural_geo", "Procedural mesh builders with deterministic vertex normals."),
            ("src/ui/ControlsPanel.tsx", "ui_controls", "Minimal interactive control panel wired to scene state."),
            ("src/ui/HudOverlay.tsx", "ui_hud", "Lightweight loading progress, FPS toggle, and selection HUD."),
            ("src/state/sceneStore.ts", "state_store", "Reactive scene state store with URL hash preset sync."),
            ("src/utils/perfMonitor.ts", "perf_monitor", "Frame-time sampling and automatic quality-tier downgrade."),
            ("src/main.ts", "app_entry", "App bootstrap mounting canvas, HUD, and cleanup hooks."),
        ),
        wave3=(
            ("tests/scene_state.test.ts", "qa_state", "Unit tests for camera bounds, state transitions, and asset disposal."),
            ("tests/perf_budget.test.ts", "qa_perf", "Memory disposal, shader compile guard, and quality-tier tests."),
            ("docs/ASSETS_AND_BUILD.md", "docs_build", "Asset pipeline, compression notes, and production build guide."),
        ),
    ),
    "codebase_refactor_qa": _NicheBlueprintSpec(
        wave1=(
            ("docs/REFACTOR_PLAN.md", "audit_plan", "Module boundary map, risk matrix, and incremental refactor plan."),
            ("src/shared_contracts.py", "core_contracts", "Stabilized public interfaces and compatibility shims."),
        ),
        wave2=(
            ("src/core_domain.py", "refactor_domain", "Extracted pure domain logic decoupled from I/O and framework code."),
            ("src/data_access.py", "refactor_data", "Consolidated data access layer with parameterized queries."),
            ("src/service_layer.py", "refactor_services", "Clean service orchestration with explicit error handling."),
            ("src/validators.py", "refactor_validators", "Centralized input validation and boundary checks."),
            ("src/config_loader.py", "refactor_config", "Strict env/config loader replacing scattered global reads."),
            ("src/logging_setup.py", "refactor_logging", "Structured logging and correlation ID propagation."),
            ("src/error_handlers.py", "refactor_errors", "Consistent typed exception mapping at API/CLI boundaries."),
            ("src/caching.py", "refactor_cache", "Bounded caching helpers fixing hot-path latency bottlenecks."),
            ("src/concurrency.py", "refactor_async", "Race-free concurrency helpers with explicit timeouts."),
            ("src/security_hardening.py", "refactor_sec", "Sanitization, secret redaction, and safe subprocess wrappers."),
            ("src/compat_bridge.py", "compat_bridge", "Backward-compatible facade preserving existing caller contracts."),
            ("src/type_defs.py", "type_defs", "Complete static type annotations for strict type checking."),
            ("src/perf_fixes.py", "perf_fixes", "Targeted N+1 query and memory-churn eliminations."),
            ("src/cleanup_helpers.py", "cleanup_helpers", "Dead-code removal utilities and resource context managers."),
            ("src/cli_verify.py", "cli_verify", "Verification script comparing legacy vs refactored outputs."),
        ),
        wave3=(
            ("tests/test_regression.py", "qa_regression", "Characterization and regression tests locking existing behavior."),
            ("tests/test_security_qa.py", "qa_security", "Static-risk, boundary, and error-path hardening test suite."),
            ("docs/CHANGELOG_QA.md", "docs_qa", "Diff summary, benchmark notes, and rollback instructions."),
        ),
    ),
    "devtools_cli_mcp": _NicheBlueprintSpec(
        wave1=(
            ("src/protocol.py", "protocol_contracts", "CLI/MCP command schemas, JSON-RPC types, and exit codes."),
            ("src/config.py", "tool_config", "Config file discovery, precedence rules, and default profiles."),
        ),
        wave2=(
            ("src/parser.py", "cmd_parser", "Strict argument/flag parser with helpful usage diagnostics."),
            ("src/mcp_server.py", "mcp_server", "MCP stdio/HTTP server exposing typed tools and resources."),
            ("src/tool_handlers.py", "tool_handlers", "Deterministic command/tool handlers returning structured results."),
            ("src/fs_utils.py", "fs_utils", "Path-traversal-safe filesystem helpers with atomic writes."),
            ("src/subprocess_runner.py", "proc_runner", "Safe subprocess execution with timeouts and captured output."),
            ("src/diff_engine.py", "diff_engine", "Unified diff generation and preview/dry-run support."),
            ("src/formatter.py", "output_fmt", "Human-readable table, JSON, and compact status formatters."),
            ("src/cache.py", "local_cache", "Content-addressed local cache for instant repeat runs."),
            ("src/plugin_loader.py", "plugin_loader", "Safe extension discovery and schema validation."),
            ("src/diagnostics.py", "diagnostics", "Doctor/health checks for runtime dependencies and config."),
            ("src/templates.py", "templates", "Scaffolding templates for quick project initialization."),
            ("src/telemetry_local.py", "local_logs", "Opt-in structured debug logging to stderr/file."),
            ("src/sdk_client.py", "sdk_client", "Reusable Python/API client wrapping core tool logic."),
            ("src/completions.py", "completions", "Shell completion generator for bash, zsh, and fish."),
            ("src/main.py", "cli_entry", "Main CLI and MCP server entrypoint."),
        ),
        wave3=(
            ("tests/test_cli_mcp.py", "qa_cli", "CLI exit-code, JSON output, and MCP protocol round-trip tests."),
            ("tests/test_path_security.py", "qa_security", "Path-traversal, injection, timeout, and malformed-input tests."),
            ("docs/USAGE.md", "docs_usage", "Command reference, MCP client config snippets, and examples."),
        ),
    ),
}


@dataclass(slots=True, frozen=True)
class SwarmWavePlan:
    """Single execution wave within a multi-agent AI swarm blueprint."""

    wave_number: int
    name: str
    agent_count: int
    model_tier: str
    deliverables: tuple[str, ...]
    est_minutes: int


@dataclass(slots=True, frozen=True)
class AISwarmBlueprint:
    """Complete AI swarm execution plan, payout economics, and US outreach pack."""

    order_title: str
    niche: str
    total_agents: int
    waves: tuple[SwarmWavePlan, ...]
    estimated_delivery_hours: float
    recommended_quote_usd: float
    milestone_split: str
    recommended_rail: str
    net_usd_on_card: float
    net_kzt_on_card: float
    direct_email_subject: str
    direct_email_body: str
    forum_dm_reply: str
    swarm_plan_workers: tuple[dict[str, Any], ...]
    budget_is_estimated: bool = False

    def to_swarm_plan_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable plan dict runnable by ``tools/swarm/swarm.py``."""
        return {"workers": [dict(worker) for worker in self.swarm_plan_workers]}


def _clean_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _truncate_words(text: str, max_len: int) -> str:
    cleaned = _clean_text(text)
    if len(cleaned) <= max_len:
        return cleaned
    if max_len <= 3:
        return cleaned[:max_len]
    cut = cleaned[: max_len - 3].rstrip()
    idx = cut.rfind(" ")
    if idx >= max_len // 2:
        cut = cut[:idx].rstrip(" ,;:-/")
    else:
        cut = cut.rstrip(" ,;:-/")
    return f"{cut}..."


def _normalize_niche(raw: str) -> str:
    norm = _clean_text(raw).lower().replace("-", "_").replace(" ", "_")
    if norm in _NICHE_SPECS:
        return norm
    return ""


def _clamp_agents(count: int | None, default: int) -> int:
    if count is None:
        return max(_MIN_AGENTS, min(_MAX_AGENTS, default))
    try:
        num = int(count)
    except (TypeError, ValueError):
        return max(_MIN_AGENTS, min(_MAX_AGENTS, default))
    return max(_MIN_AGENTS, min(_MAX_AGENTS, num))


def _infer_niche_and_agents(title: str, text: str) -> tuple[str, int]:
    """Infer niche and recommended agent count using scorer module or keyword fallback."""
    try:
        from ai_swarm_niche_scorer import evaluate_ai_swarm_fit  # type: ignore[import-not-found]

        fit = evaluate_ai_swarm_fit(title, text)
        inferred_niche = _normalize_niche(getattr(fit, "primary_niche", "") or getattr(fit, "niche", ""))
        inferred_agents = getattr(fit, "recommended_agents", None)
        if inferred_niche:
            return inferred_niche, _clamp_agents(inferred_agents, _DEFAULT_AGENT_COUNTS[inferred_niche])
    except Exception:
        pass

    combined = f"{title} {text}".lower()
    best_niche = _DEFAULT_NICHE
    best_score = 0
    for candidate, keywords in _NICHE_KEYWORDS.items():
        score = 0
        for kw in keywords:
            if kw in combined:
                score += 2 if " " in kw else 1
        if score > best_score:
            best_score = score
            best_niche = candidate

    return best_niche, _DEFAULT_AGENT_COUNTS[best_niche]


def _split_agents_across_waves(total_agents: int) -> tuple[int, int, int]:
    """Split 4..20 agents cleanly into (wave1, wave2, wave3)."""
    w1 = 1 if total_agents <= 8 else 2
    if total_agents <= 6:
        w3 = 1
    elif total_agents <= 13:
        w3 = 2
    else:
        w3 = 3
    w2 = total_agents - w1 - w3
    return w1, w2, w3


def _build_waves_and_workers(
    *,
    order_title: str,
    order_text: str,
    niche: str,
    total_agents: int,
    source_url: str,
) -> tuple[tuple[SwarmWavePlan, ...], tuple[dict[str, Any], ...]]:
    """Construct wave summaries and conflict-free swarm.py worker definitions."""
    spec = _NICHE_SPECS[niche]
    niche_label = _NICHE_LABELS[niche]
    w1_count, w2_count, w3_count = _split_agents_across_waves(total_agents)
    brief = _truncate_words(order_text or order_title, 280)
    source_note = f" Reference: {source_url}" if source_url else ""

    w1_items = spec.wave1[:w1_count]
    w1_files = [item[0] for item in w1_items]
    w2_items = spec.wave2[:w2_count]
    w2_files = [item[0] for item in w2_items]
    w3_items = spec.wave3[:w3_count]
    w3_files = [item[0] for item in w3_items]

    workers: list[dict[str, Any]] = []

    # Wave 1: Shared Contracts & Core (gemini-helium)
    for idx, (out_file, role, desc) in enumerate(w1_items, start=1):
        ctx = list(w1_files[: idx - 1])
        workers.append(
            {
                "id": f"w1_{idx:02d}_{role}",
                "model": _MODEL_HELIUM,
                "context_files": ctx,
                "output_files": [out_file],
                "prompt": (
                    f"Wave 1 ({niche_label}) for '{order_title}'. "
                    f"Implement {out_file}: {desc} "
                    f"Order context: {brief}.{source_note} "
                    "Keep interfaces strictly typed, minimal, and production-ready."
                ),
            }
        )

    # Wave 2: Parallel isolated workers (flash-lite for leaf modules, helium for complex core)
    for idx, (out_file, role, desc) in enumerate(w2_items, start=1):
        model = _MODEL_HELIUM if idx <= max(2, w2_count // 3) else _MODEL_FLASH_LITE
        workers.append(
            {
                "id": f"w2_{idx:02d}_{role}",
                "model": model,
                "context_files": list(w1_files),
                "output_files": [out_file],
                "prompt": (
                    f"Wave 2 parallel worker ({niche_label}) for '{order_title}'. "
                    f"Implement {out_file} only (no edits to other files): {desc} "
                    f"Follow shared contracts in {', '.join(w1_files)}. "
                    f"Order context: {brief}."
                ),
            }
        )

    # Wave 3: Automated Tests, Security & QA
    all_impl_files = w1_files + w2_files
    qa_context_limit = min(len(all_impl_files), 8)
    for idx, (out_file, role, desc) in enumerate(w3_items, start=1):
        is_docs = out_file.endswith(".md")
        model = _MODEL_FLASH_LITE if is_docs else _MODEL_HELIUM
        ctx = list(w1_files) if is_docs else all_impl_files[:qa_context_limit]
        workers.append(
            {
                "id": f"w3_{idx:02d}_{role}",
                "model": model,
                "context_files": ctx,
                "output_files": [out_file],
                "prompt": (
                    f"Wave 3 QA/Verification ({niche_label}) for '{order_title}'. "
                    f"Create {out_file}: {desc} "
                    f"Verify compatibility with {', '.join(ctx)}."
                ),
            }
        )

    w1_est = 12 + (w1_count * 4)
    w2_est = 18 + (w2_count * 2)
    w3_est = 15 + (w3_count * 5)

    w2_tier = f"{_MODEL_HELIUM} / {_MODEL_FLASH_LITE}"
    w3_tier = _MODEL_HELIUM if w3_count < 3 else f"{_MODEL_HELIUM} / {_MODEL_FLASH_LITE}"

    waves = (
        SwarmWavePlan(
            wave_number=1,
            name="Wave 1: Shared Contracts & Core",
            agent_count=w1_count,
            model_tier=_MODEL_HELIUM,
            deliverables=tuple(w1_files),
            est_minutes=w1_est,
        ),
        SwarmWavePlan(
            wave_number=2,
            name=f"Wave 2: {w2_count} Parallel Hydrogen/Helium Workers (isolated contexts)",
            agent_count=w2_count,
            model_tier=w2_tier,
            deliverables=tuple(w2_files),
            est_minutes=w2_est,
        ),
        SwarmWavePlan(
            wave_number=3,
            name="Wave 3: Automated Tests, Security & QA",
            agent_count=w3_count,
            model_tier=w3_tier,
            deliverables=tuple(w3_files),
            est_minutes=w3_est,
        ),
    )

    return waves, tuple(workers)


def _resolve_quote_usd(budget_usd: float | None, niche: str) -> float:
    if budget_usd is not None:
        try:
            val = float(budget_usd)
            if math.isfinite(val) and val > 0.0:
                return round(val, 2)
        except (TypeError, ValueError):
            pass
    return _FALLBACK_BUDGETS.get(niche, 1200.0)


def _compute_rail_net(gross_usd: float, rail_id: str, usd_kzt_rate: float) -> tuple[float, float]:
    if _HAS_PAYOUT_CALC:
        opt = calculate_rail_payout(
            gross_usd,
            rail_id,
            target_currency="USD_CARD",
            usd_kzt_rate=usd_kzt_rate,
        )
        return opt.net_usd, opt.net_kzt

    sender_fee, pct_fee = _FALLBACK_RAIL_SPECS[rail_id]
    total_fee = round(sender_fee + round(gross_usd * pct_fee, 2), 2)
    net_usd = max(0.0, round(gross_usd - total_fee, 2))
    net_kzt = max(0.0, round(net_usd * usd_kzt_rate, 2))
    return net_usd, net_kzt


def _select_kz_rail_and_payout(
    quote_usd: float,
    usd_kzt_rate: float,
) -> tuple[str, float, float]:
    """Select a KZ-card-compatible USD payout rail and compute net USD/KZT."""
    rate = usd_kzt_rate if math.isfinite(usd_kzt_rate) and usd_kzt_rate > 0 else DEFAULT_USD_KZT_RATE
    if quote_usd <= 400.0:
        rail_id = "paysend"
        net_usd, net_kzt = _compute_rail_net(quote_usd, rail_id, rate)
        return _RAIL_DISPLAY_NAMES[rail_id], net_usd, net_kzt

    if quote_usd <= 3000.0:
        rail_id = "wise"
        net_usd, net_kzt = _compute_rail_net(quote_usd, rail_id, rate)
        return _RAIL_DISPLAY_NAMES[rail_id], net_usd, net_kzt

    wise_usd, wise_kzt = _compute_rail_net(quote_usd, "wise", rate)
    swift_usd, swift_kzt = _compute_rail_net(quote_usd, "swift_wire", rate)
    if swift_usd >= wise_usd:
        return _RAIL_DISPLAY_NAMES["swift_wire"], swift_usd, swift_kzt
    return _RAIL_DISPLAY_NAMES["wise"], wise_usd, wise_kzt


def _estimate_delivery_hours(waves: tuple[SwarmWavePlan, ...], quote_usd: float) -> float:
    wave_minutes = sum(w.est_minutes for w in waves)
    integration_buffer = 90 if quote_usd < 1500 else 180 if quote_usd < 3000 else 300
    total_hours = (wave_minutes + integration_buffer) / 60.0
    return round(max(2.0, total_hours), 1)


def _greeting_name(client_name: str) -> str:
    cleaned = _clean_text(client_name).lstrip("@")
    if not cleaned or "@" in cleaned:
        return "there"
    first = cleaned.split()[0].strip(",.:;!?")
    if not first or len(first) > 24 or not any(ch.isalpha() for ch in first):
        return "there"
    return first


def _build_outreach_copy(
    *,
    order_title: str,
    niche: str,
    client_name: str,
    total_agents: int,
    estimated_delivery_hours: float,
    quote_usd: float,
    milestone_split: str,
    recommended_rail: str,
) -> tuple[str, str, str]:
    """Generate native US-English email subject, body, and short forum/DM reply."""
    greeting = _greeting_name(client_name)
    niche_label = _NICHE_LABELS[niche]
    short_title = _truncate_words(order_title, 48) if order_title else niche_label
    subject = _truncate_words(f"Fast tested delivery for {short_title}", _MAX_SUBJECT_LEN)
    eta_label = f"{estimated_delivery_hours:.0f}h" if estimated_delivery_hours.is_integer() else f"{estimated_delivery_hours:.1f}h"
    alt_rails = "Wise, Paysend, or SWIFT wire"

    email_body = (
        f"Hi {greeting},\n\n"
        f"I read through your brief for {short_title} and already mapped out a clean "
        f"3-wave build plan (core contracts first, parallel module delivery, then automated "
        f"tests and security QA) so you get working, documented code in roughly {eta_label} "
        "without agency bloat or slow back-and-forth.\n\n"
        "You get direct engineer communication, clean Git deliverables, reproducible setup "
        "docs, and a verified demo before final sign-off.\n\n"
        f"Terms: ${quote_usd:,.0f} USD flat scope on a straightforward independent contractor "
        f"invoice ({milestone_split}), settled directly in USD via {recommended_rail} "
        f"(or {alt_rails}, whichever is simplest on your side).\n\n"
        "Want me to send over the milestone breakdown and kick off Wave 1 today?\n\n"
        "Best,\nAlex"
    )

    dm_reply = (
        f"Hey {greeting} — I can build {short_title} cleanly and fast using a parallel "
        f"3-wave workflow ({total_agents} scoped workstreams: contracts, parallel modules, "
        f"automated tests & QA) targeting a verified demo in ~{eta_label}. Zero agency bloat, "
        f"clean deliverables. Flat ${quote_usd:,.0f} USD ({milestone_split}) on a simple direct "
        f"USD invoice via {recommended_rail} (or {alt_rails}). Happy to share the module plan!"
    )

    return subject, email_body, dm_reply


def build_ai_swarm_blueprint(
    title: str,
    text: str = "",
    *,
    niche: str = "",
    budget_usd: float | None = None,
    recommended_agents: int | None = None,
    client_name: str = "",
    source_url: str = "",
    usd_kzt_rate: float = 505.0,
) -> AISwarmBlueprint:
    """Build a complete multi-wave AI swarm execution blueprint and direct USD pitch."""
    order_title = _clean_text(title) or "Direct Client Engineering Project"
    order_text = _clean_text(text)
    clean_url = _clean_text(source_url)

    resolved_niche = _normalize_niche(niche)
    if not resolved_niche:
        inferred_niche, inferred_agents = _infer_niche_and_agents(order_title, order_text)
        resolved_niche = inferred_niche
        total_agents = _clamp_agents(recommended_agents, inferred_agents)
    else:
        total_agents = _clamp_agents(recommended_agents, _DEFAULT_AGENT_COUNTS[resolved_niche])

    waves, workers = _build_waves_and_workers(
        order_title=order_title,
        order_text=order_text,
        niche=resolved_niche,
        total_agents=total_agents,
        source_url=clean_url,
    )

    has_explicit_budget = (
        budget_usd is not None
        and isinstance(budget_usd, (int, float))
        and math.isfinite(float(budget_usd))
        and float(budget_usd) > 0
    )
    quote_usd = _resolve_quote_usd(budget_usd, resolved_niche)
    milestone_split = "50% upfront / 50% on verified demo"
    safe_rate = float(usd_kzt_rate) if math.isfinite(float(usd_kzt_rate)) and float(usd_kzt_rate) > 0 else DEFAULT_USD_KZT_RATE
    recommended_rail, net_usd, net_kzt = _select_kz_rail_and_payout(quote_usd, safe_rate)
    delivery_hours = _estimate_delivery_hours(waves, quote_usd)

    subject, email_body, dm_reply = _build_outreach_copy(
        order_title=order_title,
        niche=resolved_niche,
        client_name=client_name,
        total_agents=total_agents,
        estimated_delivery_hours=delivery_hours,
        quote_usd=quote_usd,
        milestone_split=milestone_split,
        recommended_rail=recommended_rail,
    )

    return AISwarmBlueprint(
        order_title=order_title,
        niche=resolved_niche,
        total_agents=total_agents,
        waves=waves,
        estimated_delivery_hours=delivery_hours,
        recommended_quote_usd=quote_usd,
        milestone_split=milestone_split,
        recommended_rail=recommended_rail,
        net_usd_on_card=net_usd,
        net_kzt_on_card=net_kzt,
        direct_email_subject=subject,
        direct_email_body=email_body,
        forum_dm_reply=dm_reply,
        swarm_plan_workers=workers,
        budget_is_estimated=not has_explicit_budget,
    )


def blueprint_to_dict(bp: AISwarmBlueprint) -> dict[str, Any]:
    """Serialize an ``AISwarmBlueprint`` into a JSON-compatible dictionary."""
    return {
        "order_title": bp.order_title,
        "niche": bp.niche,
        "total_agents": bp.total_agents,
        "waves": [
            {
                "wave_number": w.wave_number,
                "name": w.name,
                "agent_count": w.agent_count,
                "model_tier": w.model_tier,
                "deliverables": list(w.deliverables),
                "est_minutes": w.est_minutes,
            }
            for w in bp.waves
        ],
        "estimated_delivery_hours": bp.estimated_delivery_hours,
        "recommended_quote_usd": bp.recommended_quote_usd,
        "milestone_split": bp.milestone_split,
        "recommended_rail": bp.recommended_rail,
        "net_usd_on_card": bp.net_usd_on_card,
        "net_kzt_on_card": bp.net_kzt_on_card,
        "direct_email_subject": bp.direct_email_subject,
        "direct_email_body": bp.direct_email_body,
        "forum_dm_reply": bp.forum_dm_reply,
        "swarm_plan": bp.to_swarm_plan_dict(),
    }


def format_blueprint_markdown(bp: AISwarmBlueprint) -> str:
    """Format a concise Russian + English Markdown summary for Telegram and CLI."""
    lines = [
        f"**AI Swarm Blueprint: {bp.order_title}**",
        f"Ниша / Niche: `{bp.niche}` | Агенты: `{bp.total_agents}` | ETA: `~{bp.estimated_delivery_hours:.1f}h`",
        "",
        "**План волн (3-Wave Execution):**",
    ]
    for wave in bp.waves:
        preview = ", ".join(f"`{f}`" for f in wave.deliverables[:4])
        extra = f" (+{len(wave.deliverables) - 4})" if len(wave.deliverables) > 4 else ""
        lines.append(
            f"- **W{wave.wave_number}** ({wave.agent_count} ag., `{wave.model_tier}`, ~{wave.est_minutes} мин): "
            f"{wave.name} — {preview}{extra}"
        )

    lines.extend(
        [
            "",
            "**Экономика и вывод на карту KZ:**",
            f"- Чек / Quote: **${bp.recommended_quote_usd:,.2f} USD** ({bp.milestone_split})",
            f"- Канал вывода: **{bp.recommended_rail}** (direct USD invoice -> KZ card)",
            f"- Чистыми на карту: **${bp.net_usd_on_card:,.2f} USD** (~`{bp.net_kzt_on_card:,.0f} KZT`)",
            "",
            "**Direct Email (US English):**",
            f"- Subject: `{bp.direct_email_subject}`",
            "```",
            bp.direct_email_body,
            "```",
            "",
            "**Short DM / Forum Reply:**",
            "```",
            bp.forum_dm_reply,
            "```",
        ]
    )
    return "\n".join(lines)
