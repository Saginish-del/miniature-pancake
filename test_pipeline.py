"""Unit and integration tests for the gemini-3.5-flash-lite tg-scout pipeline.

Runs completely offline using local ThreadingHTTPServer mocks, temporary SQLite
databases, and fake clients/clocks.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
from typing import Any
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage

from channel_discovery import is_suspicious_username, normalize_channel_link, validate_channel_html
import contracts
from contracts import (
    BotConfig,
    DEFAULT_FETCH_LIMIT,
    DEFAULT_FILTER_TPM_LIMIT,
    DEFAULT_LLM_BATCH_SIZE,
    DEFAULT_LLM_CONCURRENCY,
    DEFAULT_LLM_FILTER_MODEL,
    DEFAULT_MAX_POST_AGE_HOURS,
    DEFAULT_MAX_POST_CHARS,
    DEFAULT_MIN_SCORE,
    DEFAULT_ROUTER_MODEL,
    DiscoveredChannel,
    Lead,
    PostFilterResult,
    STATUS_NEW,
    compute_content_hash,
    load_bot_config,
)
from llm_filter import (
    BATCH_POST_MAX_CHARS,
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT_SEC,
    LLMPostFilter,
    LLM_BATCH_SIZE,
    MAX_OUTPUT_TOKENS,
    MAX_POST_CHARS,
    TpmRateLimiter,
    detect_kzt_payment,
    parse_batch_llm_json_response,
    parse_llm_json_response,
    prefilter_post,
    truncate_post_text,
)
from scoring import CONTACT_FALLBACK, generate_draft_reply
from scout_service import ScoutService
from storage import LeadStorage
from tg_bot import ScoutBot, format_lead_message


class _MockRouterServer:
    """Local IPv4 HTTP server simulating the Gemini-compatible router."""

    def __init__(self, handler_fn: Any) -> None:
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw_body = self.rfile.read(length).decode("utf-8", errors="replace")
                try:
                    payload = json.loads(raw_body)
                except json.JSONDecodeError:
                    payload = {"_raw": raw_body}
                with outer._lock:
                    outer.requests.append(
                        {
                            "path": self.path,
                            "headers": dict(self.headers),
                            "body": payload,
                        }
                    )
                    req_index = len(outer.requests) - 1

                status, resp_obj = handler_fn(req_index, self.path, payload)
                if isinstance(resp_obj, (bytes, bytearray)):
                    resp_bytes = bytes(resp_obj)
                elif isinstance(resp_obj, str):
                    resp_bytes = resp_obj.encode("utf-8")
                else:
                    resp_bytes = json.dumps(resp_obj, ensure_ascii=False).encode("utf-8")

                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(resp_bytes)))
                self.end_headers()
                self.wfile.write(resp_bytes)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "_MockRouterServer":
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


def _gemini_response(
    text: str,
    *,
    thought_text: str | None = None,
    finish_reason: str = "STOP",
    model_version: str = "gemini-3.5-flash-lite",
) -> dict[str, Any]:
    parts: list[dict[str, Any]] = []
    if thought_text is not None:
        parts.append({"thought": True, "text": thought_text})
    parts.append({"text": text})
    return {
        "modelVersion": model_version,
        "candidates": [
            {
                "finishReason": finish_reason,
                "content": {"parts": parts},
            }
        ],
    }


def _build_channel_html(
    title: str,
    description: str,
    posts: list[str],
    *,
    subscribers: str = "1.2K",
    include_channel_info: bool = True,
) -> str:
    blocks = []
    for idx, post in enumerate(posts, start=1):
        blocks.append(
            f'<div class="tgme_widget_message_wrap">'
            f'<div class="tgme_widget_message_text js-message_text" data-post="ch/{idx}">{post}</div>'
            f"</div>"
        )
    if include_channel_info:
        header = (
            '<div class="tgme_channel_info">'
            f'<div class="tgme_channel_info_header_title"><span>{title}</span></div>'
            f'<div class="tgme_channel_info_description">{description}</div>'
            f'<div class="tgme_channel_info_counter">'
            f'<span class="counter_value">{subscribers}</span>'
            f'<span class="counter_type">subscribers</span>'
            f"</div></div>"
        )
    else:
        header = (
            f'<div class="tgme_page_title"><span>{title}</span></div>'
            f'<div class="tgme_page_extra">@{title.lower()}</div>'
            f'<div class="tgme_page_description">{description}</div>'
        )
    return f"<html><body>{header}<div class='tgme_channel_history'>{''.join(blocks)}</div></body></html>"


class _DummyMTProtoClient:
    async def __aenter__(self) -> "_DummyMTProtoClient":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class TestContractsAndConfig(unittest.TestCase):
    def test_defaults_use_gemini_flash_lite(self) -> None:
        self.assertEqual(DEFAULT_LLM_FILTER_MODEL, "gemini-3.5-flash-lite")
        self.assertEqual(DEFAULT_ROUTER_MODEL, "gemini-3.5-flash-lite")
        self.assertEqual(DEFAULT_FILTER_TPM_LIMIT, 250000)
        self.assertEqual(DEFAULT_LLM_CONCURRENCY, 2)
        self.assertEqual(DEFAULT_LLM_BATCH_SIZE, 8)
        self.assertEqual(LLM_BATCH_SIZE, 8)
        self.assertEqual(DEFAULT_MAX_POST_AGE_HOURS, 48)
        self.assertEqual(DEFAULT_MIN_SCORE, 75)
        self.assertEqual(DEFAULT_FETCH_LIMIT, 60)
        self.assertEqual(DEFAULT_MAX_POST_CHARS, 1500)
        self.assertEqual(MAX_OUTPUT_TOKENS, 4096)
        self.assertEqual(DEFAULT_TIMEOUT_SEC, 60.0)
        self.assertEqual(DEFAULT_MAX_RETRIES, 0)

        default_flt = LLMPostFilter()
        self.assertEqual(default_flt.timeout_sec, 60.0)
        self.assertEqual(default_flt.max_retries, 0)
        self.assertEqual(default_flt.batch_size, 8)

        for name in dir(contracts):
            if name.startswith("DEFAULT_"):
                val = getattr(contracts, name)
                if isinstance(val, str):
                    self.assertNotIn("gemma", val.lower(), msg=f"{name} still references gemma")

        with patch.dict("os.environ", {}, clear=True):
            cfg = load_bot_config(
                env_path=None,
                require_bot_credentials=False,
                require_mtproto_credentials=False,
            )
        self.assertEqual(cfg.router_model, "gemini-3.5-flash-lite")
        self.assertEqual(cfg.filter_model, "gemini-3.5-flash-lite")
        self.assertEqual(cfg.filter_tpm_limit, 250000)
        self.assertEqual(cfg.llm_concurrency, 2)
        self.assertEqual(cfg.llm_batch_size, 8)
        self.assertEqual(cfg.max_post_age_hours, 48)
        self.assertEqual(cfg.min_score, 75)
        self.assertEqual(cfg.fetch_limit, 60)

    def test_compute_content_hash_normalizes_urls_and_whitespace(self) -> None:
        text_a = (
            "Нужен Python разработчик для создания Telegram-бота с оплатой ЮKassa. "
            "Бюджет 45000 руб. Подробнее: https://t.me/channel_one/123"
        )
        text_b = (
            "  нужен   python разработчик для создания telegram-бота с оплатой юkassa.  \n"
            "Бюджет 45000 руб.   Подробнее:   http://example.com/ref?id=999  "
        )
        text_c = "Нужен разработчик сайта на WordPress для магазина цветов, бюджет 15000 руб."

        hash_a = compute_content_hash(text_a)
        hash_b = compute_content_hash(text_b)
        hash_c = compute_content_hash(text_c)

        self.assertEqual(len(hash_a), 64)
        self.assertEqual(hash_a, hash_b)
        self.assertNotEqual(hash_a, hash_c)


class TestStorageMigrationAndDedup(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test_leads.db"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_legacy_leads_table_migration(self) -> None:
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            """
            CREATE TABLE leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                message_id INTEGER NOT NULL,
                chat_title TEXT NOT NULL DEFAULT '',
                text TEXT NOT NULL,
                msg_link TEXT NOT NULL DEFAULT '',
                published_at TEXT NOT NULL DEFAULT '',
                sender_username TEXT,
                sender_id INTEGER,
                contact TEXT NOT NULL DEFAULT 'не указан',
                budget TEXT NOT NULL DEFAULT 'не указан',
                stack_json TEXT NOT NULL DEFAULT '[]',
                relevance_score INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'new',
                draft_reply TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(chat_id, message_id)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO leads (chat_id, message_id, text, created_at)
            VALUES (?, ?, ?, ?)
            """,
            ("itmankz", 42, "Старый заказ на бота", datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        conn.close()

        storage = LeadStorage(self.db_path)
        try:
            cols = {
                row[1]
                for row in storage._conn.execute("PRAGMA table_info(leads)").fetchall()
            }
            self.assertTrue({"title", "category", "reason", "is_kzt_payment"}.issubset(cols))

            old_lead = storage.get_lead_by_message("itmankz", 42)
            self.assertIsNotNone(old_lead)
            assert old_lead is not None
            self.assertEqual(old_lead.text, "Старый заказ на бота")
            self.assertEqual(old_lead.title, "")
            self.assertEqual(old_lead.category, "")
            self.assertEqual(old_lead.reason, "")
            self.assertFalse(old_lead.is_kzt_payment)

            new_lead = Lead(
                chat_id="@PythonPortal",
                message_id=99,
                text="Нужен бот на aiogram, оплата 120000 тенге",
                title="Бот на aiogram",
                category="telegram-bot",
                reason="Явный заказ",
                relevance_score=90,
                is_kzt_payment=True,
            )
            saved, is_new = storage.save_lead(new_lead)
            self.assertTrue(is_new)
            self.assertEqual(saved.title, "Бот на aiogram")
            self.assertEqual(saved.category, "telegram-bot")
            self.assertEqual(saved.reason, "Явный заказ")
            self.assertTrue(saved.is_kzt_payment)
        finally:
            storage.close()

    def test_content_hash_dedup_and_prune(self) -> None:
        storage = LeadStorage(self.db_path)
        try:
            h_recent = compute_content_hash("Заказ 1: нужен парсер Wildberries")
            h_old = compute_content_hash("Заказ 2: старый парсер")

            self.assertTrue(storage.record_content_hash(h_recent, chat_id="ch1", message_id=1))
            self.assertFalse(storage.record_content_hash(h_recent, chat_id="ch1", message_id=1))
            self.assertTrue(storage.has_recent_content_hash(h_recent, within_hours=72))

            old_ts = (datetime.now(timezone.utc) - timedelta(hours=80)).isoformat()
            with storage._conn:
                storage._conn.execute(
                    "INSERT INTO content_hashes (content_hash, chat_id, message_id, created_at) VALUES (?, ?, ?, ?)",
                    (h_old, "ch2", 2, old_ts),
                )
            self.assertFalse(storage.has_recent_content_hash(h_old, within_hours=72))
            self.assertEqual(storage.prune_content_hashes(older_than_hours=72), 1)
            self.assertTrue(storage.has_recent_content_hash(h_recent, within_hours=72))
        finally:
            storage.close()

    def test_channel_crud(self) -> None:
        storage = LeadStorage(self.db_path)
        try:
            ch1, created = storage.save_channel(
                DiscoveredChannel(username="@PythonPortal", title="Python Portal", source="manual")
            )
            self.assertTrue(created)
            self.assertEqual(ch1.username, "pythonportal")

            inserted = storage.save_channels(
                [
                    DiscoveredChannel(username="pythonportal", title="Dup"),
                    DiscoveredChannel(username="itmankz", title="IT Man KZ"),
                    DiscoveredChannel(username="n8n_ru", title="N8N RU"),
                ]
            )
            self.assertEqual([c.username for c in inserted], ["itmankz", "n8n_ru"])

            self.assertTrue(storage.set_channel_active("itmankz", False))
            active = {c.username for c in storage.list_channels(active_only=True)}
            all_ch = {c.username for c in storage.list_channels(active_only=False)}
            self.assertEqual(active, {"pythonportal", "n8n_ru"})
            self.assertEqual(all_ch, {"pythonportal", "itmankz", "n8n_ru"})

            self.assertTrue(storage.delete_channel("itmankz"))
            self.assertIsNone(storage.get_channel("itmankz"))
            self.assertFalse(storage.delete_channel("itmankz"))
        finally:
            storage.close()


class TestChannelDiscoveryHardening(unittest.TestCase):
    def test_rejects_spam_crypto_gibberish_bots_invites_reserved(self) -> None:
        bad_handles = [
            "euro_buyerr",
            "apt750inj",
            "apt139usdt_01",
            "nnwseclmk5hg",
            "btc94370eth",
            "icp5584xaut",
            "icp6003sui",
            "apt1301bch",
            "fyftdtctfu6gg",
            "userc4ae7848dba42910unityorbit00",
            "my_helper_bot",
            "https://t.me/+abc123XYZ",
            "+abc123XYZ",
            "joinchat",
            "share",
            "botfather",
        ]
        for handle in bad_handles:
            with self.subTest(handle=handle):
                self.assertIsNone(normalize_channel_link(handle))
        self.assertTrue(is_suspicious_username("euro_buyerr"))
        self.assertTrue(is_suspicious_username("nnwseclmk5hg"))

    def test_accepts_legitimate_it_freelance_channels(self) -> None:
        good_handles = [
            "pythonportal",
            "python_zakazy",
            "it_portal",
            "itmankz",
            "job_developer",
            "program_job",
            "freelance_chat_it",
            "vakansii_tehspecialists",
            "js_freelance",
            "n8n_ru",
            "tg_bots_chat",
        ]
        for handle in good_handles:
            with self.subTest(handle=handle):
                norm = normalize_channel_link(handle)
                self.assertIsNotNone(norm)
                assert norm is not None
                self.assertEqual(norm[0], handle)
                self.assertEqual(norm[1], f"https://t.me/{handle}")

    def test_validate_channel_html_strict_rules(self) -> None:
        personal = _build_channel_html(
            "Alexey",
            "Фриланс заказы python бот",
            ["Пост 1 заказ python", "Пост 2 бот", "Пост 3 парсер"],
            include_channel_info=False,
        )
        ok, info = validate_channel_html("python_zakazy", personal)
        self.assertFalse(ok)
        self.assertIn(info["status"], {"user_or_no_preview", "no_channel_info", "unsupported_page"})

        few_posts = _build_channel_html(
            "Python Orders",
            "Фриланс заказы Python",
            ["Нужен python бот", "Нужен парсер"],
        )
        ok, info = validate_channel_html("python_zakazy", few_posts)
        self.assertFalse(ok)
        self.assertEqual(info["status"], "too_few_posts")

        low_rel = _build_channel_html(
            "Cooking Recipes",
            "Вкусные рецепты каждый день",
            ["Борщ за 30 минут", "Паста карбонара", "Свежий салат с томатами"],
        )
        ok, info = validate_channel_html("cooking_club", low_rel)
        self.assertFalse(ok)
        self.assertEqual(info["status"], "low_relevance")

        spam = _build_channel_html(
            "USDT Signals & Casino",
            "Крипта сигналы BTC ETH USDT casino ставки на спорт",
            [
                "Покупай BTC и USDT прямо сейчас! 100x",
                "Казино фриспины и ставки на спорт без вложений",
                "Нужен бот для p2p арбитраж крипты",
            ],
        )
        ok, info = validate_channel_html("python_zakazy", spam)
        self.assertFalse(ok)
        self.assertEqual(info["status"], "spam_detected")

        valid = _build_channel_html(
            "Python Freelance Orders",
            "Фриланс заказы по разработке ботов и парсеров на Python",
            [
                "Нужен телеграм бот на aiogram, бюджет 30 000 руб",
                "Требуется парсер сайта на Python, оплата по ТЗ",
                "Автоматизация CRM и интеграция API через n8n",
            ],
        )
        ok, info = validate_channel_html("python_zakazy", valid)
        self.assertTrue(ok)
        self.assertEqual(info["status"], "ok")
        self.assertEqual(info["subscribers"], 1200)
        self.assertGreaterEqual(info["order_signal_count"], 2)


class TestLLMFilterAndScoring(unittest.TestCase):
    def test_prefilter_word_boundaries_and_zero_http_calls(self) -> None:
        valid_posts = [
            "Нужен скрипт на Python для парсинга сайта, бюджет 10000 руб",
            "Сделать телеграмм бота для доставки еды, ставка 1500 в час",
        ]
        for post in valid_posts:
            with self.subTest(post=post):
                self.assertEqual(prefilter_post(post), (True, "ok"))

        rejected_posts = [
            "Короткий пост",
            "Ищу работу Python разработчиком, моё портфолио: https://example.com",
            "Сделаю телеграм бота под ключ для вас, ставки на спорт и капперы",
            "Крипта сигналы и арбитраж крипты, гарантированный доход",
            "Требуется разработчик в штат, офис 5/2, оформление по ТК РФ",
            "#вакансия Python разработчик, полная занятость, оклад 150000 руб в месяц",
            "Нужна постоянная поддержка на месяц для существующего бота, ежемесячное сопровождение",
        ]
        with _MockRouterServer(lambda i, p, b: (200, _gemini_response("{}"))) as server:
            flt = LLMPostFilter(router_url=server.url, model="gemini-3.5-flash-lite")
            for post in rejected_posts:
                with self.subTest(rejected=post):
                    res = flt.analyze_post(post)
                    self.assertFalse(res.is_order)
                    self.assertTrue(res.rejected_by_prefilter)
                    self.assertFalse(res.used_llm)
            self.assertEqual(len(server.requests), 0)

    def test_kzt_payment_detection_and_tg_trap(self) -> None:
        kzt_posts = [
            "Нужен телеграм бот для магазина, бюджет 150 000 тенге",
            "Разработать парсер на Python, оплата ₸ 80000",
            "Нужен AI скрипт, оплата на Kaspi после проверки",
            "Сделать бота на aiogram, бюджет 150000 тг, писать @buyer",
        ]
        for post in kzt_posts:
            with self.subTest(kzt_post=post):
                self.assertTrue(detect_kzt_payment(post))

        trap_post = "Нужен бот в тг, писать в тг @client, бюджет 15000 руб"
        self.assertFalse(detect_kzt_payment(trap_post))

        def kzt_handler(idx: int, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            return 200, _gemini_response(
                json.dumps(
                    {
                        "is_order": True,
                        "score": 80,
                        "title": "Бот с оплатой в тенге",
                        "budget": "150000 тенге",
                        "stack": ["python", "aiogram"],
                        "category": "telegram-bot",
                        "is_kzt_payment": True,
                        "reason": "Разовый заказ в тенге",
                    },
                    ensure_ascii=False,
                )
            )

        with _MockRouterServer(kzt_handler) as server:
            flt = LLMPostFilter(router_url=server.url, model="gemini-3.5-flash-lite")
            res = flt.analyze_post("Нужен бот на Python, оплата 150000 тенге на Kaspi")
            self.assertTrue(res.is_order)
            self.assertTrue(res.is_kzt_payment)
            self.assertEqual(res.relevance_score, 95)  # 80 + 15 boost

        def kzt_cap_handler(idx: int, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            return 200, _gemini_response(
                json.dumps(
                    {
                        "is_order": True,
                        "score": 92,
                        "title": "Бот с оплатой Kaspi",
                        "budget": "200000 тенге",
                        "stack": ["python"],
                        "category": "telegram-bot",
                        "is_kzt_payment": True,
                        "reason": "Разовый заказ",
                    },
                    ensure_ascii=False,
                )
            )

        with _MockRouterServer(kzt_cap_handler) as server:
            flt = LLMPostFilter(router_url=server.url, model="gemini-3.5-flash-lite")
            res = flt.analyze_post("Нужен бот на Python, оплата 200000 тенге")
            self.assertEqual(res.relevance_score, 100)

        def trap_handler(idx: int, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            return 200, _gemini_response(
                json.dumps(
                    {
                        "is_order": True,
                        "score": 82,
                        "title": "Бот в тг за рубли",
                        "budget": "15000 руб",
                        "stack": ["python"],
                        "category": "telegram-bot",
                        "is_kzt_payment": False,
                        "reason": "Разовый заказ в рублях",
                    },
                    ensure_ascii=False,
                )
            )

        with _MockRouterServer(trap_handler) as server:
            flt = LLMPostFilter(router_url=server.url, model="gemini-3.5-flash-lite")
            res = flt.analyze_post(trap_post)
            self.assertTrue(res.is_order)
            self.assertFalse(res.is_kzt_payment)
            self.assertEqual(res.relevance_score, 82)

        trap_lead = Lead(
            id=10,
            chat_id="some_channel",
            message_id=10,
            title="Бот в тг за рубли",
            budget="15000 руб",
            contact="@client",
            relevance_score=82,
            is_kzt_payment=False,
            text=trap_post,
        )
        trap_card = format_lead_message(trap_lead)
        self.assertNotIn("#оплата_тг", trap_card)

    def test_truncation_limit_1500_chars(self) -> None:
        long_text = "Нужен Python разработчик для создания телеграм бота. " * 60
        truncated = truncate_post_text(long_text)
        self.assertEqual(MAX_POST_CHARS, 1500)
        self.assertLessEqual(len(truncated), 1500)

    def test_router_request_shape_thought_stripping_and_lenient_json(self) -> None:
        raw_json_with_newline = (
            '{"is_order": true, "score": 92, "title": "Телеграм-бот для доставки", '
            '"budget": "45000 руб", "stack": ["Python", "Aiogram"], '
            '"category": "telegram-bot", "reason": "Прямой заказ\nс понятным бюджетом"}'
        )
        parsed_raw = parse_llm_json_response(raw_json_with_newline)
        self.assertTrue(parsed_raw["is_order"])
        self.assertEqual(parsed_raw["score"], 92)

        fenced = f"Вот ответ:\n```json\n{raw_json_with_newline}\n```"
        parsed_fenced = parse_llm_json_response(fenced)
        self.assertEqual(parsed_fenced["title"], "Телеграм-бот для доставки")
        self.assertEqual(parsed_fenced["stack"], ["python", "aiogram"])

        def handler(idx: int, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            return 200, _gemini_response(
                fenced,
                thought_text='{"is_order": false, "score": 0}',
                finish_reason="STOP",
                model_version="gemini-3.5-flash-lite",
            )

        with _MockRouterServer(handler) as server:
            flt = LLMPostFilter(router_url=server.url, model="gemini-3.5-flash-lite")
            res = flt.analyze_post(
                "Нужен телеграм-бот на Python/aiogram для доставки еды, бюджет 45000 руб",
                chat_username="itmankz",
            )
            self.assertTrue(res.is_order)
            self.assertTrue(res.used_llm)
            self.assertFalse(res.used_fallback)
            self.assertEqual(res.relevance_score, 92)
            self.assertEqual(res.title, "Телеграм-бот для доставки")
            self.assertEqual(res.budget, "45000 руб")
            self.assertIn("python", res.stack)
            self.assertIn("aiogram", res.stack)
            self.assertEqual(res.category, "telegram-bot")
            self.assertIn("Прямой заказ", res.reason)

            self.assertEqual(len(server.requests), 1)
            req = server.requests[0]
            self.assertEqual(req["path"], "/v1beta/models/gemini-3.5-flash-lite:generateContent")
            gen_cfg = req["body"]["generationConfig"]
            self.assertEqual(gen_cfg["maxOutputTokens"], 4096)
            self.assertEqual(gen_cfg["responseMimeType"], "application/json")

    def test_empty_and_malformed_json_log_diagnostics_and_fallback(self) -> None:
        post = "Нужен скрипт на Python для парсинга сайта, бюджет 25000 руб"

        def empty_handler(idx: int, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            return 200, _gemini_response("", finish_reason="MAX_TOKENS", model_version="gemini-3.5-flash-lite")

        with _MockRouterServer(empty_handler) as server:
            flt = LLMPostFilter(router_url=server.url, model="gemini-3.5-flash-lite", max_retries=0)
            with self.assertLogs("llm_filter", level="WARNING") as cm:
                res = flt.analyze_post(post)
            self.assertTrue(res.used_fallback)
            self.assertFalse(res.used_llm)
            log_text = "\n".join(cm.output)
            self.assertIn("MAX_TOKENS", log_text)
            self.assertIn("gemini-3.5-flash-lite", log_text)

        def bad_json_handler(idx: int, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            return 200, _gemini_response("{broken json", finish_reason="STOP", model_version="gemini-3.5-flash-lite")

        with _MockRouterServer(bad_json_handler) as server:
            flt = LLMPostFilter(router_url=server.url, model="gemini-3.5-flash-lite", max_retries=0)
            with self.assertLogs("llm_filter", level="WARNING") as cm:
                res = flt.analyze_post(post)
            self.assertTrue(res.used_fallback)
            self.assertFalse(res.used_llm)
            log_text = "\n".join(cm.output)
            self.assertIn("STOP", log_text)
            self.assertIn("gemini-3.5-flash-lite", log_text)
            self.assertIn("broken json", log_text)

    def test_batch_12_posts_single_http_call_and_no_client_retry_storm(self) -> None:
        def batch_12_handler(idx: int, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            prompt = body["contents"][0]["parts"][0]["text"]
            for k in range(12):
                self.assertIn(f"[{k}]", prompt)
            arr = [
                {
                    "idx": k,
                    "is_order": (k % 2 == 0),
                    "score": 85 if (k % 2 == 0) else 10,
                    "title": f"Пост #{k}",
                    "budget": f"{(k + 1) * 5000} руб" if (k % 2 == 0) else "не указан",
                    "stack": ["python", "aiogram"] if (k % 2 == 0) else [],
                    "category": "telegram-bot" if (k % 2 == 0) else "other",
                    "reason": f"классификация {k}",
                }
                for k in range(12)
            ]
            return 200, _gemini_response(
                json.dumps(arr, ensure_ascii=False),
                thought_text="Analyzing 12 posts...",
            )

        posts_12 = [
            {
                "text": (
                    f"Нужен разработчик для задачи номер {k}: телеграм бот и скрипт на Python. "
                    + ("Детали ТЗ и требования к проекту. " * 40)
                ),
                "sender_username": f"client_{k}",
            }
            for k in range(12)
        ]

        with _MockRouterServer(batch_12_handler) as server:
            flt = LLMPostFilter(router_url=server.url, model="gemini-3.5-flash-lite", batch_size=12)
            results = asyncio.run(flt.analyze_posts_batch_async(posts_12, batch_size=12))

            self.assertEqual(len(server.requests), 1)
            req = server.requests[0]
            self.assertEqual(req["body"]["generationConfig"]["maxOutputTokens"], 4096)
            prompt_sent = req["body"]["contents"][0]["parts"][0]["text"]
            for block in prompt_sent.split("Посты:\n", 1)[1].split("\n---\n"):
                body_after_idx = block.split("] ", 1)[1]
                self.assertLessEqual(len(body_after_idx), BATCH_POST_MAX_CHARS)

        self.assertEqual(len(results), 12)
        for k, res in enumerate(results):
            self.assertTrue(res.used_llm)
            self.assertFalse(res.used_fallback)
            self.assertEqual(res.is_order, k % 2 == 0)
            self.assertEqual(res.title, f"Пост #{k}")
            self.assertEqual(res.contact, f"@client_{k}")

        with _MockRouterServer(lambda i, p, b: (429, {"error": "rate_limited"})) as server_429:
            flt_no_retry = LLMPostFilter(router_url=server_429.url, model="gemini-3.5-flash-lite", batch_size=12)
            fallback_results = asyncio.run(flt_no_retry.analyze_posts_batch_async(posts_12, batch_size=12))
            self.assertEqual(len(server_429.requests), 1)
            self.assertTrue(all(r.used_fallback for r in fallback_results))

    def test_batch_partial_fallback_missing_idx_and_truncated_array(self) -> None:
        posts_4 = [
            {"text": "Нужен Python разработчик для написания телеграм-бота на aiogram, бюджет 40000 руб."},
            {"text": "Требуется сделать скрипт парсер товаров на Python, оплата 20000 руб по ТЗ."},
            {"text": "Поделитесь советом, какую клавиатуру выбрать для программирования дома?"},
            {"text": "Нужен разработчик на FastAPI для интеграции CRM и оплаты, бюджет 60000 руб."},
        ]

        def missing_idx_handler(i: int, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            partial = [
                {
                    "idx": 0,
                    "is_order": True,
                    "score": 93,
                    "title": "Бот на aiogram",
                    "budget": "40000 руб",
                    "stack": ["python", "aiogram"],
                    "category": "telegram-bot",
                    "reason": "ок 0",
                },
                {
                    "idx": 3,
                    "is_order": True,
                    "score": 91,
                    "title": "Интеграция FastAPI CRM",
                    "budget": "60000 руб",
                    "stack": ["fastapi"],
                    "category": "backend",
                    "reason": "ок 3",
                },
            ]
            return 200, _gemini_response(json.dumps(partial, ensure_ascii=False))

        with _MockRouterServer(missing_idx_handler) as server:
            flt = LLMPostFilter(router_url=server.url, model="gemini-3.5-flash-lite")
            res = asyncio.run(flt.analyze_posts_batch_async(posts_4))
            self.assertEqual(len(server.requests), 1)

        self.assertTrue(res[0].used_llm and not res[0].used_fallback)
        self.assertEqual(res[0].title, "Бот на aiogram")
        self.assertTrue(res[1].used_fallback and not res[1].used_llm)
        self.assertTrue(res[1].is_order)
        self.assertTrue(res[2].used_fallback and not res[2].used_llm)
        self.assertFalse(res[2].is_order)
        self.assertTrue(res[3].used_llm and not res[3].used_fallback)
        self.assertEqual(res[3].title, "Интеграция FastAPI CRM")

        truncated_raw = (
            '[{"idx": 0, "is_order": true, "score": 89, "title": "Спасенный заказ 0", '
            '"budget": "40000 руб", "stack": ["python"], "category": "telegram-bot", "reason": "ok"}, '
            '{"idx": 1, "is_order": true, "title": "Обрезан'
        )
        parsed_map, had_err = parse_batch_llm_json_response(truncated_raw)
        self.assertTrue(had_err)
        self.assertIn(0, parsed_map)
        self.assertNotIn(1, parsed_map)

        with _MockRouterServer(lambda i, p, b: (200, _gemini_response(truncated_raw))) as server2:
            flt2 = LLMPostFilter(router_url=server2.url, model="gemini-3.5-flash-lite")
            res2 = asyncio.run(flt2.analyze_posts_batch_async(posts_4[:2]))
            self.assertEqual(len(server2.requests), 1)
            self.assertTrue(res2[0].used_llm and res2[0].title == "Спасенный заказ 0")
            self.assertTrue(res2[1].used_fallback and not res2[1].used_llm)

    def test_parallel_batch_concurrency_and_order_preservation(self) -> None:
        active = 0
        max_active = 0
        counter_lock = threading.Lock()

        def slow_chunk_handler(idx: int, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            nonlocal active, max_active
            with counter_lock:
                active += 1
                max_active = max(max_active, active)
            try:
                time.sleep(0.08)
                prompt = body["contents"][0]["parts"][0]["text"]
                blocks = prompt.split("Посты:\n", 1)[1].split("\n---\n")
                arr = []
                for blk in blocks:
                    local_idx = int(blk.split("]", 1)[0].lstrip("["))
                    tag = blk.split("ORDER_TAG_")[-1].split()[0]
                    arr.append(
                        {
                            "idx": local_idx,
                            "is_order": True,
                            "score": 80,
                            "title": f"Заказ {tag}",
                            "budget": "не указан",
                            "stack": ["python"],
                            "category": "telegram-bot",
                            "reason": f"ok {tag}",
                        }
                    )
                return 200, _gemini_response(json.dumps(arr, ensure_ascii=False))
            finally:
                with counter_lock:
                    active -= 1

        posts = [
            {"text": f"Нужен бот на Python для задач клиента ORDER_TAG_{i} срочно"}
            for i in range(24)
        ]
        with _MockRouterServer(slow_chunk_handler) as server:
            limiter = TpmRateLimiter(tpm_limit=250000, clock=time.monotonic)
            flt = LLMPostFilter(
                router_url=server.url,
                model="gemini-3.5-flash-lite",
                rate_limiter=limiter,
            )
            results = asyncio.run(flt.analyze_posts_batch_async(posts, concurrency=2, batch_size=12))
            self.assertEqual(len(server.requests), 2)

        self.assertEqual(len(results), 24)
        self.assertEqual(max_active, 2)
        for i, res in enumerate(results):
            self.assertEqual(res.title, f"Заказ {i}")

    def test_generate_draft_reply_uses_1024_tokens_and_flash_lite(self) -> None:
        def handler(idx: int, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            return 200, _gemini_response("Добрый день! Готов реализовать бот на Python.")

        lead = Lead(
            chat_id="itmankz",
            message_id=1,
            text="Нужен бот на Python",
            stack=["python", "aiogram"],
            budget="30000 руб",
        )
        with _MockRouterServer(handler) as server:
            reply = generate_draft_reply(lead, router_url=server.url, model="gemini-3.5-flash-lite")
            self.assertIn("Готов реализовать", reply)
            self.assertEqual(len(server.requests), 1)
            req = server.requests[0]
            self.assertEqual(req["path"], "/v1beta/models/gemini-3.5-flash-lite:generateContent")
            self.assertEqual(req["body"]["generationConfig"]["maxOutputTokens"], 1024)


class TestScoutServiceAndBotEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "e2e.db"
        self.storage = LeadStorage(self.db_path)

    def tearDown(self) -> None:
        self.storage.close()
        self._tmp.cleanup()

    def test_scan_once_cross_channel_dedup_repeat_scan_and_filtering(self) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        cross_base = (
            "Нужен опытный Python разработчик для создания Telegram-бота с оплатой ЮKassa. "
            "Бюджет 50 000 руб. Пишите @client_tg"
        )
        dump_payload = {
            "chats": [
                {
                    "status": "ok",
                    "username": "ch_one",
                    "title": "Channel One",
                    "fetched_count": 3,
                    "messages": [
                        {
                            "id": 101,
                            "date": now_iso,
                            "text": f"{cross_base} https://t.me/ch_one/101",
                            "sender_username": "client_tg",
                        },
                        {
                            "id": 102,
                            "date": now_iso,
                            "text": "Ищу работу Python разработчиком, моё портфолио: github.com/dev",
                        },
                        {
                            "id": 103,
                            "date": now_iso,
                            "text": "Ищем человека для ведения канала про котиков и кулинарию каждый день",
                        },
                    ],
                },
                {
                    "status": "ok",
                    "username": "ch_two",
                    "title": "Channel Two",
                    "fetched_count": 1,
                    "messages": [
                        {
                            "id": 201,
                            "date": now_iso,
                            "text": f"{cross_base} https://t.me/ch_two/201",
                        },
                    ],
                },
                {
                    "status": "ok",
                    "username": "ch_three",
                    "title": "Channel Three",
                    "fetched_count": 1,
                    "messages": [
                        {
                            "id": 301,
                            "date": now_iso,
                            "text": f"{cross_base} https://t.me/ch_three/301",
                        },
                    ],
                },
            ]
        }

        def router_handler(idx: int, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            prompt = body["contents"][0]["parts"][0]["text"]
            blocks = prompt.split("Посты:\n", 1)[1].split("\n---\n")
            arr = []
            for blk in blocks:
                local_idx = int(blk.split("]", 1)[0].lstrip("["))
                if "ЮKassa" in blk:
                    arr.append(
                        {
                            "idx": local_idx,
                            "is_order": True,
                            "score": 95,
                            "title": "Telegram-бот с ЮKassa",
                            "budget": "50 000 руб",
                            "stack": ["python", "telegram-bot"],
                            "category": "telegram-bot",
                            "reason": "Прямой заказ с бюджетом",
                        }
                    )
                else:
                    arr.append(
                        {
                            "idx": local_idx,
                            "is_order": False,
                            "score": 5,
                            "title": "Не заказ",
                            "budget": "не указан",
                            "stack": [],
                            "category": "other",
                            "reason": "Не IT заказ",
                        }
                    )
            return 200, _gemini_response(json.dumps(arr, ensure_ascii=False))

        with _MockRouterServer(router_handler) as server:
            cfg = BotConfig(
                tg_api_id=12345,
                tg_api_hash="hash",
                bot_token="123:token",
                admin_chat_id=999,
                router_url=server.url,
                router_model="gemini-3.5-flash-lite",
                filter_model="gemini-3.5-flash-lite",
                channels=("ch_one", "ch_two", "ch_three"),
                db_path=self.db_path,
            )
            service = ScoutService(
                config=cfg,
                storage=self.storage,
                client_factory=_DummyMTProtoClient,
            )
            mock_dump = AsyncMock(return_value=dump_payload)
            with patch("scout_service.dump_candidates", new=mock_dump):
                report1 = asyncio.run(service.scan_once())
                self.assertEqual(mock_dump.await_args.kwargs.get("limit"), 60)

                self.assertEqual(report1.scanned_chats, 3)
                self.assertEqual(report1.content_deduped, 2)
                self.assertEqual(report1.prefiltered_out, 1)
                self.assertEqual(report1.llm_checked, 2)
                self.assertEqual(report1.llm_rejected, 1)
                self.assertEqual(report1.matched_orders, 1)
                self.assertEqual(len(report1.new_leads), 1)
                saved = report1.new_leads[0]
                self.assertEqual(saved.title, "Telegram-бот с ЮKassa")
                self.assertEqual(saved.category, "telegram-bot")
                self.assertEqual(saved.reason, "Прямой заказ с бюджетом")
                self.assertEqual(len(server.requests), 1)

                repeat_dump = {
                    "chats": [
                        {
                            "status": "ok",
                            "username": "ch_one",
                            "title": "Channel One",
                            "fetched_count": 1,
                            "messages": [
                                {
                                    "id": 101,
                                    "date": now_iso,
                                    "text": f"{cross_base} https://t.me/ch_one/101",
                                }
                            ],
                        }
                    ]
                }
                with patch("scout_service.dump_candidates", new=AsyncMock(return_value=repeat_dump)):
                    report2 = asyncio.run(service.scan_once())

                self.assertEqual(len(report2.new_leads), 0)
                self.assertEqual(report2.matched_orders, 1)
                self.assertEqual(len(server.requests), 1)

    def test_scan_once_age_cutoff_fallback_block_min_score_sorting_and_contact(self) -> None:
        now = datetime.now(timezone.utc)
        fresh_iso = now.isoformat()
        stale_iso = (now - timedelta(hours=50)).isoformat()

        dump_payload = {
            "chats": [
                {
                    "status": "ok",
                    "username": "orders_channel",
                    "title": "Orders Channel",
                    "fetched_count": 5,
                    "messages": [
                        {
                            "id": 1,
                            "date": stale_iso,
                            "text": "OLD_POST нужен Python бот для учета продаж, бюджет 30000 руб",
                        },
                        {
                            "id": 2,
                            "date": fresh_iso,
                            "text": "FALLBACK_POST нужен Python парсер товаров на маркетплейсе срочно",
                        },
                        {
                            "id": 3,
                            "date": fresh_iso,
                            "text": "LOW_SCORE_POST нужен простой скрипт автоматизации на Python",
                        },
                        {
                            "id": 4,
                            "date": fresh_iso,
                            "text": "RUB_HIGH_POST нужен Telegram-бот на aiogram, бюджет 60000 руб",
                            "direct_contacts": ["@orders_channel"],
                        },
                        {
                            "id": 5,
                            "date": fresh_iso,
                            "text": "KZT_POST нужен Telegram-бот для кофейни, оплата 150000 тенге на Kaspi",
                        },
                    ],
                }
            ]
        }

        class _FakePostFilter:
            def __init__(self) -> None:
                self.seen_texts: list[str] = []

            async def analyze_posts_batch_async(
                self,
                posts: list[dict[str, Any]],
                *,
                concurrency: int = 2,
                batch_size: int | None = None,
            ) -> list[PostFilterResult]:
                self.seen_texts = [p["text"] for p in posts]
                results: list[PostFilterResult] = []
                for p in posts:
                    txt = p["text"]
                    if "FALLBACK_POST" in txt:
                        results.append(
                            PostFilterResult(
                                is_order=True,
                                relevance_score=90,
                                used_llm=False,
                                used_fallback=True,
                                title="Fallback lead",
                            )
                        )
                    elif "LOW_SCORE_POST" in txt:
                        results.append(
                            PostFilterResult(
                                is_order=True,
                                relevance_score=74,
                                used_llm=True,
                                used_fallback=False,
                                title="Low score lead",
                            )
                        )
                    elif "RUB_HIGH_POST" in txt:
                        results.append(
                            PostFilterResult(
                                is_order=True,
                                relevance_score=96,
                                used_llm=True,
                                used_fallback=False,
                                title="Rub high lead",
                                is_kzt_payment=False,
                            )
                        )
                    elif "KZT_POST" in txt:
                        results.append(
                            PostFilterResult(
                                is_order=True,
                                relevance_score=80,
                                used_llm=True,
                                used_fallback=False,
                                title="KZT priority lead",
                                is_kzt_payment=True,
                            )
                        )
                return results

        fake_filter = _FakePostFilter()
        cfg = BotConfig(
            tg_api_id=12345,
            tg_api_hash="hash",
            bot_token="123:token",
            admin_chat_id=999,
            channels=("orders_channel",),
            max_post_age_hours=48,
            min_score=75,
            fetch_limit=60,
            db_path=self.db_path,
        )
        service = ScoutService(
            config=cfg,
            storage=self.storage,
            client_factory=_DummyMTProtoClient,
            post_filter=fake_filter,  # type: ignore[arg-type]
        )

        mock_dump = AsyncMock(return_value=dump_payload)
        with patch("scout_service.dump_candidates", new=mock_dump):
            report = asyncio.run(service.scan_once())

        # fetch_limit=60 used by default
        self.assertEqual(mock_dump.await_args.kwargs.get("limit"), 60)

        # Post older than 48h must never reach LLM
        self.assertTrue(all("OLD_POST" not in t for t in fake_filter.seen_texts))
        self.assertEqual(len(fake_filter.seen_texts), 4)

        # Fallback and < min_score (75) posts must not be saved or returned
        self.assertEqual([lead.message_id for lead in report.new_leads], [5, 4])
        self.assertIsNone(self.storage.get_lead_by_message("orders_channel", 1))
        self.assertIsNone(self.storage.get_lead_by_message("orders_channel", 2))
        self.assertIsNone(self.storage.get_lead_by_message("orders_channel", 3))

        # KZT lead comes first even with lower score (80 vs 96)
        first, second = report.new_leads
        self.assertTrue(first.is_kzt_payment)
        self.assertEqual(first.message_id, 5)
        self.assertFalse(second.is_kzt_payment)
        self.assertEqual(second.message_id, 4)

        # No direct contact -> CONTACT_FALLBACK, never @orders_channel
        self.assertEqual(first.contact, CONTACT_FALLBACK)
        self.assertEqual(second.contact, CONTACT_FALLBACK)
        self.assertNotEqual(second.contact, "@orders_channel")

        # Priority badge is the VERY FIRST line of card for KZT leads
        kzt_card = format_lead_message(first)
        self.assertTrue(kzt_card.startswith("🔥 ПРИОРИТЕТ | #оплата_тг\n"))
        rub_card = format_lead_message(second)
        self.assertNotIn("#оплата_тг", rub_card)

    def test_bot_formatting_channel_commands_and_retry_after(self) -> None:
        long_text = "<script>alert(1)</script> Нужен Python бот для магазина. " * 15
        lead = Lead(
            id=1,
            chat_id="itmankz",
            message_id=77,
            chat_title="IT & <Dev>",
            title="Бот <Shop> & Pay",
            category="telegram-bot",
            budget="30 000 <руб>",
            stack=["python", "aiogram"],
            contact="@buyer",
            relevance_score=88,
            status=STATUS_NEW,
            text=long_text,
            msg_link="https://t.me/itmankz/77?a=1&b=2",
        )
        card = format_lead_message(lead)
        self.assertIn("Бот &lt;Shop&gt; &amp; Pay", card)
        self.assertIn("telegram-bot", card)
        self.assertIn("&lt;script&gt;", card)
        self.assertNotIn("<script>", card)
        self.assertIn("...", card)
        import html as _html
        snippet_part = card.split("\n\n", 1)[1]
        self.assertLessEqual(len(_html.unescape(snippet_part)), 400)

        cfg = BotConfig(
            tg_api_id=12345,
            tg_api_hash="hash",
            bot_token="123:token",
            admin_chat_id=999,
            channels=("itmankz",),
            db_path=self.db_path,
        )
        fake_scout = MagicMock()
        fake_scout.get_active_channels.return_value = ["itmankz"]
        bot_ui = ScoutBot(config=cfg, storage=self.storage, scout_service=fake_scout)

        def _make_msg(text: str) -> MagicMock:
            msg = MagicMock()
            msg.text = text
            msg.chat.id = 999
            msg.from_user = MagicMock(id=999)
            msg.answer = AsyncMock()
            msg.bot = MagicMock()
            return msg

        bad_msg = _make_msg("/addchannel @btc94370eth")
        asyncio.run(bot_ui._handle_addchannel(bad_msg))
        bad_msg.answer.assert_awaited_once()
        self.assertIn("отклонён", bad_msg.answer.await_args.args[0])
        self.assertIsNone(self.storage.get_channel("btc94370eth"))

        good_msg = _make_msg("/addchannel @python_zakazy")
        asyncio.run(bot_ui._handle_addchannel(good_msg))
        self.assertIsNotNone(self.storage.get_channel("python_zakazy"))

        del_msg = _make_msg("/delchannel @python_zakazy")
        asyncio.run(bot_ui._handle_delchannel(del_msg))
        self.assertIsNone(self.storage.get_channel("python_zakazy"))

        retry_exc = TelegramRetryAfter(
            method=SendMessage(chat_id=999, text="x"),
            message="Flood control exceeded",
            retry_after=0,
        )
        mock_bot = MagicMock()
        mock_bot.send_message = AsyncMock(side_effect=[retry_exc, MagicMock()])
        sent = asyncio.run(bot_ui.send_new_leads(mock_bot, [lead]))
        self.assertEqual(sent, 1)
        self.assertEqual(mock_bot.send_message.await_count, 2)


if __name__ == "__main__":
    unittest.main()
