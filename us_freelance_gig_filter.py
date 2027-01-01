"""ReDoS-safe Full-Time Job Killer for US freelance gig filtering.

Pure-stdlib filter that rejects corporate jobs, salaried vacancies, executive
titles, and long-term employment listings while keeping ONLY one-off freelance
projects, fixed-price gigs, paid dev bounties (USD fiat), and short-term
freelance tasks.

All scans are linearly bounded to ``3000`` characters with no nested
quantifiers to guarantee < 2ms worst-case runtime even on adversarial inputs.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Sequence

__all__ = [
    "GigFilterVerdict",
    "check_freelance_gig_only",
]

# ---------------------------------------------------------------------------
# 0. Bounds and normalization helpers
# ---------------------------------------------------------------------------

_MAX_SCAN_CHARS = 3000
_NEG_BEFORE_WINDOW = 32
_ANNUAL_COMP_THRESHOLD = 40_000

_WHITESPACE_COLLAPSE_RE = re.compile(r"[ \t\r\f\v]{2,}")
_HAS_ALNUM_RE = re.compile(r"[A-Za-z0-9]")
_CLAUSE_BREAK_RE = re.compile(r"[.;!?\n\r()]")

_NEG_BEFORE_RE = re.compile(
    r"(?<![\w])(?:not|non|no|never|without|not\s+a|not\s+an|not\s+for|no\s+longer)(?![\w])"
    r"(?:[-\s]{0,3}(?:looking\s+for|seeking|hiring|a|an|full))?\s*$",
    re.IGNORECASE,
)


def _normalize_bounded(*parts: str, max_chars: int = _MAX_SCAN_CHARS) -> str:
    """Join non-empty parts, collapse horizontal whitespace, and cap length."""
    joined = "\n".join(p for p in parts if p)
    if not joined:
        return ""
    if len(joined) > max_chars * 2:
        joined = joined[: max_chars * 2]
    return _WHITESPACE_COLLAPSE_RE.sub(" ", joined)[:max_chars]


def _is_negated(text: str, start: int) -> bool:
    """Return True if match at ``start`` is negated inside its local clause."""
    raw_before = text[max(0, start - _NEG_BEFORE_WINDOW) : start]
    before_clause = _CLAUSE_BREAK_RE.split(raw_before)[-1]
    return bool(_NEG_BEFORE_RE.search(before_clause))


# ---------------------------------------------------------------------------
# 1. Public verdict dataclass
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class GigFilterVerdict:
    """Immutable verdict produced by ``check_freelance_gig_only``."""

    is_freelance_gig: bool
    is_fulltime_job: bool
    reason: str
    matched_job_signals: tuple[str, ...]
    matched_gig_signals: tuple[str, ...]


# ---------------------------------------------------------------------------
# 2. Full-time / corporate job rejection rules (linear, ReDoS-safe)
# ---------------------------------------------------------------------------

_EMPLOYMENT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "fulltime",
        re.compile(r"\b(?:full-time|full time|fulltime)\b", re.IGNORECASE),
    ),
    (
        "permanent_role",
        re.compile(r"\bpermanent\s+(?:role|position|job|employment)\b", re.IGNORECASE),
    ),
    (
        "join_our_team",
        re.compile(r"\bjoin\s+our\s+team\b", re.IGNORECASE),
    ),
    (
        "employee",
        re.compile(r"\bemployees?\b", re.IGNORECASE),
    ),
    (
        "benefits_401k",
        re.compile(r"\b401\s*\(?k\)?\b", re.IGNORECASE),
    ),
    (
        "pto",
        re.compile(r"\b(?:paid\s+time\s+off|unlimited\s+pto)\b", re.IGNORECASE),
    ),
    (
        "insurance_benefits",
        re.compile(
            r"\b(?:health\s+insurance|dental(?:\s+(?:insurance|coverage|plan))?|vision\s+insurance|benefits\s+package)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "salary_terms",
        re.compile(
            r"\b(?:annual\s+salary|base\s+salary|salary\s+range)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "career_growth",
        re.compile(r"\bcareer\s+growth\b", re.IGNORECASE),
    ),
    (
        "hiring_for_a",
        re.compile(r"\bhiring\s+for\s+a\b", re.IGNORECASE),
    ),
    (
        "lemon_io",
        re.compile(r"\blemon\.io\b", re.IGNORECASE),
    ),
    (
        "part_time_role",
        re.compile(r"\bpart[-\s]time\b", re.IGNORECASE),
    ),
    (
        "long_term_collab",
        re.compile(
            r"\blong[-\s]term\s+(?:collaboration|role|position|developer|engineer|partner|hire)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "founding_tech_lead",
        re.compile(
            r"\b(?:founding\s+(?:technical\s+lead|engineer|developer|cto)|technical\s+lead)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "agency_role_hire",
        re.compile(
            r"\b(?:junior|senior|mid[-\s]?level)\s+[a-z0-9 &/-]{0,30}\b(?:engineer|developer|specialist)\b|"
            r"\bfor\s+(?:a|an|our)\s+[a-z0-9 &/-]{0,35}\bagency\b",
            re.IGNORECASE,
        ),
    ),
    (
        "bounty_proposal_beggar",
        re.compile(r"\[?\s*bounty\s+proposal\b", re.IGNORECASE),
    ),
)

_ANNUAL_RATE_RE = re.compile(
    r"(?:/\s*(?:yr|year)\b|\ba\s+year\b|\bper\s+year\b|\bannually\b)",
    re.IGNORECASE,
)

# Matches annual salary figures such as $60k-$120k, $80k+, $100,000, $45k.
# Numeric value is checked against _ANNUAL_COMP_THRESHOLD (>= 40,000) so
# fixed-price freelance builds ($150-$15,000) are not rejected.
_ANNUAL_COMP_AMOUNT_RE = re.compile(
    r"(?<![A-Za-z0-9])\$\s*(\d{1,3})(?:,(\d{3}))?(?:\s*(k))?(?:\s*\+)?(?:\s*[-–—]\s*\$?\s*\d{1,3}(?:,\d{3})?(?:\s*k)?)?",
    re.IGNORECASE,
)

_CORPORATE_TITLE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "vp_title",
        re.compile(r"\b(?:VP\s*,|VP\s+of\b|Vice\s+President\b)", re.IGNORECASE),
    ),
    (
        "director_title",
        re.compile(r"\b(?:Director\s*,|Director\s+of\b)", re.IGNORECASE),
    ),
    (
        "head_of",
        re.compile(r"\bHead\s+of\b", re.IGNORECASE),
    ),
    (
        "chief_title",
        re.compile(
            r"\bChief\s+(?:Executive|Technology|Financial|Operating|Marketing|Product|"
            r"Revenue|Information|Security|Data|AI|People|Legal|Staff|Growth|Design|"
            r"Architect|Engineer|Scientist|Designer|Counsel|Officer)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "staff_principal_eng",
        re.compile(r"\b(?:Staff\s+Engineer|Principal\s+Engineer)\b", re.IGNORECASE),
    ),
    (
        "corporate_manager",
        re.compile(r"\b(?:Product\s+Manager|Marketing\s+Manager)\b", re.IGNORECASE),
    ),
    (
        "corporate_ops_sales",
        re.compile(
            r"\b(?:Customer\s+Service\s+Agent|Sales\s+Development\s+Representative)\b",
            re.IGNORECASE,
        ),
    ),
)

_TITLE_CHIEF_PREFIX_RE = re.compile(r"\bChief\s+[A-Za-z]+", re.IGNORECASE)

# ---------------------------------------------------------------------------
# 3. Positive freelance gig / bounty / project signals
# ---------------------------------------------------------------------------

_GIG_SIGNAL_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "fixed_price",
        re.compile(r"\b(?:fixed[-\s]price|fixed\s+budget|one[-\s]off|one[-\s]time\s+(?:task|project|gig|build))\b", re.IGNORECASE),
    ),
    (
        "bounty",
        re.compile(r"\b(?:bounty|paid\s+issue|opire|github\s+issue|seeking\s+freelancer)\b", re.IGNORECASE),
    ),
    (
        "short_gig",
        re.compile(r"\b(?:freelance\s+(?:gig|project|task|work)|short[-\s]term\s+(?:gig|project|task|contract)|quick\s+(?:fix|task|gig))\b", re.IGNORECASE),
    ),
    (
        "deliverable_type",
        re.compile(
            r"\b(?:scraper|scraping|telegram\s+bot|discord\s+bot|script|landing\s+page|"
            r"wordpress|shopify|bug\s+fix|hotfix|webhook|automation|mvp\s+build|"
            r"react\s+(?:feature|component|fix)|python\s+(?:script|bot|scraper|fix|feature))\b",
            re.IGNORECASE,
        ),
    ),
)

_GIG_SOURCE_HINTS: tuple[str, ...] = (
    "opire",
    "github",
    "freelancer",
    "hn_",
    "hackernews",
    "forhire",
    "slavelabour",
)


# ---------------------------------------------------------------------------
# 4. Internal matchers
# ---------------------------------------------------------------------------


def _collect_annual_comp_hits(text: str) -> list[str]:
    """Detect USD annual compensation amounts >= $40,000."""
    hits: list[str] = []
    for match in _ANNUAL_COMP_AMOUNT_RE.finditer(text):
        whole_part = match.group(1)
        comma_part = match.group(2)
        k_suffix = match.group(3)

        if k_suffix:
            amount = int(whole_part) * 1000
        elif comma_part:
            amount = int(whole_part) * 1000 + int(comma_part)
        else:
            continue

        if amount >= _ANNUAL_COMP_THRESHOLD:
            snippet = match.group(0).strip()
            if not _is_negated(text, match.start()):
                hits.append(snippet)
    return hits


def _append_unique(target: list[str], seen: set[str], value: str) -> None:
    key = value.lower()
    if key and key not in seen:
        seen.add(key)
        target.append(value)


# ---------------------------------------------------------------------------
# 5. Public API
# ---------------------------------------------------------------------------


def check_freelance_gig_only(
    text: str,
    *,
    title: str = "",
    budget_hint: str = "",
    source_key: str = "",
    tags: Sequence[str] = (),
) -> GigFilterVerdict:
    """Return whether a listing is a genuine one-off freelance gig vs. a full-time job.

    Rejects listings containing full-time employment terms, benefits, annual
    salary formats (>= $40,000/yr), corporate executive/staff titles, or
    vetted-talent job boards such as ``lemon.io``.
    """
    tag_str = " ".join(str(t) for t in tags if t)
    bounded_title = _normalize_bounded(title, max_chars=500)
    bounded_source = (source_key or "").strip().lower()[:200]
    bounded = _normalize_bounded(title, budget_hint, text, tag_str, source_key)

    job_signals: list[str] = []
    job_seen: set[str] = set()
    gig_signals: list[str] = []
    gig_seen: set[str] = set()

    if bounded_source and any(hint in bounded_source for hint in _GIG_SOURCE_HINTS):
        _append_unique(gig_signals, gig_seen, f"source:{bounded_source}")

    if bounded and _HAS_ALNUM_RE.search(bounded):
        # 1. Full-time / employment / benefits phrases
        for _label, pattern in _EMPLOYMENT_RULES:
            for match in pattern.finditer(bounded):
                if _is_negated(bounded, match.start()):
                    continue
                _append_unique(job_signals, job_seen, match.group(0).strip())

        # 2. Annual salary format terms (/yr, /year, per year, a year, annually)
        for match in _ANNUAL_RATE_RE.finditer(bounded):
            if _is_negated(bounded, match.start()):
                continue
            _append_unique(job_signals, job_seen, match.group(0).strip())

        # 3. Annual compensation amounts >= $40,000
        for hit in _collect_annual_comp_hits(bounded):
            _append_unique(job_signals, job_seen, hit)

        # 4. Corporate executive / staff / manager titles
        for _label, pattern in _CORPORATE_TITLE_RULES:
            for match in pattern.finditer(bounded):
                if _is_negated(bounded, match.start()):
                    continue
                _append_unique(job_signals, job_seen, match.group(0).strip())

        if bounded_title:
            for match in _TITLE_CHIEF_PREFIX_RE.finditer(bounded_title):
                if _is_negated(bounded_title, match.start()):
                    continue
                _append_unique(job_signals, job_seen, match.group(0).strip())

        # 5. Positive freelance gig / bounty signals
        for _label, pattern in _GIG_SIGNAL_RULES:
            for match in pattern.finditer(bounded):
                _append_unique(gig_signals, gig_seen, match.group(0).strip())

    if job_signals:
        return GigFilterVerdict(
            is_freelance_gig=False,
            is_fulltime_job=True,
            reason=f"fulltime_job_rejected: {', '.join(job_signals[:4])}",
            matched_job_signals=tuple(job_signals),
            matched_gig_signals=tuple(gig_signals),
        )

    reason = (
        f"freelance_gig: {', '.join(gig_signals[:3])}"
        if gig_signals
        else "no_fulltime_signals"
    )
    return GigFilterVerdict(
        is_freelance_gig=True,
        is_fulltime_job=False,
        reason=reason,
        matched_job_signals=(),
        matched_gig_signals=tuple(gig_signals),
    )
