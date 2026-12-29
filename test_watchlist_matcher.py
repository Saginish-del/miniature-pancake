"""Unit tests for watchlist_matcher module."""

from __future__ import annotations

import unittest

from contracts import Lead, SOURCE_REDDIT, SOURCE_TELEGRAM
from watchlist_matcher import (
    WatchlistMatch,
    WatchlistRule,
    WatchlistStore,
    format_watchlist_html,
    parse_watch_expression,
)


def _make_lead(
    text: str,
    *,
    title: str = "",
    budget_usd: float | None = None,
    is_crypto_payment: bool = False,
    is_kzt_payment: bool = False,
    stack: list[str] | None = None,
    category: str = "",
    message_id: int = 1,
    chat_id: str = "itmankz",
    source_type: str = SOURCE_TELEGRAM,
) -> Lead:
    return Lead(
        chat_id=chat_id,
        message_id=message_id,
        text=text,
        title=title,
        budget_usd=budget_usd,
        is_crypto_payment=is_crypto_payment,
        is_kzt_payment=is_kzt_payment,
        stack=list(stack or []),
        category=category,
        source_type=source_type,
    )


class TestParseWatchExpression(unittest.TestCase):
    """Tests for parse_watch_expression."""

    def test_parses_keywords_kzt_min_budget_and_exclude(self) -> None:
        rule = parse_watch_expression("python+kaspi min:100 -wordpress")

        self.assertIsInstance(rule, WatchlistRule)
        include_lower = [kw.lower() for kw in rule.include_keywords]
        exclude_lower = [kw.lower() for kw in rule.exclude_keywords]
        self.assertIn("python", include_lower)
        self.assertEqual(exclude_lower, ["wordpress"])
        self.assertTrue(rule.require_kzt)
        self.assertEqual(rule.min_budget_usd, 100.0)
        self.assertTrue(rule.is_active)

    def test_parses_crypto_expression(self) -> None:
        rule = parse_watch_expression("telegram+usdt min:250 -spam")

        include_lower = [kw.lower() for kw in rule.include_keywords]
        exclude_lower = [kw.lower() for kw in rule.exclude_keywords]
        self.assertIn("telegram", include_lower)
        self.assertIn("spam", exclude_lower)
        self.assertTrue(rule.require_crypto)
        self.assertEqual(rule.min_budget_usd, 250.0)


class TestWatchlistStoreCRUD(unittest.TestCase):
    """Tests for WatchlistStore persistence and CRUD operations."""

    def setUp(self) -> None:
        self.store = WatchlistStore(":memory:")

    def tearDown(self) -> None:
        self.store.close()

    def test_add_list_toggle_remove_rule(self) -> None:
        rule = WatchlistRule(
            id=None,
            name="python-kzt",
            include_keywords=["python", "aiogram"],
            exclude_keywords=["wordpress"],
            niches=["bots"],
            require_crypto=False,
            require_kzt=True,
            min_budget_usd=100.0,
            score_boost=15,
            is_active=True,
            created_at="",
        )
        self.store.add_rule(rule)

        rules = self.store.list_rules()
        self.assertEqual(len(rules), 1)
        saved = rules[0]
        self.assertIsNotNone(saved.id)
        self.assertEqual(saved.name, "python-kzt")
        self.assertTrue(saved.is_active)
        self.assertTrue(saved.require_kzt)
        self.assertEqual(saved.min_budget_usd, 100.0)
        self.assertEqual(saved.exclude_keywords, ["wordpress"])

        # Toggle rule off
        self.store.toggle_rule(saved.id)
        self.assertEqual(self.store.list_rules(active_only=True), [])
        after_off = self.store.list_rules(active_only=False)
        self.assertEqual(len(after_off), 1)
        self.assertFalse(after_off[0].is_active)

        # Toggle rule back on
        self.store.toggle_rule(saved.id)
        after_on = self.store.list_rules(active_only=True)
        self.assertEqual(len(after_on), 1)
        self.assertTrue(after_on[0].is_active)

        # Remove rule
        removed = self.store.remove_rule(saved.id)
        self.assertTrue(removed)
        self.assertEqual(self.store.list_rules(), [])


