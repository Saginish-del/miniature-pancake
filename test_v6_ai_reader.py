"""Unit tests for tg-scout v6: AI Order Reader, RUB/RF killer, 3-day freshness,
anti-hallucination budgets, maintainer-only GitHub bounties, and discovery guardrails.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import unittest

from ai_order_reader import (
    AIOrderVerdict,
    check_fast_reject,
    check_rub_or_rf,
    compute_age_hours,
    format_post_age_ru,
    parse_ai_order_verdict,
)
from ai_swarm_execution_blueprint import build_ai_swarm_blueprint
from contracts import ExternalItem, SOURCE_RSS
from source_discovery_swarm import is_blocked_candidate_url
from us_freelance_gig_filter import check_freelance_gig_only
from us_github_fiat_fetcher import parse_github_usd_issues
from v6_ai_radar import V6AcceptedOrder, _build_lead_from_v6, format_v6_order_card_html


class TestV6AIOrderReader(unittest.TestCase):
    def test_rub_and_rf_banks_strictly_rejected(self) -> None:
        samples = [
            ("Нужен бот на Python", "Бюджет 35 000 руб, оплата на Сбер или СБП"),
            ("Сделать парсер", "Оплата 15000 ₽ на карту Тинькофф"),
            ("Telegram bot", "Payment in RUB via YooMoney / Т-Банк"),
            ("Скрипт автоматизации", "Только РФ, оформление как самозанятый или ИП РФ"),
            ("Лендинг на React", "Бюджет 40к р. на карту Мир"),
        ]
        for title, body in samples:
            with self.subTest(title=title):
                rejected, reason = check_rub_or_rf(title, body)
                self.assertTrue(rejected, f"Expected RUB/RF reject for: {body}")
                self.assertIn("rub_or_rf", reason)

    def test_kazakhstan_kzt_and_us_usd_allowed_past_rub_guard(self) -> None:
        kz_ok, _ = check_rub_or_rf(
            "Нужен Telegram бот для записи в клинику в Алматы",
            "Бюджет 200 000 ₸, оплата напрямую на Kaspi или Halyk без посредников.",
        )
        self.assertFalse(kz_ok)

        us_ok, _ = check_rub_or_rf(
            "[Hiring] Fix n8n webhook + Stripe sync script ($250 fixed)",
            "Looking for a freelance dev to fix our n8n workflow. Can pay via Wise or Paysend.",
        )
        self.assertFalse(us_ok)

    def test_strict_3_day_freshness_window(self) -> None:
        now = datetime.now(timezone.utc)
        fresh = (now - timedelta(hours=12)).isoformat().replace("+00:00", "Z")
        stale = (now - timedelta(hours=80)).isoformat().replace("+00:00", "Z")

        rej_fresh, _ = check_fast_reject("Build Telegram bot", "Simple bot $300", published_at=fresh, max_age_hours=72)
        self.assertFalse(rej_fresh)

        rej_stale, reason = check_fast_reject("Build Telegram bot", "Simple bot $300", published_at=stale, max_age_hours=72)
        self.assertTrue(rej_stale)
        self.assertIn("too_old", reason)

        self.assertIn("ч назад", format_post_age_ru(fresh, now=now))
        self.assertGreater(compute_age_hours(stale, now=now) or 0.0, 72.0)

    def test_fast_reject_kills_vacancies_and_bounty_proposals(self) -> None:
        bad_titles = [
            "[HIRING] Founding Technical Lead – AI Automation (Remote)",
            "[Hiring] Junior automation & operations engineer (remote, part-time)",
            "[HIRING] AI Automation Developer — Long-Term Collaboration (Remote)",
            "[HIRING] Long-term n8n + AI voice developer for a US home services agency",
            "[Bounty Proposal $100] Arabic (ar) README translation",
            "[For Hire] Experienced n8n developer available for freelance work",
            "Вакансия Python разработчик в штат (график 5/2)",
        ]
        for title in bad_titles:
            with self.subTest(title=title):
                rejected, _ = check_fast_reject(title, "Some description")
                self.assertTrue(rejected, f"Expected fast reject for: {title}")

    def test_parse_ai_verdict_enforces_too_complex_and_fulltime_skip(self) -> None:
        too_complex_json = json.dumps(
            {
                "verdict": "ACCEPT",
                "skip_reason": "",
                "is_one_off_gig": True,
                "complexity": "too_complex",
                "estimated_days": 30,
                "region": "US_USD",
                "budget_amount": 5000,
                "budget_currency": "USD",
                "budget_quote": "$5000",
                "summary_ru": "Огромная ERP система.",
                "why_verdict": "Too big.",
                "direct_contact": "ceo@corp.com",
                "score": 85,
            }
        )
        v = parse_ai_order_verdict(too_complex_json, full_source_text="Build ERP $5000")
        self.assertEqual(v.verdict, "SKIP")
        self.assertEqual(v.skip_reason, "too_complex")

        not_gig_json = json.dumps(
            {
                "verdict": "ACCEPT",
                "skip_reason": "",
                "is_one_off_gig": False,
                "complexity": "easy",
                "estimated_days": 2,
                "region": "US_USD",
                "budget_amount": None,
                "budget_currency": "",
                "budget_quote": "",
                "summary_ru": "Вакансия в агентство.",
                "why_verdict": "Ongoing hire.",
                "direct_contact": "",
                "score": 80,
            }
        )
        v2 = parse_ai_order_verdict(not_gig_json, full_source_text="Hiring developer")
        self.assertEqual(v2.verdict, "SKIP")
        self.assertEqual(v2.skip_reason, "fulltime_hiring")

    def test_anti_hallucination_budget_guard(self) -> None:
        # LLM tries to invent $1500 when the post mentions NO numbers at all!
        hallucinated = json.dumps(
            {
                "verdict": "ACCEPT",
                "skip_reason": "",
                "is_one_off_gig": True,
                "complexity": "easy",
                "estimated_days": 1.0,
                "region": "US_USD",
                "budget_amount": 1500,
                "budget_currency": "USD",
                "budget_quote": "$1500",
                "summary_ru": "Сделать простой парсер и webhook.",
                "why_verdict": "Конкретная разовая задача.",
                "direct_contact": "founder@example.com",
                "score": 82,
            }
        )
        v = parse_ai_order_verdict(
            hallucinated,
            full_source_text="Need a quick Python scraper and webhook for my store. Email founder@example.com",
        )
        self.assertEqual(v.verdict, "ACCEPT")
        self.assertIsNone(v.budget_amount)
        self.assertEqual(v.budget_label, "Не указан")

        # Card renderer must NEVER print fake $1,500 when budget_amount is None
        item = ExternalItem(
            source_type=SOURCE_RSS,
            source_key="us_direct:make_hire",
            external_id="t-1",
            title="Need a quick Python scraper + webhook",
            text="Need a quick Python scraper and webhook",
            url="https://community.make.com/t/1",
            published_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        )
        lead = _build_lead_from_v6(item, v)
        bp = build_ai_swarm_blueprint(item.title, item.text, budget_usd=None)
        self.assertTrue(bp.budget_is_estimated)
        card = format_v6_order_card_html(V6AcceptedOrder(item=item, verdict=v, lead=lead, blueprint=bp))
        self.assertIn("не указан", card.lower())
        self.assertNotIn("1,500", card)
        self.assertNotIn("750,486", card)

    def test_fail_closed_on_corrupted_llm_output(self) -> None:
        v = parse_ai_order_verdict("not valid json {{{", full_source_text="anything")
        self.assertEqual(v.verdict, "SKIP")
        self.assertEqual(v.skip_reason, "llm_parse_error")
        self.assertFalse(v.checked_by_llm)

    def test_discovery_blocks_russian_and_exchange_domains(self) -> None:
        for bad_url in (
            "https://fl.ru/projects/",
            "https://kwork.ru/projects",
            "https://freelance.habr.com/tasks",
            "https://www.upwork.com/nx/find-work/",
            "https://www.fiverr.com/categories",
            "https://example.ru/orders",
            "https://remoteok.com/remote-dev-jobs",
        ):
            blocked, _ = is_blocked_candidate_url(bad_url)
            self.assertTrue(blocked, f"Expected blocked: {bad_url}")

        ok, _ = is_blocked_candidate_url("https://community.make.com/c/hire-a-pro/50")
        self.assertFalse(ok)
        ok_kz, _ = is_blocked_candidate_url("https://t.me/s/kzfreelance")
        self.assertFalse(ok_kz)

    def test_github_fiat_rejects_non_maintainer_bounty_proposals(self) -> None:
        now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        payload = {
            "items": [
                {
                    "id": 1,
                    "number": 101,
                    "state": "open",
                    "title": "[Bounty Proposal $100] Arabic README translation",
                    "body": "Hi team proposing a paid contribution under Open Collective $100",
                    "html_url": "https://github.com/org/repo/issues/101",
                    "repository_url": "https://api.github.com/repos/org/repo",
                    "created_at": now_iso,
                    "author_association": "NONE",
                    "user": {"login": "spammer123"},
                    "labels": [{"name": "bounty"}],
                },
                {
                    "id": 2,
                    "number": 102,
                    "state": "open",
                    "title": "Fix OAuth token refresh race condition ($300 USD bounty)",
                    "body": "Official maintainer bounty $300 USD paid via Open Collective / Wise.",
                    "html_url": "https://github.com/org/repo/issues/102",
                    "repository_url": "https://api.github.com/repos/org/repo",
                    "created_at": now_iso,
                    "author_association": "OWNER",
                    "user": {"login": "maintainer"},
                    "labels": [{"name": "bounty"}],
                },
            ]
        }
        items = parse_github_usd_issues(payload, max_age_hours=72)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].author, "maintainer")

    def test_gig_filter_rejects_new_v6_vacancy_patterns(self) -> None:
        v = check_freelance_gig_only(
            title="[HIRING] Founding Technical Lead – AI Automation (Remote)",
            text="Join us to lead our automation roadmap.",
        )
        self.assertFalse(v.is_freelance_gig)
        self.assertTrue(v.is_fulltime_job)

    def test_freelance_kz_parser_skips_closed_orders(self) -> None:
        from kz_freelance_fetcher import parse_freelance_kz_listing

        sample_html = """
        <a href="/ru/jobs/project/bot-dlya-kafe/111">Нужен Telegram бот для кафе</a>
        <a href="/ru/jobs/project/bot-dlya-kafe/111">Сделать бота на Python, оплата 120 000 ₸</a>
        <a href="/ru/jobs/project/staryi-zakaz/222">Парсер сайта Заказ завершен Удалённо</a>
        """
        open_items = parse_freelance_kz_listing(sample_html)
        self.assertEqual(len(open_items), 1)
        self.assertEqual(open_items[0]["path"], "/ru/jobs/project/bot-dlya-kafe/111")

    def test_craigslist_spam_and_date_parser(self) -> None:
        from us_craigslist_gigs_fetcher import _CL_SPAM_TITLE_RE, _normalize_iso

        self.assertIsNotNone(_CL_SPAM_TITLE_RE.search("Get Paid Up to $600 to Test AI Tools | Remote Study"))
        self.assertIsNotNone(_CL_SPAM_TITLE_RE.search("New York Residents Wanted – Earn $10 for Website Feedback"))
        self.assertIsNone(_CL_SPAM_TITLE_RE.search("Need Python Telegram Bot & Web Scraper ($300 fixed)"))
        self.assertEqual(_normalize_iso("2027-01-01T00:05:23-0500"), "2027-01-01T05:05:23Z")


if __name__ == "__main__":
    unittest.main()
