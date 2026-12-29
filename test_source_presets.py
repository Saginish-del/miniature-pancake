"""Unit tests for source_presets.py."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import html
import unittest

from contracts import (
    DEFAULT_GITHUB_QUERIES,
    DEFAULT_GITHUB_REPOS,
    DEFAULT_MIN_BUDGET_USD,
    DEFAULT_MIN_SCORE,
    DEFAULT_RSS_FEEDS,
    DEFAULT_SUPERTEAM_TARGETS,
    DEFAULT_TG_WEB_CHANNELS,
    SOURCE_GITHUB,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
    ExternalSource,
)
from source_presets import (
    RADAR_PRESETS,
    RadarPreset,
    build_preset_sources,
    format_presets_html,
    get_preset,
    list_presets,
)

EXPECTED_PRESET_NAMES = (
    "kz_kzt_focus",
    "crypto_bounty_hunter",
    "appsec_auditor",
    "python_bot_sniper",
    "full_radar",
    "us_usd_card_hunter",
    "us_startup_contracts",
    "us_high_ticket_dev",
    "us_ai_swarm_direct",
)


class TestSourcePresets(unittest.TestCase):
    """Tests for curated radar presets registry and helpers."""

    def test_all_five_presets_exist_in_registry_and_list(self) -> None:
        self.assertEqual(tuple(RADAR_PRESETS.keys()), EXPECTED_PRESET_NAMES)
        presets = list_presets()
        self.assertEqual(len(presets), len(EXPECTED_PRESET_NAMES))
        self.assertEqual(tuple(p.name for p in presets), EXPECTED_PRESET_NAMES)
        for key, preset in RADAR_PRESETS.items():
            self.assertIsInstance(preset, RadarPreset)
            self.assertEqual(preset.name, key)
            self.assertTrue(preset.title)
            self.assertTrue(preset.description)
            self.assertTrue(preset.sources)

    def test_preset_is_frozen(self) -> None:
        preset = get_preset("kz_kzt_focus")
        with self.assertRaises(FrozenInstanceError):
            preset.min_score = 99  # type: ignore[misc]

    def test_get_preset_lookup_and_normalization(self) -> None:
        for name in EXPECTED_PRESET_NAMES:
            self.assertIs(get_preset(name), RADAR_PRESETS[name])
            self.assertIs(get_preset(name.upper()), RADAR_PRESETS[name])
            self.assertIs(get_preset(f"  {name.replace('_', '-')}  "), RADAR_PRESETS[name])

    def test_get_preset_unknown_raises_key_error(self) -> None:
        for bad_name in ("nonexistent", "", "   "):
            with self.assertRaises(KeyError) as ctx:
                get_preset(bad_name)
            msg = str(ctx.exception)
            for available in EXPECTED_PRESET_NAMES:
                self.assertIn(available, msg)

    def test_crypto_bounty_hunter_details(self) -> None:
        preset = get_preset("crypto_bounty_hunter")
        self.assertTrue(preset.crypto_kzt_only)
        self.assertTrue(preset.no_legal_docs_only)
        self.assertIn(SOURCE_SUPERTEAM, preset.sources)
        self.assertIn("bounty", preset.superteam_targets)
        self.assertTrue(
            any("ton-society" in repo for repo in preset.github_repos),
            f"Expected ton-society repo in {preset.github_repos}",
        )
        self.assertEqual(preset.github_queries, DEFAULT_GITHUB_QUERIES)

    def test_kz_kzt_focus_details(self) -> None:
        preset = get_preset("kz_kzt_focus")
        self.assertFalse(preset.crypto_kzt_only)
        self.assertTrue(preset.no_legal_docs_only)
        self.assertIn(SOURCE_TG_WEB, preset.sources)
        self.assertIn("kzfreelance", preset.tg_web_channels)
        self.assertFalse(
            any("fl.ru" in url or "freelancehunt" in url or "kwork" in url for url in preset.rss_feeds),
            f"KYC-walled exchange RSS must NOT be in kz_kzt_focus: {preset.rss_feeds}",
        )
        for bad_ch in ("it_zakazy", "workmasterit", "zablik_orders"):
            self.assertNotIn(bad_ch, preset.tg_web_channels)

    def test_full_radar_matches_contract_defaults(self) -> None:
        preset = get_preset("full_radar")
        self.assertEqual(preset.tg_web_channels, DEFAULT_TG_WEB_CHANNELS)
        self.assertEqual(preset.github_queries, DEFAULT_GITHUB_QUERIES)
        self.assertEqual(preset.github_repos, DEFAULT_GITHUB_REPOS)
        self.assertEqual(preset.rss_feeds, DEFAULT_RSS_FEEDS)
        self.assertEqual(preset.superteam_targets, DEFAULT_SUPERTEAM_TARGETS)
        self.assertEqual(preset.min_score, DEFAULT_MIN_SCORE)
        self.assertEqual(preset.min_budget_usd, DEFAULT_MIN_BUDGET_USD)

    def test_build_preset_sources_returns_valid_external_sources(self) -> None:
        for preset in list_presets():
            built = build_preset_sources(preset)
            self.assertGreater(len(built), 0)
            seen: set[tuple[str, str]] = set()
            for src in built:
                self.assertIsInstance(src, ExternalSource)
                self.assertIn(
                    src.source_type,
                    (SOURCE_TG_WEB, SOURCE_GITHUB, SOURCE_RSS, SOURCE_SUPERTEAM),
                )
                self.assertTrue(src.target)
                self.assertEqual(src.notes, f"preset:{preset.name}")
                key = (src.source_type, src.target)
                self.assertNotIn(key, seen)
                seen.add(key)

    def test_build_preset_sources_deduplicates_and_skips_empty(self) -> None:
        custom = RadarPreset(
            name="custom_test",
            title="Custom",
            description="Custom preset for dedup test",
            sources=(SOURCE_TG_WEB, SOURCE_GITHUB, SOURCE_RSS, SOURCE_SUPERTEAM),
            tg_web_channels=("kzfreelance", "@KzFreelance", ""),
            github_queries=("is:issue is:open bounty", "is:issue is:open bounty"),
            github_repos=("ton-society/grants-and-bounties", "ton-society/grants-and-bounties", ""),
            rss_feeds=("https://example.com/feed.xml", "https://example.com/feed.xml"),
            superteam_targets=("bounty", "bounties"),
            min_score=70,
            min_budget_usd=20.0,
            crypto_kzt_only=False,
            no_legal_docs_only=True,
        )
        built = build_preset_sources(custom)
        keys = [(s.source_type, s.target) for s in built]
        self.assertEqual(
            keys,
            [
                (SOURCE_TG_WEB, "kzfreelance"),
                (SOURCE_GITHUB, "is:issue is:open bounty"),
                (SOURCE_GITHUB, "ton-society/grants-and-bounties"),
                (SOURCE_RSS, "https://example.com/feed.xml"),
                (SOURCE_SUPERTEAM, "bounty"),
            ],
        )

    def test_format_presets_html(self) -> None:
        rendered = format_presets_html()
        self.assertIn("<b>Radar Presets</b>", rendered)
        self.assertIn("<code>/preset &lt;name&gt;</code>", rendered)
        for preset in list_presets():
            self.assertIn(html.escape(preset.title), rendered)
            self.assertIn(f"<code>{html.escape(preset.name)}</code>", rendered)
            self.assertIn(html.escape(preset.description), rendered)
            self.assertIn(f"score≥{preset.min_score}", rendered)
            self.assertIn(f"budget≥${preset.min_budget_usd:g}", rendered)
            if preset.crypto_kzt_only:
                self.assertIn("crypto/KZT-only", rendered)
            if preset.no_legal_docs_only:
                self.assertIn("no-legal-docs", rendered)
            built_count = len(build_preset_sources(preset))
            self.assertIn(f"Sources ({built_count}):", rendered)


if __name__ == "__main__":
    unittest.main()