class TestWatchlistMatching(unittest.TestCase):
    """Tests for WatchlistStore.match_lead."""

    def setUp(self) -> None:
        self.store = WatchlistStore(":memory:")

    def tearDown(self) -> None:
        self.store.close()

    def test_matches_kzt_lead_and_returns_boost(self) -> None:
        self.store.add_rule(
            WatchlistRule(
                id=None,
                name="py-kaspi",
                include_keywords=["python"],
                exclude_keywords=["wordpress"],
                niches=[],
                require_crypto=False,
                require_kzt=True,
                min_budget_usd=100.0,
                score_boost=20,
                is_active=True,
                created_at="",
            )
        )
        lead = _make_lead(
            "Нужен разработчик Python для Telegram бота, оплата Kaspi",
            title="Python bot Kaspi",
            budget_usd=150.0,
            is_kzt_payment=True,
            stack=["Python"],
        )

        matches = self.store.match_lead(lead)
        self.assertEqual(len(matches), 1)
        match = matches[0]
        self.assertIsInstance(match, WatchlistMatch)
        self.assertEqual(match.rule_name, "py-kaspi")
        self.assertEqual(match.score_boost, 20)
        self.assertTrue(any("python" in term.lower() for term in match.matched_terms))

    def test_matches_crypto_lead(self) -> None:
        self.store.add_rule(
            WatchlistRule(
                id=None,
                name="go-crypto",
                include_keywords=["golang"],
                exclude_keywords=[],
                niches=[],
                require_crypto=True,
                require_kzt=False,
                min_budget_usd=200.0,
                score_boost=15,
                is_active=True,
                created_at="",
            )
        )
        lead = _make_lead(
            "[HIRING] Golang backend developer, payment in USDT TRC20",
            title="Golang USDT backend",
            budget_usd=500.0,
            is_crypto_payment=True,
            source_type=SOURCE_REDDIT,
            chat_id="reddit:forhire",
            stack=["Golang"],
        )

        matches = self.store.match_lead(lead)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].rule_name, "go-crypto")

    def test_skips_excluded_keyword(self) -> None:
        self.store.add_rule(
            WatchlistRule(
                id=None,
                name="py-no-wp",
                include_keywords=["python"],
                exclude_keywords=["wordpress"],
                niches=[],
                require_crypto=False,
                require_kzt=True,
                min_budget_usd=100.0,
                score_boost=10,
                is_active=True,
                created_at="",
            )
        )
        lead = _make_lead(
            "Нужен python скрипт для интеграции с WordPress, оплата на Kaspi",
            title="Python + WordPress",
            budget_usd=300.0,
            is_kzt_payment=True,
            stack=["Python", "WordPress"],
        )

        self.assertEqual(self.store.match_lead(lead), [])

    def test_respects_min_budget_usd(self) -> None:
        self.store.add_rule(
            WatchlistRule(
                id=None,
                name="min-100",
                include_keywords=["python"],
                exclude_keywords=[],
                niches=[],
                require_crypto=False,
                require_kzt=False,
                min_budget_usd=100.0,
                score_boost=10,
                is_active=True,
                created_at="",
            )
        )
        low_budget_lead = _make_lead(
            "Need small Python script urgently",
            budget_usd=50.0,
            stack=["Python"],
        )
        self.assertEqual(self.store.match_lead(low_budget_lead), [])

    def test_respects_require_crypto_and_require_kzt(self) -> None:
        self.store.add_rule(
            WatchlistRule(
                id=None,
                name="crypto-only",
                include_keywords=["python"],
                exclude_keywords=[],
                niches=[],
                require_crypto=True,
                require_kzt=False,
                min_budget_usd=0.0,
                score_boost=10,
                is_active=True,
                created_at="",
            )
        )
        self.store.add_rule(
            WatchlistRule(
                id=None,
                name="kzt-only",
                include_keywords=["python"],
                exclude_keywords=[],
                niches=[],
                require_crypto=False,
                require_kzt=True,
                min_budget_usd=0.0,
                score_boost=10,
                is_active=True,
                created_at="",
            )
        )

        plain_lead = _make_lead(
            "Python API task with bank wire transfer",
            budget_usd=200.0,
            is_crypto_payment=False,
            is_kzt_payment=False,
        )
        self.assertEqual(self.store.match_lead(plain_lead), [])

        kzt_lead = _make_lead(
            "Python API task with Kaspi transfer",
            budget_usd=200.0,
            is_crypto_payment=False,
            is_kzt_payment=True,
        )
        self.assertEqual([m.rule_name for m in self.store.match_lead(kzt_lead)], ["kzt-only"])

        crypto_lead = _make_lead(
            "Python API task paid in USDC",
            budget_usd=200.0,
            is_crypto_payment=True,
            is_kzt_payment=False,
        )
        self.assertEqual([m.rule_name for m in self.store.match_lead(crypto_lead)], ["crypto-only"])

    def test_inactive_rule_does_not_match(self) -> None:
        self.store.add_rule(
            WatchlistRule(
                id=None,
                name="paused-rule",
                include_keywords=["python"],
                exclude_keywords=[],
                niches=[],
                require_crypto=False,
                require_kzt=False,
                min_budget_usd=0.0,
                score_boost=10,
                is_active=False,
                created_at="",
            )
        )
        lead = _make_lead("Python developer needed", budget_usd=300.0)
        self.assertEqual(self.store.match_lead(lead), [])


class TestFormatWatchlistHtml(unittest.TestCase):
    """Tests for format_watchlist_html."""

    def test_escapes_html_safely(self) -> None:
        rules = [
            WatchlistRule(
                id=1,
                name="<script>alert('xss')</script>",
                include_keywords=["python&fastapi", "<b>bot</b>"],
                exclude_keywords=["<img src=x onerror=alert(1)>"],
                niches=[],
                require_crypto=True,
                require_kzt=False,
                min_budget_usd=100.0,
                score_boost=15,
                is_active=True,
                created_at="",
            )
        ]

        rendered = format_watchlist_html(rules)

        self.assertNotIn("<script>", rendered)
        self.assertNotIn("<img ", rendered)
        self.assertNotIn("<b>bot</b>", rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertIn("python&amp;fastapi", rendered)
        self.assertIn("&lt;b&gt;bot&lt;/b&gt;", rendered)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", rendered)

    def test_handles_empty_rules(self) -> None:
        rendered = format_watchlist_html([])
        self.assertIsInstance(rendered, str)
        self.assertTrue(len(rendered) > 0)


if __name__ == "__main__":
    unittest.main()
