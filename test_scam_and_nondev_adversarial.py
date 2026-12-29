"""Adversarial edge-case and anti-ReDoS tests for non_dev_filter and scam_guard."""

from __future__ import annotations

import time
import unittest

from non_dev_filter import detect_non_dev_or_news, has_strong_dev_signal
from scam_guard import assess_order_risk, format_risk_badge

_MAX_LATENCY_MS = 50.0


def _elapsed_ms(fn, *args, **kwargs) -> tuple[object, float]:
    start = time.perf_counter()
    result = fn(*args, **kwargs)
    elapsed = (time.perf_counter() - start) * 1000.0
    return result, elapsed


class TestNonDevFilterAdversarial(unittest.TestCase):
    """Adversarial, edge-case, and latency tests for non_dev_filter."""

    def test_mixed_smm_and_python_orders_are_kept(self) -> None:
        cases = [
            (
                "Нужен SMM-специалист и таргетолог для запуска, а также Python-бот на aiogram с REST API.",
                "SMM + Python разработчик",
            ),
            (
                "Команда ищет таргетолога и контент-мейкера. Основная задача — написать парсер на Playwright и webhook интеграцию.",
                "Маркетинг и автоматизация",
            ),
            (
                "SMM отдел и отдел продаж в Алматы. Нужен FastAPI backend и PostgreSQL для CRM.",
                "Разработка API для отдела продаж",
            ),
            (
                "Сделать карточки для Kaspi магазина и параллельно разработать телеграм-бот с оплатой.",
                "Kaspi + TG бот",
            ),
        ]
        for text, title in cases:
            with self.subTest(title=title):
                self.assertTrue(has_strong_dev_signal(f"{title}\n{text}"))
                is_filtered, reason = detect_non_dev_or_news(text, title=title)
                self.assertFalse(is_filtered, f"Unexpectedly filtered with reason={reason!r}")
                self.assertEqual(reason, "")

    def test_kazakh_smm_sales_and_design_noise_filtered(self) -> None:
        cases = [
            (
                "Алматы, требуется SMM-менеджер и таргетолог для салона красоты, ведение сторис.",
                "SMM в Алматы",
                "non_dev_smm_marketing",
            ),
            (
                "Ищем менеджера по продажам и РОП в отдел продаж, холодные звонки по базе.",
                "Отдел продаж",
                "non_dev_sales_hr",
            ),
            (
                "Нужны карточки для Kaspi магазина и инфографика для маркетплейсов (WB/Ozon).",
                "Дизайн карточек Kaspi",
                "non_dev_design_cards",
            ),
            (
                "Требуется видеомонтажёр для рилс и монтаж видео для YouTube канала.",
                "Монтаж Reels",
                "non_dev_video_photo",
            ),
            (
                "Нужен копирайтер для написания текстов и рерайтер, есть a ton of articles.",
                "Тексты",
                "non_dev_copy_translate",
            ),
        ]
        for text, title, expected_reason in cases:
            with self.subTest(expected_reason=expected_reason):
                is_filtered, reason = detect_non_dev_or_news(text, title=title)
                self.assertTrue(is_filtered)
                self.assertEqual(reason, expected_reason)

    def test_ton_strict_matching_avoids_false_dev_signal(self) -> None:
        self.assertFalse(has_strong_dev_signal("We have a ton of copywriting work and tons of buttons."))
        self.assertTrue(has_strong_dev_signal("Need developer for TON wallet integration"))
        self.assertTrue(has_strong_dev_signal("Connect tonconnect in web app"))

    def test_editorial_digest_filtered_even_with_dev_keywords(self) -> None:
        text = "Свежие заказы с бюджетом · 14:20\n1. Python бот на aiogram\n2. FastAPI backend"
        is_filtered, reason = detect_non_dev_or_news(text)
        self.assertTrue(is_filtered)
        self.assertEqual(reason, "editorial_news_or_digest")

    def test_html_heavy_payload_does_not_bypass_or_hang(self) -> None:
        html_noise = ("<div><span><b>" + "<!-- comment -->" * 40 + "</b></span></div>") * 40
        self.assertGreaterEqual(len(html_noise), 20_000)

        dev_payload = f"<p>Нужен Python FastAPI разработчик</p>{html_noise}"
        (is_filtered, reason), elapsed = _elapsed_ms(
            detect_non_dev_or_news, dev_payload, title="Backend API"
        )
        self.assertFalse(is_filtered)
        self.assertEqual(reason, "")
        self.assertLess(elapsed, _MAX_LATENCY_MS)

        smm_payload = f"<p>Требуется таргетолог и SMM специалист</p>{html_noise}"
        (is_filtered_smm, reason_smm), elapsed_smm = _elapsed_ms(
            detect_non_dev_or_news, smm_payload, title="Таргет"
        )
        self.assertTrue(is_filtered_smm)
        self.assertEqual(reason_smm, "non_dev_smm_marketing")
        self.assertLess(elapsed_smm, _MAX_LATENCY_MS)

    def test_repeated_ru_en_adversarial_inputs_under_50ms(self) -> None:
        payloads = [
            "копирайтер " * 2200,
            "таргетолог и смм " * 1500,
            "карточки для kaspi магазина " * 900,
            "a ton of non dev text " * 1100,
            "подборка " + "новостей " * 3000,
            "свежие заказы " + " " * 25_000 + "с бюджетом",
            "<a href='https://example.com'>" + "x" * 25_000 + "</a>",
        ]
        for idx, payload in enumerate(payloads):
            with self.subTest(case=idx, length=len(payload)):
                self.assertGreaterEqual(len(payload), 20_000)
                result, elapsed = _elapsed_ms(detect_non_dev_or_news, payload, title="test" * 100)
                self.assertIsInstance(result, tuple)
                self.assertLess(elapsed, _MAX_LATENCY_MS)


