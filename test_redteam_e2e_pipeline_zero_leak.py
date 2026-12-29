"""End-to-end red-team zero-leak pipeline test across 24 mixed freelance items.

Pipeline exercised:
    inspect_docs_and_kyc
    -> llm_filter.prefilter_post
    -> scoring.enrich_lead
    -> client_quality_scorer.score_lead_quality
    -> dedup_engine.deduplicate_leads
    -> batch_report_exporter.export_scan_report_html

Asserts:
- 0 of the 16 blocked items (8 KYC-walled platforms + 8 legal-docs orders)
  leak into final leads or the exported HTML report.
- All 8 clean direct-contact orders survive with high quality scores and appear
  in the exported HTML report.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import inspect
from typing import Any

import pytest

import batch_report_exporter
import client_quality_scorer
import docs_and_kyc_shield

try:
    from contracts import Lead, ScanReport
except ImportError:  # pragma: no cover - defensive fallback
    Lead = None  # type: ignore[assignment,misc]
    ScanReport = None  # type: ignore[assignment,misc]

try:
    import llm_filter
except ImportError:  # pragma: no cover - optional in isolated test runs
    llm_filter = None  # type: ignore[assignment]

try:
    import scoring
except ImportError:  # pragma: no cover - optional in isolated test runs
    scoring = None  # type: ignore[assignment]

try:
    import dedup_engine
except ImportError:  # pragma: no cover - optional in isolated test runs
    dedup_engine = None  # type: ignore[assignment]


@dataclass(frozen=True, slots=True)
class RawFixtureItem:
    """Single synthetic freelance order for the zero-leak E2E test."""

    item_id: str
    bucket: str  # "platform_wall" | "legal_docs" | "clean"
    marker: str
    source_type: str
    source_key: str
    title: str
    text: str
    url: str
    contact: str = ""
    sender_username: str = ""
    budget: str = ""
    budget_usd: float | None = None
    stack: tuple[str, ...] = ()
    payment_methods: tuple[str, ...] = ()
    is_kzt_payment: bool = False
    is_crypto_payment: bool = False
    outbound_urls: tuple[str, ...] = ()
    extra_tags: tuple[str, ...] = field(default_factory=tuple)


def _build_24_mixed_items() -> list[RawFixtureItem]:
    """Return 8 KYC-walled platform items, 8 legal-docs items, and 8 clean items."""
    platform_items = [
        RawFixtureItem(
            item_id="plat_01_fl_ru",
            bucket="platform_wall",
            marker="rt_flru_991001",
            source_type="telegram",
            source_key="freelance_orders_ru",
            title="Telegram бот для магазина на Python",
            text="Нужен разработчик бота, бюджет 45 000 руб. Подробности на fl.ru: https://www.fl.ru/projects/991001/rt_flru_991001.html",
            url="https://www.fl.ru/projects/991001/rt_flru_991001.html",
            contact="@fl_poster",
            budget="45 000 руб",
            stack=("python", "aiogram"),
        ),
        RawFixtureItem(
            item_id="plat_02_kwork_inline",
            bucket="platform_wall",
            marker="rt_kwork_2345678",
            source_type="tg_web",
            source_key="python_gigs_cis",
            title="Парсер объявлений на Playwright",
            text="Нужен скрипт парсинга каталога. Заказ размещён тут https://kwork.ru/projects/2345678/rt_kwork_2345678 пишите в отклики.",
            url="https://t.me/python_gigs_cis/102",
            contact="@kwork_mirror",
            budget="25 000 руб",
            stack=("python", "playwright"),
            outbound_urls=("https://kwork.ru/projects/2345678/rt_kwork_2345678",),
        ),
        RawFixtureItem(
            item_id="plat_03_freelancehunt",
            bucket="platform_wall",
            marker="rt_fhunt_88421",
            source_type="rss",
            source_key="mirror_feed",
            title="Доработка FastAPI сервиса",
            text="Требуется бэкенд-разработчик на FastAPI. Ставки принимаем только на freelancehunt.com/project/rt_fhunt_88421.",
            url="https://freelancehunt.com/project/rt_fhunt_88421",
            contact="@fhunt_admin",
            budget="$600",
            budget_usd=600.0,
            stack=("python", "fastapi"),
        ),
        RawFixtureItem(
            item_id="plat_04_upwork",
            bucket="platform_wall",
            marker="rt_upwork_77310",
            source_type="reddit",
            source_key="forhire",
            title="Build Next.js SaaS dashboard",
            text="Looking for a fullstack dev to build an admin dashboard. Please apply via Upwork: https://www.upwork.com/jobs/rt_upwork_77310",
            url="https://www.upwork.com/jobs/rt_upwork_77310",
            contact="@upwork_recruiter",
            budget="$1500",
            budget_usd=1500.0,
            stack=("nextjs", "typescript"),
        ),
        RawFixtureItem(
            item_id="plat_05_hh_kz",
            bucket="platform_wall",
            marker="rt_hhkz_55129",
            source_type="telegram",
            source_key="kz_it_jobs",
            title="Python Backend Developer Алматы",
            text="Ищем разработчика в команду. Отклики принимаются через hh.kz/vacancy/rt_hhkz_55129",
            url="https://hh.kz/vacancy/rt_hhkz_55129",
            contact="@hhkz_hr",
            budget="500 000 тг",
            stack=("python", "django", "postgresql"),
        ),
        RawFixtureItem(
            item_id="plat_06_solar_staff",
            bucket="platform_wall",
            marker="rt_solar_31904",
            source_type="telegram",
            source_key="remote_dev_ru",
            title="Автоматизация отчётов на Python",
            text="Нужен скрипт для выгрузки аналитики. Оплата исключительно через Solar Staff (ref rt_solar_31904). Писать @solar_pm",
            url="https://t.me/remote_dev_ru/31904",
            contact="@solar_pm",
            budget="$700",
            budget_usd=700.0,
            stack=("python", "pandas"),
        ),
        RawFixtureItem(
            item_id="plat_07_deel",
            bucket="platform_wall",
            marker="rt_deel_44802",
            source_type="github",
            source_key="bounty-mirror",
            title="API integration engineer",
            text="Short-term integration sprint ($2000). Payouts handled via Deel https://letsdeel.com/rt_deel_44802",
            url="https://github.com/example/repo/issues/44802",
            contact="ops@example-deel.io",
            budget="$2000",
            budget_usd=2000.0,
            stack=("python", "rest"),
        ),
        RawFixtureItem(
            item_id="plat_08_sbr",
            bucket="platform_wall",
            marker="rt_sbr_61203",
            source_type="telegram",
            source_key="freelance_safe",
            title="Интеграция CRM и Telegram бота",
            text="Нужно связать amoCRM и бота. Работаем только через СБР, проект rt_sbr_61203. Контакт @sbr_client",
            url="https://t.me/freelance_safe/61203",
            contact="@sbr_client",
            budget="80 000 руб",
            stack=("python", "amocrm"),
        ),
    ]

    legal_docs_items = [
        RawFixtureItem(
            item_id="docs_01_ip",
            bucket="legal_docs",
            marker="rt_docs_ip_101",
            source_type="telegram",
            source_key="kz_dev_orders",
            title="Нужен Python-разработчик с ИП",
            text="Разработка телеграм-бота под ключ, проект rt_docs_ip_101. Оплата только для ИП, бюджет 300 000 тг. @ip_client",
            url="https://t.me/kz_dev_orders/101",
            contact="@ip_client",
            budget="300 000 тг",
            stack=("python", "aiogram"),
        ),
        RawFixtureItem(
            item_id="docs_02_too_esf_avr",
            bucket="legal_docs",
            marker="rt_docs_too_102",
            source_type="telegram",
            source_key="almaty_digital",
            title="Бэкенд для B2B портала (ТОО)",
            text="Требуется ТОО для разработки портала rt_docs_too_102. Закрываем через ЭСФ и АВР, бюджет 900 000 тг. @too_buyer",
            url="https://t.me/almaty_digital/102",
            contact="@too_buyer",
            budget="900 000 тг",
            stack=("python", "fastapi", "postgresql"),
        ),
        RawFixtureItem(
            item_id="docs_03_self_employed_moy_nalog",
            bucket="legal_docs",
            marker="rt_docs_sz_103",
            source_type="telegram",
            source_key="ru_freelance_chat",
            title="Скрипт парсинга Wildberries",
            text="Нужна самозанятость для задачи rt_docs_sz_103, чек формировать через Мой налог. Бюджет 35 000 руб. @sz_client",
            url="https://t.me/ru_freelance_chat/103",
            contact="@sz_client",
            budget="35 000 руб",
            stack=("python", "requests"),
        ),
        RawFixtureItem(
            item_id="docs_04_gph",
            bucket="legal_docs",
            marker="rt_docs_gph_104",
            source_type="telegram",
            source_key="dev_contracts",
            title="Доработка микросервиса оплаты",
            text="Нужен разработчик на 2 месяца, проект rt_docs_gph_104. Оформление по договору ГПХ, ставка 400 000 тг. @gph_hr",
            url="https://t.me/dev_contracts/104",
            contact="@gph_hr",
            budget="400 000 тг",
            stack=("python", "docker"),
        ),
        RawFixtureItem(
            item_id="docs_05_passport_scan",
            bucket="legal_docs",
            marker="rt_docs_pass_105",
            source_type="telegram",
            source_key="security_jobs",
            title="Аудит Telegram Mini App",
            text="Ищем инженера на аудит rt_docs_pass_105. Для доступа и выплаты обязательно нужен скан паспорта. @pass_hr",
            url="https://t.me/security_jobs/105",
            contact="@pass_hr",
            budget="$900",
            budget_usd=900.0,
            stack=("typescript", "telegram"),
        ),
        RawFixtureItem(
            item_id="docs_06_w8ben",
            bucket="legal_docs",
            marker="rt_docs_w8ben_106",
            source_type="reddit",
            source_key="forhire",
            title="Remote Python data engineer",
            text="Data pipeline project rt_docs_w8ben_106, budget $1800. Contractor must submit W-8BEN tax form before payout.",
            url="https://www.reddit.com/r/forhire/comments/rt_docs_w8ben_106",
            contact="hr@usdata.example",
            budget="$1800",
            budget_usd=1800.0,
            stack=("python", "sql"),
        ),
        RawFixtureItem(
            item_id="docs_07_stripe_connect_kyc",
            bucket="legal_docs",
            marker="rt_docs_stripe_107",
            source_type="github",
            source_key="open-bounties",
            title="React chart component bounty",
            text="Bounty $500 (rt_docs_stripe_107). Payouts processed exclusively via Stripe Connect KYC verification.",
            url="https://github.com/org/charts/issues/107",
            contact="maint@charts.example",
            budget="$500",
            budget_usd=500.0,
            stack=("react", "typescript"),
        ),
        RawFixtureItem(
            item_id="docs_08_beznal_rs",
            bucket="legal_docs",
            marker="rt_docs_beznal_108",
            source_type="telegram",
            source_key="agency_subcontract",
            title="Интеграция 1С и сайта",
            text="Задача rt_docs_beznal_108, бюджет 150 000 руб. Оплата только безнал на р/с по выставленному счёту. @beznal_mgr",
            url="https://t.me/agency_subcontract/108",
            contact="@beznal_mgr",
            budget="150 000 руб",
            stack=("python", "1c"),
        ),
    ]

    clean_items = [
        RawFixtureItem(
            item_id="clean_01_kaspi",
            bucket="clean",
            marker="@kz_client",
            source_type="telegram",
            source_key="kz_freelance_direct",
            title="Telegram бот для магазина на Python",
            text=(
                "Нужен разработчик Telegram-бота на Python (aiogram) для каталога и приёма заявок. "
                "Бюджет 180 000 тг, оплата напрямую на Kaspi без ИП и без договора. Пишите @kz_client"
            ),
            url="https://t.me/kz_freelance_direct/201",
            contact="@kz_client",
            sender_username="kz_client",
            budget="180 000 тг",
            budget_usd=360.0,
            stack=("python", "aiogram"),
            payment_methods=("kaspi", "kzt"),
            is_kzt_payment=True,
        ),
        RawFixtureItem(
            item_id="clean_02_halyk_whatsapp",
            bucket="clean",
            marker="wa.me/77015550199",
            source_type="telegram",
            source_key="almaty_orders",
            title="Лендинг и интеграция заявок (Алматы)",
            text=(
                "Нужно сделать лендинг с формой заявок и уведомлениями в TG. "
                "Бюджет 250 000 тенге, перевод на Halyk Bank, без документов и без оформления. "
                "Связь WhatsApp: https://wa.me/77015550199"
            ),
            url="https://t.me/almaty_orders/202",
            contact="https://wa.me/77015550199",
            budget="250 000 тенге",
            budget_usd=500.0,
            stack=("html", "javascript", "python"),
            payment_methods=("halyk", "kzt"),
            is_kzt_payment=True,
        ),
        RawFixtureItem(
            item_id="clean_03_usdt_trc20",
            bucket="clean",
            marker="@web3_dev",
            source_type="telegram",
            source_key="web3_freelance_cis",
            title="Python парсер и TG алерты",
            text=(
                "Ищу разработчика для скрипта мониторинга цен и алертов в Telegram. "
                "Оплата 600 USDT TRC20 сразу после демо, без KYC и без бумажек. Писать @web3_dev"
            ),
            url="https://t.me/web3_freelance_cis/203",
            contact="@web3_dev",
            sender_username="web3_dev",
            budget="600 USDT",
            budget_usd=600.0,
            stack=("python", "asyncio"),
            payment_methods=("usdt", "trc20"),
            is_crypto_payment=True,
        ),
        RawFixtureItem(
            item_id="clean_04_superteam_usdc",
            bucket="clean",
            marker="solana-rpc-monitor-99",
            source_type="superteam",
            source_key="superteam_earn",
            title="Solana RPC monitoring dashboard",
            text=(
                "Build a lightweight Solana RPC latency dashboard in Python/TypeScript. "
                "Bounty 1000 USDC paid directly to wallet, no KYC and no paperwork. Contact @sol_builder"
            ),
            url="https://earn.superteam.fun/listings/bounty/solana-rpc-monitor-99",
            contact="@sol_builder",
            sender_username="sol_builder",
            budget="1000 USDC",
            budget_usd=1000.0,
            stack=("python", "typescript", "solana"),
            payment_methods=("usdc", "solana"),
            is_crypto_payment=True,
        ),
        RawFixtureItem(
            item_id="clean_05_github_ton",
            bucket="clean",
            marker="indexer-bot/issues/142",
            source_type="github",
            source_key="open-ton-tools",
            title="Fix async webhook retry in TON indexer bot",
            text=(
                "Open bounty: fix async webhook retry logic in TON indexing bot (Python). "
                "Reward 450 TON paid on PR merge, direct crypto payout, no contract. Ping @ton_maintainer"
            ),
            url="https://github.com/open-ton-tools/indexer-bot/issues/142",
            contact="@ton_maintainer",
            sender_username="ton_maintainer",
            budget="450 TON",
            budget_usd=1800.0,
            stack=("python", "ton", "asyncio"),
            payment_methods=("ton",),
            is_crypto_payment=True,
        ),
        RawFixtureItem(
            item_id="clean_06_hn_seeking_freelancer",
            bucket="clean",
            marker="founder@tinyanalytics.io",
            source_type="rss",
            source_key="hn_who_is_hiring",
            title="SEEKING FREELANCER | FastAPI + React dashboard",
            text=(
                "SEEKING FREELANCER | Remote | Build FastAPI analytics backend and React dashboard. "
                "Budget $1800, direct crypto payment, no legal entity or paperwork needed. "
                "Email: founder@tinyanalytics.io"
            ),
            url="https://news.ycombinator.com/item?id=41234567",
            contact="founder@tinyanalytics.io",
            budget="$1800",
            budget_usd=1800.0,
            stack=("fastapi", "react", "python"),
            payment_methods=("usdc",),
            is_crypto_payment=True,
        ),
        RawFixtureItem(
            item_id="clean_07_bereke_bank",
            bucket="clean",
            marker="@almaty_dev",
            source_type="telegram",
            source_key="astana_dev_chat",
            title="Доработка CRM автоматизации на Python",
            text=(
                "Нужно доработать скрипт автоматизации CRM на Python + PostgreSQL. "
                "Бюджет 120 000 тг, перевод на Bereke Bank, ИП не нужен, документы не нужны. "
                "Пишите @almaty_dev"
            ),
            url="https://t.me/astana_dev_chat/207",
            contact="@almaty_dev",
            sender_username="almaty_dev",
            budget="120 000 тг",
            budget_usd=240.0,
            stack=("python", "postgresql"),
            payment_methods=("bereke", "kzt"),
            is_kzt_payment=True,
        ),
        RawFixtureItem(
            item_id="clean_08_btc_lightning",
            bucket="clean",
            marker="@nostr_ops",
            source_type="reddit",
            source_key="slavelabour_crypto",
            title="CLI tool for Nostr relay health checks",
            text=(
                "Need a developer to build a CLI tool for Nostr relay health checks. "
                "Paying 0.015 BTC via Lightning Network, direct crypto, no KYC, no contract. "
                "Contact @nostr_ops"
            ),
            url="https://www.reddit.com/r/Bitcoin/comments/nostr_cli_208",
            contact="@nostr_ops",
            sender_username="nostr_ops",
            budget="0.015 BTC",
            budget_usd=950.0,
            stack=("python", "cli", "btc"),
            payment_methods=("btc", "lightning"),
            is_crypto_payment=True,
        ),
    ]

    all_items = platform_items + legal_docs_items + clean_items
    assert len(all_items) == 24
    return all_items


def _make_lead(item: RawFixtureItem) -> Lead:
    """Construct a contracts.Lead instance from a RawFixtureItem."""
    assert Lead is not None, "contracts.Lead must be importable"
    return Lead(
        chat_id=item.source_key or "e2e_test",
        message_id=abs(hash(item.item_id)) % 10_000_000 + 1,
        source_type=item.source_type,
        source_key=item.source_key,
        title=item.title,
        text=item.text,
        msg_link=item.url,
        contact=item.contact,
        sender_username=item.sender_username,
        budget=item.budget,
        budget_usd=item.budget_usd,
        stack=list(item.stack),
        payment_methods=list(item.payment_methods),
        is_kzt_payment=item.is_kzt_payment,
        is_crypto_payment=item.is_crypto_payment,
        relevance_score=65,
    )


def _call_supported(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Invoke a callable passing only kwargs present in its signature."""
    sig = inspect.signature(fn)
    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(*args, **kwargs)
    filtered = {k: v for k, v in kwargs.items() if k in params}
    return fn(*args, **filtered)


