import unittest

from contracts import SOURCE_REDDIT, SOURCE_TELEGRAM
from llm_filter import prefilter_post


class TestLLMFilterStrictRules(unittest.TestCase):
    """Unit tests for zero-token prefilter_post strict filtering rules."""

    def test_paywall_showcase_stubs_rejected(self) -> None:
        stubs = [
            "💻 Разработка · витрина (задержка 90 мин) ... Контакт заказчика — в @tg_lead0_bot",
            "LeadRadar — доступно по подписке",
        ]
        for text in stubs:
            with self.subTest(text=text):
                ok, reason = prefilter_post(text, min_chars=10, source_type=SOURCE_TELEGRAM)
                self.assertFalse(ok)
                self.assertTrue(
                    reason.startswith(("aggregator_stub:", "platform_kyc_wall:")),
                    f"Expected aggregator_stub or platform_kyc_wall rejection, got {reason!r}",
                )

    def test_disguised_hr_vacancies_rejected(self) -> None:
        hr_posts = [
            "Ищем Python разработчика, испытательный срок 3 месяца",
            "Нужен backend разработчик, зарплатная вилка от 300к",
            "Senior backend engineer, full medical and benefits package 401k",
            "Требуется разработчик на проект, отправьте резюме на почту",
        ]
        for text in hr_posts:
            with self.subTest(text=text):
                ok, reason = prefilter_post(text, min_chars=10)
                self.assertFalse(ok)
                self.assertTrue(
                    reason.startswith("disguised_hr:"),
                    f"Expected disguised_hr rejection, got {reason!r}",
                )

    def test_corporate_non_dev_titles_rejected(self) -> None:
        titles = [
            "Software Engineering Intern",
            "Technical Program Manager",
            "Compliance Engineer",
        ]
        for title in titles:
            with self.subTest(title=title):
                ok, reason = prefilter_post(title, min_chars=10, source_type=SOURCE_REDDIT)
                self.assertFalse(ok)
                self.assertEqual(reason, "stop_word:corporate_non_dev_role")

    def test_funded_crypto_bounty_with_bonus_rev_share_passes(self) -> None:
        text = "5000 USDC + Revenue Share — Build Solana Router SDK"
        ok, reason = prefilter_post(text, min_chars=10, source_type=SOURCE_REDDIT)
        self.assertTrue(ok, f"Expected funded bounty to pass, got {reason!r}")
        self.assertEqual(reason, "ok")

    def test_pure_rev_share_or_equity_only_rejected(self) -> None:
        unpaid_posts = [
            "Looking for a Python developer to build MVP, rev share only",
            "Need a full-stack engineer for startup, equity only",
        ]
        for text in unpaid_posts:
            with self.subTest(text=text):
                ok, reason = prefilter_post(text, min_chars=10, source_type=SOURCE_REDDIT)
                self.assertFalse(ok)
                self.assertTrue(
                    reason.startswith("disguised_hr:") or reason.startswith("stop_word:"),
                    f"Expected unpaid rejection, got {reason!r}",
                )

    def test_clean_ru_kz_telegram_bot_kaspi_without_ip_passes(self) -> None:
        text = (
            "Нужен Telegram-бот на Python (aiogram) для приёма и обработки заявок. "
            "Бюджет 200 000 тенге, оплата на Kaspi, без ИП и договора."
        )
        ok, reason = prefilter_post(text, min_chars=10, source_type=SOURCE_TELEGRAM)
        self.assertTrue(ok, f"Expected clean KZT order without IP to pass, got {reason!r}")
        self.assertEqual(reason, "ok")


if __name__ == "__main__":
    unittest.main()