class TestScamGuardAdversarial(unittest.TestCase):
    """Adversarial scam detection, zero-FP checks, and anti-ReDoS tests for scam_guard."""

    def test_upfront_fee_scam_blocked(self) -> None:
        samples = [
            "Требуется страховой взнос перед началом работы.",
            "Нужен залог за получение заказа 10 000 тенге.",
            "Оплатите комиссию за верификацию аккаунта для старта.",
            "Security deposit required to start this project.",
            "Please pay a registration fee to receive the task.",
        ]
        for text in samples:
            with self.subTest(text=text):
                res = assess_order_risk(text)
                self.assertIn("upfront_fee_scam", res.flags)
                self.assertEqual(res.risk_level, "high")
                self.assertTrue(res.should_block)
                self.assertIn("Высокий риск", format_risk_badge(res))

    def test_wallet_drainer_phishing_blocked(self) -> None:
        samples = [
            "Connect your wallet to claim bonus tokens immediately.",
            "Verify your wallet with seed phrase to confirm payout.",
            "Import your private key to run our test contract.",
            "Подключите кошелёк для верификации и клейма награды.",
            "Введите сид фразу в форме ниже.",
        ]
        for text in samples:
            with self.subTest(text=text):
                res = assess_order_risk(text)
                self.assertIn("wallet_drainer_phish", res.flags)
                self.assertEqual(res.risk_level, "high")
                self.assertTrue(res.should_block)

    def test_illegal_stealer_and_carding_blocked(self) -> None:
        samples = [
            "Нужно написать стиллер и крипто-дрейнер под Windows.",
            "Требуется помощь: обнал и кардинг, работаем через дропы.",
            "Заказ на взлом аккаунта телеграм и ddos-атаку.",
            "Нужен скрипт для пробива по базе.",
        ]
        for text in samples:
            with self.subTest(text=text):
                res = assess_order_risk(text)
                self.assertIn("fake_carding_illegal", res.flags)
                self.assertEqual(res.risk_level, "high")
                self.assertTrue(res.should_block)

    def test_unrealistic_micro_budget_uber_clone(self) -> None:
        res = assess_order_risk(
            "Нужен полный клон Uber под ключ с мобильными приложениями и админкой.",
            title="Клон Uber",
            budget_usd=30,
        )
        self.assertIn("unrealistic_micro_scope", res.flags)
        self.assertEqual(res.risk_level, "medium")
        self.assertFalse(res.should_block)
        self.assertIn("medium", format_risk_badge(res))

        ok_budget = assess_order_risk(
            "Нужен клон Uber под ключ.",
            title="Клон Uber",
            budget_usd=5000,
        )
        self.assertNotIn("unrealistic_micro_scope", ok_budget.flags)

    def test_pay_after_launch_and_unpaid_test_traps(self) -> None:
        pay_after = assess_order_risk(
            "Нужен Python разработчик, оплата после запуска и процент от будущей прибыли."
        )
        self.assertIn("pay_after_launch_trap", pay_after.flags)
        self.assertEqual(pay_after.risk_level, "medium")

        unpaid_test = assess_order_risk(
            "Сделайте рабочий прототип бесплатно до оплаты, потом обсудим контракт."
        )
        self.assertIn("unpaid_test_exploitation", unpaid_test.flags)
        self.assertEqual(unpaid_test.risk_level, "medium")

    def test_suspicious_shortener_only_post(self) -> None:
        res = assess_order_risk("Подробности тут https://bit.ly/AbC123")
        self.assertIn("suspicious_shortener_only", res.flags)
        self.assertEqual(res.risk_level, "medium")

        legit_with_shortener = assess_order_risk(
            "Python FastAPI backend, детали https://bit.ly/AbC123 и @legit_pm"
        )
        self.assertNotIn("suspicious_shortener_only", legit_with_shortener.flags)

    def test_zero_false_positives_on_legit_usdc_and_kzt_orders(self) -> None:
        usdc_order = assess_order_risk(
            (
                "Build a production FastAPI microservice with PostgreSQL, Docker, and REST API "
                "endpoints. Deliverables include unit tests and OpenAPI docs. "
                "Budget: $5000 USDC via Arbitrum or Base. Direct payment upon milestone completion."
            ),
            title="Senior Backend Engineer (FastAPI + PostgreSQL)",
            budget_usd=5000,
            url="https://github.com/acme/backend-service",
        )
        self.assertEqual(usdc_order.risk_level, "low")
        self.assertEqual(usdc_order.risk_score, 0)
        self.assertEqual(usdc_order.flags, [])
        self.assertFalse(usdc_order.should_block)
        self.assertEqual(format_risk_badge(usdc_order), "")

        kzt_order = assess_order_risk(
            (
                "Нужно разработать Telegram-бот на aiogram 3 с интеграцией webhook и админ-панелью. "
                "Бюджет 250 000 ₸, оплата напрямую на Kaspi после демонстрации готовых этапов."
            ),
            title="Python / aiogram бот для автоматизации",
            budget_usd=500,
            url="https://t.me/kazakh_founder",
        )
        self.assertEqual(kzt_order.risk_level, "low")
        self.assertEqual(kzt_order.risk_score, 0)
        self.assertEqual(kzt_order.flags, [])
        self.assertFalse(kzt_order.should_block)
        self.assertEqual(format_risk_badge(kzt_order), "")

    def test_pathological_20k_inputs_under_50ms(self) -> None:
        payloads = [
            "тестовое бесплатно " + "a" * 22_000 + " прод",
            "оплата после " + " " * 22_000 + "запуска",
            "https://bit.ly/" + "a" * 22_000,
            "seed phrase " * 2000,
            "клон uber " * 2500,
            "<script>" + "x" * 25_000 + "</script>",
        ]
        for idx, payload in enumerate(payloads):
            with self.subTest(case=idx, length=len(payload)):
                self.assertGreaterEqual(len(payload), 20_000)
                res, elapsed = _elapsed_ms(
                    assess_order_risk,
                    payload,
                    title="title " * 150,
                    budget_usd=30,
                    url="https://bit.ly/abc",
                )
                self.assertIsNotNone(res)
                self.assertLess(elapsed, _MAX_LATENCY_MS)


class TestCombinedZeroTokenSafety(unittest.TestCase):
    """Combined non_dev_filter + scam_guard pipeline latency on 20k+ char inputs."""

    def test_combined_pipeline_under_50ms_per_input(self) -> None:
        adversarial_inputs = [
            ("HTML flood", "<div>" * 5000 + "Python aiogram" + "</div>" * 5000),
            ("RU repeat", ("таргетолог смм отдел продаж " * 900)),
            ("Scam repeat", ("страховой взнос залог за получение заказа " * 600)),
            ("URL flood", ("https://bit.ly/abc123 " * 1200)),
            ("Mixed legit", ("FastAPI Docker PostgreSQL " * 900 + "250 000 ₸")),
        ]
        for label, payload in adversarial_inputs:
            with self.subTest(label=label, length=len(payload)):
                self.assertGreaterEqual(len(payload), 20_000)
                start = time.perf_counter()
                _ = detect_non_dev_or_news(payload, title=label)
                _ = assess_order_risk(payload, title=label, budget_usd=30)
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                self.assertLess(elapsed_ms, _MAX_LATENCY_MS)


if __name__ == "__main__":
    unittest.main()
