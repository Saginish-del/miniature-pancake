from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import http.server
import json
import os
import pathlib
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp

from contracts import (
    BotConfig,
    DiscoveredChannel,
    ExternalSource,
    Lead,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_RSS,
    SOURCE_TELEGRAM,
    STATUS_APPLIED,
    STATUS_NEW,
    compute_canonical_text_hash,
    compute_token_jaccard,
    extract_dedup_fingerprint,
    load_bot_config,
    normalize_author,
    normalize_source_target,
    stable_external_message_id,
)
from external_sources import (
    ExternalRadarFetcher,
    GitHubBountyFetcher,
    RedditFetcher,
    RSSFetcher,
    parse_feed_xml,
)
from llm_filter import (
    LLMPostFilter,
    TpmRateLimiter,
    prefilter_post,
)
from scoring import (
    build_fallback_draft_reply,
    compute_relevance_score,
    detect_crypto_payment,
    detect_kzt_payment,
    detect_lead_language,
    extract_budget_usd,
    extract_stack_from_text,
    generate_draft_reply,
)
from storage import LeadStorage


class MockRouterHandler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)
        prompt_text = ""
        try:
            req = json.loads(body.decode("utf-8"))
            for c in req.get("contents", []):
                for p in c.get("parts", []):
                    prompt_text += p.get("text", "")
        except Exception:
            pass

        if "JSON-массивом" in prompt_text or "idx" in prompt_text:
            text_val = json.dumps([
                {
                    "idx": 0,
                    "is_order": True,
                    "score": 85,
                    "title": "Go microservice backend",
                    "budget": "$1000",
                    "budget_usd": 1000.0,
                    "stack": ["go", "api"],
                    "category": "backend",
                    "is_kzt_payment": False,
                    "is_crypto_payment": False,
                    "payment_methods": [],
                    "draft_reply": "Hi, I can build this Go backend. Let's connect!",
                    "reason": "Valid go order"
                }
            ])
        else:
            text_val = json.dumps({
                "is_order": True,
                "score": 90,
                "title": "Build Telegram Bot in Python",
                "budget": "$500",
                "budget_usd": 500.0,
                "stack": ["python", "aiogram"],
                "category": "telegram-bot",
                "is_kzt_payment": False,
                "is_crypto_payment": True,
                "payment_methods": ["usdt"],
                "draft_reply": "Hi! Ready to build this bot in Python. Let's discuss specs!",
                "reason": "Clear target order"
            })

        response_data = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"text": text_val}
                        ]
                    },
                    "finishReason": "STOP"
                }
            ],
            "modelVersion": "gemini-3.5-flash-lite"
        }

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(response_data).encode("utf-8"))

    def log_message(self, format, *args):
        pass


