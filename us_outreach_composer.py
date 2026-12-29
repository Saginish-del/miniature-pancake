"""Native American business English outreach composer for US startup/client gigs.

Generates tailored cold emails, short DMs, GitHub issue claim comments,
3-day follow-ups, and direct USD contractor payout clauses backed by
``usd_card_payout_calculator``.
"""

from __future__ import annotations

from dataclasses import dataclass
import html
import math
import re
from typing import Sequence

from usd_card_payout_calculator import (
    CardPayoutOption,
    recommend_best_rail_for_amount,
)

_MAX_SUBJECT_LEN = 79
_MAX_DM_LEN = 449
_FALLBACK_BUDGET_FOR_RAIL_PICK = 1000.0

_RAIL_ALIASES: dict[str, str] = {
    "paysend": "paysend",
    "wise": "wise",
    "transferwise": "wise",
    "visa direct": "visa_direct",
    "visa_direct": "visa_direct",
    "visa": "visa_direct",
    "remitly": "remitly",
    "revolut": "revolut",
    "payoneer": "payoneer",
    "ach": "payoneer",
    "us ach": "payoneer",
    "swift": "swift_wire",
    "swift wire": "swift_wire",
    "swift_wire": "swift_wire",
    "wire": "swift_wire",
    "wire transfer": "swift_wire",
}

_TECH_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Python", re.compile(r"\bpython\b", re.IGNORECASE)),
    ("FastAPI", re.compile(r"\bfastapi\b", re.IGNORECASE)),
    ("Django", re.compile(r"\bdjango\b", re.IGNORECASE)),
    ("Flask", re.compile(r"\bflask\b", re.IGNORECASE)),
    ("TypeScript", re.compile(r"\btypescript\b|\bts\b", re.IGNORECASE)),
    ("JavaScript", re.compile(r"\bjavascript\b|\bnode(?:\.js|js)?\b", re.IGNORECASE)),
    ("React", re.compile(r"\breact(?:\.js|js)?\b", re.IGNORECASE)),
    ("Next.js", re.compile(r"\bnext(?:\.js|js)\b", re.IGNORECASE)),
    ("Vue", re.compile(r"\bvue(?:\.js|js)?\b", re.IGNORECASE)),
    ("Go", re.compile(r"\bgolang\b|\bgo\s+(?:api|backend|service|dev)\b", re.IGNORECASE)),
    ("Rust", re.compile(r"\brust\b", re.IGNORECASE)),
    ("PostgreSQL", re.compile(r"\bpostgres(?:ql)?\b", re.IGNORECASE)),
    ("Redis", re.compile(r"\bredis\b", re.IGNORECASE)),
    ("Docker", re.compile(r"\bdocker\b", re.IGNORECASE)),
    ("AWS", re.compile(r"\baws\b", re.IGNORECASE)),
    ("GraphQL", re.compile(r"\bgraphql\b", re.IGNORECASE)),
    ("REST APIs", re.compile(r"\brest(?:ful)?\s+api", re.IGNORECASE)),
    ("Stripe", re.compile(r"\bstripe\b", re.IGNORECASE)),
    ("Playwright", re.compile(r"\bplaywright\b", re.IGNORECASE)),
    ("AI/LLM integration", re.compile(r"\b(?:llm|openai|anthropic|gpt|rag|ai\s+agent)\b", re.IGNORECASE)),
)

_RAIL_SHORT_LABELS: dict[str, str] = {
    "paysend": "Paysend",
    "wise": "Wise",
    "visa_direct": "Visa Direct",
    "remitly": "Remitly",
    "revolut": "Revolut",
    "payoneer": "Payoneer",
    "swift_wire": "SWIFT wire",
}


@dataclass(slots=True, frozen=True)
class USOutreachPack:
    """Generated US English outreach kit for a single opportunity."""

    subject_line: str
    cold_email: str
    short_dm: str
    github_claim: str
    payment_clause: str
    recommended_rail: str
    estimated_net_usd: float | None
    follow_up_email: str


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _truncate_on_word(text: str, max_len: int) -> str:
    cleaned = _clean_text(text)
    if len(cleaned) <= max_len:
        return cleaned
    if max_len <= 3:
        return cleaned[:max_len]
    cut = cleaned[: max_len - 3].rstrip()
    space_idx = cut.rfind(" ")
    if space_idx >= max_len // 2:
        cut = cut[:space_idx].rstrip(" ,;:-/")
    else:
        cut = cut.rstrip(" ,;:-/")
    return f"{cut}..."


