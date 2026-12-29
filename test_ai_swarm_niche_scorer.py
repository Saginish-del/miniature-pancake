import unittest
import time
import sys
import re
from ai_swarm_niche_scorer import (
    evaluate_ai_swarm_fit, 
    swarm_fit_to_dict, 
    SWARM_NICHES
)

class TestAISwarmNicheScorer(unittest.TestCase):

    # 1. Niche Coverage Tests
    def test_niche_ai_agents_automation(self):
        report = evaluate_ai_swarm_fit("Build a custom AI agent using LangChain, Pinecone and n8n workflow automation.")
        self.assertTrue(report.is_swarm_fit)
        self.assertEqual(report.primary_niche, "ai_agents_automation")
        self.assertGreaterEqual(report.recommended_agents, 4)

    def test_niche_fullstack_saas_mvp(self):
        report = evaluate_ai_swarm_fit("Develop a full-stack SaaS MVP with Next.js, Supabase, and Tailwind CSS.")
        self.assertTrue(report.is_swarm_fit)
        self.assertEqual(report.primary_niche, "fullstack_saas_mvp")

    def test_niche_scrapers_etl_apis(self):
        report = evaluate_ai_swarm_fit("Build a Python scraper with Playwright and data pipeline into PostgreSQL.")
        self.assertTrue(report.is_swarm_fit)
        self.assertEqual(report.primary_niche, "scrapers_etl_apis")

    def test_niche_plugins_integrations(self):
        report = evaluate_ai_swarm_fit("Custom Shopify plugin integration with Stripe webhooks.")
        self.assertTrue(report.is_swarm_fit)
        self.assertEqual(report.primary_niche, "plugins_integrations")

    def test_niche_webgl_3d_apps(self):
        report = evaluate_ai_swarm_fit("Create a 3D product configurator using Three.js and React Three Fiber.")
        self.assertTrue(report.is_swarm_fit)
        self.assertEqual(report.primary_niche, "webgl_3d_apps")

    def test_niche_codebase_refactor_qa(self):
        report = evaluate_ai_swarm_fit("Codebase refactoring and adding a full test suite with pytest and playwright.")
        self.assertTrue(report.is_swarm_fit)
        self.assertEqual(report.primary_niche, "codebase_refactor_qa")

    def test_niche_devtools_cli_mcp(self):
        report = evaluate_ai_swarm_fit("Build a CLI tool using Python for Model Context Protocol servers.")
        self.assertTrue(report.is_swarm_fit)
        self.assertEqual(report.primary_niche, "devtools_cli_mcp")

    # 2. Parallelism & S-Tier Tests
    def test_s_tier_multi_module_performance(self):
        report = evaluate_ai_swarm_fit("Full-stack end-to-end SaaS MVP with dashboard, auth, database, and webhook integrations.", budget_usd=5000)
        self.assertGreaterEqual(report.speedup_multiplier, 6.0)
        self.assertGreaterEqual(report.recommended_agents, 12)
        self.assertEqual(report.tier, "S_SWARM_KILLER")

    # 3. Hard Rejection Tests
    def test_rejection_logo_design(self):
        report = evaluate_ai_swarm_fit("Need a professional logo design and brand identity for my startup.")
        self.assertFalse(report.is_swarm_fit)
        self.assertEqual(report.tier, "REJECT_NON_SWARM")

    def test_rejection_video_editing(self):
        report = evaluate_ai_swarm_fit("Edit a 10-minute video using Adobe Premiere Pro and After Effects.")
        self.assertFalse(report.is_swarm_fit)

    def test_rejection_cold_calling(self):
        report = evaluate_ai_swarm_fit("Looking for a cold calling sales representative for our firm.")
        self.assertFalse(report.is_swarm_fit)

    def test_rejection_virtual_assistant(self):
        report = evaluate_ai_swarm_fit("Need a virtual assistant for data entry and customer support.")
        self.assertFalse(report.is_swarm_fit)

    def test_rejection_copywriting(self):
        report = evaluate_ai_swarm_fit("Looking for a ghostwriter to write blog posts and copy.")
        self.assertFalse(report.is_swarm_fit)

    def test_rejection_physical_soldering(self):
        report = evaluate_ai_swarm_fit("Need someone to perform PCB soldering for our prototype boards.")
        self.assertFalse(report.is_swarm_fit)

    def test_rejection_self_promo(self):
        report = evaluate_ai_swarm_fit("[For Hire] I am an expert developer looking for new freelance work.")
        self.assertFalse(report.is_swarm_fit)

    # 4. Edge Cases & Mixed Signal Tests
    def test_mixed_tech_media_allowed(self):
        # Should not be rejected because it mentions Python, n8n, and API
        report = evaluate_ai_swarm_fit("Build a Python/n8n AI video automation pipeline using FFmpeg and ElevenLabs API.")
        self.assertTrue(report.is_swarm_fit)
        self.assertIn("ai_agents_automation", report.matched_niches)

    def test_mixed_tech_3d_allowed(self):
        report = evaluate_ai_swarm_fit("Three.js 3D product configurator in React with Python backend.")
        self.assertTrue(report.is_swarm_fit)
        self.assertIn("webgl_3d_apps", report.matched_niches)

    def test_serialization_dict(self):
        report = evaluate_ai_swarm_fit("Build a SaaS MVP in Next.js.")
        data = swarm_fit_to_dict(report)
        self.assertIsInstance(data, dict)
        self.assertEqual(data["primary_niche"], "fullstack_saas_mvp")

    # 5. Performance / Anti-ReDoS
    def test_performance_anti_redos(self):
        # Large input containing many repetitions to trigger potential ReDoS if regex was bad
        adversarial = "Build a Next.js + FastAPI AI agent SaaS MVP. " + ("python " * 20000) + ("ai " * 20000)
        start = time.perf_counter()
        report = evaluate_ai_swarm_fit(adversarial)
        end = time.perf_counter()
        self.assertLess(end - start, 0.020, "Latency exceeded 20ms threshold")
        self.assertTrue(report.is_swarm_fit)

    def test_empty_input(self):
        report = evaluate_ai_swarm_fit("")
        self.assertFalse(report.is_swarm_fit)
        self.assertEqual(report.reject_reason, "empty_or_non_text")

    def test_budget_boost_logic(self):
        report = evaluate_ai_swarm_fit("Build a simple web scraper.", budget_usd=2500)
        self.assertGreater(report.swarm_score, 50)
        self.assertGreaterEqual(report.parallelizability_score, 40)

    def test_invalid_types_handled(self):
        report = evaluate_ai_swarm_fit(None, title=None) # type: ignore
        self.assertFalse(report.is_swarm_fit)

    def test_case_insensitivity(self):
        report = evaluate_ai_swarm_fit("PYTHON NEXT.JS BACKEND")
        self.assertTrue(report.is_swarm_fit)

    def test_all_niches_exist(self):
        for niche in SWARM_NICHES:
            self.assertIn(niche, ["ai_agents_automation", "fullstack_saas_mvp", "scrapers_etl_apis", "plugins_integrations", "webgl_3d_apps", "codebase_refactor_qa", "devtools_cli_mcp"])

if __name__ == "__main__":
    unittest.main()