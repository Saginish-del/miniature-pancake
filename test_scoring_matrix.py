"""Matrix unit tests for scoring.py lead analysis, payment policies, and draft replies."""

from __future__ import annotations

import re
import unittest

from contracts import (
    Lead,
    PostFilterResult,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_SUPERTEAM,
    SOURCE_TELEGRAM,
    SOURCE_TG_WEB,
)
from scoring import (
    CONTACT_FALLBACK,
    MAX_DRAFT_REPLY_CHARS,
    NOT_SPECIFIED,
    analyze_lead_text,
    apply_filter_result_to_lead,
    build_fallback_draft_reply,
    compute_relevance_score,
    detect_crypto_payment,
    detect_kzt_payment,
    detect_lead_language,
    enrich_lead,
    extract_budget_from_text,
    extract_budget_usd,
    extract_contact_from_text,
    extract_stack_from_text,
)

_CYRILLIC_RE = re.compile(r"[а-яА-ЯёЁ]")
_LATIN_RE = re.compile(r"[a-zA-Z]")


class TestPaymentAndScoreMatrix(unittest.TestCase):
    """Verify KZT/Kaspi, crypto no-KYC, and legal paperwork scoring rules."""

    def test_kzt_kaspi_order_gets_flag_and_higher_score_than_generic_fiat(self) -> None:
        generic_text = (
            "Нужен Python скрипт для автоматизации отчетов. "
            "Оплата на карту. Писать @client_dev"
        )
        kzt_text = (
            "Нужен Python скрипт для автоматизации отчетов. "
            "Оплата в тенге на Kaspi. Писать @client_dev"
        )

        generic = analyze_lead_text(generic_text, source_type=SOURCE_TELEGRAM)
        kzt = analyze_lead_text(kzt_text, source_type=SOURCE_TELEGRAM)

        self.assertFalse(generic.is_kzt_payment)
        self.assertTrue(kzt.is_kzt_payment)
        self.assertIn("kzt", kzt.payment_methods)
        self.assertIn("kaspi", kzt.payment_methods)
        self.assertFalse(kzt.requires_legal_docs)
        self.assertGreater(kzt.relevance_score, generic.relevance_score)
        self.assertEqual(kzt.relevance_score, min(100, generic.relevance_score + 15))

    def test_kzt_detection_ignores_bare_tg_telegram_shorthand(self) -> None:
        self.assertFalse(detect_kzt_payment("Нужен бот, пишите в тг @some_user"))
        self.assertTrue(detect_kzt_payment("Бюджет 150000 тг, оплата на Kaspi"))

    def test_crypto_usdt_usdc_no_kyc_gets_flag_and_score_boost(self) -> None:
        generic_text = (
            "Need a Python scraper for product listings. "
            "Paid via card. DM me."
        )
        crypto_text = (
            "Need a Python scraper for product listings. "
            "Paying in USDT / USDC, no KYC. DM me."
        )

        generic = analyze_lead_text(generic_text, source_type=SOURCE_REDDIT)
        crypto = analyze_lead_text(crypto_text, source_type=SOURCE_REDDIT)

        self.assertFalse(generic.is_crypto_payment)
        self.assertTrue(crypto.is_crypto_payment)
        self.assertIn("usdt", crypto.payment_methods)
        self.assertIn("usdc", crypto.payment_methods)
        self.assertFalse(crypto.requires_legal_docs)
        self.assertGreater(crypto.relevance_score, generic.relevance_score)
        self.assertEqual(crypto.relevance_score, min(100, generic.relevance_score + 12))

    def test_legal_docs_orders_are_zeroed_out(self) -> None:
        cases = [
            "Нужен Python разработчик для Telegram бота. Оплата по договору на ИП.",
            "Ищем бэкенд на FastAPI. Работаем только с ТОО, оплата по безналу.",
            "Требуется автоматизация на Python. Нужен ЭСФ и акт выполненных работ.",
            "Разработка парсера. Оформление по договору оказания услуг.",
            "Need a Python API developer. KYC required before payment.",
        ]
        for text in cases:
            with self.subTest(text=text):
                analysis = analyze_lead_text(text, source_type=SOURCE_TELEGRAM)
                self.assertTrue(analysis.requires_legal_docs)
                self.assertTrue(analysis.legal_docs_reason)
                self.assertEqual(analysis.relevance_score, 0)

    def test_negated_legal_docs_not_blocked(self) -> None:
        text = (
            "Нужен Python бот для Telegram. "
            "Без ИП, ТОО и договора, оплата на Kaspi."
        )
        analysis = analyze_lead_text(text, source_type=SOURCE_TELEGRAM)
        self.assertFalse(analysis.requires_legal_docs)
        self.assertTrue(analysis.is_kzt_payment)
        self.assertGreater(analysis.relevance_score, 0)

    def test_crypto_source_key_adds_crypto_flag(self) -> None:
        is_crypto, methods = detect_crypto_payment(
            "Build a Python CLI tool", source_key="jobs4bitcoins"
        )
        self.assertTrue(is_crypto)
        self.assertIn("btc", methods)


