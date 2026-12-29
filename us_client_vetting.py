"""US freelance client trust & anti-scam vetting engine for international contractors.

Calibrated for non-US / international contractors taking US USD orders onto a
bank card or international USD rail (Wise, Payoneer, SWIFT, Stripe, PayPal).
Pure Python stdlib, bounded to 8000 characters, linear ReDoS-safe regexes.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

__all__ = [
    "USClientVetReport",
    "vet_us_client",
]

_MAX_SCAN_CHARS = 8000
_NEG_BEFORE_WINDOW = 40

_WHITESPACE_COLLAPSE_RE = re.compile(r"[ \t\r\f\v]{2,}")
_CLAUSE_BREAK_RE = re.compile(r"[.;!?\n\r()]")
_NEG_BEFORE_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:no|not|never|without|zero|avoid|skip|zero\s+tolerance\s+for)"
    r"(?![A-Za-z0-9_])(?:[-\s]{0,4}(?:need\s+for|required))?",
    re.IGNORECASE,
)


@dataclass(slots=True, frozen=True)
class USClientVetReport:
    """Immutable client trust & anti-scam vetting report."""

    trust_score: int
    verdict: str
    is_scam: bool
    is_staffing_mill: bool
    scam_flags: tuple[str, ...]
    positive_signals: tuple[str, ...]
    summary: str


def _normalize_bounded(*parts: str, max_chars: int = _MAX_SCAN_CHARS) -> str:
    joined = "\n".join(p for p in parts if p)
    if not joined:
        return ""
    if len(joined) > max_chars * 2:
        joined = joined[: max_chars * 2]
    return _WHITESPACE_COLLAPSE_RE.sub(" ", joined)[:max_chars]


def _is_negated(text: str, start: int) -> bool:
    raw_before = text[max(0, start - _NEG_BEFORE_WINDOW) : start]
    clause = _CLAUSE_BREAK_RE.split(raw_before)[-1]
    return bool(_NEG_BEFORE_RE.search(clause))


# ---------------------------------------------------------------------------
# 1. Hard-block US freelance scam patterns (linear, bounded windows)
# ---------------------------------------------------------------------------

_FAKE_CHECK_EQUIPMENT_RE = re.compile(
    r"\b(?:"
    r"(?:send|mail|email|issue|provide)\s+(?:you\s+)?(?:a\s+|an\s+)?(?:e-?check|check|cheque|cashier'?s\s+check)"
    r".{0,48}(?:buy|purchase|order|laptop|macbook|computer|equipment|software|hardware|supplies|vendor)"
    r"|mobile\s+deposit\s+(?:a\s+)?check"
    r"|(?:buy|purchase|order)\s+(?:your\s+)?(?:laptop|macbook|equipment|software|hardware|supplies)"
    r".{0,40}(?:our|approved|designated)\s+vendor"
    r"|check\s+(?:for|to\s+cover)\s+(?:home\s+office\s+)?(?:equipment|laptop|software|supplies)"
    r"|reimburse\s+(?:you\s+)?(?:via|by)\s+(?:a\s+)?check"
    r")\b",
    re.IGNORECASE,
)

_UPFRONT_FEE_RE = re.compile(
    r"\b(?:"
    r"(?:pay|send|deposit|cover|wire|submit)\s+(?:a\s+|an\s+|the\s+)?(?:small\s+)?"
    r"(?:\$\d{1,5}(?:\.\d{1,2})?\s+(?:usd\s+)?)?"
    r"(?:upfront|registration|onboarding|background(?:\s+check)?|id\s+verification|verification|training|activation|security|refundable)"
    r"(?:\s+(?:security|onboarding|registration|background))?"
    r"\s+(?:fee|deposit|charge)"
    r"|(?:upfront|registration|onboarding|background(?:\s+check)?|id\s+verification|verification|training|activation|security|refundable)"
    r"\s+(?:fee|deposit|charge)\s+(?:is\s+)?(?:required|needed|mandatory|due|before|to)"
    r"|(?:upfront|registration|onboarding|refundable|small)\s+(?:fee|deposit)\s+to\s+(?:unlock|release|receive|claim|start|onboard|withdraw|payout)"
    r"|(?:send|pay)\s+(?:a\s+)?(?:small\s+|upfront\s+)?(?:fee|deposit)\s+to\s+(?:unlock|release|receive|claim|start|onboard|withdraw|payout)"
    r"|fee\s+(?:is\s+)?required\s+(?:before|to)\s+(?:start|onboard|withdraw|payout|unlock|release|receive|claim)"
    r"|\$\d{1,5}(?:\.\d{1,2})?\s+(?:upfront|registration|onboarding|refundable|activation|security)\s+(?:fee|deposit)"
    r")\b",
    re.IGNORECASE,
)

_FAKE_HR_MESSENGER_RE = re.compile(
    r"\b(?:"
    r"(?:message|contact|text|dm|reach\s+out\s+to|add)\s+(?:our\s+|the\s+)?"
    r"(?:hr|hiring\s+manager|recruiter|interview\s+desk|admin)"
    r".{0,32}(?:on|via|at)\s+(?:telegram|whatsapp|signal)"
    r"|(?:telegram|whatsapp|signal)\s+(?:for|to\s+complete)\s+(?:an?\s+)?(?:instant|immediate|text-?only|chat-?only)\s+(?:interview|hire|onboarding)"
    r"|text-?only\s+interview\s+(?:on|via)\s+(?:telegram|whatsapp|signal)"
    r"|(?:instant|immediate)\s+\$\d{2,4}\s*/?\s*(?:hr|hour)\s+(?:data\s+entry|typing|copy\s+paste)"
    r"|(?:data\s+entry|typing\s+jobs?|copy-?paste)\s+(?:at|for)\s+\$(?:[5-9]\d|\d{3,4})\s*/?\s*(?:hr|hour)"
    r")\b",
    re.IGNORECASE,
)

_MALICIOUS_REPO_DRAINER_RE = re.compile(
    r"\b(?:"
    r"(?:run|execute|test|launch|clone)\s+"
    r"(?:(?:our|this|the|a|an)\s+)?(?:(?:npm|yarn|pnpm|node|python|cargo|test|coding|take-?home)\s+)?"
    r"(?:repo|repository|project|codebase|assessment|task)"
    r".{0,48}(?:wallet|metamask|phantom|seed\s+phrase|private\s+key|mainnet|mnemonic)"
    r"|(?:connect|link|verify|import|sign\s+in\s+with|approve)\s+"
    r"(?:(?:your|a|an|the)\s+)?(?:(?:crypto|solana|eth|web3|phantom|metamask)\s+)?"
    r"(?:wallet|metamask|phantom|seed\s+phrase|private\s+key|mnemonic)"
    r"|(?:seed\s+phrase|private\s+key|mnemonic)\s+(?:is\s+)?(?:required|needed|mandatory)"
    r"|(?:paste|share|send|enter|provide|submit|input)\s+(?:your\s+)?(?:seed\s+phrase|private\s+key|mnemonic)"
    r")\b",
    re.IGNORECASE,
)

_ACCOUNT_RENTAL_RE = re.compile(
    r"\b(?:"
    r"(?:rent|lease|borrow|lend|share)(?:\s+out)?\s+(?:your|an?)\s+"
    r"(?:(?:us|u\.s\.|verified|american|usa)\s+)?"
    r"(?:upwork|fiverr|linkedin|freelancer|toptal|freelance)"
    r"(?:\s*/\s*(?:upwork|fiverr|linkedin|freelancer|toptal|freelance))?"
    r"\s+(?:account|profile|identity)"
    r"|(?:rent|lease|borrow|lend|share)(?:\s+out)?\s+(?:your|an?)\s+(?:us|u\.s\.)\s+(?:account|profile|identity|ssn)"
    r"|(?:upwork|linkedin|fiverr|freelancer|toptal|freelance)\s+account\s+(?:rental|farming|sharing|partnership|split)"
    r"|account\s+rental\s+(?:split|share|deal|partnership|commission|offer|for\s+\d{1,2}%|\d{1,2}%)"
    r"|share\s+your\s+(?:identity|ssn|id)\s+(?:for|to\s+create)\s+(?:an?\s+)?(?:upwork|linkedin|fiverr|freelance|us)\s+account"
    r"|use\s+your\s+(?:(?:us|u\.s\.)\s+)?(?:upwork|linkedin|fiverr|freelance)\s+account\s+for\s+(?:a\s+)?\d{1,2}%"
    r")(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

_HARD_SCAM_RULES: tuple[tuple[str, int, re.Pattern[str]], ...] = (
    ("fake_check_equipment", 75, _FAKE_CHECK_EQUIPMENT_RE),
    ("upfront_fee_scam", 75, _UPFRONT_FEE_RE),
    ("fake_hr_messenger_scam", 65, _FAKE_HR_MESSENGER_RE),
    ("malicious_repo_drainer", 80, _MALICIOUS_REPO_DRAINER_RE),
    ("account_rental_farming", 75, _ACCOUNT_RENTAL_RE),
)

# ---------------------------------------------------------------------------
# 2. US staffing mills & recruiter spam
# ---------------------------------------------------------------------------

_STAFFING_MILL_RE = re.compile(
    r"\b(?:"
    r"robert\s+half|teksystems|tek\s+systems|cybercoders|insight\s+global"
    r"|kforce|randstad|apex\s+systems|motion\s+recruitment|dice\s+w2\s+recruiter"
    r"|revature|aerotek|kelly\s+services|adecco|manpowergroup|modis|akkodis"
    r"|experis|judge\s+group|beacon\s+hill\s+staffing|collabera|prolim"
    r"|staffing\s+(?:agency|firm|partner|recruiter)"
    r"|recruiting\s+(?:agency|firm)"
    r")\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# 3. Positive trust signals & email/domain checks
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(
    r"[A-Za-z0-9._%+-]{1,64}@([A-Za-z0-9.-]{1,128}\.[A-Za-z]{2,12})"
)

_FREE_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "hotmail.com",
        "outlook.com",
        "live.com",
        "msn.com",
        "aol.com",
        "icloud.com",
        "me.com",
        "proton.me",
        "protonmail.com",
        "mail.ru",
        "yandex.ru",
        "gmx.com",
        "zoho.com",
    }
)

_YC_GITHUB_FOUNDER_RE = re.compile(
    r"\b(?:"
    r"y\s*combinator|yc\s+[ws]\d{2}|yc-?backed"
    r"|co-?founder|founder|cto|ceo|vp\s+of\s+engineering|head\s+of\s+engineering"
    r"|direct\s+(?:client|hire|contract)|hiring\s+directly|no\s+(?:agencies|recruiters)"
    r")\b",
    re.IGNORECASE,
)

_GITHUB_OR_COMPANY_URL_RE = re.compile(
    r"https?://(?:github\.com/[A-Za-z0-9_.-]{1,64}|[A-Za-z0-9.-]{2,64}\.(?:io|ai|dev|co|com|org|us))"
    r"(?:/[A-Za-z0-9_./-]{0,64})?",
    re.IGNORECASE,
)

_CLEAR_TECH_SCOPE_RE = re.compile(
    r"\b(?:"
    r"python|typescript|javascript|react|next\.?js|node\.?js|golang|rust|java|kotlin|swift|flutter"
    r"|django|fastapi|flask|postgres(?:ql)?|redis|docker|kubernetes|terraform|aws|gcp"
    r"|graphql|rest\s+api|webhook|microservices|ci/cd|pull\s+requests?|code\s+review|architecture"
    r")\b",
    re.IGNORECASE,
)

_REALISTIC_USD_RE = re.compile(
    r"(?<![A-Za-z])\$\s*(?:"
    r"(?:[2-9]\d|1\d\d|2[0-4]\d)\s*(?:-|–|to)\s*(?:[3-9]\d|1\d\d|2\d\d|300)\s*/?\s*(?:hr|hour)"
    r"|(?:[2-9]\d|1\d\d|200)\s*/\s*(?:hr|hour)"
    r"|(?:[3-9]\d{2}|[1-9]\d{3,4}(?:,\d{3})?)\s*(?:-|–|to)?\s*(?:[1-9]\d{3,5}(?:,\d{3})?)?\s*(?:usd|fixed|project|mo|month)?"
    r")",
    re.IGNORECASE,
)

_SAFE_PAYOUT_TERMS_RE = re.compile(
    r"\b(?:"
    r"wise|transferwise|payoneer|paysend|remitly|swift|wire\s+transfer|stripe|paypal"
    r"|direct\s+(?:usd\s+)?invoice|milestone(?:s|\s+payments?)?|50%\s+upfront|net\s*(?:15|30)"
    r"|statement\s+of\s+work|sow|contractor\s+agreement|1099|c2c"
    r")\b",
    re.IGNORECASE,
)


def vet_us_client(
    text: str,
    *,
    title: str = "",
    author: str = "",
    company: str = "",
    url: str = "",
    contact: str = "",
) -> USClientVetReport:
    """Evaluate a US freelance client posting for trust, staffing spam, and scams."""
    bounded = _normalize_bounded(title, company, author, contact, url, text)
    if not bounded:
        return USClientVetReport(
            trust_score=40,
            verdict="caution_agency",
            is_scam=False,
            is_staffing_mill=False,
            scam_flags=(),
            positive_signals=(),
            summary="Empty or insufficient client details; verify scope and payout terms.",
        )

    score = 50
    scam_flags: list[str] = []
    positive_signals: list[str] = []
    hard_block = False

    # 1. Hard-block scam checks
    for flag_name, penalty, pattern in _HARD_SCAM_RULES:
        for match in pattern.finditer(bounded):
            if not _is_negated(bounded, match.start()):
                scam_flags.append(flag_name)
                score -= penalty
                hard_block = True
                break

    # 2. Staffing mill / recruiter spam check
    is_staffing_mill = False
    for match in _STAFFING_MILL_RE.finditer(bounded):
        if not _is_negated(bounded, match.start()):
            is_staffing_mill = True
            break
    if is_staffing_mill:
        score -= 15

    # 3. Email domain analysis
    email_domains = [m.group(1).lower() for m in _EMAIL_RE.finditer(bounded)]
    has_corp_email = any(d not in _FREE_EMAIL_DOMAINS for d in email_domains)
    has_free_email_only = bool(email_domains) and not has_corp_email

    if has_corp_email:
        positive_signals.append("company_domain_email")
        score += 15

    # 4. Positive trust signals
    if _YC_GITHUB_FOUNDER_RE.search(bounded):
        positive_signals.append("yc_or_founder_direct")
        score += 15

    if _GITHUB_OR_COMPANY_URL_RE.search(bounded):
        positive_signals.append("company_or_github_url")
        score += 8

    tech_hits = len({m.group(0).lower() for m in _CLEAR_TECH_SCOPE_RE.finditer(bounded)})
    if tech_hits >= 2:
        positive_signals.append("clear_technical_scope")
        score += 10

    if _REALISTIC_USD_RE.search(bounded):
        positive_signals.append("realistic_usd_range")
        score += 10

    if _SAFE_PAYOUT_TERMS_RE.search(bounded):
        positive_signals.append("safe_payout_or_milestone_terms")
        score += 10

    if has_free_email_only and "company_or_github_url" not in positive_signals and not company.strip():
        scam_flags.append("free_email_no_company_context")
        score -= 12

    trust_score = max(0, min(100, score))

    # 5. Determine verdict
    if hard_block or (scam_flags and trust_score <= 20):
        verdict = "hard_block_scam"
        is_scam = True
    elif scam_flags and trust_score < 45:
        verdict = "suspect_scam"
        is_scam = True
    elif is_staffing_mill:
        verdict = "caution_agency"
        is_scam = False
    elif trust_score >= 60:
        verdict = "trusted_direct"
        is_scam = False
    else:
        verdict = "caution_agency"
        is_scam = False

    # 6. Human-readable summary
    if verdict == "hard_block_scam":
        summary = f"HARD BLOCK ({trust_score}/100): {', '.join(scam_flags)}"
    elif verdict == "suspect_scam":
        summary = f"SUSPECT ({trust_score}/100): {', '.join(scam_flags)}"
    elif verdict == "caution_agency":
        reason = "staffing mill / agency" if is_staffing_mill else "limited direct trust signals"
        summary = f"CAUTION ({trust_score}/100): {reason}"
    else:
        summary = f"TRUSTED DIRECT ({trust_score}/100): {', '.join(positive_signals[:3]) or 'verified signals'}"

    return USClientVetReport(
        trust_score=trust_score,
        verdict=verdict,
        is_scam=is_scam,
        is_staffing_mill=is_staffing_mill,
        scam_flags=tuple(scam_flags),
        positive_signals=tuple(positive_signals),
        summary=summary,
    )
