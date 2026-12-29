"""Unified US USD-to-Card relevance, payout, and trust scoring engine for tg-scout v4.

Combines policy filtering, USD compensation normalization, client trust/anti-scam
vetting, timezone overlap analysis, direct contact extraction, docs/KYC shield
checks, and USD-to-card payout rail estimation into a single immutable verdict.

Zero third-party dependencies (Python stdlib only).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass
import re
from typing import Any, Sequence

from us_client_vetting import USClientVetReport, vet_us_client
from us_rate_normalizer import USRateInsight, parse_us_rate
from us_timezone_overlap import TimezoneOverlapReport, analyze_us_timezone_overlap
from us_usd_policy import USPolicyVerdict, inspect_us_usd_order

try:
    from us_direct_contact_extractor import (
        USContactProfile,
        extract_us_contacts,
    )
except ImportError:  # pragma: no cover - fallback for isolated testing
    @dataclass(slots=True, frozen=True)
    class USContactProfile:  # type: ignore[no-redef]
        emails: tuple[str, ...] = ()
        company_emails: tuple[str, ...] = ()
        telegram_handles: tuple[str, ...] = ()
        urls: tuple[str, ...] = ()
        has_direct_contact: bool = False
        best_channel: str = ""

    def extract_us_contacts(
        text: str,
        *,
        title: str = "",
        author: str = "",
        url: str = "",
    ) -> USContactProfile:
        combined = " ".join(p for p in (title, author, url, text) if p)[:6000]
        emails = tuple(
            dict.fromkeys(
                re.findall(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,128}\.[A-Za-z]{2,12}", combined)
            )
        )
        free_domains = {
            "gmail.com", "googlemail.com", "yahoo.com", "hotmail.com",
            "outlook.com", "live.com", "icloud.com", "proton.me", "mail.ru", "yandex.ru",
        }
        corp = tuple(e for e in emails if e.rsplit("@", 1)[-1].lower() not in free_domains)
        return USContactProfile(
            emails=emails,
            company_emails=corp,
            has_direct_contact=bool(emails),
            best_channel="company_email" if corp else ("email" if emails else ""),
        )

try:
    from usd_card_payout_calculator import compare_usd_card_payouts
except ImportError:  # pragma: no cover - fallback for isolated testing
    def compare_usd_card_payouts(
        gross_usd: float,
        *,
        usd_kzt_rate: float = 505.0,
    ) -> list[dict[str, Any]]:
        if gross_usd <= 0:
            return []
        # Conservative default rail comparison (net after typical FX/transfer fee)
        rails = (
            ("wise", 0.015, 0.0),
            ("payoneer", 0.02, 0.0),
            ("paysend", 0.018, 2.0),
            ("swift_wire", 0.01, 25.0),
        )
        results: list[dict[str, Any]] = []
        for name, pct, fixed in rails:
            net_usd = max(0.0, round(gross_usd * (1.0 - pct) - fixed, 2))
            net_kzt = round(net_usd * usd_kzt_rate, 0)
            results.append({
                "rail": name,
                "net_usd": net_usd,
                "net_kzt": net_kzt,
            })
        results.sort(key=lambda item: item["net_usd"], reverse=True)
        return results

try:
    from docs_and_kyc_shield import inspect_docs_and_kyc
except ImportError:  # pragma: no cover - fallback for isolated testing
    inspect_docs_and_kyc = None  # type: ignore[assignment]

__all__ = [
    "USLeadScore",
    "evaluate_us_usd_card_order",
    "score_to_dict",
]

_MAX_SCAN_CHARS = 8000

_SCOPE_KEYWORDS_RE = re.compile(
    r"\b(?:"
    r"python|typescript|javascript|react|next\.?js|vue|svelte|node\.?js|golang|rust|java|kotlin|swift|flutter"
    r"|full[\s-]?stack|back[\s-]?end|front[\s-]?end|devops|mlops|sre"
    r"|django|fastapi|flask|postgres(?:ql)?|redis|docker|kubernetes|terraform|aws|gcp"
    r"|ai|llm|gpt|openai|anthropic|rag|agent(?:s|ic)?|machine\s+learning|automation|n8n|zapier|make\.com"
    r"|scraping|scraper|telegram\s+bot|bot\s+development|api\s+integration|webhook|saas|mvp"
    r"|ui/ux|product\s+design|figma|web\s+design|landing\s+page|design\s+system"
    r"|data\s+engineer(?:ing)?|analytics|etl|sql"
    r")\b",
    re.IGNORECASE,
)

_RAIL_ALIAS_MAP: dict[str, str] = {
    "wise": "wise",
    "transferwise": "wise",
    "payoneer": "payoneer",
    "paysend": "paysend",
    "remitly": "remitly",
    "visa_direct": "visa_direct",
    "mastercard_send": "mastercard_send",
    "swift": "swift_wire",
    "swift_wire": "swift_wire",
    "wire": "swift_wire",
    "revolut": "revolut",
    "paypal": "paypal_to_card",
    "paypal_to_card": "paypal_to_card",
    "stripe": "stripe_direct",
    "stripe_direct": "stripe_direct",
    "direct_usd_invoice": "direct_usd_invoice",
}


@dataclass(slots=True, frozen=True)
class USLeadScore:
    """Immutable unified US USD-to-Card evaluation result."""

    allowed: bool
    score: int
    reject_reason: str
    policy: USPolicyVerdict
    rate: USRateInsight
    vetting: USClientVetReport
    timezone: TimezoneOverlapReport
    contact_profile: USContactProfile
    recommended_rail: str
    estimated_net_usd: float | None
    estimated_net_kzt: float | None
    reasons: tuple[str, ...]
    kz_payout_verdict: Any = None
    swarm_fit: Any = None


def _resolve_gross_usd(rate: USRateInsight) -> float | None:
    """Pick the best representative gross USD amount for payout estimation."""
    if not rate.has_usd_rate:
        return None
    if rate.estimated_project_usd and rate.estimated_project_usd > 0:
        return float(rate.estimated_project_usd)
    if rate.monthly_equivalent_usd and rate.monthly_equivalent_usd > 0:
        return float(rate.monthly_equivalent_usd)
    if rate.min_usd is not None and rate.max_usd is not None:
        mid = (rate.min_usd + rate.max_usd) / 2.0
        if rate.billing_type == "hourly":
            return round(mid * 40.0, 2)
        return round(mid, 2)
    return None


def _extract_payout_fields(option: Any) -> tuple[str, float | None, float | None]:
    """Safely read ``(rail, net_usd, net_kzt)`` from a payout option dict or dataclass."""
    if isinstance(option, dict):
        rail = str(option.get("rail") or option.get("name") or option.get("method") or "")
        net_usd = option.get("net_usd")
        net_kzt = option.get("net_kzt")
    else:
        rail = str(
            getattr(option, "rail", "")
            or getattr(option, "name", "")
            or getattr(option, "method", "")
        )
        net_usd = getattr(option, "net_usd", None)
        net_kzt = getattr(option, "net_kzt", None)

    try:
        net_usd_val = round(float(net_usd), 2) if net_usd is not None else None
    except (TypeError, ValueError):
        net_usd_val = None
    try:
        net_kzt_val = round(float(net_kzt), 0) if net_kzt is not None else None
    except (TypeError, ValueError):
        net_kzt_val = None
    return rail, net_usd_val, net_kzt_val


def _recommend_payout_rail(
    gross_usd: float | None,
    detected_rails: tuple[str, ...],
    usd_kzt_rate: float,
) -> tuple[str, float | None, float | None]:
    """Choose best payout rail and estimate net USD/KZT."""
    preferred_rail = ""
    for r in detected_rails:
        canon = _RAIL_ALIAS_MAP.get(r.lower(), r.lower())
        if canon:
            preferred_rail = canon
            break

    if gross_usd is None or gross_usd <= 0:
        return (preferred_rail or "wise"), None, None

    try:
        options = compare_usd_card_payouts(gross_usd, usd_kzt_rate=usd_kzt_rate)
    except TypeError:
        try:
            options = compare_usd_card_payouts(gross_usd)
        except Exception:
            options = []
    except Exception:
        options = []

    if isinstance(options, dict):
        options_list: list[Any] = [options]
    elif isinstance(options, (list, tuple)):
        options_list = list(options)
    else:
        options_list = []

    if not options_list:
        return (preferred_rail or "wise"), round(gross_usd * 0.985, 2), round(gross_usd * 0.985 * usd_kzt_rate, 0)

    parsed = [_extract_payout_fields(opt) for opt in options_list]
    # If client explicitly named a card rail, prefer it when available
    if preferred_rail:
        for rail, net_usd, net_kzt in parsed:
            if _RAIL_ALIAS_MAP.get(rail.lower(), rail.lower()) == preferred_rail:
                return rail, net_usd, net_kzt

    # Otherwise pick option with highest net_usd
    parsed.sort(key=lambda item: (item[1] if item[1] is not None else -1.0), reverse=True)
    best_rail, best_usd, best_kzt = parsed[0]
    if best_kzt is None and best_usd is not None:
        best_kzt = round(best_usd * usd_kzt_rate, 0)
    return (best_rail or preferred_rail or "wise"), best_usd, best_kzt


def _check_docs_and_kyc_shield(
    text: str,
    *,
    title: str,
    url: str,
    source_key: str,
) -> tuple[bool, str]:
    """Run optional ``docs_and_kyc_shield.inspect_docs_and_kyc`` check safely."""
    if inspect_docs_and_kyc is None:
        return False, ""
    try:
        verdict = inspect_docs_and_kyc(text, title=title, url=url, source_key=source_key)
    except TypeError:
        try:
            verdict = inspect_docs_and_kyc(text)
        except Exception:
            return False, ""
    except Exception:
        return False, ""

    if isinstance(verdict, dict):
        allowed = verdict.get("allowed")
        blocked = verdict.get("blocked") or (allowed is False)
        reason = str(verdict.get("reason") or verdict.get("reject_reason") or verdict.get("category") or "kyc_wall")
    else:
        allowed = getattr(verdict, "allowed", None)
        blocked = bool(getattr(verdict, "blocked", False) or getattr(verdict, "is_blocked", False) or (allowed is False))
        reason = str(
            getattr(verdict, "reason", "")
            or getattr(verdict, "reject_reason", "")
            or getattr(verdict, "category", "")
            or "kyc_wall"
        )

    if blocked:
        return True, f"us_platform_wall: {reason}"
    return False, ""


def _has_direct_contact(contact_profile: USContactProfile) -> tuple[bool, bool]:
    """Return ``(has_any_direct, has_company_or_founder_email)``."""
    company_emails = getattr(contact_profile, "company_emails", ()) or ()
    emails = getattr(contact_profile, "emails", ()) or ()
    has_any = bool(
        getattr(contact_profile, "has_direct_contact", False)
        or company_emails
        or emails
        or getattr(contact_profile, "telegram_handles", ())
        or getattr(contact_profile, "direct_emails", ())
    )
    has_corp = bool(company_emails or getattr(contact_profile, "founder_email", ""))
    return has_any, has_corp


def _reject(
    reason: str,
    policy: USPolicyVerdict,
    rate: USRateInsight,
    vetting: USClientVetReport,
    timezone: TimezoneOverlapReport,
    contact_profile: USContactProfile,
    reasons: list[str],
    *,
    kz_payout_verdict: Any = None,
    swarm_fit: Any = None,
) -> USLeadScore:
    if reason and reason not in reasons:
        reasons.insert(0, reason)
    return USLeadScore(
        allowed=False,
        score=0,
        reject_reason=reason,
        policy=policy,
        rate=rate,
        vetting=vetting,
        timezone=timezone,
        contact_profile=contact_profile,
        recommended_rail="",
        estimated_net_usd=None,
        estimated_net_kzt=None,
        reasons=tuple(reasons),
        kz_payout_verdict=kz_payout_verdict,
        swarm_fit=swarm_fit,
    )


def evaluate_us_usd_card_order(
    text: str,
    *,
    title: str = "",
    url: str = "",
    source_key: str = "",
    location: str = "",
    author: str = "",
    company: str = "",
    contact: str = "",
    budget_hint: str = "",
    tags: Sequence[str] = (),
    require_explicit_usd: bool = False,
    min_hourly_usd: float = 20.0,
    min_fixed_usd: float = 150.0,
    usd_kzt_rate: float = 505.0,
    check_docs_shield: bool = True,
    gigs_only: bool = False,
    no_exchanges: bool = False,
    no_paypal_only: bool = False,
    swarm_niche_only: bool = False,
) -> USLeadScore:
    """Evaluate and score a US USD-to-Card remote freelance/contract order."""
    text = " ".join((text or "")[:8000].split())[:1400]
    title = " ".join((title or "")[:1000].split())[:250]
    policy = inspect_us_usd_order(
        text,
        title=title,
        url=url,
        source_key=source_key,
        location=location,
        budget_hint=budget_hint,
        tags=tags,
        require_us_signal=False,
        require_explicit_usd=require_explicit_usd,
    )
    rate = parse_us_rate(text, title=title, budget_hint=budget_hint)
    contact_profile = extract_us_contacts(text, title=title, author=author, url=url)
    extracted_contacts = [
        str(x)
        for x in (
            *(getattr(contact_profile, "company_emails", ()) or ()),
            *(getattr(contact_profile, "emails", ()) or ()),
        )[:3]
    ]
    if contact:
        extracted_contacts.insert(0, str(contact).strip()[:200])
    contact_hint = " ".join(extracted_contacts)
    vetting = vet_us_client(
        text,
        title=title,
        author=author,
        company=company,
        url=url,
        contact=contact_hint,
    )
    timezone = analyze_us_timezone_overlap(text, title=title, location=location)

    reasons: list[str] = []
    kz_verdict: Any = None
    swarm_fit: Any = None

    # ------------------------------------------------------------------
    # Hard-block gates (strictly allowed=False, score=0)
    # ------------------------------------------------------------------
    # 0a. KZ Card Payout & Anti-Exchange Guard (v5)
    if no_exchanges or no_paypal_only:
        try:
            from us_kz_card_payout_guard import inspect_kz_card_payout

            kz_verdict = inspect_kz_card_payout(
                text,
                title=title,
                url=url,
                contact=contact_hint,
                source_key=source_key,
                budget_usd=_resolve_gross_usd(rate),
                block_exchanges=no_exchanges,
                block_paypal_only=no_paypal_only,
                block_stripe_connect_only=no_paypal_only,
            )
            if not kz_verdict.allowed:
                prefix = (
                    "us_platform_wall"
                    if kz_verdict.block_category == "exchange_blocked"
                    else f"us_kz_payout_blocked:{kz_verdict.block_category}"
                )
                return _reject(
                    f"{prefix}: {kz_verdict.block_reason}",
                    policy, rate, vetting, timezone, contact_profile, reasons,
                    kz_payout_verdict=kz_verdict,
                )
        except Exception:
            pass

    # 0b. Full-time job killer when gigs_only=True
    if gigs_only:
        try:
            from us_freelance_gig_filter import check_freelance_gig_only

            gig_verdict = check_freelance_gig_only(
                text,
                title=title,
                budget_hint=budget_hint,
                source_key=source_key,
                tags=tags,
            )
            if gig_verdict.is_fulltime_job or not gig_verdict.is_freelance_gig:
                return _reject(
                    f"us_fulltime_job_excluded: {gig_verdict.reason}",
                    policy, rate, vetting, timezone, contact_profile, reasons,
                    kz_payout_verdict=kz_verdict,
                )
        except Exception:
            pass

    # 0c. AI-Swarm 20-Agent Niche Fit (v5)
    if swarm_niche_only or source_key.startswith("us_direct:"):
        try:
            from ai_swarm_niche_scorer import evaluate_ai_swarm_fit

            swarm_fit = evaluate_ai_swarm_fit(
                text,
                title=title,
                tags=tags,
                budget_usd=_resolve_gross_usd(rate),
                source_key=source_key,
                check_gig_filter=gigs_only,
            )
            if swarm_niche_only and not swarm_fit.is_swarm_fit:
                return _reject(
                    f"us_non_swarm_niche: {swarm_fit.reject_reason or 'non_swarm'}",
                    policy, rate, vetting, timezone, contact_profile, reasons,
                    kz_payout_verdict=kz_verdict,
                    swarm_fit=swarm_fit,
                )
        except Exception:
            pass

    # 1. Crypto-only payment
    if policy.crypto_rejected:
        reason = policy.reject_reason or "us_crypto_excluded: crypto_payment_detected"
        return _reject(
            reason, policy, rate, vetting, timezone, contact_profile, reasons,
            kz_payout_verdict=kz_verdict, swarm_fit=swarm_fit,
        )

    # 2. W-2 / US residency / citizen / SSN / W-9 / clearance / on-site wall
    if policy.us_residency_w2_rejected:
        reason = policy.reject_reason or "us_w2_residency_wall: us_only_or_w2"
        return _reject(
            reason, policy, rate, vetting, timezone, contact_profile, reasons,
            kz_payout_verdict=kz_verdict, swarm_fit=swarm_fit,
        )

    # 3. Hard-block scam
    if vetting.verdict == "hard_block_scam":
        flags = ", ".join(vetting.scam_flags) or "scam_detected"
        return _reject(
            f"us_scam_blocked: {flags}",
            policy, rate, vetting, timezone, contact_profile, reasons,
            kz_payout_verdict=kz_verdict, swarm_fit=swarm_fit,
        )

    # 4. Unpaid / equity-only trap
    if rate.is_unpaid_or_equity_only and not rate.has_usd_rate:
        return _reject(
            "us_unpaid_trap", policy, rate, vetting, timezone, contact_profile, reasons,
            kz_payout_verdict=kz_verdict, swarm_fit=swarm_fit,
        )

    # 5. KYC freelance platform wall (policy + optional docs_and_kyc_shield)
    is_us_gig_board = (
        gigs_only
        and not no_exchanges
        and source_key in ("us_freelance_projects", "us_opire_usd")
    )
    if not is_us_gig_board and not policy.allowed and policy.reject_reason.startswith("us_platform_wall:"):
        return _reject(
            policy.reject_reason, policy, rate, vetting, timezone, contact_profile, reasons,
            kz_payout_verdict=kz_verdict, swarm_fit=swarm_fit,
        )

    if check_docs_shield and not is_us_gig_board:
        shield_blocked, shield_reason = _check_docs_and_kyc_shield(
            text, title=title, url=url, source_key=source_key
        )
        if shield_blocked:
            return _reject(
                shield_reason, policy, rate, vetting, timezone, contact_profile, reasons,
                kz_payout_verdict=kz_verdict, swarm_fit=swarm_fit,
            )

    # 6. Any remaining policy rejection (e.g. non-USD CIS/RUB or missing explicit USD when required)
    if not policy.allowed and not (is_us_gig_board and policy.reject_reason.startswith("us_platform_wall:")):
        reason = policy.reject_reason or "us_non_usd: policy_rejected"
        return _reject(
            reason, policy, rate, vetting, timezone, contact_profile, reasons,
            kz_payout_verdict=kz_verdict, swarm_fit=swarm_fit,
        )

    # ------------------------------------------------------------------
    # Additive scoring (0..100)
    # ------------------------------------------------------------------
    score = 25
    if gigs_only and is_us_gig_board and rate.has_usd_rate and not rate.is_lowball:
        score += 22
        reasons.append("us_one_off_gig_verified")

    if source_key.startswith("us_direct:"):
        score += 12
        reasons.append("direct_client_zero_exchange")

    if swarm_fit is not None and getattr(swarm_fit, "is_swarm_fit", False):
        tier = getattr(swarm_fit, "tier", "")
        if tier == "S_SWARM_KILLER":
            score += 16
            reasons.append(f"ai_swarm_killer:{getattr(swarm_fit, 'primary_niche', '')}")
        elif tier == "A_STRONG_FIT":
            score += 10
            reasons.append(f"ai_swarm_strong:{getattr(swarm_fit, 'primary_niche', '')}")
        else:
            score += 5
            reasons.append(f"ai_swarm_fit:{getattr(swarm_fit, 'primary_niche', '')}")

    # US client & eligibility signals
    if policy.is_us_client:
        score += 12
        reasons.append("us_client_signal")
    if policy.is_worldwide_eligible:
        score += 8
        reasons.append("worldwide_eligible")
    if policy.detected_card_rails:
        score += 8
        reasons.append(f"card_rails:{','.join(policy.detected_card_rails[:3])}")

    # USD compensation tier & lowball penalty
    lowball_penalized = False
    if rate.has_usd_rate:
        if rate.rate_tier == "premium":
            score += 24
            reasons.append("usd_rate_premium")
        elif rate.rate_tier == "strong":
            score += 20
            reasons.append("usd_rate_strong")
        elif rate.rate_tier == "fair":
            score += 14
            reasons.append("usd_rate_fair")
        elif rate.rate_tier == "lowball" or rate.is_lowball:
            score -= 25
            lowball_penalized = True
            reasons.append("penalty_lowball_rate")

        if not lowball_penalized:
            if (
                rate.billing_type == "hourly"
                and rate.effective_hourly_usd is not None
                and rate.effective_hourly_usd < min_hourly_usd
            ):
                score -= 25
                reasons.append(f"penalty_below_min_hourly:{rate.effective_hourly_usd}")
            elif (
                rate.billing_type == "fixed"
                and rate.estimated_project_usd is not None
                and rate.estimated_project_usd < min_fixed_usd
            ):
                score -= 25
                reasons.append(f"penalty_below_min_fixed:{rate.estimated_project_usd}")
    elif policy.is_usd_fiat:
        score += 6
        reasons.append("usd_fiat_mentioned")

    # Timezone / async comfort & strict PST night-shift penalty
    if timezone.is_async or timezone.comfort_rating == "great_async":
        score += 8
        reasons.append("async_friendly")
    elif timezone.comfort_rating == "good_overlap":
        score += 4
        reasons.append("good_tz_overlap")
    elif timezone.comfort_rating == "night_shift_risk" and timezone.strict_live_hours_required:
        score -= 15
        reasons.append("penalty_strict_night_shift")

    # Direct contact / founder email signals
    has_direct, has_corp_email = _has_direct_contact(contact_profile)
    has_founder_sig = "yc_or_founder_direct" in vetting.positive_signals
    if has_corp_email or has_founder_sig:
        score += 10
        reasons.append("direct_founder_or_corp_contact")
    elif has_direct:
        score += 5
        reasons.append("direct_contact")

    # Clean technical / AI / automation / design / fullstack scope
    bounded_scope = f"{title} {text} {' '.join(str(t) for t in tags if t)}"[:_MAX_SCAN_CHARS]
    scope_hits = {m.group(0).lower() for m in _SCOPE_KEYWORDS_RE.finditer(bounded_scope)}
    if len(scope_hits) >= 2:
        score += 10
        reasons.append("strong_target_scope")
    elif len(scope_hits) == 1:
        score += 6
        reasons.append("target_scope")

    # Client trust & staffing mill penalty
    if vetting.verdict == "trusted_direct":
        score += 8
        reasons.append("trusted_direct_client")
    elif vetting.verdict == "suspect_scam":
        score -= 25
        reasons.append("penalty_suspect_scam")

    if vetting.is_staffing_mill:
        score -= 20
        reasons.append("penalty_staffing_mill")

    final_score = max(0, min(100, int(round(score))))

    gross_usd = _resolve_gross_usd(rate)
    recommended_rail, est_net_usd, est_net_kzt = _recommend_payout_rail(
        gross_usd, policy.detected_card_rails, usd_kzt_rate
    )
    if kz_verdict is not None and getattr(kz_verdict, "recommended_pitch_rail", "") and recommended_rail == "paypal_to_card":
        recommended_rail = kz_verdict.recommended_pitch_rail

    return USLeadScore(
        allowed=True,
        score=final_score,
        reject_reason="",
        policy=policy,
        rate=rate,
        vetting=vetting,
        timezone=timezone,
        contact_profile=contact_profile,
        recommended_rail=recommended_rail,
        estimated_net_usd=est_net_usd,
        estimated_net_kzt=est_net_kzt,
        reasons=tuple(reasons),
        kz_payout_verdict=kz_verdict,
        swarm_fit=swarm_fit,
    )


def _to_json_safe(value: Any) -> Any:
    """Convert dataclasses, tuples, and sets into JSON-serializable primitives."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if is_dataclass(value) and not isinstance(value, type):
        return {k: _to_json_safe(v) for k, v in asdict(value).items()}
    if isinstance(value, dict):
        return {str(k): _to_json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_to_json_safe(v) for v in value]
    return str(value)


def score_to_dict(res: USLeadScore) -> dict[str, Any]:
    """Return a JSON-safe summary dictionary for API, dashboard, or CLI output."""
    return {
        "allowed": res.allowed,
        "score": res.score,
        "reject_reason": res.reject_reason,
        "recommended_rail": res.recommended_rail,
        "estimated_net_usd": res.estimated_net_usd,
        "estimated_net_kzt": res.estimated_net_kzt,
        "reasons": list(res.reasons),
        "policy": _to_json_safe(res.policy),
        "rate": _to_json_safe(res.rate),
        "vetting": _to_json_safe(res.vetting),
        "timezone": _to_json_safe(res.timezone),
        "contact_profile": _to_json_safe(res.contact_profile),
        "kz_payout_verdict": _to_json_safe(res.kz_payout_verdict),
        "swarm_fit": _to_json_safe(res.swarm_fit),
    }
