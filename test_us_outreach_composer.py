import unittest
from unittest.mock import patch, MagicMock
from us_outreach_composer import compose_us_outreach, format_us_outreach_html

class TestUSOutreachComposer(unittest.TestCase):

    def test_basic_composition(self):
        pack = compose_us_outreach("Build API", "Build an API", company="Acme")
        self.assertIn("Acme", pack.subject_line)
        self.assertTrue(len(pack.subject_line) <= 79)
        self.assertTrue(len(pack.short_dm) <= 449)

    def test_budget_variations(self):
        budgets = [200.0, 1200.0, 4000.0]
        for b in budgets:
            pack = compose_us_outreach("API Dev", "Build", budget_usd=b)
            self.assertIn(f"${b:,.0f}", pack.payment_clause)

    def test_forbidden_terms(self):
        forbidden = ["crypto", "usdt", "usdc"]
        pack = compose_us_outreach("Job", "Code", company="Inc")
        content = (pack.cold_email + pack.short_dm + pack.github_claim + pack.payment_clause).lower()
        for term in forbidden:
            self.assertNotIn(term, content)

    def test_stack_inference(self):
        pack = compose_us_outreach("Python FastAPI job", "Using python and fastapi")
        self.assertIn("Python", pack.cold_email)
        self.assertIn("FastAPI", pack.cold_email)

    def test_rail_recommendation(self):
        pack = compose_us_outreach("Job", "Build", detected_rails=["wise"])
        self.assertIn("Wise", pack.recommended_rail)

    def test_short_dm_length_constraint(self):
        pack = compose_us_outreach("Big Project", "A long text description", company="BigCorp")
        self.assertTrue(len(pack.short_dm) <= 449)

    def test_subject_length_constraint(self):
        pack = compose_us_outreach("Very long project title that should be truncated to fit the subject line requirement", "Desc")
        self.assertTrue(len(pack.subject_line) <= 79)

    def test_html_escaping(self):
        pack = compose_us_outreach("<script>alert(1)</script>", "text")
        html_out = format_us_outreach_html(pack)
        self.assertNotIn("<script>", html_out)
        self.assertIn("&lt;script&gt;", html_out)

    def test_follow_up_exists(self):
        pack = compose_us_outreach("Task", "Body", company="C")
        self.assertTrue(len(pack.follow_up_email) > 0)
        self.assertIn("floating this back to the top", pack.follow_up_email)

    def test_github_claim_structure(self):
        pack = compose_us_outreach("Bug", "Fix", budget_usd=500)
        self.assertIn("Hi maintainers", pack.github_claim)
        self.assertIn("$500", pack.github_claim)

    def test_empty_company_handling(self):
        pack = compose_us_outreach("Freelance", "Dev", company="")
        pack_with_company = compose_us_outreach("Freelance", "Dev", company="Acme")
        self.assertIn("at Acme", pack_with_company.cold_email)
        self.assertNotIn("at Acme", pack.cold_email)

    def test_portfolio_url_integration(self):
        url = "https://github.com/user"
        pack = compose_us_outreach("Job", "Build", portfolio_url=url)
        self.assertIn(url, pack.cold_email)

    def test_developer_name_parameter(self):
        name = "Jane Doe"
        pack = compose_us_outreach("Job", "Build", developer_name=name)
        self.assertIn(name, pack.cold_email)
        self.assertIn(name, pack.short_dm)

    def test_greeting_parsing(self):
        pack = compose_us_outreach("Job", "Body", contact="@John")
        self.assertTrue(pack.cold_email.startswith("Hi John,"))

    def test_stack_list_truncation(self):
        # Test that we don't have more than 4 items
        pack = compose_us_outreach("Job", "", stack=["A", "B", "C", "D", "E"])
        # The phrase should contain 3 items comma-separated
        self.assertIn("A, B, and C", pack.cold_email)

if __name__ == '__main__':
    unittest.main()
