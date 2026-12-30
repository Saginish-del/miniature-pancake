from __future__ import annotations
from dataclasses import dataclass, asdict
import re
import json
from typing import Any, Sequence

from us_usd_policy import inspect_us_usd_order
from us_rate_normalizer import parse_us_rate

@dataclass(slots=True, frozen=True)
class USSourceAuditRow:
    source_key: str
    fetched_count: int
    allowed_count: int
    crypto_rejected: int
    w2_us_only_rejected: int
    scam_rejected: int
    with_usd_rate: int
    with_direct_contact: int
    avg_usd: float
    purity_pct: float
    verdict: str
    error: str

_MAX_SCAN_CHARS = 3500
_DIRECT_CONTACT_RE = re.compile(r"(?:t\.me/|@[a-zA-Z0-9_]{4,32}|[a-zA-Z0-9._%+-]{1,64}@[a-zA-Z0-9.-]{1,128}\.[a-zA-Z]{2,12})", re.IGNORECASE)
_SCAM_RE = re.compile(r"\b(?:scam|fake|click\s+here|unauthorized|fraud|phishing|nigerian|too\s+good\s+to\s+be\s+true)\b", re.IGNORECASE)

def _extract_fields(item: Any) -> dict[str, str]:
    getter = item.get if isinstance(item, dict) else lambda k, d: getattr(item, k, d)
    url = str(getter("url", "") or "") or str(getter("msg_link", "") or "")
    return {
        "text": str(getter("text", "") or ""),
        "title": str(getter("title", "") or ""),
        "url": url,
        "contact": str(getter("contact", "") or ""),
    }

def audit_us_items_for_source(source_key: str, items: Sequence[Any], *, error: str = '') -> USSourceAuditRow:
    fetched = len(items)
    if fetched == 0:
        return USSourceAuditRow(source_key, 0, 0, 0, 0, 0, 0, 0, 0.0, 0.0, 'EMPTY_OR_ERROR', error)

    allowed_count = 0
    crypto_rejected = 0
    w2_us_only_rejected = 0
    scam_rejected = 0
    with_usd_rate = 0
    with_direct_contact = 0
    usd_sums = []

    for item in items:
        f = _extract_fields(item)
        text = f"{f['title']} {f['text']}"[:_MAX_SCAN_CHARS]

        if _SCAM_RE.search(text):
            scam_rejected += 1
            continue

        verdict = inspect_us_usd_order(text, title=f['title'], url=f['url'], source_key=source_key, require_explicit_usd=False)
        if not verdict.allowed:
            if verdict.crypto_rejected: crypto_rejected += 1
            elif verdict.us_residency_w2_rejected: w2_us_only_rejected += 1
            continue

        allowed_count += 1
        rate = parse_us_rate(text, title=f['title'])
        if rate.has_usd_rate:
            with_usd_rate += 1
            avg = (rate.min_usd + rate.max_usd) / 2.0 if rate.min_usd and rate.max_usd else (rate.min_usd or rate.max_usd or 0.0)
            usd_sums.append(avg)
        
        if _DIRECT_CONTACT_RE.search(f"{f['contact']} {f['url']} {text}"[:_MAX_SCAN_CHARS]):
            with_direct_contact += 1

    purity_pct = (allowed_count / fetched) * 100.0
    avg_usd = sum(usd_sums) / len(usd_sums) if usd_sums else 0.0

    if crypto_rejected / fetched >= 0.40:
        verdict = 'PURGE_CRYPTO'
    elif w2_us_only_rejected / fetched >= 0.70 and allowed_count == 0:
        verdict = 'PURGE_US_ONLY_W2'
    elif purity_pct >= 50.0 and allowed_count >= 1:
        verdict = 'KEEP_US_GOLD'
    else:
        verdict = 'KEEP_US_MIXED'

    return USSourceAuditRow(source_key, fetched, allowed_count, crypto_rejected, w2_us_only_rejected, scam_rejected, with_usd_rate, with_direct_contact, round(avg_usd, 2), round(purity_pct, 1), verdict, error)

def format_us_audit_table(rows: Sequence[USSourceAuditRow]) -> str:
    header = f"{'KEY':<15} {'FETCH':>6} {'ALLOWED':>8} {'PURITY%':>8} {'AVG_USD':>10} {'VERDICT':<16}"
    lines = [header, "-" * len(header)]
    for r in rows:
        lines.append(f"{r.source_key:<15} {r.fetched_count:>6} {r.allowed_count:>8} {r.purity_pct:>7.1f}% {r.avg_usd:>10.0f} {r.verdict:<16}")
    return "\n".join(lines)

def audit_results_to_json(rows: Sequence[USSourceAuditRow]) -> str:
    return json.dumps([asdict(r) for r in rows], indent=2)