class TestEnrichAndApplyFilter(unittest.TestCase):
    """Verify enrich_lead and apply_filter_result_to_lead state updates."""

    def test_enrich_lead_kzt_tg_web(self) -> None:
        lead = Lead(
            chat_id="kzfreelance",
            message_id=101,
            text=(
                "Нужен Telegram бот на Python (aiogram). "
                "Бюджет 150000 тг, оплата на Kaspi. Писать @kz_client"
            ),
            source_type=SOURCE_TG_WEB,
            source_key="kzfreelance",
        )
        enriched = enrich_lead(lead)

        self.assertTrue(enriched.is_kzt_payment)
        self.assertIn("kaspi", enriched.payment_methods)
        self.assertIn("kzt", enriched.payment_methods)
        self.assertEqual(enriched.language, "ru")
        self.assertEqual(enriched.contact, "@kz_client")
        self.assertIn("python", enriched.stack)
        self.assertIn("aiogram", enriched.stack)
        self.assertEqual(enriched.budget_usd, 300.0)
        self.assertGreater(enriched.relevance_score, 0)

    def test_enrich_lead_legal_docs_sets_score_zero(self) -> None:
        lead = Lead(
            chat_id="it_zakazy",
            message_id=202,
            text="Нужен Python разработчик. Оплата только через ИП/ТОО по договору и ЭСФ.",
            source_type=SOURCE_TELEGRAM,
        )
        enriched = enrich_lead(lead)
        self.assertEqual(enriched.relevance_score, 0)

    def test_apply_filter_result_merges_fields_and_clamps_reply(self) -> None:
        lead = Lead(
            chat_id="python_jobs",
            message_id=303,
            text="Need Python FastAPI backend. Paying 200 USDT.",
            source_type=SOURCE_TELEGRAM,
            stack=["python"],
            contact="@python_jobs",
        )
        long_reply = "Hi! " + ("experienced Python FastAPI developer ready to start " * 8)
        result = PostFilterResult(
            is_order=True,
            relevance_score=88,
            title="Python FastAPI Backend",
            budget="200 USDT",
            stack=["Python", "fastapi", "docker"],
            category="backend",
            contact="@python_jobs",
            reason="Strong stack match and crypto payment",
            is_crypto_payment=True,
            payment_methods=["usdt"],
            budget_usd=200.0,
            draft_reply=long_reply,
            language="en",
        )

        updated = apply_filter_result_to_lead(lead, result)

        self.assertEqual(updated.relevance_score, 88)
        self.assertEqual(updated.title, "Python FastAPI Backend")
        self.assertEqual(updated.category, "backend")
        self.assertEqual(updated.budget, "200 USDT")
        self.assertEqual(updated.budget_usd, 200.0)
        self.assertTrue(updated.is_crypto_payment)
        self.assertIn("usdt", updated.payment_methods)
        self.assertEqual(updated.stack, ["python", "fastapi", "docker"])
        self.assertEqual(updated.language, "en")
        self.assertEqual(updated.contact, CONTACT_FALLBACK)
        self.assertLessEqual(len(updated.draft_reply), MAX_DRAFT_REPLY_CHARS)


