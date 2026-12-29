"""Tests for strict_platform_wall config, runtime setting, and scan_external_once filtering."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import datetime, timezone

from contracts import (
    SOURCE_TG_WEB,
    BotConfig,
    ExternalFetchResult,
    ExternalItem,
    ExternalSource,
    load_bot_config,
)
from scout_service import ScoutService
from storage import LeadStorage


class _FakeExternalFetcher:
    def __init__(self, items: list[ExternalItem]) -> None:
        self._items = items

    async def fetch_sources(
        self,
        sources: Sequence[ExternalSource],
    ) -> list[ExternalFetchResult]:
        target = sources[0].target if sources else "kzfreelance"
        return [
            ExternalFetchResult(
                source_type=SOURCE_TG_WEB,
                target=target,
                items=list(self._items),
            )
        ]


def _make_config(**overrides: object) -> BotConfig:
    defaults: dict[str, object] = {
        "tg_api_id": 12345,
        "tg_api_hash": "test_hash",
        "telegram_enabled": False,
        "reddit_enabled": False,
        "github_enabled": False,
        "rss_enabled": False,
        "superteam_enabled": False,
        "tg_web_enabled": True,
        "tg_web_channels": ("kzfreelance",),
        "llm_filter_enabled": False,
        "min_score": 0,
        "min_budget_usd": 0.0,
        "min_hourly_usd": 0.0,
        "crypto_only_external": False,
        "no_legal_docs_only": True,
        "strict_platform_wall": True,
    }
    defaults.update(overrides)
    return BotConfig(**defaults)  # type: ignore[arg-type]


def test_bot_config_strict_platform_wall_defaults_to_true() -> None:
    cfg = BotConfig(tg_api_id=1, tg_api_hash="hash")
    assert cfg.strict_platform_wall is True


def test_load_bot_config_parses_strict_platform_wall(monkeypatch) -> None:
    monkeypatch.setenv("STRICT_PLATFORM_WALL", "0")
    cfg_false = load_bot_config(
        env_path=None,
        require_bot_credentials=False,
        require_mtproto_credentials=False,
    )
    assert cfg_false.strict_platform_wall is False

    monkeypatch.setenv("STRICT_PLATFORM_WALL", "1")
    cfg_true = load_bot_config(
        env_path=None,
        require_bot_credentials=False,
        require_mtproto_credentials=False,
    )
    assert cfg_true.strict_platform_wall is True


def test_is_strict_platform_wall_reads_storage_override() -> None:
    storage = LeadStorage(":memory:")
    storage.init_db()
    try:
        cfg_true = _make_config(strict_platform_wall=True)
        service = ScoutService(config=cfg_true, storage=storage)
        assert service.is_strict_platform_wall() is True

        storage.set_setting("strict_platform_wall", "0")
        assert service.is_strict_platform_wall() is False

        storage.set_setting("strict_platform_wall", "true")
        assert service.is_strict_platform_wall() is True

        cfg_false = _make_config(strict_platform_wall=False)
        service_false = ScoutService(config=cfg_false, storage=storage)
        storage.set_setting("strict_platform_wall", "")
        assert service_false.is_strict_platform_wall() is False
    finally:
        storage.close()


def test_scan_external_once_drops_kwork_url_when_strict_wall_enabled() -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    kwork_item = ExternalItem(
        source_type=SOURCE_TG_WEB,
        source_key="kzfreelance",
        external_id="tg_web:kzfreelance:101",
        title="Python bot order",
        text=(
            "Нужен Python разработчик для создания Telegram бота под ключ, "
            "бюджет $250, подробности и отклик на площадке."
        ),
        url="https://t.me/kzfreelance/101",
        published_at=now_iso,
        author="kwork_poster",
        tags=["url:https://kwork.ru/projects/777"],
    )

    storage = LeadStorage(":memory:")
    storage.init_db()
    try:
        cfg = _make_config(strict_platform_wall=True, llm_filter_enabled=False, min_score=0)
        service = ScoutService(
            config=cfg,
            storage=storage,
            external_fetcher=_FakeExternalFetcher([kwork_item]),
        )
        report = asyncio.run(service.scan_external_once(source_types=[SOURCE_TG_WEB]))
        assert report.fetched_items == 1
        assert len(report.new_leads) == 0
        assert storage.list_leads() == []
    finally:
        storage.close()


def test_scan_external_once_saves_clean_direct_contact_order_with_strict_wall() -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    kwork_item = ExternalItem(
        source_type=SOURCE_TG_WEB,
        source_key="kzfreelance",
        external_id="tg_web:kzfreelance:201",
        title="Python bot order via Kwork",
        text=(
            "Нужен Python разработчик для создания Telegram бота под ключ, "
            "бюджет $250, отклик по ссылке."
        ),
        url="https://t.me/kzfreelance/201",
        published_at=now_iso,
        author="kwork_poster",
        tags=["url:https://kwork.ru/projects/777"],
    )
    clean_item = ExternalItem(
        source_type=SOURCE_TG_WEB,
        source_key="kzfreelance",
        external_id="tg_web:kzfreelance:202",
        title="Telegram bot Python order",
        text=(
            "Ищу разработчика на Python/FastAPI для интеграции Telegram бота "
            "с CRM, бюджет $300, пишите в личку @kz_client."
        ),
        url="https://t.me/kzfreelance/202",
        published_at=now_iso,
        author="@kz_client",
        contact="@kz_client",
    )

    class _FakeAcceptPostFilter:
        def __init__(self) -> None:
            self.seen_texts: list[str] = []

        async def analyze_posts_batch_async(self, posts, **_kwargs):
            from contracts import PostFilterResult

            out = []
            for p in posts:
                self.seen_texts.append(p["text"])
                out.append(
                    PostFilterResult(
                        is_order=True,
                        relevance_score=85,
                        title=p.get("title") or "Clean order",
                        used_llm=True,
                        used_fallback=False,
                    )
                )
            return out

    storage = LeadStorage(":memory:")
    storage.init_db()
    fake_filter = _FakeAcceptPostFilter()
    try:
        cfg = _make_config(strict_platform_wall=True, llm_filter_enabled=True, min_score=0)
        service = ScoutService(
            config=cfg,
            storage=storage,
            post_filter=fake_filter,  # type: ignore[arg-type]
            external_fetcher=_FakeExternalFetcher([kwork_item, clean_item]),
        )
        report = asyncio.run(service.scan_external_once(source_types=[SOURCE_TG_WEB]))
        assert report.fetched_items == 2
        assert len(fake_filter.seen_texts) == 1
        assert len(report.new_leads) == 1
        saved = storage.list_leads()
        assert len(saved) == 1
        assert saved[0].external_id == "tg_web:kzfreelance:202"
        assert saved[0].contact == "@kz_client"
    finally:
        storage.close()
