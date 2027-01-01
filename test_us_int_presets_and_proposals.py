import unittest
import os
from unittest.mock import patch
from pathlib import Path
from source_presets import get_preset, is_us_usd_card_preset, RADAR_PRESETS
from contracts import load_bot_config, SOURCE_SUPERTEAM, SOURCE_TG_WEB
from proposal_generator import generate_proposal_pack
from contracts import Lead, SOURCE_GITHUB

class TestUSPresetsAndProposals(unittest.TestCase):
    def setUp(self):
        self.us_presets = ["us_usd_card_hunter", "us_startup_contracts", "us_high_ticket_dev"]

    def test_preset_names_in_card_mode(self):
        for name in self.us_presets:
            self.assertTrue(is_us_usd_card_preset(name))
            self.assertIn(name, RADAR_PRESETS)

    def test_non_us_presets_not_in_card_mode(self):
        self.assertFalse(is_us_usd_card_preset("full_radar"))
        self.assertFalse(is_us_usd_card_preset("crypto_bounty_hunter"))

    def test_preset_source_constraints(self):
        for name in self.us_presets:
            preset = get_preset(name)
            self.assertNotIn(SOURCE_SUPERTEAM, preset.sources)
            self.assertNotIn(SOURCE_TG_WEB, preset.sources)
            self.assertEqual(len(preset.tg_web_channels), 0)
            self.assertEqual(len(preset.superteam_targets), 0)

    def test_preset_query_safety(self):
        for name in self.us_presets:
            preset = get_preset(name)
            for q in preset.github_queries:
                tokens = q.lower().split()
                for token in tokens:
                    if not token.startswith("-"):
                        self.assertNotIn("crypto", token)
                        self.assertNotIn("solana", token)
                        self.assertNotIn("usdt", token)

    def test_bot_config_env_parsing(self):
        with patch.dict(os.environ, {"US_USD_CARD_MODE": "true"}):
            config = load_bot_config(require_bot_credentials=False, require_mtproto_credentials=False)
            self.assertTrue(config.us_usd_card_mode)

    def test_bot_config_env_parsing_false(self):
        with patch.dict(os.environ, {"US_USD_CARD_MODE": "false"}):
            config = load_bot_config(require_bot_credentials=False, require_mtproto_credentials=False)
            self.assertFalse(config.us_usd_card_mode)

    def test_proposal_generator_us_mode_output(self):
        lead = Lead(
            chat_id="test",
            message_id=1,
            text="We need a contract developer for our startup in California.",
            title="US Startup Developer",
            source_type=SOURCE_GITHUB
        )
        pack = generate_proposal_pack(lead, us_usd_card_mode=True)
        self.assertEqual(pack.language, "en")
        self.assertIn("USD", pack.payment_hook)
        self.assertNotIn("crypto", pack.detailed_bid.lower())
        self.assertNotIn("USDT", pack.detailed_bid.upper())

    def test_proposal_generator_us_no_crypto_mention(self):
        lead = Lead(
            chat_id="test",
            message_id=1,
            text="Hire someone for US payments.",
            title="Dev",
            source_type=SOURCE_GITHUB
        )
        pack = generate_proposal_pack(lead, us_usd_card_mode=True)
        self.assertNotIn("crypto", pack.github_claim.lower())

    def test_us_high_ticket_preset_values(self):
        preset = get_preset("us_high_ticket_dev")
        self.assertGreaterEqual(preset.min_budget_usd, 500.0)
        self.assertTrue(preset.no_legal_docs_only)

    def test_us_startup_preset_values(self):
        preset = get_preset("us_startup_contracts")
        self.assertGreaterEqual(preset.min_budget_usd, 200.0)

    def test_card_hunter_rss_feeds_presence(self):
        preset = get_preset("us_usd_card_hunter")
        self.assertGreater(len(preset.rss_feeds), 5)
        self.assertIn("https://remoteok.com/api", preset.rss_feeds)

    def test_lead_proposal_pack_structure(self):
        lead = Lead(chat_id="x", message_id=1, text="Hello world")
        pack = generate_proposal_pack(lead, us_usd_card_mode=True)
        self.assertTrue(len(pack.short_dm) > 0)
        self.assertTrue(len(pack.detailed_bid) > 0)
        self.assertTrue(len(pack.github_claim) > 0)

    def test_bot_config_defaults_false(self):
        import os as _os
        from unittest.mock import patch as _patch

        with _patch.dict(_os.environ, {}, clear=True):
            config = load_bot_config(env_path=None, require_bot_credentials=False, require_mtproto_credentials=False)
        self.assertFalse(config.us_usd_card_mode)

    def test_is_us_preset_logic_robust(self):
        self.assertTrue(is_us_usd_card_preset("us-usd-card-hunter"))
        self.assertTrue(is_us_usd_card_preset("US_USD_CARD_HUNTER"))
        self.assertTrue(is_us_usd_card_preset("  us_usd_card_hunter  "))

    def test_proposal_pack_language_en_for_us_mode(self):
        lead = Lead(chat_id="x", message_id=1, text="Russian text but in US mode")
        pack = generate_proposal_pack(lead, us_usd_card_mode=True)
        self.assertEqual(pack.language, "en")