class TestFallbackDraftReplies(unittest.TestCase):
    """Verify bilingual fallback draft replies by source type and length limit."""

    def test_superteam_reply_is_english_mentions_crypto_or_delivery_and_fits_limit(self) -> None:
        lead = Lead(
            chat_id="superteam",
            message_id=401,
            text="Build a Solana CLI monitoring tool. Reward: 1000 USDC.",
            source_type=SOURCE_SUPERTEAM,
            source_key="superteam",
            stack=["python", "cli"],
            is_crypto_payment=True,
            payment_methods=["usdc", "sol"],
            language="en",
        )
        reply = build_fallback_draft_reply(lead)

        self.assertTrue(reply)
        self.assertLessEqual(len(reply), 260)
        self.assertLessEqual(len(reply), MAX_DRAFT_REPLY_CHARS)
        self.assertTrue(_LATIN_RE.search(reply))
        self.assertFalse(_CYRILLIC_RE.search(reply))
        low = reply.lower()
        self.assertTrue(
            any(
                token in low
                for token in ("deliver", "build", "submit", "usdt", "usdc", "ton", "crypto", "web3")
            ),
            msg=f"Expected delivery/crypto reference in Superteam reply, got: {reply!r}",
        )

    def test_tg_web_russian_kzt_reply_mentions_kaspi_or_kzt(self) -> None:
        lead = Lead(
            chat_id="kzfreelance",
            message_id=402,
            text="Нужен Telegram-бот на aiogram для приема заявок. Оплата на Kaspi в тенге.",
            source_type=SOURCE_TG_WEB,
            source_key="kzfreelance",
            stack=["python", "aiogram", "telegram-bot"],
            is_kzt_payment=True,
            payment_methods=["kzt", "kaspi"],
            language="ru",
        )
        reply = build_fallback_draft_reply(lead)

        self.assertTrue(reply)
        self.assertLessEqual(len(reply), 260)
        self.assertLessEqual(len(reply), MAX_DRAFT_REPLY_CHARS)
        self.assertTrue(_CYRILLIC_RE.search(reply))
        low = reply.lower()
        self.assertTrue(
            any(token in low for token in ("kaspi", "kzt", "тенге")),
            msg=f"Expected Kaspi/KZT reference in RU reply, got: {reply!r}",
        )

    def test_tg_web_russian_crypto_reply_mentions_crypto(self) -> None:
        lead = Lead(
            chat_id="web3hiring",
            message_id=403,
            text="Нужен парсер маркетплейса на Python. Оплата в USDT без лишней бюрократии.",
            source_type=SOURCE_TG_WEB,
            source_key="web3hiring",
            stack=["python", "parser"],
            is_crypto_payment=True,
            payment_methods=["usdt"],
            language="ru",
        )
        reply = build_fallback_draft_reply(lead)

        self.assertTrue(reply)
        self.assertLessEqual(len(reply), 260)
        self.assertLessEqual(len(reply), MAX_DRAFT_REPLY_CHARS)
        self.assertTrue(_CYRILLIC_RE.search(reply))
        low = reply.lower()
        self.assertTrue(
            any(token in low for token in ("usdt", "ton", "крипт")),
            msg=f"Expected crypto reference in RU reply, got: {reply!r}",
        )

    def test_reply_length_always_bounded_across_sources(self) -> None:
        for source_type, text, lang in (
            (SOURCE_SUPERTEAM, "Build a full Rust/Python indexing pipeline for Solana", "en"),
            (SOURCE_GITHUB, "Implement async retry backoff in Go CLI client", "en"),
            (SOURCE_REDDIT, "[Hiring] Python automation bot for Discord and Telegram", "en"),
            (SOURCE_TG_WEB, "Нужна автоматизация на n8n + Python API с интеграцией CRM", "ru"),
            (SOURCE_TELEGRAM, "Нужен Android/Kotlin клиент с REST API и push уведомлениями", "ru"),
        ):
            with self.subTest(source_type=source_type):
                lead = Lead(
                    chat_id=f"{source_type}_chat",
                    message_id=500,
                    text=text,
                    source_type=source_type,
                    stack=["python", "automation", "api", "cli", "telegram-bot"],
                    is_crypto_payment=True,
                    language=lang,
                )
                reply = build_fallback_draft_reply(lead)
                self.assertLessEqual(len(reply), 260)
                self.assertLessEqual(len(reply), MAX_DRAFT_REPLY_CHARS)


class TestHelperExtractors(unittest.TestCase):
    """Verify supporting language, budget, stack, and contact helpers."""

    def test_detect_lead_language(self) -> None:
        self.assertEqual(detect_lead_language("Нужен бот", SOURCE_SUPERTEAM), "en")
        self.assertEqual(detect_lead_language("Нужен бот", SOURCE_GITHUB), "en")
        self.assertEqual(detect_lead_language("Need bot", SOURCE_TELEGRAM), "ru")
        self.assertEqual(detect_lead_language("Нужен Python бот", SOURCE_TG_WEB), "ru")
        self.assertEqual(detect_lead_language("Need Python scraper", SOURCE_TG_WEB), "en")

    def test_extract_budget_and_usd(self) -> None:
        self.assertEqual(extract_budget_from_text("Budget: $50-$120"), "$50-$120")
        self.assertEqual(extract_budget_from_text("No budget mentioned"), NOT_SPECIFIED)
        self.assertEqual(extract_budget_usd("Budget $15-$30/hr"), (30.0, True))
        self.assertEqual(extract_budget_usd("Reward: 250 USDT"), (250.0, False))

    def test_extract_stack_and_contact(self) -> None:
        stack = extract_stack_from_text("Нужен Telegram бот на Python (aiogram) + FastAPI")
        self.assertIn("python", stack)
        self.assertIn("aiogram", stack)
        self.assertIn("fastapi", stack)
        self.assertGreater(compute_relevance_score("", stack=stack), 60)

        contact = extract_contact_from_text(
            "Писать @channel_name или @real_client", chat_username="channel_name"
        )
        self.assertEqual(contact, "@real_client")


if __name__ == "__main__":
    unittest.main()
