"""Cross-source order deduplication and lead-merging engine for tg-scout radar.

Collapses cross-posted freelance orders across Telegram channels, FL.ru,
Freelancehunt, Reddit, and GitHub while keeping the richest copy (direct
@contact, explicit budget, KZT/Crypto flags, higher score, merged metadata).
"""

from __future__ import annotations

from dataclasses import replace
import re
from typing import Sequence

from contracts import (
    Lead,
    compute_canonical_text_hash,
    compute_token_jaccard,
    extract_dedup_fingerprint,
)

_URL_RE = re.compile(r"(?:https?://\S+|(?:www\.)?t(?:elegram)?\.me/\S+)", re.IGNORECASE)
_TAG_RE = re.compile(
    r"(?:\[\s*(?:hiring|task|paid|bounty|for\s*hire|offer|urgent|crypto|btc|usdt)[^\]]*\]"
    r"|\(\s*(?:hiring|task|paid|bounty)[^)]*\))",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")
_DIRECT_CONTACT_RE = re.compile(r"(?:@[a-z0-9_]{3,}|t\.me/[a-z0-9_]{3,}|\b[\w.+-]+@[\w-]+\.[\w.-]+\b)", re.IGNORECASE)

_PLACEHOLDER_VALUES: frozenset[str] = frozenset(
    {"", "не указан", "не указано", "не указана", "unknown", "n/a", "none", "-", "—"}
)


def _clean_text(text: str) -> str:
    cleaned = _URL_RE.sub(" ", text or "")
    cleaned = _TAG_RE.sub(" ", cleaned)
    return _WS_RE.sub(" ", cleaned).strip()


def _lead_text(lead: Lead) -> str:
    text = (lead.text or "").strip()
    title = (lead.title or "").strip()
    if title and title.lower() not in text[: max(len(title) + 20, 120)].lower():
        return f"{title}\n{text}".strip()
    return text


def _is_explicit(value: str | None) -> bool:
    return bool(value and value.strip().lower() not in _PLACEHOLDER_VALUES)


def _has_direct_contact(contact: str | None) -> bool:
    return bool(contact and _DIRECT_CONTACT_RE.search(contact))


def _merge_unique(first: Sequence[str], second: Sequence[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for item in (*first, *second):
        val = str(item).strip()
        key = val.lower()
        if val and key not in seen:
            seen.add(key)
            merged.append(val)
    return merged


def _set_jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def compute_shingle_set(text: str, *, k: int = 3) -> frozenset[str]:
    """Return word k-shingles over normalized lowercase tokens."""
    size = max(1, int(k))
    tokens = [tok for tok in _WORD_RE.findall(_clean_text(text).lower()) if len(tok) >= 2]
    if not tokens:
        return frozenset()
    if len(tokens) < size:
        return frozenset({" ".join(tokens)})
    return frozenset(" ".join(tokens[i : i + size]) for i in range(len(tokens) - size + 1))


def _similarity_from_features(
    hash_a: str,
    fp_a: str,
    shingles_a: frozenset[str],
    hash_b: str,
    fp_b: str,
    shingles_b: frozenset[str],
) -> float:
    if hash_a and hash_a == hash_b:
        return 1.0
    tok_sim = compute_token_jaccard(fp_a, fp_b)
    shingle_sim = _set_jaccard(shingles_a, shingles_b)
    if tok_sim and shingle_sim:
        score = 0.55 * tok_sim + 0.45 * shingle_sim
    else:
        score = max(tok_sim, shingle_sim)
    return max(0.0, min(1.0, score))


def compute_order_similarity(text_a: str, text_b: str) -> float:
    """Compute 0.0..1.0 order similarity from canonical hash, tokens, and 3-shingles."""
    if not text_a or not text_b:
        return 0.0
    hash_a = compute_canonical_text_hash(text_a)
    hash_b = compute_canonical_text_hash(text_b)
    if hash_a and hash_a == hash_b:
        return 1.0
    return _similarity_from_features(
        hash_a,
        extract_dedup_fingerprint(text_a),
        compute_shingle_set(text_a, k=3),
        hash_b,
        extract_dedup_fingerprint(text_b),
        compute_shingle_set(text_b, k=3),
    )


def _lead_richness_score(lead: Lead) -> tuple[float, int, int]:
    score = 0.0
    if _has_direct_contact(lead.contact):
        score += 30.0
    elif _is_explicit(lead.contact):
        score += 10.0
    if lead.is_kzt_payment:
        score += 15.0
    if lead.is_crypto_payment:
        score += 15.0
    if _is_explicit(lead.budget):
        score += 15.0
    if lead.budget_usd is not None and lead.budget_usd > 0:
        score += 5.0
    score += float(lead.relevance_score) * 0.25
    if lead.draft_reply:
        score += 5.0
    score += min(6.0, len(lead.stack) * 1.5)
    return (score, int(lead.relevance_score), len(_clean_text(lead.text)))


def pick_richer_lead(lead_a: Lead, lead_b: Lead) -> Lead:
    """Return the richer copy of two duplicate leads with missing fields merged in."""
    if _lead_richness_score(lead_a) >= _lead_richness_score(lead_b):
        primary, secondary = lead_a, lead_b
    else:
        primary, secondary = lead_b, lead_a

    contact = primary.contact
    if not _has_direct_contact(contact) and _has_direct_contact(secondary.contact):
        contact = secondary.contact
    elif not _is_explicit(contact) and _is_explicit(secondary.contact):
        contact = secondary.contact

    budget = primary.budget if _is_explicit(primary.budget) else (
        secondary.budget if _is_explicit(secondary.budget) else primary.budget
    )
    budget_usd = primary.budget_usd if primary.budget_usd is not None else secondary.budget_usd

    return replace(
        primary,
        contact=contact,
        budget=budget,
        budget_usd=budget_usd,
        is_kzt_payment=bool(primary.is_kzt_payment or secondary.is_kzt_payment),
        is_crypto_payment=bool(primary.is_crypto_payment or secondary.is_crypto_payment),
        payment_methods=_merge_unique(primary.payment_methods, secondary.payment_methods),
        stack=_merge_unique(primary.stack, secondary.stack),
        title=primary.title or secondary.title,
        category=primary.category or secondary.category,
        draft_reply=primary.draft_reply or secondary.draft_reply,
        sender_username=primary.sender_username or secondary.sender_username,
        sender_id=primary.sender_id if primary.sender_id is not None else secondary.sender_id,
        author=primary.author or secondary.author,
        language=primary.language or secondary.language,
        relevance_score=max(primary.relevance_score, secondary.relevance_score),
    )


def deduplicate_leads(
    leads: Sequence[Lead],
    *,
    threshold: float = 0.68,
) -> tuple[list[Lead], int]:
    """Collapse cross-source duplicate leads preserving order and keeping the richest copy."""
    if not leads:
        return [], 0

    cutoff = max(0.0, min(1.0, float(threshold)))
    unique: list[tuple[Lead, str, str, frozenset[str]]] = []
    removed_count = 0

    for lead in leads:
        text = _lead_text(lead)
        c_hash = compute_canonical_text_hash(text)
        fp = extract_dedup_fingerprint(text)
        shingles = compute_shingle_set(text, k=3)

        best_idx = -1
        best_sim = -1.0
        for idx, (_existing, ex_hash, ex_fp, ex_shingles) in enumerate(unique):
            sim = _similarity_from_features(c_hash, fp, shingles, ex_hash, ex_fp, ex_shingles)
            if sim >= cutoff and sim > best_sim:
                best_sim = sim
                best_idx = idx

        if best_idx >= 0:
            existing_lead, ex_hash, ex_fp, ex_shingles = unique[best_idx]
            merged = pick_richer_lead(existing_lead, lead)
            if merged.text == existing_lead.text and merged.title == existing_lead.title:
                unique[best_idx] = (merged, ex_hash, ex_fp, ex_shingles)
            else:
                unique[best_idx] = (merged, c_hash, fp, shingles)
            removed_count += 1
        else:
            unique.append((lead, c_hash, fp, shingles))

    return [item[0] for item in unique], removed_count
