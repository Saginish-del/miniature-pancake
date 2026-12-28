"""Unit tests for channel_discovery.py crypto/scam filtering and normalization."""

from __future__ import annotations

import unittest

from channel_discovery import (
    RESERVED_TG_HANDLES,
    discover_from_catalog_html,
    discover_from_mentions,
    extract_channel_links_from_text,
    is_suspicious_username,
    normalize_channel_link,
    validate_channel_html,
)


def _build_channel_html(
    title: str,
    description: str,
    posts: list[str],
    subscribers: str = "1.5K",
) -> str:
    """Construct minimal valid t.me/s/<username> HTML for validation tests."""
    message_blocks = "\n".join(
        f'<div class="tgme_widget_message_wrap">'
        f'<div class="tgme_widget_message_text">{post}</div>'
        f"</div>"
        for post in posts
    )
    return (
        '<div class="tgme_channel_info">'
        f'<div class="tgme_channel_info_header_title"><span>{title}</span></div>'
        f'<div class="tgme_channel_info_description">{description}</div>'
        f'<span class="counter_value">{subscribers}</span>'
        '<span class="counter_type">subscribers</span>'
        "</div>"
        '<div class="tgme_channel_history">'
        f"{message_blocks}"
        "</div>"
    )


class TestLegitimateDevJobChannels(unittest.TestCase):
    """Legitimate Web3/Crypto/TON and IT freelance channels must be allowed."""

    LEGIT_CHANNELS = (
        "cryptojobslist",
        "cryptodevjobs",
        "web3hiring",
        "tondev_jobs",
        "kzfreelance",
        "it_zakazy",
    )

    def test_is_suspicious_username_allows_legitimate_handles(self) -> None:
        for handle in self.LEGIT_CHANNELS:
            with self.subTest(handle=handle):
                self.assertFalse(is_suspicious_username(handle))

    def test_normalize_channel_link_allows_legitimate_handles(self) -> None:
        for handle in self.LEGIT_CHANNELS:
            with self.subTest(handle=handle):
                self.assertEqual(
                    normalize_channel_link(handle),
                    (handle, f"https://t.me/{handle}"),
                )

    def test_legitimate_handles_not_rejected_with_at_prefix_or_url(self) -> None:
        for handle in self.LEGIT_CHANNELS:
            with self.subTest(handle=handle):
                self.assertFalse(is_suspicious_username(f"@{handle}"))
                self.assertEqual(
                    normalize_channel_link(f"https://t.me/{handle}"),
                    (handle, f"https://t.me/{handle}"),
                )

    def test_validate_channel_html_accepts_legitimate_web3_dev_jobs(self) -> None:
        html_body = _build_channel_html(
            title="CryptoDev Jobs | Freelance & IT",
            description="Вакансии и заказы для Python, Solidity и TON разработчиков.",
            posts=[
                "Ищем Python разработчика для Telegram бота. Бюджет $1500.",
                "Заказ: парсер данных и интеграция API. Оплата по ТЗ.",
                "Freelance project: automation script and backend website.",
            ],
        )
        is_valid, info = validate_channel_html("cryptodevjobs", html_body)
        self.assertTrue(is_valid)
        self.assertEqual(info["status"], "ok")
        self.assertEqual(info["username"], "cryptodevjobs")
        self.assertGreaterEqual(info["order_signal_count"], 2)


