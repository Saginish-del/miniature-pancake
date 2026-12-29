"""Pytest suite auditing source_presets.RADAR_PRESETS for no-KYC / no-platform-wall purity."""

from __future__ import annotations

import re
from urllib.parse import urlparse

import pytest

from docs_and_kyc_shield import BLOCKED_KYC_PLATFORMS, inspect_docs_and_kyc
from source_presets import (
    RADAR_PRESETS,
    RadarPreset,
    build_preset_sources,
    get_preset,
    list_presets,
)

PURGED_KYC_MIRROR_CHANNELS: frozenset[str] = frozenset(
    {
        "it_zakazy",
        "zablik_orders",
        "workmasterit",
        "theyseeku",
        "job_developer",
    }
)

EXPECTED_KZ_DIRECT_CHANNELS: frozenset[str] = frozenset(
    {
        "kzfreelance",
        "program_job",
        "freelancetaverna",
        "freeworkfeed",
        "vakansii_tehspecialists",
        "job_python",
    }
)

EXPECTED_PYTHON_SNIPER_DIRECT_CHANNELS: frozenset[str] = frozenset(
    {
        "kzfreelance",
        "job_python",
        "program_job",
        "freelancetaverna",
        "freeworkfeed",
        "vakansii_tehspecialists",
        "normrabota",
    }
)

_ALL_PRESET_ITEMS = list(RADAR_PRESETS.items())


def _matches_blocked_kyc_platform(value: str) -> list[str]:
    """Return any BLOCKED_KYC_PLATFORMS tokens matched in ``value``."""
    hits: list[str] = []
    for token in BLOCKED_KYC_PLATFORMS:
        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", re.IGNORECASE)
        if pattern.search(value):
            hits.append(token)
    return hits


def test_radar_presets_not_empty() -> None:
    """Sanity check that curated presets are defined and listed consistently."""
    presets = list_presets()
    assert presets, "RADAR_PRESETS must not be empty"
    assert len(presets) == len(RADAR_PRESETS)
    assert "kz_kzt_focus" in RADAR_PRESETS
    assert "python_bot_sniper" in RADAR_PRESETS


@pytest.mark.parametrize("preset_name,preset", _ALL_PRESET_ITEMS)
def test_preset_enforces_no_legal_docs_only(preset_name: str, preset: RadarPreset) -> None:
    """(1) Every preset must enforce no_legal_docs_only=True."""
    assert preset.no_legal_docs_only is True, (
        f"Preset {preset_name!r} must have no_legal_docs_only=True"
    )


@pytest.mark.parametrize("preset_name,preset", _ALL_PRESET_ITEMS)
def test_preset_rss_feeds_have_no_blocked_kyc_domains(
    preset_name: str, preset: RadarPreset
) -> None:
    """(2) No RSS feed URL may match any domain in BLOCKED_KYC_PLATFORMS."""
    for feed_url in preset.rss_feeds:
        parsed = urlparse(feed_url)
        assert parsed.scheme in {"http", "https"}, (
            f"Preset {preset_name!r} has invalid RSS URL scheme: {feed_url!r}"
        )
        assert parsed.netloc, (
            f"Preset {preset_name!r} has RSS URL without host: {feed_url!r}"
        )

        direct_hits = _matches_blocked_kyc_platform(feed_url)
        assert not direct_hits, (
            f"Preset {preset_name!r} RSS feed {feed_url!r} matches blocked KYC "
            f"platforms: {direct_hits}"
        )

        verdict = inspect_docs_and_kyc("", url=feed_url, strict_platform_wall=True)
        assert not verdict.blocked, (
            f"Preset {preset_name!r} RSS feed {feed_url!r} was blocked by "
            f"docs_and_kyc_shield: {verdict.reason} ({verdict.matched_signals})"
        )