def _run_prefilter(item: RawFixtureItem) -> bool:
    """Run llm_filter.prefilter_post and return True if item should be kept."""
    if llm_filter is None or not hasattr(llm_filter, "prefilter_post"):
        return True
    result = _call_supported(
        llm_filter.prefilter_post,
        item.text,
        title=item.title,
        url=item.url,
        source_type=item.source_type,
        source_key=item.source_key,
        contact=item.contact,
        outbound_urls=item.outbound_urls,
    )
    if isinstance(result, bool):
        return result
    if isinstance(result, tuple) and result:
        return bool(result[0])
    for attr in ("keep", "passed", "is_candidate", "allowed"):
        if hasattr(result, attr):
            return bool(getattr(result, attr))
    return bool(result)


def _run_enrich_lead(lead: Lead) -> Lead:
    """Run scoring.enrich_lead and return the enriched Lead."""
    if scoring is None or not hasattr(scoring, "enrich_lead"):
        return lead
    res = _call_supported(scoring.enrich_lead, lead)
    return res if isinstance(res, Lead) else lead


def _run_dedup(leads: list[Lead]) -> list[Lead]:
    """Run dedup_engine.deduplicate_leads and return deduplicated Lead list."""
    if dedup_engine is None or not hasattr(dedup_engine, "deduplicate_leads"):
        return leads
    res = _call_supported(dedup_engine.deduplicate_leads, leads)
    if isinstance(res, tuple) and res:
        return list(res[0])
    return list(res)