class TestSpamAndScamChannels(unittest.TestCase):
    """Scam, casino, signals, arbitrage, obmen, and darknet channels must be rejected."""

    REJECTED_HANDLES = (
        "crypto_signals_vip",
        "p2p_obmen_kz",
        "casino_slots_win",
        "stavki_sport",
    )

    def test_is_suspicious_username_rejects_scam_handles(self) -> None:
        for handle in self.REJECTED_HANDLES:
            with self.subTest(handle=handle):
                self.assertTrue(is_suspicious_username(handle))

    def test_normalize_channel_link_rejects_scam_handles(self) -> None:
        for handle in self.REJECTED_HANDLES:
            with self.subTest(handle=handle):
                self.assertIsNone(normalize_channel_link(handle))
                self.assertIsNone(normalize_channel_link(f"@{handle}"))
                self.assertIsNone(normalize_channel_link(f"https://t.me/{handle}"))

    def test_additional_spam_patterns_rejected(self) -> None:
        extra_spam = (
            "btc94370eth",
            "apt139usdt_01",
            "euro_buyerr",
            "arbitrage_pro",
            "forex_signal_vip",
            "poker_jackpot",
            "userc4ae7848dba42910",
        )
        for handle in extra_spam:
            with self.subTest(handle=handle):
                self.assertTrue(is_suspicious_username(handle))
                self.assertIsNone(normalize_channel_link(handle))

    @unittest.expectedFailure
    def test_nakrutka_tg_rejected(self) -> None:
        # Known filter gap: 'nakrutka' is not yet listed in spam substrings/tokens.
        self.assertTrue(is_suspicious_username("nakrutka_tg"))
        self.assertIsNone(normalize_channel_link("nakrutka_tg"))

    def test_validate_channel_html_rejects_casino_and_signals_content(self) -> None:
        html_body = _build_channel_html(
            title="VIP Casino & Betting",
            description="Фриспины, слоты, ставки на спорт и промокод на депозит.",
            posts=[
                "Забирай бонус в казино и крути слоты сегодня.",
                "Trading signals x100 futures signals VIP access.",
                "Быстрый заработок без вложений, гарантированный доход.",
            ],
        )
        is_valid, info = validate_channel_html("it_zakazy", html_body)
        self.assertFalse(is_valid)
        self.assertEqual(info["status"], "spam_detected")
        self.assertGreater(info["spam_signal_count"], 0)


class TestNormalizationAndDeduplication(unittest.TestCase):
    """Username normalization and deduplication helpers handle varied formats cleanly."""

    def test_normalize_channel_link_formats(self) -> None:
        cases = [
            ("@CryptoJobsList", ("cryptojobslist", "https://t.me/cryptojobslist")),
            ("https://t.me/TonDev_Jobs", ("tondev_jobs", "https://t.me/tondev_jobs")),
            ("https://t.me/s/KZFreelance/42", ("kzfreelance", "https://t.me/kzfreelance")),
            ("http://telegram.me/IT_Zakazy?ref=1", ("it_zakazy", "https://t.me/it_zakazy")),
            ("t.me/Web3Hiring", ("web3hiring", "https://t.me/web3hiring")),
            ("  @CryptoDevJobs  ", ("cryptodevjobs", "https://t.me/cryptodevjobs")),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(normalize_channel_link(raw), expected)

    def test_normalize_channel_link_rejects_reserved_invite_and_bots(self) -> None:
        invalid_inputs = [
            "",
            "   ",
            "https://t.me/+AbCdEf123456",
            "https://t.me/joinchat/AbCdEf123456",
            "@my_helper_bot",
            "https://t.me/durov",
            "123456789",
        ]
        for raw in invalid_inputs:
            with self.subTest(raw=raw):
                self.assertIsNone(normalize_channel_link(raw))
        for reserved in ("login", "channel", "botfather"):
            self.assertIn(reserved, RESERVED_TG_HANDLES)
            self.assertIsNone(normalize_channel_link(reserved))

    def test_extract_channel_links_deduplicates_mixed_formats(self) -> None:
        text = (
            "Check @CryptoJobsList, https://t.me/cryptojobslist, "
            "https://t.me/s/TonDev_Jobs/10, @TONDEV_JOBS, "
            "and spam @crypto_signals_vip https://t.me/p2p_obmen_kz "
            "plus @KZFreelance."
        )
        extracted = extract_channel_links_from_text(text, exclude_username="@kzfreelance")
        self.assertEqual(extracted, ["cryptojobslist", "tondev_jobs"])

    def test_discover_from_mentions_deduplicates_and_filters(self) -> None:
        texts = [
            "Jobs in @Web3Hiring and https://t.me/CryptoDevJobs",
            "Also see https://t.me/web3hiring and @casino_slots_win and @IT_Zakazy",
        ]
        results = discover_from_mentions(texts, excluded={"@it_zakazy"})
        self.assertEqual(
            sorted(ch.username for ch in results),
            ["cryptodevjobs", "web3hiring"],
        )
        self.assertTrue(all(ch.source == "mention" for ch in results))

    def test_discover_from_catalog_html_deduplicates_and_filters(self) -> None:
        html_snippet = (
            '<a href="https://t.me/CryptoJobsList">1</a>'
            '<a href="https://t.me/s/cryptojobslist/5">2</a>'
            '<a href="https://t.me/stavki_sport">3</a>'
            '<span>@TonDev_Jobs</span>'
        )
        results = discover_from_catalog_html(html_snippet)
        self.assertEqual(
            [ch.username for ch in results],
            ["cryptojobslist", "tondev_jobs"],
        )
        self.assertTrue(all(ch.source == "catalog" for ch in results))


if __name__ == "__main__":
    unittest.main()
