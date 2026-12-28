"""Standalone async CLI to audit live tg-scout order sources and print a leaderboard."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import sys

from contracts import (
    BotConfig,
    ExternalFetchResult,
    ExternalSource,
    SOURCE_GITHUB,
    SOURCE_REDDIT,
    SOURCE_RSS,
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
    SourceType,
    load_bot_config,
)
from external_sources import ExternalRadarFetcher
from llm_filter import prefilter_post
from payment_policy import detect_legal_docs_requirement, is_crypto_or_kzt_payable
from source_health import compute_health_score

DEFAULT_AUDIT_SOURCES: tuple[SourceType, ...] = (
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
    SOURCE_GITHUB,
    SOURCE_RSS,
)
ALLOWED_AUDIT_SOURCES: frozenset[str] = frozenset((*DEFAULT_AUDIT_SOURCES, SOURCE_REDDIT))


@dataclass(slots=True)
class SourceAuditRow:
    """Audit metrics for a single configured source."""

    source_type: str
    target: str
    fetched_count: int = 0
    legal_docs_blocked: int = 0
    clean_candidates: int = 0
    crypto_or_kzt_hits: int = 0
    health_score: int = 0
    error: str = ""

    @property
    def sort_key(self) -> tuple[int, int, int]:
        return (self.clean_candidates, self.crypto_or_kzt_hits, self.health_score)


def _parse_sources_arg(raw: str) -> list[SourceType]:
    selected: list[SourceType] = []
    for part in raw.split(","):
        name = part.strip().lower()
        if not name:
            continue
        if name not in ALLOWED_AUDIT_SOURCES:
            raise ValueError(
                f"Unsupported source type {name!r}; choose from {sorted(ALLOWED_AUDIT_SOURCES)}"
            )
        if name not in selected:
            selected.append(name)  # type: ignore[arg-type]
    return selected or list(DEFAULT_AUDIT_SOURCES)


def _build_sources(config: BotConfig, source_types: Sequence[SourceType]) -> list[ExternalSource]:
    sources: list[ExternalSource] = []
    seen: set[tuple[SourceType, str]] = set()

    def _add(stype: SourceType, target: str) -> None:
        src = ExternalSource(source_type=stype, target=target, is_active=True)
        key = (src.source_type, src.target)
        if src.target and key not in seen:
            seen.add(key)
            sources.append(src)

    for stype in source_types:
        if stype == SOURCE_SUPERTEAM:
            for tgt in config.superteam_targets:
                _add(SOURCE_SUPERTEAM, tgt)
        elif stype == SOURCE_TG_WEB:
            for tgt in config.tg_web_channels:
                _add(SOURCE_TG_WEB, tgt)
        elif stype == SOURCE_GITHUB:
            for tgt in (*config.github_queries, *config.github_repos):
                _add(SOURCE_GITHUB, tgt)
        elif stype == SOURCE_RSS:
            for tgt in config.rss_feeds:
                _add(SOURCE_RSS, tgt)
        elif stype == SOURCE_REDDIT:
            for tgt in config.reddit_subreddits:
                _add(SOURCE_REDDIT, tgt)
    return sources


def _passes_prefilter(text: str) -> bool:
    res = prefilter_post(text)
    return bool(res[0]) if isinstance(res, tuple) else bool(res)


def _evaluate_result(result: ExternalFetchResult) -> SourceAuditRow:
    fetched = len(result.items)
    legal_blocked = 0
    clean_candidates = 0
    crypto_or_kzt_hits = 0

    for item in result.items:
        text = (item.text or "").strip()
        requires_legal, _ = detect_legal_docs_requirement(text)
        if requires_legal:
            legal_blocked += 1
            continue
        if _passes_prefilter(text):
            clean_candidates += 1
            if item.is_crypto_hint or is_crypto_or_kzt_payable(text, source_key=item.source_key):
                crypto_or_kzt_hits += 1

    error_streak = 1 if result.error else 0
    score = compute_health_score(fetched, clean_candidates, legal_blocked, error_streak)
    return SourceAuditRow(
        source_type=result.source_type,
        target=result.target,
        fetched_count=fetched,
        legal_docs_blocked=legal_blocked,
        clean_candidates=clean_candidates,
        crypto_or_kzt_hits=crypto_or_kzt_hits,
        health_score=score,
        error=result.error or "",
    )


def _truncate(val: str, width: int) -> str:
    return val if len(val) <= width else val[: width - 1] + "…"


def _render_table(rows: Sequence[SourceAuditRow]) -> str:
    header = (
        f"{'#':>2}  {'TYPE':<9}  {'TARGET':<34}  {'FETCH':>5}  "
        f"{'HR_BLK':>6}  {'CLEAN':>5}  {'PAY':>3}  {'SCORE':>5}  ERROR"
    )
    sep = "-" * len(header)
    lines = ["Source Quality Leaderboard", sep, header, sep]
    for idx, r in enumerate(rows, start=1):
        lines.append(
            f"{idx:>2}  {r.source_type:<9}  {_truncate(r.target, 34):<34}  "
            f"{r.fetched_count:>5}  {r.legal_docs_blocked:>6}  {r.clean_candidates:>5}  "
            f"{r.crypto_or_kzt_hits:>3}  {r.health_score:>5}  {_truncate(r.error, 40)}"
        )
    lines.append(sep)
    return "\n".join(lines)


def _find_disable_recommendations(rows: Sequence[SourceAuditRow]) -> list[str]:
    recs: list[str] = []
    for r in rows:
        if r.error:
            recs.append(f"- {r.source_type}:{r.target} -> error ({_truncate(r.error, 72)})")
        elif r.fetched_count == 0:
            recs.append(f"- {r.source_type}:{r.target} -> dead/empty (0 items fetched)")
        elif r.legal_docs_blocked > 0 and r.clean_candidates == 0 and r.legal_docs_blocked == r.fetched_count:
            recs.append(f"- {r.source_type}:{r.target} -> 100% HR/legal-docs spam ({r.legal_docs_blocked}/{r.fetched_count})")
    return recs


async def run_audit(source_types: Sequence[SourceType], json_out: Path | None) -> int:
    config = load_bot_config(require_bot_credentials=False, require_mtproto_credentials=False)
    sources = _build_sources(config, source_types)
    if not sources:
        print("No active sources found for the selected source types.", file=sys.stderr)
        return 1

    fetcher = ExternalRadarFetcher(config, max_concurrency=8)
    results = await fetcher.fetch_sources(sources)
    rows = sorted((_evaluate_result(res) for res in results), key=lambda r: r.sort_key, reverse=True)

    print(_render_table(rows))
    recs = _find_disable_recommendations(rows)
    print("\nRecommended to disable:")
    print("\n".join(recs) if recs else "- None (all audited sources returned usable or non-spam data).")

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "sources": [asdict(r) for r in rows],
            "disable_recommendations": recs,
        }
        json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nSaved JSON audit report to {json_out}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit configured tg-scout live order sources.")
    parser.add_argument(
        "--sources",
        default=",".join(DEFAULT_AUDIT_SOURCES),
        help="Comma-separated source types (default: superteam,tg_web,github,rss)",
    )
    parser.add_argument("--json-out", type=Path, default=None, help="Optional path to save JSON report")
    args = parser.parse_args(argv)
    return asyncio.run(run_audit(_parse_sources_arg(args.sources), args.json_out))


if __name__ == "__main__":
    raise SystemExit(main())