def _normalize_budget(budget_usd: float | None) -> float | None:
    if budget_usd is None:
        return None
    try:
        value = float(budget_usd)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0.0:
        return None
    return round(value, 2)


def _normalize_rails(detected_rails: Sequence[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in detected_rails:
        key = _clean_text(raw).lower()
        mapped = _RAIL_ALIASES.get(key)
        if mapped and mapped not in seen:
            seen.add(mapped)
            normalized.append(mapped)
    return tuple(normalized)


def _select_payout_option(
    budget_usd: float | None,
    detected_rails: Sequence[str],
) -> tuple[CardPayoutOption, float | None]:
    preferred = _normalize_rails(detected_rails)
    if budget_usd is not None:
        option = recommend_best_rail_for_amount(
            budget_usd,
            preferred_rails=preferred,
            target_currency="USD_CARD",
        )
        return option, option.net_usd

    fallback_rails = preferred if preferred else ("wise",)
    option = recommend_best_rail_for_amount(
        _FALLBACK_BUDGET_FOR_RAIL_PICK,
        preferred_rails=fallback_rails,
        target_currency="USD_CARD",
    )
    return option, None


def _resolve_stack(title: str, text: str, stack: Sequence[str]) -> tuple[str, ...]:
    resolved: list[str] = []
    seen: set[str] = set()
    for item in stack:
        cleaned = _clean_text(item)
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            resolved.append(cleaned)

    if resolved:
        return tuple(resolved[:4])

    combined = f"{title} {text}"
    for label, pattern in _TECH_PATTERNS:
        if pattern.search(combined) and label.lower() not in seen:
            seen.add(label.lower())
            resolved.append(label)
        if len(resolved) >= 4:
            break
    return tuple(resolved)


def _format_stack_phrase(stack: Sequence[str]) -> str:
    if not stack:
        return "modern backend and full-stack web systems"
    items = list(stack[:3])
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return f"{', '.join(items[:-1])}, and {items[-1]}"


def _greeting_name(contact: str) -> str:
    cleaned = _clean_text(contact).lstrip("@")
    if not cleaned or "@" in cleaned:
        return "there"
    first = cleaned.split()[0].strip(",.:;!?")
    if not first or len(first) > 24 or not any(ch.isalpha() for ch in first):
        return "there"
    return first


def _build_subject(title: str, company: str, stack: Sequence[str]) -> str:
    clean_title = _clean_text(title)
    clean_company = _clean_text(company)
    if clean_company and clean_title:
        candidate = f"{clean_title} — quick contractor note for {clean_company}"
        if len(candidate) <= _MAX_SUBJECT_LEN:
            return candidate
        short_title = _truncate_on_word(clean_title, _MAX_SUBJECT_LEN - len(clean_company) - 12)
        return _truncate_on_word(f"{short_title} for {clean_company}", _MAX_SUBJECT_LEN)
    if clean_company:
        stack_hint = stack[0] if stack else "Engineering"
        return _truncate_on_word(f"{stack_hint} contractor help for {clean_company}", _MAX_SUBJECT_LEN)
    if clean_title:
        return _truncate_on_word(f"Quick question re: {clean_title}", _MAX_SUBJECT_LEN)
    return "Available for your engineering project (direct USD contractor)"


def _build_payment_clause(option: CardPayoutOption, budget_usd: float | None) -> str:
    short_rail = _RAIL_SHORT_LABELS.get(option.rail_id, option.display_name)
    budget_note = f"For the ${budget_usd:,.0f} USD scope, " if budget_usd is not None else ""
    return (
        f"{budget_note}I work on simple international contractor terms with no W-2 or payroll overhead: "
        f"a straightforward invoice, a 50/50 milestone split (50% at kickoff, 50% on delivery), "
        f"and direct USD payout to my USD card via {short_rail} "
        f"(or Wise, Paysend, Visa Direct, Payoneer, or SWIFT wire, whichever is easiest on your end)."
    )


def _build_cold_email(
    *,
    greeting: str,
    title: str,
    company: str,
    stack_phrase: str,
    budget_usd: float | None,
    short_rail: str,
    developer_name: str,
    portfolio_url: str,
) -> str:
    project_ref = _truncate_on_word(title, 65) if title else "your open engineering project"
    company_ref = f" at {company}" if company else ""

    s1 = f"I saw your post about {project_ref}{company_ref} and wanted to reach out directly."
    s2 = (
        f"I specialize in {stack_phrase} and ship production-ready work quickly for US startups "
        f"without heavy onboarding."
    )
    s3 = (
        "If helpful, I can break the first deliverable into a clear milestone so you see working code "
        "and measurable progress within the first few days."
    )
    budget_text = f"around ${budget_usd:,.0f} USD " if budget_usd is not None else ""
    s4 = (
        f"For billing, I operate as an independent contractor {budget_text}with a simple invoice, "
        f"a 50/50 milestone split, and direct USD payout via {short_rail} (no W-2 or payroll setup needed)."
    )
    if portfolio_url:
        s5 = (
            f"You can review recent work at {portfolio_url} — would you be open to a quick 15-minute call "
            "or async chat this week to confirm scope?"
        )
    else:
        s5 = (
            "Would you be open to a quick 15-minute call or async chat this week to confirm scope "
            "and timeline?"
        )

    return f"Hi {greeting},\n\n{s1} {s2} {s3} {s4} {s5}\n\nBest,\n{developer_name}"


def _build_short_dm(
    *,
    greeting: str,
    title: str,
    company: str,
    stack_phrase: str,
    short_rail: str,
    developer_name: str,
    portfolio_url: str,
) -> str:
    company_part = f" ({company})" if company else ""
    short_title = _truncate_on_word(title, 52) if title else "your build"
    portfolio_part = f" Work: {portfolio_url}" if portfolio_url else ""

    dm = (
        f"Hey {greeting} — saw {short_title}{company_part}. "
        f"I build with {stack_phrase} and can jump in right away as an independent contractor. "
        f"Simple invoice, 50/50 milestones, direct USD payout via {short_rail} (no W-2 overhead). "
        f"Happy to share a quick plan if you're still looking.{portfolio_part} — {developer_name}"
    )
    if len(dm) <= _MAX_DM_LEN:
        return dm

    compact = (
        f"Hey {greeting} — saw {short_title}{company_part}. "
        f"I ship with {stack_phrase} as an independent contractor: simple invoice, 50/50 split, "
        f"direct USD via {short_rail} (no W-2). Open to a quick chat?{portfolio_part} — {developer_name}"
    )
    return _truncate_on_word(compact, _MAX_DM_LEN)


def _build_github_claim(
    *,
    title: str,
    stack_phrase: str,
    budget_usd: float | None,
    short_rail: str,
    developer_name: str,
    portfolio_url: str,
) -> str:
    issue_ref = _truncate_on_word(title, 70) if title else "this issue"
    budget_note = f" for the ${budget_usd:,.0f} USD bounty" if budget_usd is not None else ""
    portfolio_line = f"\n\nRecent work: {portfolio_url}" if portfolio_url else ""

    return (
        f"Hi maintainers — I'd love to take on {issue_ref}{budget_note}.\n\n"
        f"My background is in {stack_phrase}, and my plan is to reproduce the requirement cleanly, "
        "submit a focused PR with tests, and keep the diff minimal and easy to review. "
        "Could you confirm I'm clear to start before I open the PR?\n\n"
        f"On payout: a simple contractor invoice on merge (or 50/50 milestone split for larger scope) "
        f"with direct USD payout via {short_rail} works great on my side — no payroll/W-2 overhead needed."
        f"{portfolio_line}\n\nThanks,\n{developer_name}"
    )


def _build_follow_up_email(
    *,
    greeting: str,
    title: str,
    company: str,
    short_rail: str,
    developer_name: str,
) -> str:
    project_ref = _truncate_on_word(title, 60) if title else "your project"
    company_part = f" at {company}" if company else ""
    return (
        f"Hi {greeting},\n\n"
        f"Just floating this back to the top of your inbox in case things got busy this week. "
        f"I'm still glad to help ship {project_ref}{company_part} on straightforward contractor terms "
        f"(simple invoice, 50/50 milestone split, direct USD payout via {short_rail}, no W-2 overhead). "
        "No rush at all — if the timing makes sense, just reply with the best link or scope note "
        "and I'll send back a quick execution plan.\n\n"
        f"Best,\n{developer_name}"
    )


def compose_us_outreach(
    title: str,
    text: str,
    *,
    company: str = "",
    contact: str = "",
    budget_usd: float | None = None,
    stack: Sequence[str] = (),
    detected_rails: Sequence[str] = (),
    developer_name: str = "Alex",
    portfolio_url: str = "",
) -> USOutreachPack:
    """Compose a complete US English outreach pack with direct USD payout terms."""
    clean_title = _clean_text(title)
    clean_text = _clean_text(text)
    clean_company = _clean_text(company)
    clean_dev = _clean_text(developer_name) or "Alex"
    clean_portfolio = _clean_text(portfolio_url)
    clean_budget = _normalize_budget(budget_usd)

    payout_option, estimated_net_usd = _select_payout_option(clean_budget, detected_rails)
    short_rail = _RAIL_SHORT_LABELS.get(payout_option.rail_id, payout_option.display_name)
    resolved_stack = _resolve_stack(clean_title, clean_text, stack)
    stack_phrase = _format_stack_phrase(resolved_stack)
    greeting = _greeting_name(contact)

    subject_line = _build_subject(clean_title, clean_company, resolved_stack)
    payment_clause = _build_payment_clause(payout_option, clean_budget)
    cold_email = _build_cold_email(
        greeting=greeting,
        title=clean_title,
        company=clean_company,
        stack_phrase=stack_phrase,
        budget_usd=clean_budget,
        short_rail=short_rail,
        developer_name=clean_dev,
        portfolio_url=clean_portfolio,
    )
    short_dm = _build_short_dm(
        greeting=greeting,
        title=clean_title,
        company=clean_company,
        stack_phrase=stack_phrase,
        short_rail=short_rail,
        developer_name=clean_dev,
        portfolio_url=clean_portfolio,
    )
    github_claim = _build_github_claim(
        title=clean_title,
        stack_phrase=stack_phrase,
        budget_usd=clean_budget,
        short_rail=short_rail,
        developer_name=clean_dev,
        portfolio_url=clean_portfolio,
    )
    follow_up_email = _build_follow_up_email(
        greeting=greeting,
        title=clean_title,
        company=clean_company,
        short_rail=short_rail,
        developer_name=clean_dev,
    )

    return USOutreachPack(
        subject_line=subject_line,
        cold_email=cold_email,
        short_dm=short_dm,
        github_claim=github_claim,
        payment_clause=payment_clause,
        recommended_rail=payout_option.display_name,
        estimated_net_usd=estimated_net_usd,
        follow_up_email=follow_up_email,
    )


def format_us_outreach_html(pack: USOutreachPack) -> str:
    """Format a USOutreachPack as Telegram-safe escaped HTML."""
    esc = html.escape
    net_line = (
        f"<code>${pack.estimated_net_usd:,.2f}</code>"
        if pack.estimated_net_usd is not None
        else "<i>n/a (no budget provided)</i>"
    )

    parts = [
        "<b>US Outreach Pack</b>",
        f"<b>Subject:</b> <code>{esc(pack.subject_line)}</code>",
        f"<b>Recommended Rail:</b> {esc(pack.recommended_rail)}",
        f"<b>Estimated Net USD:</b> {net_line}",
        "",
        "<b>Payment Clause:</b>",
        f"<i>{esc(pack.payment_clause)}</i>",
        "",
        "<b>Cold Email:</b>",
        f"<pre>{esc(pack.cold_email)}</pre>",
        "",
        f"<b>Short DM ({len(pack.short_dm)} chars):</b>",
        f"<pre>{esc(pack.short_dm)}</pre>",
        "",
        "<b>GitHub Issue Claim:</b>",
        f"<pre>{esc(pack.github_claim)}</pre>",
        "",
        "<b>3-Day Follow-Up Email:</b>",
        f"<pre>{esc(pack.follow_up_email)}</pre>",
    ]
    return "\n".join(parts)
