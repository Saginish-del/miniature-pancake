import unittest
from us_direct_contact_extractor import (
    extract_us_contacts,
    deobfuscate_emails,
    USContactProfile,
)

class TestUSContactExtractor(unittest.TestCase):
    def test_basic_email(self):
        text = "Contact me at test@example.com"
        profile = extract_us_contacts(text)
        self.assertEqual(profile.emails, ('test@example.com',))
        self.assertEqual(profile.contact_channel, 'email')

    def test_deobfuscate_at(self):
        text = "Reach us at dev [at] startup [dot] com"
        emails = deobfuscate_emails(text)
        self.assertEqual(emails, ['dev@startup.com'])

    def test_deobfuscate_bracket_at_dot(self):
        text = "founder (at) business (dot) io"
        emails = deobfuscate_emails(text)
        self.assertEqual(emails, ['founder@business.io'])

    def test_block_noreply(self):
        text = "noreply@company.com and valid@company.com"
        emails = deobfuscate_emails(text)
        self.assertEqual(emails, ['valid@company.com'])

    def test_calendly_booking(self):
        text = "Book a slot: https://calendly.com/user/15min"
        profile = extract_us_contacts(text)
        self.assertIn('https://calendly.com/user/15min', profile.booking_urls)
        self.assertEqual(profile.contact_channel, 'calendly')

    def test_ashby_apply(self):
        text = "Apply at: https://jobs.ashbyhq.com/startup"
        profile = extract_us_contacts(text)
        self.assertIn('https://jobs.ashbyhq.com/startup', profile.apply_urls)
        self.assertEqual(profile.contact_channel, 'direct_apply')

    def test_exclude_upwork(self):
        text = "Hire me on upwork.com/freelancers/123"
        profile = extract_us_contacts(text)
        self.assertEqual(profile.apply_urls, ())
        self.assertEqual(profile.contact_channel, 'none')

    def test_founder_scoring(self):
        text = "We are looking for a co-founder"
        profile = extract_us_contacts(text, title="Founding Team")
        self.assertTrue(profile.is_founder_direct)

    def test_social_github(self):
        text = "Follow me on https://github.com/user123"
        profile = extract_us_contacts(text)
        self.assertIn('github:user123', profile.social_handles)

    def test_social_linkedin(self):
        text = "Check my profile: https://www.linkedin.com/in/john-doe/"
        profile = extract_us_contacts(text)
        self.assertIn('linkedin:john-doe', profile.social_handles)

    def test_reddit_dm(self):
        text = "Reach out to u/cooluser on reddit"
        profile = extract_us_contacts(text)
        self.assertIn('reddit:u/cooluser', profile.social_handles)

    def test_empty_input(self):
        profile = extract_us_contacts("")
        self.assertFalse(profile.has_direct_contact)
        self.assertEqual(profile.contact_channel, 'none')

    def test_score_calculation(self):
        # Founder (10) + email (95) = 100 max
        profile = extract_us_contacts("founder contact at test@test.com")
        self.assertEqual(profile.contact_score, 100)

    def test_multiple_apply_urls(self):
        text = "Apply here https://lever.co/test or https://greenhouse.io/test"
        profile = extract_us_contacts(text)
        self.assertEqual(len(profile.apply_urls), 2)

    def test_case_insensitivity_deobfuscate(self):
        text = "TEST [AT] DOMAIN [DOT] COM"
        emails = deobfuscate_emails(text)
        self.assertEqual(emails, ['test@domain.com'])

    def test_url_normalization(self):
        text = "https://calendly.com/user/" # Trailing slash handled
        profile = extract_us_contacts(text)
        self.assertEqual(profile.booking_urls[0], 'https://calendly.com/user/')
