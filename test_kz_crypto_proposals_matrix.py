"""Matrix tests for proposal_generator across all 10 dev niches and payment rails."""

from __future__ import annotations

import re
import unittest

from contracts import (
    Lead,
    SOURCE_GITHUB,
    SOURCE_SUPERTEAM,
    SOURCE_TELEGRAM,
)
from proposal_generator import (
    MAX_DETAILED_BID_LEN,
    MAX_GITHUB_CLAIM_LEN,
    MAX_SHORT_DM_LEN,
    ProposalPack,
    format_proposal_pack_html,
    generate_proposal_pack,
)

_BANNED_TERMS: tuple[str, ...] = (
    "ИП",
    "ТОО",
    "НДС",
    "ЭСФ",
    "АВР",
    "договор ГПХ",
    "Я высококвалифицированный",
)

_BANNED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (
        term,
        re.compile(
            rf"(?<![\wа-яёА-ЯЁ]){re.escape(term)}(?![\wа-яёА-ЯЁ])",
            re.IGNORECASE,
        ),
    )
    for term in _BANNED_TERMS
)

_KZT_RE = re.compile(r"(?:kaspi|kzt|тенге|каспи)", re.IGNORECASE)
_CRYPTO_RE = re.compile(r"(?:crypto|крипто|usdc|usdt|ton)", re.IGNORECASE)

# All 10 target dev niches with carefully isolated RU (KZT) and EN (crypto) fixtures.
_NICHE_CASES: tuple[dict[str, object], ...] = (
    {
        "niche": "telegram_bot",
        "ru_title": "Разработка Telegram-бота на aiogram",
        "ru_text": (
            "Нужен телеграм-бот на aiogram с меню, приёмом заявок и уведомлениями админу. "
            "Оплата на Kaspi в тенге по этапам."
        ),
        "en_title": "Build Telegram bot command router",
        "en_text": (
            "Need a python-telegram-bot / aiogram handler flow with persistent state and tests. "
            "Bounty paid in USDC."
        ),
        "stack": ["Python", "aiogram", "SQLite"],
    },
    {
        "niche": "parser_scraper",
        "ru_title": "Парсер каталога товаров",
        "ru_text": (
            "Требуется написать парсер сайта с пагинацией и выгрузкой в CSV через Playwright. "
            "Оплата напрямую на Kaspi/KZT."
        ),
        "en_title": "Reliable Playwright web scraper",
        "en_text": (
            "Implement a web scraping pipeline with Playwright retries and clean JSON export. "
            "Paid bounty in USDC."
        ),
        "stack": ["Python", "Playwright", "CSV"],
    },
    {
        "niche": "backend_api",
        "ru_title": "Доработка REST API на FastAPI",
        "ru_text": (
            "Нужен бэкенд разработчик для доработки эндпоинтов FastAPI и PostgreSQL. "
            "Оплата на карту Kaspi в тенге."
        ),
        "en_title": "FastAPI backend service endpoint",
        "en_text": (
            "Build a validated FastAPI REST API endpoint backed by PostgreSQL migrations. "
            "Reward in USDC."
        ),
        "stack": ["FastAPI", "PostgreSQL", "Python"],
    },
    {
        "niche": "appsec_audit",
        "ru_title": "Аудит безопасности веб-сервиса",
        "ru_text": (
            "Требуется пентест и аудит безопасности API с отчётом по OWASP и рекомендациями. "
            "Оплата в тенге на Kaspi."
        ),
        "en_title": "Focused AppSec security audit",
        "en_text": (
            "Run a focused security audit covering auth and OWASP vulnerabilities with PoCs. "
            "Paid bounty in USDC."
        ),
        "stack": ["AppSec", "OWASP", "Python"],
    },
    {
        "niche": "ai_agent",
        "ru_title": "ИИ-агент для базы знаний",
        "ru_text": (
            "Нужно собрать ИИ-агента с RAG на базе LLM и структурированным JSON-ответом. "
            "Оплата Kaspi/KZT."
        ),
        "en_title": "Build RAG AI agent pipeline",
        "en_text": (
            "Ship an AI agent using LangChain and RAG with strict JSON schema output. "
            "Reward paid in USDC."
        ),
        "stack": ["Python", "LangChain", "LLM"],
    },
    {
        "niche": "automation_n8n",
        "ru_title": "Автоматизация заявок через n8n",
        "ru_text": (
            "Нужна настройка n8n для автоматизации передачи лидов в AmoCRM и оповещений. "
            "Оплата на Kaspi в тенге."
        ),
        "en_title": "n8n workflow automation setup",
        "en_text": (
            "Create an n8n workflow automation connecting webhooks and CRM alerts with retries. "
            "Paid bounty in USDC."
        ),
        "stack": ["n8n", "Zapier", "Webhooks"],
    },
    {
        "niche": "mini_app",
        "ru_title": "Telegram Mini App для бронирования",
        "ru_text": (
            "Требуется сделать мини-апп в Telegram с экранами выбора слотов и проверкой initData. "
            "Оплата Kaspi/KZT."
        ),
        "en_title": "Telegram Mini App booking UI",
        "en_text": (
            "Build a Telegram Mini App (TMA) frontend with server-side initData verification. "
            "Bounty paid in USDC."
        ),
        "stack": ["TypeScript", "React", "TMA"],
    },
    {
        "niche": "android_mobile",
        "ru_title": "Разработка Android-приложения на Kotlin",
        "ru_text": (
            "Нужно реализовать экраны Android приложения на Kotlin и Jetpack Compose со сборкой APK. "
            "Оплата в тенге на Kaspi."
        ),
        "en_title": "Android Jetpack Compose feature",
        "en_text": (
            "Implement an Android mobile app screen in Kotlin and Jetpack Compose with unit tests. "
            "Paid in USDC."
        ),
        "stack": ["Kotlin", "Android", "Compose"],
    },
    {
        "niche": "web3_crypto",
        "ru_title": "Интеграция смарт-контракта Solana",
        "ru_text": (
            "Нужно подключить кошелёк и смарт-контракт на Solana для DeFi-интерфейса. "
            "Оплата напрямую на Kaspi/KZT."
        ),
        "en_title": "Solana Web3 smart contract client",
        "en_text": (
            "Implement Web3 smart contract calls and wallet signing for a Solana DeFi flow. "
            "Bounty in USDC."
        ),
        "stack": ["Solana", "Rust", "Web3"],
    },
    {
        "niche": "cli_tool",
        "ru_title": "Консольная утилита на Go",
        "ru_text": (
            "Требуется быстрая CLI-утилита с флагами, конфигом и понятными кодами возврата. "
            "Оплата на Kaspi в тенге."
        ),
        "en_title": "Cross-platform Go CLI tool",
        "en_text": (
            "Build a command-line CLI tool with clean flags, stderr handling, and exit codes. "
            "Paid bounty in USDC."
        ),
        "stack": ["Go", "CLI"],
    },
)


