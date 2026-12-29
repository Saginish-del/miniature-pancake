from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from contracts import ExternalItem, ExternalFetchResult, SOURCE_RSS
from us_discourse_orders_fetcher import (
    DiscourseBoardSpec,
    USDiscourseOrdersFetcher,
    load_discourse_boards,
    is_client_hiring_topic,
    parse_discourse_category_json,
    enrich_item_from_topic_json,
    _html_to_text_and_links,
    REJECTED_SELF_PROMO_TAG,
)


class TestUSDiscourseOrdersFetcher(unittest.TestCase):

    def test_load_discourse_boards_default(self):
        boards = load_discourse_boards()
        self.assertGreaterEqual(len(boards), 15)
        board_ids = {b.id for b in boards}
        self.assertIn("n8n_jobs", board_ids)
        self.assertIn("make_hire", board_ids)
        self.assertIn("discourse_marketplace", board_ids)

    def test_load_discourse_boards_sorting_and_priority(self):
        boards = load_discourse_boards()
        # Verify sorted by descending priority
        priorities = [b.priority for b in boards]
        self.assertEqual(priorities, sorted(priorities, reverse=True))

    def test_load_discourse_boards_auto_closed_flags(self):
        boards = load_discourse_boards()
        board_map = {b.id: b for b in boards}
        auto_closed_expected = {
            "n8n_jobs": True,
            "discourse_marketplace": True,
            "shopify_jobs": True,
            "roots_jobs": True,
            "juce_jobs": True,
            "hugo_services": True,
            "make_hire": False,
            "threejs_jobs": False,
        }
        for bid, expected in auto_closed_expected.items():
            if bid in board_map:
                self.assertEqual(board_map[bid].allow_auto_closed, expected)

    def test_is_client_hiring_topic_valid_hiring(self):
        valid_titles = [
            "[HIRING] Need Python developer for custom integration",
            "[PAID] Seeking Three.js expert for 3D configurator",
            "ASAP: Fix n8n webhook error",
            "Looking for a developer to build an AI agent",
            "Need help integrating Stripe with webhook",
        ];
        for title in valid_titles:
            ok, reason = is_client_hiring_topic(title, "")
            self.assertTrue(ok, f"Failed on title: {title} (reason: {reason})")

    def test_is_client_hiring_topic_valid_budget(self):
        ok, reason = is_client_hiring_topic("Need database migration", "We have a budget of $1500 for this task.")
        self.assertTrue(ok, f"Failed budget check: {reason}")

    def test_is_client_hiring_topic_auto_closed_allowed(self):
        ok, reason = is_client_hiring_topic("[HIRING] Project completed or closed", "", closed=True, allow_auto_closed=True)
        self.assertTrue(ok, f"Failed auto-closed allowed: {reason}")

    def test_is_client_hiring_topic_rejected_pinned(self):
        ok, _ = is_client_hiring_topic("[HIRING] Urgent task", "", pinned=True)
        self.assertFalse(ok)

    def test_is_client_hiring_topic_rejected_archived(self):
        ok, _ = is_client_hiring_topic("[HIRING] Urgent task", "", archived=True)
        self.assertFalse(ok)

    def test_is_client_hiring_topic_rejected_closed_disallowed(self):
        ok, _ = is_client_hiring_topic("[HIRING] Urgent task", "", closed=True, allow_auto_closed=False)
        self.assertFalse(ok)

    def test_is_client_hiring_topic_rejected_meta_title(self):
        meta_titles = [
            "[FILLED] Developer position taken",
            "[CLOSED] Project is done",
            "Guidelines for posting jobs",
            "About the Marketplace category",
            "Read this first",
            "How to post a job",
            "Position has been filled",
        ]
        for title in meta_titles:
            ok, _ = is_client_hiring_topic(title, "")
            self.assertFalse(ok, f"Should have rejected meta title: {title}")

    def test_is_client_hiring_topic_rejected_self_promo_title(self):
        promo_titles = [
            "[For Hire] Full Stack Developer available",
            "Available for freelance projects",
            "Looking for work and client gigs",
            "Seeking new remote opportunities",
        ]
        for title in promo_titles:
            ok, _ = is_client_hiring_topic(title, "")
            self.assertFalse(ok, f"Should have rejected self promo title: {title}")

    def test_is_client_hiring_topic_rejected_partner_ad(self):
        ok, _ = is_client_hiring_topic("Make Platinum Partner available for projects", "")
        self.assertFalse(ok)

    def test_is_client_hiring_topic_rejected_consultation(self):
        ok, _ = is_client_hiring_topic("Get a free diagnosis first for your workflow", "")
        self.assertFalse(ok)

    def test_is_client_hiring_topic_rejected_fixed_price_promo(self):
        ok, _ = is_client_hiring_topic("Automate your workflow with an AI specialist for a fixed price of $75", "")
        self.assertFalse(ok)

    def test_is_client_hiring_topic_rejected_product_ad(self):
        ok, _ = is_client_hiring_topic("Theme for sale: Best Ghost blog template", "")
        self.assertFalse(ok)

    def test_is_client_hiring_topic_rejected_pro_bono(self):
        ok, _ = is_client_hiring_topic("Looking for volunteer developer for pro bono project", "")
        self.assertFalse(ok)

    def test_is_client_hiring_topic_rejected_body_self_promo(self):
        ok, _ = is_client_hiring_topic("Need help with project", "I am a senior full-stack developer looking for contract work and new clients. DM me to hire.")
        self.assertFalse(ok)

    def test_parse_discourse_category_json_success(self):
        board = DiscourseBoardSpec(
            id="test_board",
            name="Test Board",
            base_url="https://forum.test.org",
            category_json_url="https://forum.test.org/c/jobs/1.json",
            niche="ai_agents_automation",
        )
        payload = {
            "topic_list": {
                "topics": [
                    {
                        "id": 101,
                        "title": "[HIRING] Build an AI workflow in n8n",
                        "slug": "build-ai-workflow",
                        "excerpt": "Looking for someone to build an n8n workflow. Budget $500.",
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "tags": ["automation", "n8n"],
                        "closed": False,
                        "archived": False,
                        "pinned": False,
                    },
                    {
                        "id": 102,
                        "title": "[For Hire] Available developer",
                        "slug": "available-dev",
                        "excerpt": "I am available for hire.",
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    },
                ]
            }
        }
        items = parse_discourse_category_json(payload, board=board, limit=10, max_age_hours=72, exclude_crypto=True)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item.title, "[HIRING] Build an AI workflow in n8n")
        self.assertEqual(item.external_id, "us_direct:test_board:101")
        self.assertEqual(item.source_key, "us_direct:test_board")
        self.assertIn("us_direct_client", item.tags)
        self.assertIn("zero_exchange", item.tags)
        self.assertIn("ai_agents_automation", item.tags)
        self.assertEqual(item.budget_hint, "$500")

    def test_parse_discourse_category_json_crypto_filter(self):
        board = DiscourseBoardSpec(
            id="test_board",
            name="Test Board",
            base_url="https://forum.test.org",
            category_json_url="https://forum.test.org/c/jobs/1.json",
            niche="ai_agents_automation",
        )
        payload = {
            "topic_list": {
                "topics": [
                    {
                        "id": 201,
                        "title": "[HIRING] Need smart contract developer for memecoin launch",
                        "slug": "crypto-job",
                        "excerpt": "Looking for solidity dev for Web3 airdrop.",
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    }
                ]
            }
        }
        items = parse_discourse_category_json(payload, board=board, limit=10, max_age_hours=72, exclude_crypto=True)
        self.assertEqual(len(items), 0)

    def test_parse_discourse_category_json_max_age_filter(self):
        board = DiscourseBoardSpec(
            id="test_board",
            name="Test Board",
            base_url="https://forum.test.org",
            category_json_url="https://forum.test.org/c/jobs/1.json",
            niche="ai_agents_automation",
        )
        old_date = (datetime.now(timezone.utc) - timedelta(hours=200)).isoformat()
        payload = {
            "topic_list": {
                "topics": [
                    {
                        "id": 301,
                        "title": "[HIRING] Old project",
                        "slug": "old-project",
                        "excerpt": "Need help with Python.",
                        "created_at": old_date,
                    }
                ]
            }
        }
        items = parse_discourse_category_json(payload, board=board, limit=10, max_age_hours=72, exclude_crypto=True)
        self.assertEqual(len(items), 0)

    def test_enrich_item_from_topic_json_success(self):
        item = ExternalItem(
            source_type=SOURCE_RSS,
            source_key="us_direct:test_board",
            external_id="us_direct:test_board:401",
            title="[HIRING] Initial Title",
            text="Initial text",
            body="Initial body",
            url="https://forum.test.org/t/401",
            published_at="2023-01-01T00:00:00Z",
            author="",
            contact="",
            chat_title="Test Board",
            tags=["us_direct_client", "zero_exchange"],
            budget_hint="",
            is_crypto_hint=False,
        )
        topic_data = {
            "post_stream": {
                "posts": [
                    {
                        "username": "client_alice",
                        "cooked": "<p>Hello, we need a developer to build an API integration. Budget is $1200. Contact me at alice@company.com or via <a href=\"https://calendly.com/alice-meeting\">Calendly</a>.</p>",
                        "created_at": "2023-01-01T01:00:00Z",
                    }
                ]
            },
            "closed": False,
            "archived": False,
            "pinned": False,
        }
        enriched = enrich_item_from_topic_json(item, topic_data)
        self.assertEqual(enriched.author, "client_alice")
        self.assertIn("alice@company.com", enriched.contact)
        self.assertIn("calendly.com/alice-meeting", enriched.contact)
        self.assertEqual(enriched.budget_hint, "$1200")
        self.assertNotIn(REJECTED_SELF_PROMO_TAG, enriched.tags)

    def test_enrich_item_from_topic_json_rejected_self_promo(self):
        item = ExternalItem(
            source_type=SOURCE_RSS,
            source_key="us_direct:test_board",
            external_id="us_direct:test_board:402",
            title="[HIRING] Some Title",
            text="Initial text",
            body="Initial body",
            url="https://forum.test.org/t/402",
            published_at="2023-01-01T00:00:00Z",
            author="",
            contact="",
            chat_title="Test Board",
            tags=["us_direct_client", "zero_exchange"],
            budget_hint="",
            is_crypto_hint=False,
        )
        topic_data = {
            "post_stream": {
                "posts": [
                    {
                        "username": "freelancer_bob",
                        "cooked": "<p>I am a senior developer available for freelance projects and looking for contract work. Book a free consultation.</p>",
                        "created_at": "2023-01-01T01:00:00Z",
                    }
                ]
            },
            "closed": False,
            "archived": False,
            "pinned": False,
        }
        enriched = enrich_item_from_topic_json(item, topic_data)
        self.assertIn(REJECTED_SELF_PROMO_TAG, enriched.tags)

    def test_html_to_text_and_links(self):
        html_snippet = "<div><p>Hello world</p><a href=\"https://example.com/page\">Link</a></div>"
        text, links = _html_to_text_and_links(html_snippet)
        self.assertIn("Hello world", text)
        self.assertIn("https://example.com/page", links)

    def test_fetcher_fetch_board_mocked(self):
        board = DiscourseBoardSpec(
            id="n8n_jobs",
            name="n8n Community Jobs",
            base_url="https://community.n8n.io",
            category_json_url="https://community.n8n.io/c/jobs/13.json",
            niche="ai_agents_automation",
            fetch_topic_details=True,
        )
        cat_payload = {
            "topic_list": {
                "topics": [
                    {
                        "id": 501,
                        "title": "[HIRING] Need workflow automation",
                        "slug": "workflow-auto",
                        "excerpt": "Need help building an n8n workflow.",
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    }
                ]
            }
        }
        topic_payload = {
            "post_stream": {
                "posts": [
                    {
                        "username": "client_charlie",
                        "cooked": "<p>Need help building an n8n workflow. Budget $800.</p>",
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    }
                ]
            }
        }

        fetcher = USDiscourseOrdersFetcher(boards=[board], fetch_top_n_details=1)

        async def mock_fetch_json(url):
            if "c/jobs/13.json" in url:
                return cat_payload
            elif "t/501.json" in url:
                return topic_payload
            raise ValueError(f"Unexpected URL: {url}")

        with patch.object(fetcher, "_fetch_json", side_effect=mock_fetch_json):
            result = asyncio.run(fetcher.fetch_board(board))
            self.assertFalse(result.error)
            self.assertEqual(len(result.items), 1)
            self.assertEqual(result.items[0].author, "client_charlie")
            self.assertEqual(result.items[0].budget_hint, "$800")

    def test_fetcher_fetch_all_mocked_and_isolated(self):
        board1 = DiscourseBoardSpec(
            id="board_one",
            name="Board One",
            base_url="https://board1.org",
            category_json_url="https://board1.org/c/1.json",
            niche="fullstack_saas_mvp",
            fetch_topic_details=False,
        )
        board2 = DiscourseBoardSpec(
            id="board_two",
            name="Board Two",
            base_url="https://board2.org",
            category_json_url="https://board2.org/c/2.json",
            niche="fullstack_saas_mvp",
            fetch_topic_details=False,
        )

        fetcher = USDiscourseOrdersFetcher(boards=[board1, board2])

        async def mock_fetch_json(url):
            if "board1.org" in url:
                return {
                    "topic_list": {
                        "topics": [
                            {
                                "id": 601,
                                "title": "[HIRING] SaaS MVP Build",
                                "slug": "saas-mvp",
                                "excerpt": "Need fullstack dev.",
                                "created_at": datetime.now(timezone.utc).isoformat(),
                            }
                        ]
                    }
                }
            elif "board2.org" in url:
                raise RuntimeError("Network error on board 2")
            raise ValueError(f"Unexpected URL: {url}")

        with patch.object(fetcher, "_fetch_json", side_effect=mock_fetch_json):
            results = asyncio.run(fetcher.fetch_all())
            self.assertEqual(len(results), 2)
            # Board 1 should succeed
            res1 = next(r for r in results if "board_one" in r.target)
            self.assertFalse(res1.error)
            self.assertEqual(len(res1.items), 1)
            # Board 2 should isolate error gracefully
            res2 = next(r for r in results if "board_two" in r.target)
            self.assertTrue(res2.error)
            self.assertIn("Network error", res2.error)


if __name__ == "__main__":
    unittest.main()
