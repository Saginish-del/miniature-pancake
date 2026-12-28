#!/usr/bin/env python3
"""Entry point for the multi-source TG & Bounty Radar Telegram bot."""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path

from contracts import DEFAULT_ENV_PATH, load_bot_config
from scout_service import ScoutService
from storage import LeadStorage
from tg_bot import ScoutBot


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="TG & Bounty Radar — мониторинг фриланс-заказов и крипто-баунти (Telegram + Reddit + GitHub + RSS)."
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_PATH,
        help=f"Path to .env configuration file (default: {DEFAULT_ENV_PATH})",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate configuration, initialize SQLite storage, verify sources, and exit.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        help="Logging verbosity (default: INFO).",
    )
    return parser.parse_args(argv)


async def async_main(args: argparse.Namespace) -> int:
    try:
        config = load_bot_config(
            args.env_file,
            require_bot_credentials=not args.check,
            require_mtproto_credentials=True,
        )
    except ValueError as exc:
        logging.error("Ошибка конфигурации (%s): %s", args.env_file, exc)
        return 2

    session_file = Path(f"{config.session_path}.session")
    if config.telegram_enabled and not session_file.exists():
        logging.warning(
            "Файл сессии Kurigram не найден по пути %s — если Telegram-каналы не будут сканироваться, "
            "убедитесь, что TG_WEB_ENABLED=1.",
            session_file,
        )

    storage = LeadStorage(config.db_path)
    try:
        scout_service = ScoutService(config=config, storage=storage)
        bot_app = ScoutBot(config=config, storage=storage, scout_service=scout_service)

        if args.check:
            stats = storage.get_stats()
            logging.info(
                "Self-check OK | tg=%s (session_exists=%s, channels=%d) | tg_web=%s (%d) | "
                "reddit=%s (%d) | github=%s (queries=%d, repos=%d) | rss=%s (%d) | "
                "superteam=%s (%d) | min_budget=$%.0f | no_legal_docs=%s | "
                "auto_draft=%s | db=%s (leads=%d) | router=%s",
                config.telegram_enabled,
                session_file.exists(),
                len(config.channels),
                config.tg_web_enabled,
                len(config.tg_web_channels),
                config.reddit_enabled,
                len(config.reddit_subreddits),
                config.github_enabled,
                len(config.github_queries),
                len(config.github_repos),
                config.rss_enabled,
                len(config.rss_feeds),
                config.superteam_enabled,
                len(config.superteam_targets),
                config.min_budget_usd,
                config.no_legal_docs_only,
                config.auto_draft_enabled,
                config.db_path,
                stats.total,
                config.router_url,
            )
            return 0

        logging.info(
            "Запуск Radar Bot | admin_chat_id=%s | tg=%s (session_exists=%s) | tg_web=%s | "
            "ext=%ds | reddit=%s | github=%s | rss=%s | superteam=%s | router=%s | no_legal_docs=%s",
            config.admin_chat_id,
            config.telegram_enabled,
            session_file.exists(),
            config.tg_web_enabled,
            config.external_poll_interval_sec,
            config.reddit_enabled,
            config.github_enabled,
            config.rss_enabled,
            config.superteam_enabled,
            config.router_url,
            config.no_legal_docs_only,
        )
        await bot_app.run()
        return 0
    finally:
        storage.close()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    try:
        return asyncio.run(async_main(args))
    except KeyboardInterrupt:
        logging.info("Остановка бота по Ctrl+C.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())