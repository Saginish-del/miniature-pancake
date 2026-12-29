"""Standalone async CLI auditor for No-Docs & No-KYC source purity."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
import inspect
import json
from pathlib import Path
import re
import sys
from typing import Any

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

DEFAULT_AUDIT_SOURCES: tuple[SourceType, ...] = (
    SOURCE_SUPERTEAM,
    SOURCE_TG_WEB,
    SOURCE_GITHUB,
    SOURCE_RSS,
)
ALLOWED_AUDIT_SOURCES: frozenset[str] = frozenset((*DEFAULT_AUDIT_SOURCES, SOURCE_REDDIT))

VERDICT_KEEP_CLEAN = "KEEP_CLEAN"
VERDICT_REVIEW_MIXED = "REVIEW_MIXED"
VERDICT_PURGE_KYC_WALL = "PURGE_KYC_WALL"
VERDICT_PURGE_DOCS_HEAVY = "PURGE_DOCS_HEAVY"
VERDICT_EMPTY = "EMPTY"

_FALLBACK_PLATFORM_WALL_RE = re.compile(
    r"\b(?:kyc|identity\s+verification|verify\s+your\s+identity|passport|government\s+id|"
    r"driver'?s\s+license|selfie\s+verification|tax\s+id|ssn|ein|w-?9|w-?8ben|"
    r"upwork|fiverr|toptal|freelancer\.com|deactivated|platform\s+fee|escrow\s+account|"
    r"верификаци[яи]|паспорт|подтвердите\s+личность|селфи)\b",
    re.IGNORECASE,
)
_FALLBACK_DOCS_RE = re.compile(
    r"\b(?:ип|ооо|самозанятость|самозанятый|нпд|оформление\s+по\s+тк|тк\s+рф|"
    r"договор\s+гпх|гпх|безналичный\s+расчет|по\s+безналу|закрывающие\s+документы|"
    r"акт\s+выполненных\s+работ|счет\s+на\s+оплату|1099|w-?2|corp-?to-?corp|c2c|"
    r"legal\s+entity|llc\s+required|invoice\s+required|tax\s+form|vat\s+invoice)",
    re.IGNORECASE,
)
_FALLBACK_DIRECT_CONTACT_RE = re.compile(
    r"(?:@[a-zA-Z0-9_]{4,32}|t\.me/[a-zA-Z0-9_]{4,32}|"
    r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}|"
    r"\b(?:dm|pm|telegram|tg|discord|whatsapp|signal|matrix|github\.com/[^/]+/[^/]+/issues/\d+)\b)",
    re.IGNORECASE,
)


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


def _extract_item_fields(item: Any, default_source_type: str, default_target: str) -> dict[str, str]:
    if isinstance(item, dict):
        getter = item.get
    else:
        def getter(key: str, default: Any = "") -> Any:
            return getattr(item, key, default)

    title = str(getter("title", "") or "").strip()
    body = str(getter("body", "") or "").strip()
    text = str(getter("text", "") or "").strip()
    if not text:
        text = "\n".join(part for part in (title, body) if part).strip()
    return {
        "text": text,
        "title": title,
        "url": str(getter("url", "") or "").strip(),
        "contact": str(getter("contact", "") or "").strip(),
        "author": str(getter("author", "") or "").strip(),
        "source_key": str(getter("source_key", "") or default_target).strip(),
        "source_type": str(getter("source_type", "") or default_source_type).strip(),
    }


def _call_with_supported_kwargs(func: Any, text: str, kwargs: dict[str, str]) -> Any:
    try:
        sig = inspect.signature(func)
    except (TypeError, ValueError):
        return func(text)
    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return func(text, **kwargs)
    filtered = {k: v for k, v in kwargs.items() if k in params}
    return func(text, **filtered)


def _interpret_docs_kyc_result(res: Any) -> tuple[bool, bool]:
    """Return (is_platform_wall, is_docs_blocked) from diverse shield return shapes."""
    if isinstance(res, dict):
        plat = bool(
            res.get("platform_wall")
            or res.get("is_platform_wall")
            or res.get("requires_kyc")
            or res.get("kyc_blocked")
        )
        docs = bool(
            res.get("docs_blocked")
            or res.get("requires_docs")
            or res.get("requires_legal_docs")
        )
        blocked = bool(res.get("blocked") or res.get("is_blocked"))
        cat = str(res.get("category", "") or res.get("reason", "")).lower()
        if not plat and not docs and blocked:
            if any(k in cat for k in ("kyc", "platform", "wall", "identity", "passport", "account")):
                plat = True
            else:
                docs = True
        return plat, docs

    if isinstance(res, tuple):
        blocked = bool(res[0]) if res else False
        reason = str(res[1]).lower() if len(res) > 1 else ""
        if not blocked:
            return False, False
        if any(k in reason for k in ("kyc", "platform", "wall", "identity", "passport", "account")):
            return True, False
        return False, True

    if isinstance(res, bool):
        return False, res

    plat = bool(
        getattr(res, "platform_wall", False)
        or getattr(res, "is_platform_wall", False)
        or getattr(res, "requires_kyc", False)
        or getattr(res, "kyc_blocked", False)
    )
    docs = bool(
        getattr(res, "docs_blocked", False)
        or getattr(res, "requires_docs", False)
        or getattr(res, "requires_legal_docs", False)
    )
    blocked = bool(getattr(res, "blocked", False) or getattr(res, "is_blocked", False))
    cat = str(getattr(res, "category", "") or getattr(res, "reason", "")).lower()
    if not plat and not docs and blocked:
        if any(k in cat for k in ("kyc", "platform", "wall", "identity", "passport", "account")):
            plat = True
        else:
            docs = True
    return plat, docs


def _inspect_docs_and_kyc(fields: dict[str, str]) -> tuple[bool, bool]:
    text = fields["text"]
    try:
        from docs_and_kyc_shield import inspect_docs_and_kyc  # type: ignore[import-not-found]
    except ImportError:
        plat = bool(_FALLBACK_PLATFORM_WALL_RE.search(f"{text} {fields['url']}"))
        docs = bool(_FALLBACK_DOCS_RE.search(text))
        return plat, docs

    kwargs = {
        "url": fields["url"],
        "title": fields["title"],
        "source_key": fields["source_key"],
        "source_type": fields["source_type"],
    }
    res = _call_with_supported_kwargs(inspect_docs_and_kyc, text, kwargs)
    return _interpret_docs_kyc_result(res)


def _interpret_direct_contact_result(res: Any) -> bool:
    if isinstance(res, dict):
        for key in ("is_direct", "has_direct_contact", "direct_ok", "verified", "ok", "passed"):
            if key in res:
                return bool(res[key])
        return False
    if isinstance(res, tuple):
        return bool(res[0]) if res else False
    if isinstance(res, bool):
        return res
    for attr in ("is_direct", "has_direct_contact", "direct_ok", "verified", "ok", "passed"):
        if hasattr(res, attr):
            return bool(getattr(res, attr))
    return bool(res)


def _verify_direct_contact(fields: dict[str, str]) -> bool:
    text = fields["text"]
    try:
        from direct_contact_verifier import verify_direct_contact  # type: ignore[import-not-found]
    except ImportError:
        combined = " ".join((text, fields["contact"], fields["url"]))
        return bool(_FALLBACK_DIRECT_CONTACT_RE.search(combined))

    kwargs = {
        "contact": fields["contact"],
        "author": fields["author"],
        "url": fields["url"],
        "source_type": fields["source_type"],
        "source_key": fields["source_key"],
    }
    res = _call_with_supported_kwargs(verify_direct_contact, text, kwargs)
    return _interpret_direct_contact_result(res)


def _determine_verdict(fetched: int, platform_wall: int, docs_blocked: int, purity_pct: float) -> str:
    if fetched <= 0:
        return VERDICT_EMPTY
    plat_ratio = platform_wall / fetched
    docs_ratio = docs_blocked / fetched
    if plat_ratio >= 0.4 and platform_wall >= docs_blocked:
        return VERDICT_PURGE_KYC_WALL
    if docs_ratio >= 0.4:
        return VERDICT_PURGE_DOCS_HEAVY
    if purity_pct >= 60.0 and (plat_ratio + docs_ratio) <= 0.2:
        return VERDICT_KEEP_CLEAN
    return VERDICT_REVIEW_MIXED


def evaluate_source_purity(
    source_type: str,
    target: str,
    items: Sequence[Any],
    *,
    error: str = "",
) -> dict[str, Any]:
    """Compute No-Docs & No-KYC purity metrics and verdict for a single source.

    Pure testable helper that accepts ExternalItem instances or dict-like items.
    """
    fetched = len(items)
    platform_wall = 0
    docs_blocked = 0
    direct_ok = 0

    for item in items:
        fields = _extract_item_fields(item, source_type, target)
        is_plat, is_docs = _inspect_docs_and_kyc(fields)
        if is_plat:
            platform_wall += 1
            continue
        if is_docs:
            docs_blocked += 1
            continue
        if _verify_direct_contact(fields):
            direct_ok += 1

    purity_pct = round((direct_ok / fetched) * 100.0, 1) if fetched > 0 else 0.0
    verdict = _determine_verdict(fetched, platform_wall, docs_blocked, purity_pct)
    return {
        "source_type": str(source_type),
        "target": str(target),
        "fetched": fetched,
        "platform_wall": platform_wall,
        "docs_blocked": docs_blocked,
        "direct_ok": direct_ok,
        "purity_pct": purity_pct,
        "verdict": verdict,
        "error": error or "",
    }


def _truncate(val: str, width: int) -> str:
    return val if len(val) <= width else val[: width - 1] + "…"


def _row_sort_key(row: dict[str, Any]) -> tuple[float, int, int, int, str, str]:
    return (
        -float(row["purity_pct"]),
        -int(row["direct_ok"]),
        int(row["platform_wall"]) + int(row["docs_blocked"]),
        -int(row["fetched"]),
        str(row["source_type"]),
        str(row["target"]),
    )


def _render_table(rows: Sequence[dict[str, Any]]) -> str:
    header = (
        f"{'TYPE':<9}  {'TARGET':<34}  {'FETCH':>5}  {'PLAT_WALL':>9}  "
        f"{'DOCS_BLK':>8}  {'DIRECT_OK':>9}  {'PURITY_%':>8}  {'VERDICT':<16}"
    )
    sep = "-" * len(header)
    lines = ["No-Docs & No-KYC Purity Leaderboard", sep, header, sep]
    for r in rows:
        lines.append(
            f"{r['source_type']:<9}  {_truncate(str(r['target']), 34):<34}  "
            f"{r['fetched']:>5}  {r['platform_wall']:>9}  {r['docs_blocked']:>8}  "
            f"{r['direct_ok']:>9}  {r['purity_pct']:>7.1f}%  {r['verdict']:<16}"
        )
    lines.append(sep)
    return "\n".join(lines)


async def run_audit(source_types: Sequence[SourceType], json_out: Path | None) -> int:
    config = load_bot_config(require_bot_credentials=False, require_mtproto_credentials=False)
    sources = _build_sources(config, source_types)
    if not sources:
        print("No active sources found for the selected source types.", file=sys.stderr)
        return 1

    fetcher = ExternalRadarFetcher(config, max_concurrency=8)
    results: list[ExternalFetchResult] = await fetcher.fetch_sources(sources)
    rows = sorted(
        (
            evaluate_source_purity(res.source_type, res.target, res.items, error=res.error or "")
            for res in results
        ),
        key=_row_sort_key,
    )

    print(_render_table(rows))
    purge = [r for r in rows if r["verdict"] in (VERDICT_PURGE_KYC_WALL, VERDICT_PURGE_DOCS_HEAVY, VERDICT_EMPTY)]
    if purge:
        print("\nRecommended to review/purge:")
        for r in purge:
            suffix = f" ({_truncate(r['error'], 64)})" if r["error"] else ""
            print(f"- {r['source_type']}:{r['target']} -> {r['verdict']}{suffix}")

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "sources": rows,
            "summary": {
                "total_sources": len(rows),
                "keep_clean": sum(1 for r in rows if r["verdict"] == VERDICT_KEEP_CLEAN),
                "review_mixed": sum(1 for r in rows if r["verdict"] == VERDICT_REVIEW_MIXED),
                "purge_kyc_wall": sum(1 for r in rows if r["verdict"] == VERDICT_PURGE_KYC_WALL),
                "purge_docs_heavy": sum(1 for r in rows if r["verdict"] == VERDICT_PURGE_DOCS_HEAVY),
                "empty": sum(1 for r in rows if r["verdict"] == VERDICT_EMPTY),
            },
        }
        json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nSaved JSON purity report to {json_out}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit tg-scout sources for No-Docs & No-KYC direct-contact purity."
    )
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
