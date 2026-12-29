"""Unit tests for digest_builder.py."""

from __future__ import annotations

import unittest

from contracts import (
    Lead,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_TELEGRAM,
)
from digest_builder import (
    DigestBuckets,
    build_digest_html,
    build_digest_markdown,
    partition_leads_for_digest,
)


def _make_lead(
    message_id: int,
    *,
    chat_id: str = "job_python",
    title: str = "Python task",
    text: str = "Нужен разработчик для Python проекта",
    budget: str = "не указан",
    relevance_score: int = 80,
    source_type: str = SOURCE_TELEGRAM,
    is_kzt_payment: bool = False,
    is_crypto_payment: bool = False,
    payment_methods: list[str] | None = None,
    language: str = "ru",
    msg_link: str = "",
    contact: str = "@client",
) -> Lead:
    return Lead(
        chat_id=chat_id,
        message_id=message_id,
        text=text,
        title=title,
        budget=budget,
        relevance_score=relevance_score,
        source_type=source_type,
        is_kzt_payment=is_kzt_payment,
        is_crypto_payment=is_crypto_payment,
        payment_methods=list(payment_methods or []),
        language=language,
        msg_link=msg_link or f"https://t.me/{chat_id}/{message_id}",
        contact=contact,
    )


class TestDigestBuilder(unittest.TestCase):
    def test_partition_leads_separates_buckets_and_sorts_by_score_desc(self) -> None:
        kzt_low = _make_lead(
            1,
            chat_id="kzfreelance",
            title="KZT Low",
            text="Нужен бот в Алматы, оплата на Kaspi 100 000 тг",
            budget="100 000 тг",
            relevance_score=76,
            is_kzt_payment=True,
            payment_methods=["kaspi", "kzt"],
            language="ru",
        )
        kzt_high = _make_lead(
            2,
            chat_id="itmankz",
            title="KZT High",
            text="Разработка CRM в Астане, оплата 400 000 тенге на Kaspi",
            budget="400 000 тенге",
            relevance_score=95,
            is_kzt_payment=True,
            payment_methods=["kaspi", "kzt"],
            language="ru",
        )
        crypto_low = _make_lead(
            3,
            chat_id="ton-society/grants-and-bounties",
            source_type=SOURCE_GITHUB,
            title="Crypto Low",
            text="Bounty issue: fix Python parser, reward 200 USDT",
            budget="200 USDT",
            relevance_score=78,
            is_crypto_payment=True,
            payment_methods=["usdt"],
            language="en",
        )
        crypto_high = _make_lead(
            4,
            chat_id="ton-society/grants-and-bounties",
            source_type=SOURCE_GITHUB,
            title="Crypto High",
            text="Bounty: build TON bot SDK, reward 1000 USDT",
            budget="1000 USDT",
            relevance_score=94,
            is_crypto_payment=True,
            payment_methods=["usdt", "ton"],
            language="en",
        )
        cis_low = _make_lead(
            5,
            chat_id="job_python",
            title="CIS Low",
            text="Требуется Python разработчик на FastAPI, бюджет 60 000 руб",
            budget="60 000 руб",
            relevance_score=75,
            language="ru",
        )
        cis_high = _make_lead(
            6,
            chat_id="freelancetaverna",
            title="CIS High",
            text="Нужен Go/Python бэкенд разработчик для интеграции API, 180 000 руб",
            budget="180 000 руб",
            relevance_score=90,
            language="ru",
        )
        global_low = _make_lead(
            7,
            chat_id="forhire",
            source_type=SOURCE_REDDIT,
            title="Global Low",
            text="[Hiring] Need a Django developer to fix REST endpoint, $300",
            budget="$300",
            relevance_score=77,
            language="en",
        )
        global_high = _make_lead(
            8,
            chat_id="forhire",
            source_type=SOURCE_REDDIT,
            title="Global High",
            text="[Hiring] Senior Python engineer for data pipeline, $1500",
            budget="$1500",
            relevance_score=92,
            language="en",
        )

        buckets = partition_leads_for_digest(
            [
                kzt_low,
                crypto_low,
                cis_low,
                global_low,
                kzt_high,
                crypto_high,
                cis_high,
                global_high,
            ],
            max_per_bucket=8,
        )

        self.assertIsInstance(buckets, DigestBuckets)
        self.assertEqual([l.title for l in buckets.kzt_leads], ["KZT High", "KZT Low"])
        self.assertEqual([l.title for l in buckets.crypto_leads], ["Crypto High", "Crypto Low"])
        self.assertEqual([l.title for l in buckets.cis_dev_leads], ["CIS High", "CIS Low"])
        self.assertEqual([l.title for l in buckets.global_dev_leads], ["Global High", "Global Low"])

    def test_partition_leads_respects_max_per_bucket(self) -> None:
        leads = [
            _make_lead(
                i,
                title=f"KZT {i}",
                text=f"Заказ в Алматы #{i}, оплата Kaspi",
                is_kzt_payment=True,
                relevance_score=50 + i,
            )
            for i in range(1, 12)
        ]
        buckets = partition_leads_for_digest(leads, max_per_bucket=3)
        self.assertEqual(len(buckets.kzt_leads), 3)
        self.assertEqual(
            [l.relevance_score for l in buckets.kzt_leads],
            [61, 60, 59],
        )

    def test_build_digest_html_headers_and_xss_escaping(self) -> None:
        kzt_lead = _make_lead(
            10,
            chat_id="kzfreelance",
            title="<script>alert('xss')</script> Бот для Алматы",
            text="Оплата 200 000 тг на Kaspi <b>urgent</b>",
            budget="200 000 тг",
            relevance_score=91,
            is_kzt_payment=True,
            payment_methods=["kaspi", "kzt"],
            language="ru",
        )
        crypto_lead = _make_lead(
            11,
            chat_id="ton-society/grants-and-bounties",
            source_type=SOURCE_GITHUB,
            title="Bounty <img src=x onerror=alert(1)>",
            text="Reward 500 USDT for Python CLI tool",
            budget="500 USDT",
            relevance_score=89,
            is_crypto_payment=True,
            payment_methods=["usdt"],
            language="en",
        )

        html_out = build_digest_html([kzt_lead, crypto_lead], title="Тестовый <script>Дайджест</script>")

        self.assertIn("Казахстан / KZT", html_out)
        self.assertIn("Крипто-баунти", html_out)
        self.assertNotIn("<script>", html_out)
        self.assertIn("&lt;script&gt;", html_out)
        self.assertLessEqual(len(html_out), 3900)

    def test_build_digest_html_enforces_max_chars_with_40_large_leads(self) -> None:
        leads: list[Lead] = []
        for i in range(40):
            long_title = f"Order #{i} " + ("VeryLongTitleSegment " * 12)
            long_text = f"Detailed description #{i} " + ("Python FastAPI Docker Kubernetes " * 25)
            if i % 4 == 0:
                leads.append(
                    _make_lead(
                        100 + i,
                        chat_id="kzfreelance",
                        title=long_title,
                        text=long_text + " Алматы Kaspi 300 000 тг",
                        budget="300 000 тг",
                        is_kzt_payment=True,
                        relevance_score=95 - (i % 20),
                    )
                )
            elif i % 4 == 1:
                leads.append(
                    _make_lead(
                        100 + i,
                        chat_id="ton-society/grants-and-bounties",
                        source_type=SOURCE_GITHUB,
                        title=long_title,
                        text=long_text + " 500 USDT bounty",
                        budget="500 USDT",
                        is_crypto_payment=True,
                        language="en",
                        relevance_score=94 - (i % 20),
                    )
                )
            elif i % 4 == 2:
                leads.append(
                    _make_lead(
                        100 + i,
                        chat_id="job_python",
                        title=long_title,
                        text=long_text + " 120 000 руб",
                        budget="120 000 руб",
                        language="ru",
                        relevance_score=90 - (i % 20),
                    )
                )
            else:
                leads.append(
                    _make_lead(
                        100 + i,
                        chat_id="forhire",
                        source_type=SOURCE_REDDIT,
                        title=long_title,
                        text=long_text + " $900",
                        budget="$900",
                        language="en",
                        relevance_score=88 - (i % 20),
                    )
                )

        for limit in (3900, 1200, 500):
            html_out = build_digest_html(leads, max_per_bucket=10, max_chars=limit)
            self.assertLessEqual(len(html_out), limit)
            self.assertTrue(len(html_out) > 0)

    def test_build_digest_markdown_sections_and_empty_leads(self) -> None:
        empty_md = build_digest_markdown([], title="Empty Digest")
        self.assertIsInstance(empty_md, str)
        self.assertTrue(len(empty_md.strip()) > 0)
        self.assertIn("Empty Digest", empty_md)

        leads = [
            _make_lead(
                201,
                chat_id="kzfreelance",
                title="KZ Backend Order",
                text="Нужен бэкенд в Алматы, оплата на Kaspi 250 000 тг",
                budget="250 000 тг",
                relevance_score=93,
                is_kzt_payment=True,
                language="ru",
            ),
            _make_lead(
                202,
                chat_id="ton-society/grants-and-bounties",
                source_type=SOURCE_GITHUB,
                title="Solana Bounty CLI",
                text="Bounty reward 400 USDC for CLI tool",
                budget="400 USDC",
                relevance_score=88,
                is_crypto_payment=True,
                payment_methods=["usdc"],
                language="en",
            ),
            _make_lead(
                203,
                chat_id="forhire",
                source_type=SOURCE_REDDIT,
                title="Global API Project",
                text="[Hiring] Python developer for FastAPI service, $800",
                budget="$800",
                relevance_score=84,
                language="en",
            ),
        ]

        md = build_digest_markdown(leads, title="TG-Scout Digest")
        self.assertIn("# TG-Scout Digest", md)
        self.assertIn("##", md)
        self.assertIn("KZ Backend Order", md)
        self.assertIn("Solana Bounty CLI", md)
        self.assertIn("Global API Project", md)


if __name__ == "__main__":
    unittest.main()
