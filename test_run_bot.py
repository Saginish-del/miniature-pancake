import argparse
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import run_bot


def _make_config(**overrides) -> SimpleNamespace:
    defaults = {
        "session_path": Path("/tmp/nonexistent_test_session"),
        "telegram_enabled": False,
        "channels": [],
        "tg_web_enabled": True,
        "tg_web_channels": ["chan1"],
        "reddit_enabled": True,
        "reddit_subreddits": ["forhire"],
        "github_enabled": True,
        "github_queries": ["bounty"],
        "github_repos": ["owner/repo"],
        "rss_enabled": True,
        "rss_feeds": ["https://example.com/rss"],
        "superteam_enabled": False,
        "superteam_targets": [],
        "min_budget_usd": 100.0,
        "no_legal_docs_only": True,
        "auto_draft_enabled": False,
        "db_path": Path("/tmp/test_leads.db"),
        "router_url": "http://localhost:8000",
        "admin_chat_id": 123456,
        "external_poll_interval_sec": 300,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


class TestRunBot(unittest.TestCase):
    def test_parse_args_defaults(self) -> None:
        args = run_bot.parse_args([])
        self.assertEqual(args.log_level, "INFO")
        self.assertFalse(args.check)
        self.assertEqual(args.env_file, run_bot.DEFAULT_ENV_PATH)

    def test_parse_args_custom(self) -> None:
        args = run_bot.parse_args(
            ["--env-file", "test.env", "--check", "--log-level", "DEBUG"]
        )
        self.assertEqual(args.env_file, Path("test.env"))
        self.assertTrue(args.check)
        self.assertEqual(args.log_level, "DEBUG")

    @patch("run_bot.asyncio.run")
    @patch("run_bot.parse_args")
    def test_main_success(self, mock_parse: MagicMock, mock_async_run: MagicMock) -> None:
        mock_parse.return_value = argparse.Namespace(
            log_level="INFO", env_file=Path("fake.env"), check=False
        )

        def _close_and_return(coro):
            coro.close()
            return 0

        mock_async_run.side_effect = _close_and_return
        result = run_bot.main([])
        self.assertEqual(result, 0)
        mock_async_run.assert_called_once()

    @patch("run_bot.asyncio.run")
    @patch("run_bot.parse_args")
    def test_main_keyboard_interrupt(
        self, mock_parse: MagicMock, mock_async_run: MagicMock
    ) -> None:
        mock_parse.return_value = argparse.Namespace(
            log_level="INFO", env_file=Path("fake.env"), check=False
        )

        def _close_and_interrupt(coro):
            coro.close()
            raise KeyboardInterrupt

        mock_async_run.side_effect = _close_and_interrupt
        result = run_bot.main([])
        self.assertEqual(result, 0)

    @patch("run_bot.logging.basicConfig")
    @patch("run_bot.asyncio.run")
    def test_main_logging_init(
        self, mock_async_run: MagicMock, mock_basic_config: MagicMock
    ) -> None:
        def _close_and_return(coro):
            coro.close()
            return 0

        mock_async_run.side_effect = _close_and_return
        run_bot.main(["--log-level", "DEBUG"])
        mock_basic_config.assert_called_with(
            level=logging.DEBUG,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        )


class TestRunBotAsync(unittest.IsolatedAsyncioTestCase):
    @patch("run_bot.load_bot_config")
    @patch("run_bot.LeadStorage")
    @patch("run_bot.ScoutBot")
    @patch("run_bot.ScoutService")
    async def test_async_main_config_error(
        self,
        mock_scout: MagicMock,
        mock_bot: MagicMock,
        mock_storage: MagicMock,
        mock_config: MagicMock,
    ) -> None:
        mock_config.side_effect = ValueError("Config Error")
        args = argparse.Namespace(env_file=Path("fake.env"), check=False)
        result = await run_bot.async_main(args)
        self.assertEqual(result, 2)
        mock_storage.assert_not_called()
        mock_scout.assert_not_called()
        mock_bot.assert_not_called()

    @patch("run_bot.load_bot_config")
    @patch("run_bot.LeadStorage")
    @patch("run_bot.ScoutBot")
    @patch("run_bot.ScoutService")
    async def test_async_main_check_mode(
        self,
        mock_scout: MagicMock,
        mock_bot: MagicMock,
        mock_storage: MagicMock,
        mock_config: MagicMock,
    ) -> None:
        mock_config.return_value = _make_config(telegram_enabled=False)
        mock_storage.return_value.get_stats.return_value = SimpleNamespace(total=10)

        args = argparse.Namespace(env_file=Path("fake.env"), check=True)
        result = await run_bot.async_main(args)

        self.assertEqual(result, 0)
        mock_storage.return_value.get_stats.assert_called_once()
        mock_storage.return_value.close.assert_called_once()
        mock_bot.return_value.run.assert_not_called()

    @patch("run_bot.load_bot_config")
    @patch("run_bot.LeadStorage")
    @patch("run_bot.ScoutBot")
    @patch("run_bot.ScoutService")
    async def test_async_main_run_bot(
        self,
        mock_scout: MagicMock,
        mock_bot_class: MagicMock,
        mock_storage: MagicMock,
        mock_config: MagicMock,
    ) -> None:
        mock_config.return_value = _make_config(telegram_enabled=False)
        mock_bot_instance = mock_bot_class.return_value
        mock_bot_instance.run = AsyncMock()

        args = argparse.Namespace(env_file=Path("fake.env"), check=False)
        result = await run_bot.async_main(args)

        self.assertEqual(result, 0)
        mock_scout.assert_called_once()
        mock_bot_instance.run.assert_awaited_once()
        mock_storage.return_value.close.assert_called_once()

    @patch("run_bot.load_bot_config")
    @patch("run_bot.LeadStorage")
    @patch("run_bot.ScoutBot")
    @patch("run_bot.ScoutService")
    async def test_async_main_warns_missing_session(
        self,
        mock_scout: MagicMock,
        mock_bot_class: MagicMock,
        mock_storage: MagicMock,
        mock_config: MagicMock,
    ) -> None:
        mock_config.return_value = _make_config(
            telegram_enabled=True,
            session_path=Path("/tmp/definitely_missing_session_xyz"),
        )
        mock_storage.return_value.get_stats.return_value = SimpleNamespace(total=0)

        args = argparse.Namespace(env_file=Path("fake.env"), check=True)
        with self.assertLogs(level="WARNING") as cm:
            result = await run_bot.async_main(args)

        self.assertEqual(result, 0)
        self.assertTrue(any("Kurigram" in msg for msg in cm.output))
        mock_storage.return_value.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
