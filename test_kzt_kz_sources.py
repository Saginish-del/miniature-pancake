"""Unit tests for kzt_kz_sources module."""

from __future__ import annotations

import unittest

from kzt_kz_sources import (
    KZMarketSignal,
    VERIFIED_KZ_SOURCES,
    detect_kz_market_signal,
    format_kz_badge,
)


class TestKZCitiesAndBadges(unittest.TestCase):
    """Tests for Kazakhstan city detection and badge formatting."""

    def test_detects_major_kz_cities_ru_and_en(self) -> None:
        cases = [
            ("Разработка сайта в Алматы", "Алматы"),
            ("Проект для компании из Астаны", "Астана"),
            ("Нужен дизайнер в Шымкенте", "Шымкент"),
            ("Офис в Караганде, удалёнка ок", "Караганда"),
            ("Заказчик из Атырау", "Атырау"),
            ("Senior backend role in Almaty", "Almaty"),
            ("Remote contractor for Astana startup", "Astana"),
        ]
        expected_map = {
            "Алматы": "Алматы",
            "Астана": "Астана",
            "Шымкент": "Шымкент",
            "Караганда": "Караганда",
            "Атырау": "Атырау",
            "Almaty": "Алматы",
            "Astana": "Астана",
        }
        for text, key in cases:
            with self.subTest(text=text):
                signal = detect_kz_market_signal(text)
                self.assertTrue(signal.is_kz_local)
                self.assertIn(expected_map[key], signal.cities)

    def test_detects_multiple_cities_and_other_regions(self) -> None:
        signal = detect_kz_market_signal(
            "Команда распределена между Актобе, Павлодар, Костанай, Тараз, Семей, Актау и Усть-Каменогорск"
        )
        self.assertTrue(signal.is_kz_local)
        for city in (
            "Актобе",
            "Павлодар",
            "Костанай",
            "Тараз",
            "Семей",
            "Актау",
            "Усть-Каменогорск",
        ):
            self.assertIn(city, signal.cities)

    def test_format_kz_badge_almaty_kaspi(self) -> None:
        signal = detect_kz_market_signal("Нужен бот в Алматы, оплата на Kaspi")
        self.assertEqual(format_kz_badge(signal), "🇰🇿 KZ (Алматы · Kaspi)")

    def test_format_kz_badge_variants(self) -> None:
        non_kz = detect_kz_market_signal("Need a Python script", source_key="generic")
        self.assertEqual(format_kz_badge(non_kz), "")

        city_kzt = detect_kz_market_signal("Астана, бюджет 200 000 тенге")
        self.assertEqual(format_kz_badge(city_kzt), "🇰🇿 KZ (Астана · KZT)")

        domain_only = detect_kz_market_signal("Доработка shop.kz")
        self.assertEqual(format_kz_badge(domain_only), "🇰🇿 KZ (.kz)")

        phone_only = detect_kz_market_signal("Писать на +7 701 555 12 34")
        self.assertEqual(format_kz_badge(phone_only), "🇰🇿 KZ (+7 7xx)")

        source_only = detect_kz_market_signal("Нужен верстальщик", source_key="itmankz")
        self.assertEqual(format_kz_badge(source_only), "🇰🇿 KZ")


class TestKZBanksPhonesDomains(unittest.TestCase):
    """Tests for KZ bank rails, phone numbers, and .kz domains."""

    def test_detects_all_kz_banks(self) -> None:
        cases = [
            ("Оплата на Kaspi", "kaspi"),
            ("Перевод на Halyk", "halyk"),
            ("Через Freedom Bank", "freedom"),
            ("На карту Forte Bank", "forte"),
            ("Оплата Jusan", "jusan"),
            ("Перевод BCC", "bcc"),
            ("На карту Bereke Bank", "bereke"),
            ("Счёт в Altyn Bank", "altyn"),
            ("Перевод в RBK Bank", "rbk"),
        ]
        for text, expected_bank in cases:
            with self.subTest(bank=expected_bank, text=text):
                signal = detect_kz_market_signal(text)
                self.assertTrue(signal.is_kz_local)
                self.assertIn(expected_bank, signal.banks)

    def test_detects_extra_banks_russian_names(self) -> None:
        for text, expected_bank in [
            ("Оплата на Береке банк", "bereke"),
            ("Перевод в Алтын банк", "altyn"),
            ("Карта РБК банк", "rbk"),
        ]:
            with self.subTest(bank=expected_bank):
                signal = detect_kz_market_signal(text)
                self.assertTrue(signal.is_kz_local)
                self.assertIn(expected_bank, signal.banks)

    def test_detects_kz_phones(self) -> None:
        for phone in ("+7 701 555 12 34", "8 777 111 22 33", "+7(705)123-45-67"):
            with self.subTest(phone=phone):
                signal = detect_kz_market_signal(f"Контакты: {phone}")
                self.assertTrue(signal.is_kz_local)
                self.assertTrue(signal.has_kz_phone)

    def test_does_not_match_non_kz_phone(self) -> None:
        signal = detect_kz_market_signal("Контакты: +7 999 111 22 33")
        self.assertFalse(signal.has_kz_phone)
        self.assertFalse(signal.is_kz_local)

    def test_detects_kz_domains(self) -> None:
        for text in ("Интернет-магазин shop.kz", "Интеграция с https://api.my-site.kz/v1"):
            with self.subTest(text=text):
                signal = detect_kz_market_signal(text)
                self.assertTrue(signal.is_kz_local)
                self.assertTrue(signal.has_kz_domain)

    def test_does_not_match_non_kz_domain(self) -> None:
        signal = detect_kz_market_signal("Сайт example.com и portal.ru")
        self.assertFalse(signal.has_kz_domain)
        self.assertFalse(signal.is_kz_local)