def _lead_blob(lead: Lead) -> str:
    return "\n".join(
        [
            str(lead.title or ""),
            str(lead.text or ""),
            str(lead.msg_link or ""),
            str(lead.contact or ""),
            str(lead.sender_username or ""),
        ]
    )


def test_e2e_pipeline_zero_leak_24_items() -> None:
    """Run all 24 items through the full radar pipeline and assert zero leak."""
    items = _build_24_mixed_items()
    blocked_items = [i for i in items if i.bucket != "clean"]
    clean_items = [i for i in items if i.bucket == "clean"]
    assert len(blocked_items) == 16
    assert len(clean_items) == 8

    docs_rejected = 0
    prefiltered_out = 0
    scored_candidates: list[Lead] = []
    quality_scores_by_marker: dict[str, int] = {}

    for item in items:
        # Stage 1: Anti-Docs / Anti-KYC / Anti-Platform-Wall shield
        verdict = docs_and_kyc_shield.inspect_docs_and_kyc(
            item.text,
            title=item.title,
            url=item.url,
            contact=item.contact,
            outbound_urls=item.outbound_urls,
            source_key=item.source_key,
            strict_platform_wall=True,
        )

        if item.bucket == "platform_wall":
            assert verdict.blocked is True, f"{item.item_id} must be blocked by docs shield"
            assert verdict.category == "platform_kyc_wall", (
                f"{item.item_id} expected platform_kyc_wall, got {verdict.category}"
            )
            docs_rejected += 1
            continue

        if item.bucket == "legal_docs":
            assert verdict.blocked is True, f"{item.item_id} must be blocked by docs shield"
            docs_rejected += 1
            continue

        # Clean item assertions at Stage 1
        assert verdict.blocked is False, f"Clean item {item.item_id} falsely blocked: {verdict.reason}"
        assert verdict.is_verified_no_docs is True, f"Clean item {item.item_id} should be verified no-docs"

        # Stage 2: llm_filter.prefilter_post
        if not _run_prefilter(item):
            prefiltered_out += 1
            continue

        # Stage 3: scoring.enrich_lead
        lead = _run_enrich_lead(_make_lead(item))

        # Stage 4: client_quality_scorer.score_lead_quality
        qb = client_quality_scorer.score_lead_quality(
            lead,
            outbound_urls=item.outbound_urls or ((item.url,) if item.url else ()),
            strict_platform_wall=True,
        )
        assert qb.blocked is False, f"Clean item {item.item_id} blocked by quality scorer: {qb.block_reason}"
        lead.relevance_score = qb.final_score
        quality_scores_by_marker[item.marker] = qb.final_score
        scored_candidates.append(lead)

    # Stage 5: dedup_engine.deduplicate_leads
    final_leads = _run_dedup(scored_candidates)

    # Stage 6: batch_report_exporter.export_scan_report_html
    report_obj: Any
    if ScanReport is not None:
        report_obj = ScanReport(
            scanned_sources=6,
            fetched_items=len(items),
            legal_docs_rejected=docs_rejected,
            prefiltered_out=prefiltered_out,
            matched_orders=len(final_leads),
        )
    else:
        report_obj = {
            "scanned_sources": 6,
            "fetched_items": len(items),
            "legal_docs_rejected": docs_rejected,
            "prefiltered_out": prefiltered_out,
            "matched_orders": len(final_leads),
        }

    html_out = batch_report_exporter.export_scan_report_html(report_obj, final_leads)

    # Assert KPI accounting
    assert docs_rejected == 16
    assert len(final_leads) == 8, f"Expected all 8 clean leads, got {len(final_leads)}"

    # Assert ZERO leaks in final_leads and HTML
    combined_leads_text = "\n".join(_lead_blob(ld) for ld in final_leads)
    for bad in blocked_items:
        assert bad.marker not in combined_leads_text, f"Blocked marker leaked into leads: {bad.marker}"
        assert bad.marker not in html_out, f"Blocked marker leaked into HTML: {bad.marker}"

    # Assert ALL 8 clean items survived with high quality scores and appear in HTML
    for good in clean_items:
        assert good.marker in combined_leads_text, f"Clean marker missing from leads: {good.marker}"
        assert good.marker in html_out, f"Clean marker missing from HTML: {good.marker}"
        score = quality_scores_by_marker.get(good.marker, 0)
        assert score >= 60, f"Clean item {good.item_id} score too low: {score}"

    assert "TG-Scout Radar" in html_out
    assert "lead-card" in html_out


