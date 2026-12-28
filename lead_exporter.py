import csv
import io
import json
from pathlib import Path
from typing import Sequence, Any
from contracts import Lead

def _to_dict(lead: Lead) -> dict[str, Any]:
    return {
        "is_kzt_payment": lead.is_kzt_payment,
        "is_crypto_payment": lead.is_crypto_payment,
        "payment_methods": lead.payment_methods,
        "budget": lead.budget,
        "budget_usd": lead.budget_usd,
        "stack": lead.stack,
        "contact": lead.contact,
        "msg_link": lead.msg_link,
        "relevance_score": lead.relevance_score,
        "source_type": lead.source_type,
        "status": lead.status,
        "draft_reply": lead.draft_reply,
        "title": lead.title,
        "chat_title": lead.chat_title
    }

def export_leads_json(leads: Sequence[Lead]) -> str:
    return json.dumps([_to_dict(l) for l in leads], ensure_ascii=False, indent=2)

def export_leads_csv(leads: Sequence[Lead], *, include_bom: bool = True) -> str:
    output = io.StringIO()
    if include_bom:
        output.write("\ufeff")
    writer = csv.DictWriter(output, fieldnames=_to_dict(leads[0]).keys() if leads else [])
    writer.writeheader()
    for lead in leads:
        d = _to_dict(lead)
        writer.writerow({k: ", ".join(v) if isinstance(v, list) else v for k, v in d.items()})
    return output.getvalue()

def export_leads_markdown(leads: Sequence[Lead], *, title: str = "TG-Scout Leads") -> str:
    lines = [f"# {title}", "", "| Status | Source | Score | Payment | Title | Contact | Link |", "|---|---|---|---|---|---|---|"]
    for lead in leads:
        badges = []
        if lead.is_kzt_payment: badges.append("🔥KZT")
        if lead.is_crypto_payment: badges.append("🪙CRYPTO")
        badge_str = " ".join(badges)
        link = f"[Link]({lead.msg_link})" if lead.msg_link else "-"
        title_clean = lead.title.replace("|", "-")[:50]
        lines.append(f"| {lead.status} | {lead.source_type} | {lead.relevance_score} | {badge_str} | {title_clean} | {lead.contact} | {link} |")
    return "\n".join(lines)

def write_leads_export(leads: Sequence[Lead], path: Path | str, *, fmt: str = "json") -> Path:
    target = Path(path)
    if fmt == "json":
        content = export_leads_json(leads)
    elif fmt == "csv":
        content = export_leads_csv(leads)
    elif fmt == "md":
        content = export_leads_markdown(leads)
    else:
        raise ValueError(f"Unsupported format: {fmt}")
    target.write_text(content, encoding="utf-8")
    return target