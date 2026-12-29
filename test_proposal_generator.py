"""Unit tests for proposal_generator.py."""

from __future__ import annotations

import re
import unittest

from contracts import (
    SOURCE_GITHUB,
    SOURCE_SUPERTEAM,
    SOURCE_TELEGRAM,
    Lead,
)
from proposal_generator import (
    ProposalPack,
    format_proposal_pack_html,
    generate_proposal_pack,
)


class TestProposalGenerator(unittest.TestCase):
    """Tests for multi-format freelance proposal generation and HTML formatting."""

    def test_kzt_telegram_bot_lead_generates_russian_proposals(self) -> None:
        lead = Lead(
            chat_id="itmankz",
            message_id=101,
            source_type=SOURCE_TELEGRAM,
            title="Нужен Telegram бот на aiogram для магазина",
            text=(
                "Нужен телеграм-бот на Python (aiogram 3) для приема заказов и "
                "интеграции с CRM. Оплата на Kaspi или в тенге (KZT), бюджет 150 000 тг."
            ),
            budget="150 000 тг",
            stack=["Python", "aiogram"],
            is_kzt_payment=True,
            payment_methods=["kzt", "kaspi"],
            language="ru",
            relevance_score=90,
        )

        pack = generate_proposal_pack(lead)

        self.assertIsInstance(pack, ProposalPack)
        self.assertEqual(pack.language, "ru")
        self.assertTrue(pack.short_dm.strip())
        self.assertLessEqual(len(pack.short_dm), 235)
        self.assertTrue(pack.detailed_bid.strip())
        self.assertTrue(pack.niche.strip())

        combined_ru = f"{pack.short_dm}\n{pack.detailed_bid}\n{pack.payment_hook}".lower()
        self.assertTrue(
            any(
                kw in combined_ru
                for kw in ("kaspi", "каспи", "kzt", "тенге", "перевод", "напрямую", "карт")
            ),
            f"Expected Kaspi/KZT or direct transfer mention in: {combined_ru!r}",
        )

        all_text = (
            f"{pack.short_dm}\n{pack.detailed_bid}\n"
            f"{pack.github_claim}\n{pack.payment_hook}"
        )
        self.assertIsNone(
            re.search(r"(?<![\wа-яё])(?:ип|тоо|ндс)(?![\wа-яё])", all_text, re.IGNORECASE),
            f"Proposal must never mention ИП/ТОО/НДС, got: {all_text!r}",
        )

    def test_github_and_superteam_usdc_bounty_generates_english_proposals(self) -> None:
        leads = [
            Lead(
                chat_id="github:org/repo",
                message_id=202,
                source_type=SOURCE_GITHUB,
                source_key="org/repo",
                title="[Bounty $400 USDC] Build CLI & FastAPI webhook verifier",
                text=(
                    "Open bounty: implement FastAPI webhook signature verification "
                    "and CLI test runner in Python. Reward: 400 USDC on Base. "
                    "No KYC required, submit PR with technical plan."
                ),
                budget="$400 USDC",
                budget_usd=400.0,
                stack=["Python", "FastAPI"],
                is_crypto_payment=True,
                payment_methods=["usdc", "base"],
                language="en",
                relevance_score=92,
            ),
            Lead(
                chat_id="superteam:bounty",
                message_id=303,
                source_type=SOURCE_SUPERTEAM,
                source_key="bounty",
                title="Solana AI Agent Bounty - 500 USDC",
                text=(
                    "Build an autonomous Solana portfolio alert agent in Python. "
                    "Paid 500 USDC directly to wallet, no KYC."
                ),
                budget="500 USDC",
                budget_usd=500.0,
                stack=["Python", "Solana"],
                is_crypto_payment=True,
                payment_methods=["usdc", "sol"],
                language="en",
                relevance_score=90,
            ),
        ]

        for lead in leads:
            with self.subTest(source_type=lead.source_type):
                pack = generate_proposal_pack(lead)

                self.assertIsInstance(pack, ProposalPack)
                self.assertEqual(pack.language, "en")
                self.assertTrue(pack.short_dm.strip())
                self.assertLessEqual(len(pack.short_dm), 235)
                self.assertTrue(pack.detailed_bid.strip())
                self.assertTrue(pack.github_claim.strip())
                self.assertGreater(len(pack.github_claim.strip()), 20)

                claim_low = pack.github_claim.lower()
                self.assertTrue(
                    any(
                        kw in claim_low
                        for kw in (
                            "plan",
                            "pr",
                            "test",
                            "implement",
                            "step",
                            "deliver",
                            "approach",
                            "architecture",
                            "milestone",
                            "1.",
                        )
                    ),
                    f"Expected technical plan in github_claim, got: {pack.github_claim!r}",
                )

                combined_en = (
                    f"{pack.short_dm}\n{pack.detailed_bid}\n"
                    f"{pack.github_claim}\n{pack.payment_hook}"
                ).lower()
                self.assertTrue(
                    any(
                        kw in combined_en
                        for kw in (
                            "crypto",
                            "usdc",
                            "usdt",
                            "no-kyc",
                            "no kyc",
                            "without kyc",
                            "wallet",
                            "clean",
                            "direct",
                        )
                    ),
                    f"Expected crypto/no-KYC/clean delivery mention in: {combined_en!r}",
                )

    def test_format_proposal_pack_html_escapes_script_and_wraps_pre(self) -> None:
        xss_lead = Lead(
            chat_id="itmankz",
            message_id=404,
            source_type=SOURCE_TELEGRAM,
            title="<script>alert('xss_title')</script> Telegram Bot",
            text="<script>alert('xss_body')</script> Нужен бот на Python, оплата Kaspi",
            stack=["Python", "<script>alert(1)</script>"],
            is_kzt_payment=True,
            payment_methods=["kaspi"],
            language="ru",
            relevance_score=85,
        )
        generated_pack = generate_proposal_pack(xss_lead)
        generated_html = format_proposal_pack_html(generated_pack)

        self.assertNotIn("<script>", generated_html.lower())
        self.assertNotIn("</script>", generated_html.lower())
        self.assertIn("<pre>", generated_html.lower())
        self.assertIn("</pre>", generated_html.lower())

        injected_pack = ProposalPack(
            short_dm="Hello <script>alert('dm')</script>",
            detailed_bid="Bid <script>alert('bid')</script>",
            github_claim="Claim <script>alert('gh')</script>",
            language="en",
            niche="telegram_bot<script>alert('niche')</script>",
            payment_hook="USDC <script>alert('pay')</script>",
        )
        escaped_html = format_proposal_pack_html(injected_pack)

        self.assertNotIn("<script>", escaped_html.lower())
        self.assertNotIn("</script>", escaped_html.lower())
        self.assertIn("&lt;script&gt;", escaped_html.lower())
        self.assertIn("<pre>", escaped_html.lower())
        self.assertIn("</pre>", escaped_html.lower())


if __name__ == "__main__":
    unittest.main()