@pytest.mark.parametrize("preset_name,preset", _ALL_PRESET_ITEMS)
def test_preset_tg_web_channels_exclude_purged_kyc_mirrors(
    preset_name: str, preset: RadarPreset
) -> None:
    """(3) No tg_web_channels entry may include purged KYC mirror channels."""
    normalized = {ch.strip().lstrip("@").lower() for ch in preset.tg_web_channels}
    leaked_purged = sorted(normalized & PURGED_KYC_MIRROR_CHANNELS)
    assert not leaked_purged, (
        f"Preset {preset_name!r} still contains purged KYC mirror channels: "
        f"{leaked_purged}"
    )

    for channel in preset.tg_web_channels:
        direct_hits = _matches_blocked_kyc_platform(channel)
        assert not direct_hits, (
            f"Preset {preset_name!r} TG channel {channel!r} matches blocked KYC "
            f"platforms: {direct_hits}"
        )


def test_kz_kzt_focus_contains_kzfreelance_and_direct_cis_channels() -> None:
    """(4) kz_kzt_focus must contain kzfreelance and direct CIS freelance channels."""
    preset = get_preset("kz_kzt_focus")
    channels = {ch.strip().lstrip("@").lower() for ch in preset.tg_web_channels}

    assert "kzfreelance" in channels
    assert EXPECTED_KZ_DIRECT_CHANNELS.issubset(channels), (
        f"kz_kzt_focus missing expected direct CIS channels: "
        f"{sorted(EXPECTED_KZ_DIRECT_CHANNELS - channels)}"
    )
    assert preset.rss_feeds == ()
    assert preset.github_queries == ()
    assert preset.github_repos == ()
    assert preset.superteam_targets == ()
    assert not (channels & PURGED_KYC_MIRROR_CHANNELS)


def test_python_bot_sniper_contains_hn_algolia_and_direct_tg_channels() -> None:
    """(5) python_bot_sniper must include hn.algolia.com and direct TG channels."""
    preset = get_preset("python_bot_sniper")

    assert any(
        urlparse(feed).netloc.lower() == "hn.algolia.com" for feed in preset.rss_feeds
    ), f"python_bot_sniper missing hn.algolia.com feed in {preset.rss_feeds!r}"

    channels = {ch.strip().lstrip("@").lower() for ch in preset.tg_web_channels}
    assert "kzfreelance" in channels
    assert "job_python" in channels
    assert EXPECTED_PYTHON_SNIPER_DIRECT_CHANNELS.issubset(channels), (
        f"python_bot_sniper missing expected direct TG channels: "
        f"{sorted(EXPECTED_PYTHON_SNIPER_DIRECT_CHANNELS - channels)}"
    )
    assert not (channels & PURGED_KYC_MIRROR_CHANNELS)


@pytest.mark.parametrize("preset_name,preset", _ALL_PRESET_ITEMS)
def test_build_preset_sources_succeeds_without_empty_targets(
    preset_name: str, preset: RadarPreset
) -> None:
    """(6) build_preset_sources must succeed with non-empty, deduplicated targets."""
    sources = build_preset_sources(preset)
    assert sources, f"Preset {preset_name!r} built an empty source list"

    seen: set[tuple[str, str]] = set()
    for src in sources:
        assert isinstance(src.source_type, str) and src.source_type.strip(), (
            f"Preset {preset_name!r} has empty source_type: {src!r}"
        )
        assert isinstance(src.target, str) and src.target.strip(), (
            f"Preset {preset_name!r} has empty target: {src!r}"
        )
        assert src.notes == f"preset:{preset.name}"

        key = (src.source_type, src.target)
        assert key not in seen, (
            f"Preset {preset_name!r} produced duplicate source entry: {key!r}"
        )
        seen.add(key)

        verdict = inspect_docs_and_kyc(
            "",
            url=src.target if src.source_type == "rss" else "",
            source_key=f"{src.source_type}:{src.target}",
            strict_platform_wall=True,
        )
        assert not verdict.blocked, (
            f"Preset {preset_name!r} materialized blocked source {src!r}: "
            f"{verdict.reason} ({verdict.matched_signals})"
        )
