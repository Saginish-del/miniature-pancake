"""Tests for v3 Anti-Docs / Anti-KYC-Platform-Wall shield & HTML export in live_radar_scan."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from contracts import (
    ExternalFetchResult,
    ExternalItem,
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
)
import live_radar_scan


def _make_fake_fetcher_cls(items_by_source: dict[str, list[ExternalItem]]):
    """Build a drop-in ExternalRadarFetcher mock that performs zero network calls."""

    class FakeFetcher:
        def __init__(self, config, max_concurrency: int = 6) -> None:
            self.config = config
            self.max_concurrency = max_concurrency

        async def fetch_sources(self, sources) -> list[ExternalFetchResult]:
            results: list[ExternalFetchResult] = []
            emitted_types: set[str] = set()
            for src in sources:
                if src.source_type in emitted_types:
                    continue
                items = items_by_source.get(src.source_type, [])
                if items:
                    emitted_types.add(src.source_type)
                    results.append(
                        ExternalFetchResult(
                            source_type=src.source_type,
                            target=src.target,
                            items=list(items),
                        )
                    )
            return results

    return FakeFetcher


def _make_kwork_outbound_item() -> ExternalItem:
    return ExternalItem(
        source_type=SOURCE_TG_WEB,
        source_key="freeworkfeed",
        external_id="tg:freeworkfeed:101",
        title="Нужен Python разработчик для Telegram бота",
        text=(
            "Нужен разработчик на Python (aiogram) для создания Telegram бота под заказы. "
            "Бюджет $400. Оплата сразу после теста. Писать @client_kwork."
        ),
        url="https://t.me/freeworkfeed/101",
        published_at="2025-05-01T10:00:00+00:00",
        contact="@client_kwork",
        chat_title="FreeWork Feed",
        tags=["url:https://kwork.ru/projects/123"],
        budget_hint="$400",
    )


def _make_fl_ru_direct_item() -> ExternalItem:
    return ExternalItem(
        source_type=SOURCE_TG_WEB,
        source_key="freelancetaverna",
        external_id="tg:freelancetaverna:99",
        title="FastAPI backend developer needed",
        text=(
            "Требуется FastAPI backend разработчик для REST API и PostgreSQL. "
            "Бюджет $600. Прямой контакт @client_fl."
        ),
        url="https://www.fl.ru/projects/99",
        published_at="2025-05-01T10:05:00+00:00",
        contact="@client_fl",
        chat_title="Freelance Taverna",
        budget_hint="$600",
    )


def _make_ip_esf_item() -> ExternalItem:
    return ExternalItem(
        source_type=SOURCE_TG_WEB,
        source_key="kzfreelance",
        external_id="tg:kzfreelance:202",
        title="Разработка Python парсера, только ИП и ЭСФ",
        text=(
            "Нужен Python разработчик для парсинга данных и Telegram бота. "
            "Бюджет 250 000 тг. Работа строго официально: требуется ИП, выставление ЭСФ "
            "и акт выполненных работ по договору. Контакт @corp_kz."
        ),
        url="https://t.me/kzfreelance/202",
        published_at="2025-05-01T10:10:00+00:00",
        contact="@corp_kz",
        chat_title="KZ Freelance",
        budget_hint="250 000 тг",
    )


def _make_clean_kz_kaspi_item() -> ExternalItem:
    return ExternalItem(
        source_type=SOURCE_TG_WEB,
        source_key="kzfreelance",
        external_id="tg:kzfreelance:301",
        title="Нужен Telegram бот на Python (aiogram) + FastAPI",
        text=(
            "Ищу разработчика для создания Telegram бота на Python (aiogram 3) с админкой на FastAPI "
            "и PostgreSQL. Бюджет 180 000 тг, оплата на Kaspi Gold без посредников. "
            "Писать напрямую @almaty_dev_client."
        ),
        url="https://t.me/kzfreelance/301",
        published_at="2025-05-01T11:00:00+00:00",
        contact="@almaty_dev_client",
        chat_title="KZ Freelance",
        budget_hint="180 000 тг",
    )


def _make_clean_crypto_superteam_item() -> ExternalItem:
    return ExternalItem(
        source_type=SOURCE_SUPERTEAM,
        source_key="superteam:bounty",
        external_id="superteam:bounty:solana-bot-42",
        title="Build Solana Telegram Alert Bot (1200 USDC Bounty)",
        text=(
            "Need a Python or TypeScript developer to build a Solana wallet alert Telegram bot "
            "with webhook monitoring and PostgreSQL storage. Reward: 1200 USDC paid directly on-chain. "
            "Contact @sol_sponsor."
        ),
        url="https://earn.superteam.fun/listings/bounty/solana-bot-42",
        published_at="2025-05-01T11:15:00+00:00",
        contact="@sol_sponsor",
        chat_title="Superteam Earn",
        budget_hint="1200 USDC",
        is_crypto_hint=True,
    )


def test_parse_args_supports_allow_kyc_platforms_and_export_html() -> None:
    default_args = live_radar_scan.parse_args([])
    assert default_args.allow_kyc_platforms is False
    assert default_args.export_html == ""

    custom_args = live_radar_scan.parse_args(
        ["--allow-kyc-platforms", "--export-html", "reports/scan_v3.html"]
    )
    assert custom_args.allow_kyc_platforms is True
    assert custom_args.export_html == "reports/scan_v3.html"


def test_run_scan_strict_mode_blocks_kyc_platform_walls_and_legal_docs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_cls = _make_fake_fetcher_cls(
        {
            SOURCE_TG_WEB: [
                _make_kwork_outbound_item(),
                _make_fl_ru_direct_item(),
                _make_ip_esf_item(),
            ]
        }
    )
    monkeypatch.setattr(live_radar_scan, "ExternalRadarFetcher", fake_cls)

    args = live_radar_scan.parse_args(["--sources", "tg_web", "--min-score", "20"])
    report = asyncio.run(live_radar_scan.run_scan(args))

    assert report["strict_platform_wall"] is True
    assert report["platform_kyc_wall_rejected"] == 2
    assert report["legal_docs_rejected"] == 1
    assert report["leads_matched"] == 0
    assert report["leads"] == []

    reasons = [sample["reason"] for sample in report["legal_docs_samples"]]
    assert sum(1 for r in reasons if r.startswith("platform_kyc_wall")) == 2
    assert any(not r.startswith("platform_kyc_wall") for r in reasons)


def test_run_scan_clean_kz_kaspi_and_crypto_superteam_survive_with_docs_badge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_cls = _make_fake_fetcher_cls(
        {
            SOURCE_TG_WEB: [_make_clean_kz_kaspi_item()],
            SOURCE_SUPERTEAM: [_make_clean_crypto_superteam_item()],
        }
    )
    monkeypatch.setattr(live_radar_scan, "ExternalRadarFetcher", fake_cls)

    args = live_radar_scan.parse_args(["--sources", "tg_web,superteam", "--min-score", "20"])
    report = asyncio.run(live_radar_scan.run_scan(args))

    assert report["platform_kyc_wall_rejected"] == 0
    assert report["legal_docs_rejected"] == 0
    assert report["leads_matched"] == 2
    assert len(report["leads"]) == 2

    for lead in report["leads"]:
        assert "docs_badge" in lead
        assert isinstance(lead["docs_badge"], str)
        assert lead["docs_badge"].strip() != ""

    assert any(lead["is_kzt_payment"] for lead in report["leads"])
    assert any(lead["is_crypto_payment"] for lead in report["leads"])


def test_run_scan_allow_kyc_platforms_passes_clean_platform_but_blocks_ip_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clean_platform_item = ExternalItem(
        source_type=SOURCE_TG_WEB,
        source_key="freelancetaverna",
        external_id="tg:freelancetaverna:777",
        title="Python FastAPI scraper developer needed",
        text=(
            "Нужен разработчик на Python (FastAPI + Playwright) для парсера и Telegram бота. "
            "Бюджет $450. Оплата сразу после сдачи. Писать @platform_direct."
        ),
        url="https://www.fl.ru/projects/777",
        published_at="2025-05-01T12:00:00+00:00",
        contact="@platform_direct",
        chat_title="Freelance Taverna",
        tags=["url:https://kwork.ru/projects/456"],
        budget_hint="$450",
    )
    ip_too_item = ExternalItem(
        source_type=SOURCE_TG_WEB,
        source_key="kzfreelance",
        external_id="tg:kzfreelance:778",
        title="Backend разработка, договор с ИП/ТОО",
        text=(
            "Требуется Python backend разработчик для API. Бюджет 300 000 тг. "
            "Заключаем договор только с ИП/ТОО, оплата безналом с ЭСФ. Контакт @too_client."
        ),
        url="https://www.fl.ru/projects/778",
        published_at="2025-05-01T12:05:00+00:00",
        contact="@too_client",
        chat_title="KZ Freelance",
        budget_hint="300 000 тг",
    )

    fake_cls = _make_fake_fetcher_cls({SOURCE_TG_WEB: [clean_platform_item, ip_too_item]})
    monkeypatch.setattr(live_radar_scan, "ExternalRadarFetcher", fake_cls)

    args = live_radar_scan.parse_args(
        ["--sources", "tg_web", "--allow-kyc-platforms", "--min-score", "20"]
    )
    report = asyncio.run(live_radar_scan.run_scan(args))

    assert report["strict_platform_wall"] is False
    assert report["platform_kyc_wall_rejected"] == 0
    assert report["legal_docs_rejected"] == 1
    assert report["leads_matched"] == 1
    assert report["leads"][0]["external_id"] == "tg:freelancetaverna:777"
    assert "docs_badge" in report["leads"][0]


def test_run_scan_export_html_writes_standalone_file_with_surviving_leads(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake_cls = _make_fake_fetcher_cls(
        {
            SOURCE_TG_WEB: [_make_clean_kz_kaspi_item(), _make_kwork_outbound_item()],
            SOURCE_SUPERTEAM: [_make_clean_crypto_superteam_item()],
        }
    )
    monkeypatch.setattr(live_radar_scan, "ExternalRadarFetcher", fake_cls)

    html_path = tmp_path / "nested" / "radar_v3_report.html"
    args = live_radar_scan.parse_args(
        [
            "--sources",
            "tg_web,superteam",
            "--min-score",
            "20",
            "--export-html",
            str(html_path),
        ]
    )
    report = asyncio.run(live_radar_scan.run_scan(args))

    assert report["platform_kyc_wall_rejected"] == 1
    assert report["leads_matched"] == 2
    assert html_path.exists()

    html = html_path.read_text(encoding="utf-8")
    lower_html = html.lower()
    assert "<!doctype html>" in lower_html or "<html" in lower_html
    assert "</html>" in lower_html
    assert "<body" in lower_html
    assert "Build Solana Telegram Alert Bot" in html
    assert "@almaty_dev_client" in html
    assert "kwork.ru/projects/123" not in html