class TestRadarCore(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), MockRouterHandler)
        cls.server_port = cls.server.server_port
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.router_url = f"http://127.0.0.1:{cls.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    # --- 1. Contracts Tests ---
    def test_normalize_source_target(self):
        self.assertEqual(normalize_source_target(SOURCE_REDDIT, "r/forhire"), "forhire")
        self.assertEqual(normalize_source_target(SOURCE_REDDIT, "https://www.reddit.com/r/DoneDirtCheap/"), "donedirtcheap")
        self.assertEqual(normalize_source_target(SOURCE_REDDIT, "invalid$$$"), "")
        self.assertEqual(normalize_source_target(SOURCE_GITHUB, "https://github.com/owner/repo.git"), "owner/repo")
        self.assertEqual(normalize_source_target(SOURCE_GITHUB, "is:issue is:open bounty"), "is:issue is:open bounty")
        self.assertEqual(normalize_source_target(SOURCE_GITHUB, "a" * 300), "")
        self.assertEqual(normalize_source_target(SOURCE_RSS, "https://example.com/rss.xml"), "https://example.com/rss.xml")
        self.assertEqual(normalize_source_target(SOURCE_RSS, "ftp://example.com/rss.xml"), "")
        self.assertEqual(normalize_source_target(SOURCE_RSS, "not a url"), "")

    def test_normalize_author(self):
        self.assertEqual(normalize_author("u/Alice", SOURCE_REDDIT), "reddit:alice")
        self.assertEqual(normalize_author("/u/Bob", SOURCE_REDDIT), "reddit:bob")
        self.assertEqual(normalize_author("@Charlie"), "charlie")
        self.assertEqual(normalize_author("[deleted]"), "")
        self.assertEqual(normalize_author("AutoModerator"), "")

    def test_hashes_and_fingerprints(self):
        msg_id = stable_external_message_id("test-ext-id-123")
        self.assertIsInstance(msg_id, int)
        self.assertGreater(msg_id, 0)

        h1 = compute_canonical_text_hash("[Hiring] Build Python Bot - $500 https://t.co/abc")
        h2 = compute_canonical_text_hash("(TASK) Build Python Bot! $500")
        self.assertEqual(h1, h2)

        fp1 = extract_dedup_fingerprint("Need senior python developer for telegram bot and fastapi")
        fp2 = extract_dedup_fingerprint("Looking for python developer to code telegram bot & fastapi backend")
        jaccard = compute_token_jaccard(fp1, fp2)
        self.assertGreaterEqual(jaccard, 0.4)

    def test_load_bot_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = pathlib.Path(tmp) / ".env"
            env_file.write_text(
                "TG_API_ID=12345\n"
                "TG_API_HASH=testhash\n"
                "BOT_TOKEN=123456:ABC-DEF\n"
                "ADMIN_CHAT_ID=987654321\n"
                "REDDIT_SUBREDDITS=forhire,slavelabour\n"
                "GITHUB_REPOS=owner/repo\n"
                "RSS_FEEDS=https://example.com/feed.xml\n"
                "MIN_BUDGET_USD=50.0\n"
                "CRYPTO_ONLY_EXTERNAL=true\n"
                "TELEGRAM_ENABLED=0\n",
                encoding="utf-8",
            )
            cfg = load_bot_config(env_file, require_mtproto_credentials=False)
            self.assertEqual(cfg.reddit_subreddits, ("forhire", "slavelabour"))
            self.assertEqual(cfg.github_repos, ("owner/repo",))
            self.assertEqual(cfg.rss_feeds, ("https://example.com/feed.xml",))
            self.assertEqual(cfg.min_budget_usd, 50.0)
            self.assertTrue(cfg.crypto_only_external)
            self.assertFalse(cfg.telegram_enabled)

    # --- 2. Storage Tests ---
    def test_storage_migrations_and_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = pathlib.Path(tmp) / "test.db"
            # Create legacy schema without new columns
            conn = sqlite3.connect(str(db_path))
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
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE content_hashes (
                    content_hash TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT INTO leads (chat_id, message_id, text, created_at) VALUES (?, ?, ?, ?)",
                ("testchat", 1, "Old lead text", datetime.now(timezone.utc).isoformat()),
            )
            conn.commit()
            conn.close()

            # Initialize LeadStorage to trigger automatic migration
            storage = LeadStorage(db_path)

            # Verify old lead persisted and migrated
            lead = storage.get_lead_by_message("testchat", 1)
            self.assertIsNotNone(lead)
            self.assertEqual(lead.text, "Old lead text")
            self.assertEqual(lead.source_type, SOURCE_TELEGRAM)

            # Test (source_type, external_id) uniqueness
            l1 = Lead(
                chat_id="reddit:forhire",
                message_id=100,
                text="Reddit bounty item",
                source_type=SOURCE_REDDIT,
                external_id="t3_abc123",
            )
            saved1, is_new1 = storage.save_lead(l1)
            self.assertTrue(is_new1)

            l2 = Lead(
                chat_id="reddit:forhire",
                message_id=101,
                text="Reddit bounty item duplicate ext id",
                source_type=SOURCE_REDDIT,
                external_id="t3_abc123",
            )
            saved2, is_new2 = storage.save_lead(l2)
            self.assertFalse(is_new2)
            self.assertEqual(saved2.id, saved1.id)

            # Test list_leads filters & get_stats
            leads_crypto = storage.list_leads(crypto_only=True)
            self.assertEqual(len(leads_crypto), 0)
            stats = storage.get_stats()
            self.assertGreaterEqual(stats.total, 2)

            # Test find_similar_content_hash
            h = compute_canonical_text_hash("Need python developer for scraping task")
            fp = extract_dedup_fingerprint("python developer scraping task telegram bot")
            storage.record_content_hash(h, author="reddit:alice", fingerprint=fp)

            similar_found = storage.find_similar_content_hash(
                content_hash=h,
                author="reddit:alice",
                fingerprint=fp,
                within_hours=72,
            )
            self.assertTrue(similar_found)

            # Test Sources, Muted Authors, Settings CRUD
            src = ExternalSource(source_type=SOURCE_REDDIT, target="forhire")
            saved_src, is_new_src = storage.save_source(src)
            self.assertTrue(is_new_src)
            self.assertIsNotNone(storage.get_source(SOURCE_REDDIT, "forhire"))

            storage.mute_author("reddit:spammer", reason="spam")
            self.assertTrue(storage.is_author_muted("reddit:spammer", source_type=SOURCE_REDDIT))
            self.assertTrue(storage.is_author_muted("u/spammer", source_type=SOURCE_REDDIT))
            storage.mute_author("globalspam", reason="spam")
            self.assertTrue(storage.is_author_muted("u/globalspam", source_type=SOURCE_REDDIT))
            storage.unmute_author("spammer")
            self.assertFalse(storage.is_author_muted("spammer"))

            storage.set_setting("test_key", "test_val")
            self.assertEqual(storage.get_setting("test_key"), "test_val")
            self.assertIn("test_key", storage.list_settings())
            storage.close()

    # --- 3. External Sources & RSS Tests ---
    def test_rss_feed_xml_parsing(self):
        rss_xml = """
        <?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
          <channel>
            <title>Test RSS Feed</title>
            <item>
              <title>Python Developer Needed</title>
              <description><![CDATA[<p>Looking for a Python dev to build a bot. Budget $500.</p>]]></description>
              <link>https://example.com/job/1</link>
              <guid>guid-123</guid>
              <pubDate>Mon, 01 Jan 2024 12:00:00 GMT</pubDate>
              <author>dev_lead</author>
            </item>
          </channel>
        </rss>
        """
        items = parse_feed_xml(rss_xml, feed_url="https://example.com/rss.xml", source_type=SOURCE_RSS)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Python Developer Needed")
        self.assertEqual(items[0].external_id, "guid-123")
        self.assertIn("Python dev", items[0].text)

    @patch("aiohttp.ClientSession.get")
    def test_reddit_fetcher_success_and_fallback(self, mock_get):
        cfg = BotConfig(
            tg_api_id=123,
            tg_api_hash="abc",
            bot_token="123:abc",
            admin_chat_id=1,
            reddit_subreddits=("forhire",),
        )
        fetcher = RedditFetcher(cfg)

        # Mock successful JSON response
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.charset = "utf-8"
        mock_resp.headers = {}
        mock_resp.content = None
        mock_resp.read = AsyncMock(return_value=json.dumps({
            "data": {
                "children": [
                    {
                        "data": {
                            "id": "post1",
                            "name": "t3_post1",
                            "title": "[Hiring] Python Bot Developer",
                            "selftext": "Need bot in python @developer_contact",
                            "author": "client1",
                            "permalink": "/r/forhire/comments/post1/",
                            "created_utc": 1700000000,
                            "link_flair_text": "Hiring"
                        }
                    }
                ]
            }
        }).encode("utf-8"))
        mock_get.return_value.__aenter__.return_value = mock_resp

        async def _run():
            async with aiohttp.ClientSession() as session:
                return await fetcher.fetch(session, "forhire")

        result = asyncio.run(_run())

        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0].title, "[Hiring] Python Bot Developer")

    @patch("aiohttp.ClientSession.get")
    def test_github_bounty_fetcher(self, mock_get):
        cfg = BotConfig(
            tg_api_id=123,
            tg_api_hash="abc",
            bot_token="123:abc",
            admin_chat_id=1,
            github_queries=("is:issue is:open bounty",),
        )
        fetcher = GitHubBountyFetcher(cfg)

        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.charset = "utf-8"
        mock_resp.headers = {}
        mock_resp.content = None
        mock_resp.read = AsyncMock(return_value=json.dumps({
            "items": [
                {
                    "id": 999,
                    "number": 42,
                    "title": "Fix bug with bounty 💎 $500",
                    "body": "Please fix this python issue",
                    "state": "open",
                    "assignees": [],
                    "html_url": "https://github.com/owner/repo/issues/42",
                    "repository_url": "https://api.github.com/repos/owner/repo",
                    "labels": [{"name": "bounty"}],
                    "user": {"login": "maintainer"},
                    "created_at": "2024-01-01T00:00:00Z"
                }
            ]
        }).encode("utf-8"))
        mock_get.return_value.__aenter__.return_value = mock_resp

        async def _run():
            async with aiohttp.ClientSession() as session:
                return await fetcher.fetch(session, "is:issue is:open bounty")

        result = asyncio.run(_run())

        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0].external_id, "owner/repo#42")
        self.assertEqual(result.items[0].budget_hint, "💎 $500")

    @patch("aiohttp.ClientSession.get")
    def test_github_bounty_platform_detection_and_stale_filtering(self, mock_get):
        cfg = BotConfig(
            tg_api_id=123,
            tg_api_hash="abc",
            bot_token="123:abc",
            admin_chat_id=1,
            github_queries=("is:issue is:open bounty",),
            github_include_assigned=False,
        )
        fetcher = GitHubBountyFetcher(cfg)

        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.charset = "utf-8"
        mock_resp.headers = {}
        mock_resp.content = None
        mock_resp.read = AsyncMock(return_value=json.dumps({
            "items": [
                {
                    "id": 1,
                    "number": 10,
                    "title": "Add OAuth support",
                    "body": "Funded via https://console.algora.io/challenges/10\n/bounty $750",
                    "state": "open",
                    "assignees": [],
                    "html_url": "https://github.com/org/app/issues/10",
                    "repository_url": "https://api.github.com/repos/org/app",
                    "labels": [{"name": "💎 Bounty"}, {"name": "enhancement"}],
                    "user": {"login": "owner"},
                    "created_at": "2024-01-01T00:00:00Z",
                },
                {
                    "id": 2,
                    "number": 11,
                    "title": "Fix parser crash",
                    "body": "Reward via Opire: /reward 300 USDC at https://app.opire.dev/issues/11",
                    "state": "open",
                    "assignees": [],
                    "html_url": "https://github.com/org/app/issues/11",
                    "repository_url": "https://api.github.com/repos/org/app",
                    "labels": [{"name": "help wanted"}],
                    "user": {"login": "owner"},
                    "created_at": "2024-01-02T00:00:00Z",
                },
                {
                    "id": 3,
                    "number": 12,
                    "title": "Speed up indexing",
                    "body": "Already taken by someone",
                    "state": "open",
                    "assignees": [],
                    "html_url": "https://github.com/org/app/issues/12",
                    "repository_url": "https://api.github.com/repos/org/app",
                    "labels": [{"name": "bounty"}, {"name": "bounty claimed"}],
                    "user": {"login": "owner"},
                    "created_at": "2024-01-02T00:00:00Z",
                },
                {
                    "id": 4,
                    "number": 13,
                    "title": "[Claimed] Refactor CLI",
                    "body": "/bounty $200",
                    "state": "open",
                    "assignees": [],
                    "html_url": "https://github.com/org/app/issues/13",
                    "repository_url": "https://api.github.com/repos/org/app",
                    "labels": [{"name": "bounty"}],
                    "user": {"login": "owner"},
                    "created_at": "2024-01-02T00:00:00Z",
                },
                {
                    "id": 5,
                    "number": 14,
                    "title": "Locked issue",
                    "body": "/bounty $100",
                    "state": "open",
                    "locked": True,
                    "assignees": [],
                    "html_url": "https://github.com/org/app/issues/14",
                    "repository_url": "https://api.github.com/repos/org/app",
                    "labels": [{"name": "bounty"}],
                    "user": {"login": "owner"},
                    "created_at": "2024-01-02T00:00:00Z",
                },
                {
                    "id": 6,
                    "number": 15,
                    "title": "Assigned via legacy field",
                    "body": "/bounty $150",
                    "state": "open",
                    "assignees": [],
                    "assignee": {"login": "alice"},
                    "html_url": "https://github.com/org/app/issues/15",
                    "repository_url": "https://api.github.com/repos/org/app",
                    "labels": [{"name": "bounty"}],
                    "user": {"login": "owner"},
                    "created_at": "2024-01-02T00:00:00Z",
                },
                {
                    "id": 7,
                    "number": 16,
                    "title": "Support webhook retries",
                    "body": "Backed on https://polar.sh/org/app",
                    "state": "open",
                    "assignees": [],
                    "html_url": "https://github.com/org/app/issues/16",
                    "repository_url": "https://api.github.com/repos/org/app",
                    "labels": [{"name": "$250"}],
                    "user": {"login": "owner"},
                    "created_at": "2024-01-03T00:00:00Z",
                },
            ]
        }).encode("utf-8"))
        mock_get.return_value.__aenter__.return_value = mock_resp

        async def _run():
            async with aiohttp.ClientSession() as session:
                return await fetcher.fetch(session, "is:issue is:open bounty")

        result = asyncio.run(_run())

        self.assertEqual([item.external_id for item in result.items], ["org/app#10", "org/app#11", "org/app#16"])
        # Algora
        self.assertIn("algora", result.items[0].tags)
        self.assertEqual(result.items[0].budget_hint, "/bounty $750")
        self.assertTrue(result.items[0].is_crypto_hint)
        # Opire
        self.assertIn("opire", result.items[1].tags)
        self.assertEqual(result.items[1].budget_hint, "/reward 300 USDC")
        self.assertTrue(result.items[1].is_crypto_hint)
        # Polar label amount
        self.assertIn("polar", result.items[2].tags)
        self.assertEqual(result.items[2].budget_hint, "$250")
        self.assertTrue(result.items[2].is_crypto_hint)

    # --- 4. Scoring & LLM Filter Tests ---
    def test_stack_and_crypto_detection(self):
        text_go = "Looking for Golang / Go backend developer to build high-load API service. Let us go build it! Budget 2000 USDT."
        stack = extract_stack_from_text(text_go)
        self.assertIn("go", stack)
        self.assertNotIn("let", stack)

        is_crypto, methods = detect_crypto_payment(text_go)
        self.assertTrue(is_crypto)
        self.assertIn("usdt", methods)

        is_kzt = detect_kzt_payment("Оплата 150,000 тенге через Kaspi")
        self.assertTrue(is_kzt)

        usd, hourly = extract_budget_usd("Budget $50 - $100 / hr")
        self.assertEqual(usd, 100.0)
        self.assertTrue(hourly)

        # Leading currency code & ranges
        usd_code, h_code = extract_budget_usd("Pay: USDT 150-300")
        self.assertEqual(usd_code, 300.0)
        self.assertFalse(h_code)

        usd_single_code, h_single_code = extract_budget_usd("Rate USD 25/hr")
        self.assertEqual(usd_single_code, 25.0)
        self.assertTrue(h_single_code)

        # Space-separated trailing number must not merge into budget amount
        usd_sep, _ = extract_budget_usd("Need bot, budget 500 USDT 2 days deadline")
        self.assertEqual(usd_sep, 500.0)

        # Russian 'тыс' shorthand
        usd_tysh, _ = extract_budget_usd("Бюджет 30-45 тыс руб")
        self.assertEqual(usd_tysh, 500.0)

        # Satoshis
        usd_sats, _ = extract_budget_usd("Bounty: 100k sats")
        self.assertEqual(usd_sats, 80.0)

        # KZT spaced thousands
        usd_kzt, _ = extract_budget_usd("Оплата 150 000 тенге")
        self.assertEqual(usd_kzt, 300.0)

        lang_ru = detect_lead_language("Нужен разработчик на Python")
        self.assertEqual(lang_ru, "ru")
        lang_en = detect_lead_language("Need python dev for api", source_type=SOURCE_REDDIT)
        self.assertEqual(lang_en, "en")

    def test_draft_replies_and_llm_filter(self):
        lead = Lead(
            chat_id="testchat",
            message_id=10,
            text="Need Python developer for Telegram bot. Budget $300.",
            language="en",
            source_type=SOURCE_REDDIT,
        )
        fallback = build_fallback_draft_reply(lead)
        self.assertLessEqual(len(fallback), 240)

        # Test synchronous LLM filter via local mock server
        flt = LLMPostFilter(router_url=self.router_url, model="gemini-3.5-flash-lite", enabled=True)
        res = flt.analyze_post("Need python developer to build a telegram bot with aiogram and fastapi. Budget $500 USDT.")
        self.assertTrue(res.is_order)
        self.assertEqual(res.category, "telegram-bot")

        # Test batch LLM filter asynchronously
        posts = [
            {
                "text": "Need Go developer for high load backend service API. Pay 2000 USDT.",
                "source_type": SOURCE_TELEGRAM,
                "chat_username": "itmankz"
            }
        ]
        batch_results = asyncio.run(flt.analyze_posts_batch_async(posts))
        self.assertEqual(len(batch_results), 1)
        self.assertTrue(batch_results[0].is_order)

    def test_prefilter_post_rejections(self):
        # For hire rejection
        ok, reason = prefilter_post("[For Hire] Senior Python Developer looking for freelance gigs")
        self.assertFalse(ok)

        # Scam / KYC rejection
        ok, reason = prefilter_post("Need identity verification (KYC) and selfie with passport for crypto bounty")
        self.assertFalse(ok)

        # US only / geo age rejection
        ok, reason = prefilter_post("US residents only, must be 21+ with W-2 status to build python script")
        self.assertFalse(ok)

        # Low budget rejection
        ok, reason = prefilter_post("Need python bot scraper, budget $10", min_budget_usd=30.0)
        self.assertFalse(ok)

        # Valid order acceptance
        ok, reason = prefilter_post("Need python developer to build custom telegram bot @client_user. Budget $300")
        self.assertTrue(ok)

    def test_search_leads_unicode_and_filters(self):
        storage = LeadStorage(":memory:")
        try:
            storage.save_lead(
                Lead(
                    chat_id="py_jobs",
                    message_id=101,
                    title="Парсер маркетплейса",
                    text="Нужен Python-разработчик для создания парсера Wildberries",
                    stack=["python", "playwright"],
                    category="parser",
                    status=STATUS_NEW,
                    source_type=SOURCE_TELEGRAM,
                    is_crypto_payment=False,
                    budget="500 USD",
                )
            )
            storage.save_lead(
                Lead(
                    chat_id="r_forhire",
                    message_id=102,
                    title="Go Telegram Bot",
                    text="Build an async bot in Go, pay 400 USDT",
                    stack=["go", "telegram"],
                    category="telegram-bot",
                    status=STATUS_APPLIED,
                    source_type=SOURCE_REDDIT,
                    source_key="reddit:forhire",
                    author="reddit:alice",
                    is_crypto_payment=True,
                    budget="400 USDT",
                )
            )
            storage.save_lead(
                Lead(
                    chat_id="org/repo",
                    message_id=103,
                    title="Fix scraper timeout",
                    text="Bounty to fix Python scraper bug",
                    stack=["python"],
                    category="bugfix",
                    status=STATUS_NEW,
                    source_type=SOURCE_GITHUB,
                    external_id="org/repo#103",
                    is_crypto_payment=True,
                    budget="$250",
                )
            )

            # Unicode case-insensitive multi-token search
            res_ru = storage.search_leads("ПАРСЕР wildberries")
            self.assertEqual([lead.message_id for lead in res_ru], [101])

            # Search across stack/title/text with crypto filter
            res_crypto = storage.search_leads("python", crypto_only=True)
            self.assertEqual([lead.message_id for lead in res_crypto], [103])

            # Status and source filters
            res_reddit = storage.search_leads("bot", status=STATUS_APPLIED, source_type=SOURCE_REDDIT)
            self.assertEqual([lead.message_id for lead in res_reddit], [102])

            # Empty query or zero limit
            self.assertEqual(storage.search_leads("   "), [])
            self.assertEqual(storage.search_leads("python", limit=0), [])
            # Cross-field AND match (category + text) and non-matching AND
            self.assertEqual([lead.message_id for lead in storage.search_leads("parser wildberries")], [101])
            self.assertEqual(storage.search_leads("go wildberries"), [])
        finally:
            storage.close()

    def test_bot_search_command(self):
        from types import SimpleNamespace
        from tg_bot import ScoutBot

        storage = LeadStorage(":memory:")
        try:
            storage.save_lead(
                Lead(
                    chat_id="py_jobs",
                    message_id=201,
                    title="Telegram Bot на Python",
                    text="Ищу разработчика для бота с оплатой 300 USDT",
                    stack=["python", "aiogram"],
                    is_crypto_payment=True,
                    budget="300 USDT",
                )
            )
            cfg = BotConfig(
                tg_api_id=1,
                tg_api_hash="hash",
                tg_session_name="s",
                bot_token="tok",
                admin_chat_id=42,
            )
            bot = ScoutBot(cfg, storage, SimpleNamespace())

            sent_texts: list[str] = []
            sent_leads: list[Lead] = []

            async def _fake_answer(text, **kwargs):
                sent_texts.append(text)

            async def _fake_send_new_leads(_bot, leads):
                sent_leads.extend(leads)
                return len(leads)

            bot.send_new_leads = _fake_send_new_leads  # type: ignore[method-assign]

            def _make_msg(text: str, chat_id: int = 42):
                return SimpleNamespace(
                    text=text,
                    chat=SimpleNamespace(id=chat_id),
                    from_user=SimpleNamespace(id=chat_id),
                    bot=SimpleNamespace(),
                    answer=_fake_answer,
                )

            # Empty arg shows usage hint
            asyncio.run(bot._handle_search(_make_msg("/search")))
            self.assertIn("/search python bot", sent_texts[-1])

            # Non-admin ignored
            sent_texts.clear()
            asyncio.run(bot._handle_search(_make_msg("/search python", chat_id=999)))
            self.assertEqual(sent_texts, [])

            # Matching search
            asyncio.run(bot._handle_search(_make_msg("/search БОТА python")))
            self.assertEqual(len(sent_leads), 1)
            self.assertEqual(sent_leads[0].message_id, 201)
            self.assertIn("1", sent_texts[-1])

            # No matches (HTML escaped)
            sent_leads.clear()
            asyncio.run(bot._handle_search(_make_msg("/search <nope>")))
            self.assertEqual(sent_leads, [])
            self.assertIn("&lt;nope&gt;", sent_texts[-1])
        finally:
            storage.close()

    def test_bot_health_command_and_background_prune(self):
        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace
        from tg_bot import ScoutBot, format_health_message

        storage = LeadStorage(":memory:")
        try:
            ok_src, _ = storage.save_source(
                ExternalSource(source_type=SOURCE_REDDIT, target="forhire", label="r/forhire", is_active=True)
            )
            storage.update_source_check_status(ok_src.source_type, ok_src.target, error="")

            err_src, _ = storage.save_source(
                ExternalSource(source_type=SOURCE_GITHUB, target="org/repo", label="org/repo", is_active=True)
            )
            storage.update_source_check_status(err_src.source_type, err_src.target, error="HTTP 503 <boom>")

            storage.save_source(
                ExternalSource(source_type=SOURCE_RSS, target="https://example.com/rss", label="feed", is_active=True)
            )
            storage.save_source(
                ExternalSource(source_type=SOURCE_REDDIT, target="slavelabour", label="r/slavelabour", is_active=False)
            )

            # Formatter checks counts and escapes HTML in error messages
            formatted = format_health_message(
                storage.list_sources(active_only=False, limit=50),
                last_tg_scan_ts=10.0,
                last_external_scan_ts=0.0,
                now_ts=135.0,
                paused=False,
                last_prune_count=3,
                active_channels_count=2,
            )
            self.assertIn("🟢 1 OK", formatted)
            self.assertIn("🔴 1 ошибок", formatted)
            self.assertIn("⚪️ 1 не проверялись", formatted)
            self.assertIn("⏸ 1 выкл", formatted)
            self.assertIn("2м назад", formatted)
            self.assertIn("ещё не запускалось", formatted)
            self.assertIn("3 удалено", formatted)
            self.assertIn("HTTP 503 &lt;boom&gt;", formatted)

            # Seed stale + fresh content_hashes to verify background poll loop prunes stale rows
            stale_iso = (datetime.now(timezone.utc) - timedelta(hours=200)).isoformat()
            fresh_iso = datetime.now(timezone.utc).isoformat()
            with storage._conn:
                storage._conn.execute(
                    "INSERT INTO content_hashes (content_hash, chat_id, message_id, created_at) VALUES (?, ?, ?, ?)",
                    ("stale_hash", "ch", 1, stale_iso),
                )
                storage._conn.execute(
                    "INSERT INTO content_hashes (content_hash, chat_id, message_id, created_at) VALUES (?, ?, ?, ?)",
                    ("fresh_hash", "ch", 2, fresh_iso),
                )

            cfg = BotConfig(
                tg_api_id=1,
                tg_api_hash="hash",
                tg_session_name="s",
                bot_token="tok",
                admin_chat_id=42,
                telegram_enabled=False,
                reddit_enabled=False,
                github_enabled=False,
                rss_enabled=False,
                discovery_enabled=False,
                content_dedup_hours=72,
            )
            bot = ScoutBot(cfg, storage, SimpleNamespace(get_active_channels=lambda: ["itmankz"]))

            async def _run_one_iteration():
                task = asyncio.create_task(bot._poll_loop(SimpleNamespace()))
                await asyncio.sleep(0.05)
                bot._stop_event.set()
                await task

            asyncio.run(_run_one_iteration())
            self.assertEqual(bot.last_prune_count, 1)
            remaining = {
                row["content_hash"]
                for row in storage._conn.execute("SELECT content_hash FROM content_hashes").fetchall()
            }
            self.assertEqual(remaining, {"fresh_hash"})

            sent_texts: list[str] = []

            async def _fake_answer(text, **kwargs):
                sent_texts.append(text)

            def _make_msg(text: str, chat_id: int = 42):
                return SimpleNamespace(
                    text=text,
                    chat=SimpleNamespace(id=chat_id),
                    from_user=SimpleNamespace(id=chat_id),
                    bot=SimpleNamespace(),
                    answer=_fake_answer,
                )

            # Non-admin ignored
            asyncio.run(bot._handle_health(_make_msg("/health", chat_id=999)))
            self.assertEqual(sent_texts, [])

            # Admin receives health summary including last prune count
            asyncio.run(bot._handle_health(_make_msg("/health")))
            self.assertEqual(len(sent_texts), 1)
            self.assertIn("Здоровье радара", sent_texts[0])
            self.assertIn("1 удалено", sent_texts[0])
            self.assertIn("org/repo", sent_texts[0])
        finally:
            storage.close()


if __name__ == "__main__":
    unittest.main()
