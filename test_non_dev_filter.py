import time
import unittest

from non_dev_filter import detect_non_dev_or_news, has_strong_dev_signal


class TestNonDevFilter(unittest.TestCase):
    def test_non_dev_noise_rejected(self) -> None:
        samples = [
            "КОМАНДАҒА SMM керек",
            "СРОЧНО ИЩУ ГОТОВЫЙ ОТДЕЛ ПРОДАЖ",
            "Видеомонтажёр для автомобильного YouTube-канала",
            "Таргетолог для рекламы в Facebook и Instagram",
            "Отредактировать статью для журнала",
            "Карточки для Wildberries и Ozon инфографика",
            "Как искусственный интеллект влияет на почасовую ставку",
            "🔥 Свежие заказы с бюджетом · 13:00",
        ]
        for text in samples:
            with self.subTest(text=text):
                is_non_dev, reason = detect_non_dev_or_news(text)
                self.assertTrue(is_non_dev, f"Expected rejection for: {text!r}")
                self.assertIsInstance(reason, str)
                self.assertTrue(reason, f"Expected non-empty reason for: {text!r}")

    def test_real_dev_orders_pass_even_with_marketing_or_sales_domain(self) -> None:
        samples = [
            "Нужен Telegram-бот на Python aiogram для отдела продаж и CRM",
            "Скрипт парсинга карточек Wildberries на Playwright + FastAPI",
            "Нужен парсер YouTube каналов на Python + API",
            "Build Solana smart contract audit tool in Rust — 1000 USDC",
        ]
        for text in samples:
            with self.subTest(text=text):
                self.assertTrue(
                    has_strong_dev_signal(text),
                    f"Expected strong dev signal for: {text!r}",
                )
                is_non_dev, reason = detect_non_dev_or_news(text)
                self.assertFalse(
                    is_non_dev,
                    f"Expected dev order to pass, got reason={reason!r} for: {text!r}",
                )

    def test_title_parameter_supported(self) -> None:
        is_non_dev, reason = detect_non_dev_or_news(
            "Нужен специалист для запуска рекламы",
            title="Таргетолог Facebook / Instagram",
        )
        self.assertTrue(is_non_dev)
        self.assertTrue(reason)

        is_non_dev_dev, _ = detect_non_dev_or_news(
            "Интеграция с Wildberries по API, стек FastAPI + PostgreSQL",
            title="Backend Python разработчик",
        )
        self.assertFalse(is_non_dev_dev)

    def test_has_strong_dev_signal_negative(self) -> None:
        self.assertFalse(has_strong_dev_signal("Таргетолог для рекламы в Facebook и Instagram"))
        self.assertFalse(has_strong_dev_signal(""))

    def test_redos_safety_and_performance_20k_chars(self) -> None:
        payloads = [
            "SMM таргетолог монтаж инфографика Wildberries " * 450,
            "a" * 20000,
            "Python FastAPI Docker " * 900,
        ]
        for payload in payloads:
            text = payload[:20000]
            with self.subTest(prefix=text[:30]):
                start = time.perf_counter()
                has_strong_dev_signal(text)
                detect_non_dev_or_news(text, title=text[:200])
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                self.assertLess(
                    elapsed_ms,
                    50.0,
                    f"Filter took too long ({elapsed_ms:.2f} ms) on 20k-char input",
                )


if __name__ == "__main__":
    unittest.main()