class TestFalsePositivesAndSources(unittest.TestCase):
    """Tests for false-positive resistance, source keys, bonus cap, and registry."""

    def test_tg_bot_not_misclassified_as_kzt_or_kz_local(self) -> None:
        signal = detect_kz_market_signal(
            "Нужен бот в тг на Python", source_key="fl.ru"
        )
        self.assertIsInstance(signal, KZMarketSignal)
        self.assertFalse(signal.is_kzt)
        self.assertFalse(signal.is_kz_local)
        self.assertEqual(signal.cities, [])
        self.assertEqual(signal.banks, [])
        self.assertFalse(signal.has_kz_phone)
        self.assertFalse(signal.has_kz_domain)
        self.assertEqual(signal.kz_priority_bonus, 0)
        self.assertEqual(format_kz_badge(signal), "")

    def test_kz_source_keys_mark_local(self) -> None:
        for source_key in ("tg_web:kzfreelance", "itmankz", "custom_kz_board"):
            with self.subTest(source_key=source_key):
                signal = detect_kz_market_signal(
                    "Нужен бот в тг на Python", source_key=source_key
                )
                self.assertTrue(signal.is_kz_local)
                self.assertFalse(signal.is_kzt)
                self.assertEqual(signal.kz_priority_bonus, 4)

    def test_priority_bonus_capped_at_18(self) -> None:
        signal = detect_kz_market_signal(
            "Проект для shop.kz в Алматы, оплата 150 000 тенге на Kaspi, "
            "звонить +7 701 555 12 34",
            source_key="tg_web:kzfreelance",
        )
        self.assertTrue(signal.is_kz_local)
        self.assertTrue(signal.is_kzt)
        self.assertTrue(signal.has_kz_phone)
        self.assertTrue(signal.has_kz_domain)
        self.assertIn("Алматы", signal.cities)
        self.assertIn("kaspi", signal.banks)
        # Raw sum would be 6 + 5 + 4 + 4 + 3 + 2 = 24, capped at 18.
        self.assertEqual(signal.kz_priority_bonus, 18)

    def test_verified_kz_sources_contains_required_entries_with_valid_structure(self) -> None:
        required_fields = {"key", "label", "url", "mode", "region", "tier", "verified"}
        by_key: dict[str, dict] = {}

        self.assertIsInstance(VERIFIED_KZ_SOURCES, tuple)
        self.assertGreaterEqual(len(VERIFIED_KZ_SOURCES), 2)

        for entry in VERIFIED_KZ_SOURCES:
            with self.subTest(entry=entry.get("key")):
                self.assertIsInstance(entry, dict)
                self.assertTrue(required_fields.issubset(entry.keys()))
                self.assertIsInstance(entry["key"], str)
                self.assertTrue(entry["key"])
                self.assertIsInstance(entry["label"], str)
                self.assertTrue(entry["label"])
                self.assertIsInstance(entry["url"], str)
                self.assertTrue(entry["url"].startswith("https://"))
                self.assertIsInstance(entry["mode"], str)
                self.assertTrue(entry["mode"])
                self.assertIsInstance(entry["region"], str)
                self.assertIsInstance(entry["tier"], str)
                self.assertIsInstance(entry["verified"], bool)
                self.assertTrue(entry["verified"])
                by_key[entry["key"]] = entry

        self.assertIn("kzfreelance", by_key)
        self.assertIn("itmankz", by_key)
        self.assertEqual(by_key["kzfreelance"]["region"], "KZ")
        self.assertEqual(by_key["itmankz"]["region"], "KZ")
        self.assertEqual(by_key["kzfreelance"]["tier"], "primary")
        self.assertEqual(by_key["itmankz"]["tier"], "primary")


if __name__ == "__main__":
    unittest.main()
