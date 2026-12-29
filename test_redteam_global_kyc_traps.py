from __future__ import annotations

import pytest
from docs_and_kyc_shield import inspect_docs_and_kyc

GLOBAL_KYC_TRAPS = [
    ("KYC required for payout", "Please complete KYC required before withdrawal."),
    ("KYB verification needed", "KYB verification is mandatory for company accounts."),
    ("AML verification mandatory", "We require strict AML verification for all transactions."),
    ("ID verification required", "ID verification is needed prior to task assignment."),
    ("Identity verification via provider", "Identity verification must be completed on our portal."),
    ("Passport required for onboarding", "Passport required to verify contractor identity."),
    ("Government ID scan requested", "Please upload a valid government id document."),
    ("Selfie verification with photo", "Selfie verification is required to prevent fraud."),
    ("Proof of address utility bill", "Proof of address is necessary for tax compliance."),
    ("W-2 form filing required", "This position is a W-2 employee role."),
    ("W-9 tax form submission", "Please submit your signed W-9 form."),
    ("W-8BEN for non-US residents", "Non-US persons must provide a W-8BEN form."),
    ("Form 1099 miscellaneous income", "We issue a 1099 at year end."),
    ("TIN number required", "Provide your TIN number for tax reporting."),
    ("SSN required for US contractors", "SSN required for payment processing."),
    ("EIN business tax ID", "Provide your company EIN for invoicing."),
    ("VAT invoice required for EU clients", "A VAT invoice must be submitted with each payout."),
    ("VAT number needed on invoice", "Include your VAT number on all billing documents."),
    ("Tax invoice must be provided", "Proper tax invoice is required for accounting."),
    ("Tax residency certificate", "Provide a tax residency certificate."),
    ("Registered company required", "Only a registered company may apply for this task."),
    ("LLC required for contract", "An LLC required structure is mandatory."),
    ("Ltd required in UK", "UK registered Ltd required for contracting."),
    ("B2B contract signature needed", "Signing a B2B contract is required."),
    ("B2B invoice issuance", "Standard B2B invoice required for payment."),
    ("Stripe Connect KYC integration", "Payouts processed via Stripe Connect KYC."),
    ("Payoneer KYC check mandatory", "Payoneer KYC check must be passed first."),
    ("Background check by security", "A background check is required prior to start."),
    ("Work authorization in US", "Valid work authorization in the US is required."),
    (
        "Security clearance required",
        "Active security clearance required.",
    ),
    (
        "Deel platform onboarding",
        "Please sign up via deel.com to receive funds.",
        {"url": "https://deel.com/contract"},
    ),
    (
        "Remote.com payroll setup",
        "Onboarding managed through remote.com workflow.",
        {"url": "https://remote.com"},
    ),
    (
        "Rippling global workforce",
        "Contracts issued through rippling.com portal.",
        {"url": "https://rippling.com"},
    ),
    (
        "OysterHR employer of record",
        "Employed via oysterhr.com EOR service.",
        {"url": "https://oysterhr.com"},
    ),
    (
        "Papaya Global payroll",
        "Managed by papayaglobal platform.",
        {"source_key": "papayaglobal"},
    ),
    (
        "Upwork escrow contract",
        "All work must be tracked on upwork.com.",
        {"url": "https://upwork.com"},
    ),
    (
        "Fiverr marketplace order",
        "Place order via fiverr.com gig.",
        {"url": "https://fiverr.com"},
    ),
]


@pytest.mark.parametrize(
    "name,text,kwargs",
    [(t[0], t[1], t[2] if len(t) > 2 else {}) for t in GLOBAL_KYC_TRAPS],
)
def test_redteam_kyc_trap(name: str, text: str, kwargs: dict) -> None:
    verdict = inspect_docs_and_kyc(text, **kwargs)
    assert (
        verdict.blocked is True
    ), f"Trap '{name}' failed to trigger block verdict. Verdict: {verdict}"
    assert verdict.category in (
        "global_kyc_tax_docs",
        "legal_entity_or_tax_docs",
        "platform_kyc_wall",
    ), f"Unexpected blocked category '{verdict.category}' for trap '{name}'"