class TestKZCryptoProposalsMatrix(unittest.TestCase):
    """Verify proposal packs across all 10 dev niches and KZT/Crypto payment rails."""

    def _assert_pack_invariants(self, pack: ProposalPack, *, expected_niche: str, expected_lang: str) -> None:
        self.assertEqual(pack.niche, expected_niche)
        self.assertEqual(pack.language, expected_lang)

        self.assertTrue(pack.short_dm.strip(), "short_dm must be non-empty")
        self.assertLessEqual(
            len(pack.short_dm),
            MAX_SHORT_DM_LEN,
            f"short_dm exceeded {MAX_SHORT_DM_LEN} chars: {len(pack.short_dm)}",
        )
        self.assertTrue(pack.detailed_bid.strip(), "detailed_bid must be non-empty")
        self.assertLessEqual(
            len(pack.detailed_bid),
            MAX_DETAILED_BID_LEN,
            f"detailed_bid exceeded {MAX_DETAILED_BID_LEN} chars: {len(pack.detailed_bid)}",
        )
        self.assertTrue(pack.github_claim.strip(), "github_claim must be non-empty")
        self.assertLessEqual(
            len(pack.github_claim),
            MAX_GITHUB_CLAIM_LEN,
            f"github_claim exceeded {MAX_GITHUB_CLAIM_LEN} chars: {len(pack.github_claim)}",
        )

        fields = {
            "short_dm": pack.short_dm,
            "detailed_bid": pack.detailed_bid,
            "github_claim": pack.github_claim,
            "payment_hook": pack.payment_hook,
        }
        for field_name, content in fields.items():
            for term, pattern in _BANNED_PATTERNS:
                self.assertIsNone(
                    pattern.search(content),
                    f"Banned term {term!r} found in {field_name} for {expected_niche}: {content!r}",
                )

    def test_all_10_niches_kzt_kaspi_telegram_ru(self) -> None:
        self.assertEqual(len(_NICHE_CASES), 10)
        for idx, case in enumerate(_NICHE_CASES, start=1):
            niche = str(case["niche"])
            with self.subTest(niche=niche, payment="kzt_kaspi"):
                lead = Lead(
                    chat_id="itmankz",
                    message_id=1000 + idx,
                    source_type=SOURCE_TELEGRAM,
                    title=str(case["ru_title"]),
                    text=str(case["ru_text"]),
                    stack=list(case["stack"]),  # type: ignore[arg-type]
                    is_kzt_payment=True,
                    payment_methods=["kaspi", "kzt"],
                    language="ru",
                )
                pack = generate_proposal_pack(lead)
                self._assert_pack_invariants(pack, expected_niche=niche, expected_lang="ru")
                self.assertRegex(pack.payment_hook, _KZT_RE)
                self.assertRegex(pack.short_dm, _KZT_RE)
                self.assertRegex(pack.detailed_bid, _KZT_RE)

    def test_all_10_niches_github_usdc_en(self) -> None:
        for idx, case in enumerate(_NICHE_CASES, start=1):
            niche = str(case["niche"])
            with self.subTest(niche=niche, source="github", payment="usdc"):
                lead = Lead(
                    chat_id="github:org/repo",
                    message_id=2000 + idx,
                    source_type=SOURCE_GITHUB,
                    source_key="org/repo",
                    title=str(case["en_title"]),
                    text=str(case["en_text"]),
                    stack=list(case["stack"]),  # type: ignore[arg-type]
                    is_crypto_payment=True,
                    payment_methods=["usdc"],
                )
                pack = generate_proposal_pack(lead)
                self._assert_pack_invariants(pack, expected_niche=niche, expected_lang="en")
                self.assertRegex(pack.payment_hook, _CRYPTO_RE)
                self.assertRegex(pack.short_dm, _CRYPTO_RE)
                self.assertRegex(pack.detailed_bid, _CRYPTO_RE)
                self.assertRegex(pack.github_claim, _CRYPTO_RE)

    def test_all_10_niches_superteam_usdc_ton_en(self) -> None:
        for idx, case in enumerate(_NICHE_CASES, start=1):
            niche = str(case["niche"])
            with self.subTest(niche=niche, source="superteam", payment="usdc_ton"):
                lead = Lead(
                    chat_id="superteam:bounty",
                    message_id=3000 + idx,
                    source_type=SOURCE_SUPERTEAM,
                    source_key="bounty",
                    title=str(case["en_title"]),
                    text=f"{case['en_text']} Payment in USDC or TON.",
                    stack=list(case["stack"]),  # type: ignore[arg-type]
                    is_crypto_payment=True,
                    payment_methods=["usdc", "ton"],
                )
                pack = generate_proposal_pack(lead)
                self._assert_pack_invariants(pack, expected_niche=niche, expected_lang="en")
                self.assertRegex(pack.payment_hook, _CRYPTO_RE)
                self.assertRegex(pack.detailed_bid, _CRYPTO_RE)
                self.assertRegex(pack.github_claim, _CRYPTO_RE)

    def test_all_10_niches_telegram_crypto_usdt_ton_ru(self) -> None:
        for idx, case in enumerate(_NICHE_CASES, start=1):
            niche = str(case["niche"])
            with self.subTest(niche=niche, source="telegram", payment="usdt_ton"):
                ru_text = str(case["ru_text"]).replace("Kaspi/KZT", "USDT и TON").replace(
                    "на Kaspi в тенге", "в USDT/TON"
                ).replace("на карту Kaspi в тенге", "в USDT/TON").replace(
                    "в тенге на Kaspi", "в USDT/TON"
                )
                lead = Lead(
                    chat_id="web3hiring",
                    message_id=4000 + idx,
                    source_type=SOURCE_TELEGRAM,
                    title=str(case["ru_title"]),
                    text=ru_text,
                    stack=list(case["stack"]),  # type: ignore[arg-type]
                    is_crypto_payment=True,
                    payment_methods=["usdt", "ton"],
                    language="ru",
                )
                pack = generate_proposal_pack(lead)
                self._assert_pack_invariants(pack, expected_niche=niche, expected_lang="ru")
                self.assertRegex(pack.payment_hook, _CRYPTO_RE)
                self.assertRegex(pack.detailed_bid, _CRYPTO_RE)

    def test_length_caps_under_extreme_title_and_stack(self) -> None:
        long_title = "Very long bounty issue title " * 12
        long_stack = ["Python", "FastAPI", "PostgreSQL", "Redis", "Docker", "Kubernetes"]
        lead = Lead(
            chat_id="github:org/huge-repo",
            message_id=9999,
            source_type=SOURCE_GITHUB,
            source_key="org/huge-repo",
            title=long_title,
            text=f"{long_title} REST API bounty paid in USDC/USDT/TON.",
            stack=long_stack,
            is_crypto_payment=True,
            payment_methods=["usdc", "usdt", "ton"],
        )
        pack = generate_proposal_pack(lead)
        self._assert_pack_invariants(pack, expected_niche="backend_api", expected_lang="en")
        self.assertRegex(pack.payment_hook, _CRYPTO_RE)

    def test_format_proposal_pack_html_contains_no_banned_terms(self) -> None:
        lead = Lead(
            chat_id="itmankz",
            message_id=5001,
            source_type=SOURCE_TELEGRAM,
            title="Нужен Telegram-бот на aiogram",
            text="Сделать телеграм-бота для заявок, оплата на Kaspi/KZT.",
            stack=["Python", "aiogram"],
            is_kzt_payment=True,
            payment_methods=["kaspi", "kzt"],
            language="ru",
        )
        pack = generate_proposal_pack(lead)
        rendered = format_proposal_pack_html(pack)
        self.assertIn("<pre>", rendered)
        self.assertIn("telegram_bot", rendered)
        self.assertIn("RU", rendered)
        for term, pattern in _BANNED_PATTERNS:
            self.assertIsNone(pattern.search(rendered), f"Banned term {term!r} found in HTML output")


if __name__ == "__main__":
    unittest.main()
