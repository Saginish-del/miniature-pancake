import unittest
import json
import math
from ai_swarm_execution_blueprint import (
    build_ai_swarm_blueprint, 
    VALID_NICHES, 
    blueprint_to_dict, 
    format_blueprint_markdown,
    _MODEL_HELIUM,
    _MODEL_FLASH_LITE
)

class TestAISwarmBlueprint(unittest.TestCase):

    def test_all_canonical_niches(self):
        for niche in VALID_NICHES:
            bp = build_ai_swarm_blueprint(title="Test Project", niche=niche)
            self.assertEqual(bp.niche, niche)
            self.assertTrue(len(bp.waves) == 3)

    def test_inference_logic(self):
        bp = build_ai_swarm_blueprint(title="Build a scraper with python", niche="")
        self.assertEqual(bp.niche, "scrapers_etl_apis")

    def test_agent_count_bounds(self):
        # Test min
        bp_min = build_ai_swarm_blueprint(title="Test", recommended_agents=1)
        self.assertGreaterEqual(bp_min.total_agents, 4)
        # Test max
        bp_max = build_ai_swarm_blueprint(title="Test", recommended_agents=50)
        self.assertLessEqual(bp_max.total_agents, 20)

    def test_swarm_plan_structure(self):
        bp = build_ai_swarm_blueprint(title="Test", niche="ai_agents_automation")
        plan = bp.to_swarm_plan_dict()
        self.assertIn("workers", plan)
        outputs = []
        for worker in plan["workers"]:
            self.assertIn("id", worker)
            self.assertIn("model", worker)
            self.assertIn("output_files", worker)
            self.assertIn(worker["model"], [_MODEL_HELIUM, _MODEL_FLASH_LITE])
            outputs.extend(worker["output_files"])
        # Check unique outputs
        self.assertEqual(len(outputs), len(set(outputs)))

    def test_kz_rail_selection_tiers(self):
        # Tier 1: <= 400
        bp1 = build_ai_swarm_blueprint(title="T1", budget_usd=300)
        self.assertEqual(bp1.recommended_rail, "Paysend")
        self.assertLess(bp1.net_usd_on_card, 300)
        # Tier 2: 401-3000
        bp2 = build_ai_swarm_blueprint(title="T2", budget_usd=2000)
        self.assertIn(bp2.recommended_rail, ["Wise", "SWIFT Wire"])
        # Tier 3: > 3000
        bp3 = build_ai_swarm_blueprint(title="T3", budget_usd=5000)
        self.assertGreater(bp3.net_kzt_on_card, 0)

    def test_pitch_purity_constraints(self):
        forbidden = ["paypal", "upwork", "fiverr", "freelancer.com", "usdt", "crypto", "w-2"]
        bp = build_ai_swarm_blueprint(title="Test", niche="fullstack_saas_mvp")
        content = (bp.direct_email_subject + bp.direct_email_body + bp.forum_dm_reply).lower()
        for word in forbidden:
            self.assertNotIn(word, content, f"Forbidden word {word} found in copy")

    def test_json_serialization(self):
        bp = build_ai_swarm_blueprint(title="Test")
        data = blueprint_to_dict(bp)
        self.assertIsInstance(json.dumps(data), str)

    def test_markdown_formatting(self):
        bp = build_ai_swarm_blueprint(title="Test")
        md = format_blueprint_markdown(bp)
        self.assertIn("**AI Swarm Blueprint", md)
        self.assertIn("**Экономика", md)

    def test_wave_completeness(self):
        bp = build_ai_swarm_blueprint(title="Test", niche="devtools_cli_mcp")
        self.assertEqual(bp.waves[0].wave_number, 1)
        self.assertEqual(bp.waves[1].wave_number, 2)
        self.assertEqual(bp.waves[2].wave_number, 3)

    def test_default_niche_fallback(self):
        bp = build_ai_swarm_blueprint(title="Generic App")
        self.assertEqual(bp.niche, "fullstack_saas_mvp")

    def test_complex_niche_selection(self):
        bp = build_ai_swarm_blueprint(title="React Three Fiber WebGL project", niche="")
        self.assertEqual(bp.niche, "webgl_3d_apps")

    def test_net_payout_logic_integrity(self):
        bp = build_ai_swarm_blueprint(title="Test", budget_usd=1000)
        self.assertLessEqual(bp.net_usd_on_card, bp.recommended_quote_usd)
        self.assertGreater(bp.net_kzt_on_card, 0)

    def test_empty_input_graceful_handling(self):
        bp = build_ai_swarm_blueprint(title="")
        self.assertNotEqual(bp.order_title, "")
        self.assertTrue(len(bp.waves) > 0)

    def test_agent_split_logic_high(self):
        bp = build_ai_swarm_blueprint(title="Large", recommended_agents=20)
        self.assertEqual(bp.total_agents, 20)
        total_waves = sum(w.agent_count for w in bp.waves)
        self.assertEqual(total_waves, 20)

    def test_agent_split_logic_low(self):
        bp = build_ai_swarm_blueprint(title="Small", recommended_agents=4)
        self.assertEqual(bp.total_agents, 4)

    def test_model_tier_assignment(self):
        bp = build_ai_swarm_blueprint(title="Test", niche="ai_agents_automation")
        # Wave 1 should be Helium
        self.assertEqual(bp.waves[0].model_tier, _MODEL_HELIUM)

    def test_source_url_inclusion(self):
        url = "https://github.com/example"
        bp = build_ai_swarm_blueprint(title="Test", source_url=url)
        self.assertIn(url, bp.swarm_plan_workers[0]["prompt"])

    def test_milestone_formatting(self):
        bp = build_ai_swarm_blueprint(title="Test")
        self.assertIn("50%", bp.milestone_split)

    def test_niche_keyword_specificity(self):
        bp = build_ai_swarm_blueprint(title="Data pipeline with parquet", niche="")
        self.assertEqual(bp.niche, "scrapers_etl_apis")

    def test_robustness_on_bad_rate(self):
        bp = build_ai_swarm_blueprint(title="Test", usd_kzt_rate=-1.0)
        self.assertGreater(bp.net_kzt_on_card, 0)

if __name__ == '__main__':
    unittest.main()