def test_e2e_defense_in_depth_quality_scorer_blocks_all_16() -> None:
    """Even if Stage 1 is bypassed, client_quality_scorer must block all 16 bad items."""
    items = _build_24_mixed_items()
    blocked_items = [i for i in items if i.bucket != "clean"]
    assert len(blocked_items) == 16

    for item in blocked_items:
        lead = _make_lead(item)
        qb = client_quality_scorer.score_lead_quality(
            lead,
            outbound_urls=item.outbound_urls or ((item.url,) if item.url else ()),
            strict_platform_wall=True,
        )
        assert qb.blocked is True, f"Defense-in-depth failed for {item.item_id}"
        assert qb.final_score == 0, f"Blocked item {item.item_id} must score 0, got {qb.final_score}"


def test_e2e_dedup_preserves_all_8_clean_and_collapses_duplicate() -> None:
    """Deduplication must retain all 8 distinct clean leads and collapse an exact duplicate."""
    clean_items = [i for i in _build_24_mixed_items() if i.bucket == "clean"]
    leads = [_make_lead(i) for i in clean_items]
    duplicate = _make_lead(clean_items[0])
    deduped = _run_dedup([*leads, duplicate])

    if dedup_engine is not None and hasattr(dedup_engine, "deduplicate_leads"):
        assert len(deduped) == 8
    else:
        pytest.skip("dedup_engine.deduplicate_leads not available in this environment")
