import unittest
from contact_extractor import extract_all_contacts, format_contact_clickable

class TestContactExtractor(unittest.TestCase):
    def test_extract_telegram(self):
        text = "Contact @ivan_dev or t.me/petr_prog or @bad_bot or @s"
        contacts = extract_all_contacts(text, ignore_handles=["ivan_dev"])
        self.assertEqual(contacts.telegram, ["@petr_prog"])

    def test_extract_phones_and_whatsapp(self):
        text = "Call +7 777 123 45 67 or visit wa.me/77771234567"
        contacts = extract_all_contacts(text)
        self.assertIn("+7 777 123 45 67", contacts.phones)
        self.assertIn("wa.me/77771234567", contacts.phones)

    def test_extract_emails(self):
        text = "Mail noreply@example.com or support@example.com or valid@domain.com"
        contacts = extract_all_contacts(text)
        self.assertEqual(contacts.emails, ["valid@domain.com"])

    def test_ranking_and_fallback(self):
        text1 = "Email test@domain.com or reach @alice"
        self.assertEqual(extract_all_contacts(text1).best, "@alice")

        text2 = "No direct contacts"
        self.assertEqual(extract_all_contacts(text2, fallback_author="Bob").best, "Bob")
        self.assertEqual(extract_all_contacts(text2).best, "в посте (см. ссылку)")

    def test_format_contact_clickable(self):
        self.assertEqual(format_contact_clickable("@alice"), "https://t.me/alice")
        self.assertEqual(format_contact_clickable("test@domain.com"), "mailto:test@domain.com")
        self.assertEqual(format_contact_clickable("https://example.com"), "https://example.com")
        self.assertEqual(format_contact_clickable("+7 777 123 45 67"), "tel:+77771234567")
        self.assertEqual(format_contact_clickable("не указан"), "")

if __name__ == "__main__":
    unittest.main()
