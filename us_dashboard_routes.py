from __future__ import annotations

import dataclasses
import html
import math
from typing import Any, Sequence

import usd_card_payout_calculator
import us_payout_tracker
import us_outreach_composer

try:
    import us_scoring_engine
except ImportError:
    us_scoring_engine = None  # type: ignore


def _first_query_param(
    query: dict[str, list[str]] | None, key: str, default: str | None = None
) -> str | None:
    if not query:
        return default
    values = query.get(key)
    if not values:
        return default
    return values[0]


class USDashboardHandler:
    def __init__(
        self,
        lead_storage: Any,
        payout_store: us_payout_tracker.USPayoutStore | None = None,
    ) -> None:
        self.lead_storage = lead_storage
        self.payout_store = payout_store or us_payout_tracker.USPayoutStore()

    def handle_get(
        self, path: str, query: dict[str, list[str]]
    ) -> tuple[int, dict[str, Any]] | None:
        if not path.startswith("/api/us/"):
            return None

        # 1. GET /api/us/leads
        if path == "/api/us/leads":
            try:
                leads = []
                raw_leads = []
                if hasattr(self.lead_storage, "list_leads"):
                    raw_leads = self.lead_storage.list_leads()
                elif hasattr(self.lead_storage, "get_all_leads"):
                    raw_leads = self.lead_storage.get_all_leads()
                elif hasattr(self.lead_storage, "leads"):
                    raw_leads = self.lead_storage.leads

                for lead in raw_leads:
                    if dataclasses.is_dataclass(lead):
                        lead_dict = dataclasses.asdict(lead)
                    elif hasattr(lead, "__dict__"):
                        lead_dict = dict(lead.__dict__)
                    elif isinstance(lead, dict):
                        lead_dict = dict(lead)
                    else:
                        lead_dict = {}

                    if us_scoring_engine and hasattr(
                        us_scoring_engine, "evaluate_us_usd_card_order"
                    ):
                        try:
                            scored = us_scoring_engine.evaluate_us_usd_card_order(lead)
                            if hasattr(scored, "__dict__"):
                                lead_dict.update(
                                    {
                                        "us_badge": getattr(scored, "us_badge", True),
                                        "rate_badge": getattr(scored, "rate_badge", ""),
                                        "best_rail": getattr(scored, "best_rail", ""),
                                        "net_usd_on_card": getattr(
                                            scored, "net_usd_on_card", 0.0
                                        ),
                                        "net_kzt_on_card": getattr(
                                            scored, "net_kzt_on_card", 0.0
                                        ),
                                        "tz_badge": getattr(scored, "tz_badge", ""),
                                        "trust_score": getattr(
                                            scored, "trust_score", 0.0
                                        ),
                                        "contact": getattr(
                                            lead,
                                            "contact",
                                            getattr(scored, "contact", ""),
                                        ),
                                    }
                                )
                            elif isinstance(scored, dict):
                                lead_dict.update(scored)
                        except Exception:
                            pass

                    raw_budget = lead_dict.get("budget_usd")
                    try:
                        budget_val = float(raw_budget) if raw_budget is not None else 1000.0
                        if not math.isfinite(budget_val):
                            budget_val = 1000.0
                    except (TypeError, ValueError):
                        budget_val = 1000.0

                    lead_dict.setdefault("us_badge", True)
                    lead_dict.setdefault("rate_badge", "$")
                    lead_dict.setdefault("best_rail", "Wise")
                    lead_dict.setdefault("net_usd_on_card", budget_val * 0.98)
                    net_usd_val = lead_dict.get("net_usd_on_card")
                    try:
                        net_usd_num = float(net_usd_val) if net_usd_val is not None else 980.0
                        if not math.isfinite(net_usd_num):
                            net_usd_num = 980.0
                    except (TypeError, ValueError):
                        net_usd_num = 980.0
                    lead_dict.setdefault("net_kzt_on_card", net_usd_num * 505.0)
                    lead_dict.setdefault("tz_badge", "US")
                    lead_dict.setdefault("trust_score", 85.0)
                    lead_dict.setdefault("contact", lead_dict.get("contact", ""))

                    leads.append(lead_dict)

                return 200, {"status": "success", "leads": leads}
            except Exception as e:
                return 500, {"status": "error", "message": str(e)}

        # 2. GET /api/us/payout-calc
        if path == "/api/us/payout-calc":
            try:
                amount_str = _first_query_param(query, "amount", "1000")
                currency = (_first_query_param(query, "currency", "USD_CARD") or "USD_CARD").strip()
                rate_str = _first_query_param(query, "rate", "505")

                try:
                    amount = float(amount_str)  # type: ignore[arg-type]
                    rate = float(rate_str)  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    return 400, {"error": "Invalid amount or rate parameter"}

                if (
                    not math.isfinite(amount)
                    or not math.isfinite(rate)
                    or amount <= 0
                    or rate <= 0
                ):
                    return 400, {
                        "error": "Amount and rate must be greater than zero"
                    }

                report = usd_card_payout_calculator.compare_usd_card_payouts(
                    amount, target_currency=currency, usd_kzt_rate=rate
                )
                return 200, usd_card_payout_calculator.payout_report_to_dict(report)
            except Exception as e:
                return 400, {"error": str(e)}

        # 3. GET /api/us/payouts
        if path == "/api/us/payouts":
            try:
                stage_filter = _first_query_param(query, "stage", None)
                if stage_filter == "":
                    stage_filter = None
                deals = self.payout_store.list_deals(stage=stage_filter, limit=100)
                summary = self.payout_store.summarize()

                deals_data = [
                    {
                        "id": d.id,
                        "lead_id": d.lead_id,
                        "client_name": d.client_name,
                        "project_title": d.project_title,
                        "source_key": d.source_key,
                        "contact": d.contact,
                        "gross_usd": d.gross_usd,
                        "payout_rail": d.payout_rail,
                        "kz_bank": d.kz_bank,
                        "fee_usd": d.fee_usd,
                        "net_usd": d.net_usd,
                        "net_kzt": d.net_kzt,
                        "stage": d.stage,
                        "milestone_split": d.milestone_split,
                        "notes": d.notes,
                        "created_at": d.created_at,
                        "updated_at": d.updated_at,
                        "paid_at": d.paid_at,
                    }
                    for d in deals
                ]
                summary_data = {
                    "total_deals": summary.total_deals,
                    "active_pipeline_usd": summary.active_pipeline_usd,
                    "paid_gross_usd": summary.paid_gross_usd,
                    "paid_net_usd": summary.paid_net_usd,
                    "paid_net_kzt": summary.paid_net_kzt,
                    "total_fees_usd": summary.total_fees_usd,
                    "counts_by_stage": summary.counts_by_stage,
                    "by_rail": summary.by_rail,
                }
                return 200, {"deals": deals_data, "summary": summary_data}
            except Exception as e:
                return 500, {"error": str(e)}

        # 4. GET /api/us/sources
        if path == "/api/us/sources":
            return 200, {
                "sources": [
                    {
                        "key": "discourse_direct",
                        "name": "Direct-Client Discourse Communities (15 boards: n8n, Make, Discourse, Three.js, WeWeb, Frappe, Shopify...)",
                        "type": "discourse_json",
                        "zero_exchange": True,
                    },
                    {
                        "key": "hn_contract",
                        "name": "Hacker News SEEKING FREELANCER (Direct Founders)",
                        "type": "api",
                        "zero_exchange": True,
                    },
                    {
                        "key": "github_fiat",
                        "name": "GitHub Open Paid USD Issues (Direct Maintainers)",
                        "type": "github",
                        "zero_exchange": True,
                    },
                ],
                "rails": list(
                    usd_card_payout_calculator._RAIL_SPECS.keys()
                ),
            }

        # 4b. GET /api/us/swarm-leads
        if path == "/api/us/swarm-leads":
            try:
                from ai_swarm_niche_scorer import evaluate_ai_swarm_fit, swarm_fit_to_dict
                from us_kz_card_payout_guard import inspect_kz_card_payout, verdict_to_dict

                raw_leads = []
                if hasattr(self.lead_storage, "list_leads"):
                    raw_leads = self.lead_storage.list_leads()
                elif hasattr(self.lead_storage, "get_all_leads"):
                    raw_leads = self.lead_storage.get_all_leads()
                elif hasattr(self.lead_storage, "leads"):
                    raw_leads = self.lead_storage.leads

                swarm_leads = []
                for lead in raw_leads:
                    if dataclasses.is_dataclass(lead):
                        ld = dataclasses.asdict(lead)
                    elif hasattr(lead, "__dict__"):
                        ld = dict(lead.__dict__)
                    elif isinstance(lead, dict):
                        ld = dict(lead)
                    else:
                        continue
                    title = str(ld.get("title") or ld.get("project_title") or "")
                    text = str(ld.get("text") or ld.get("description") or "")
                    url = str(ld.get("msg_link") or ld.get("url") or "")
                    src_key = str(ld.get("source_key") or "")
                    budget = ld.get("budget_usd")
                    kz = inspect_kz_card_payout(
                        text, title=title, url=url, source_key=src_key, budget_usd=budget
                    )
                    if not kz.allowed:
                        continue
                    fit = evaluate_ai_swarm_fit(
                        text, title=title, budget_usd=budget, source_key=src_key, check_gig_filter=True
                    )
                    if not fit.is_swarm_fit:
                        continue
                    ld["kz_payout"] = verdict_to_dict(kz)
                    ld["swarm_fit"] = swarm_fit_to_dict(fit)
                    swarm_leads.append(ld)

                swarm_leads.sort(
                    key=lambda x: (x.get("swarm_fit", {}).get("swarm_score", 0), x.get("relevance_score", 0)),
                    reverse=True,
                )
                return 200, {"status": "success", "count": len(swarm_leads), "leads": swarm_leads}
            except Exception as e:
                return 500, {"status": "error", "message": str(e)}

        # 4c. GET /api/us/blueprint/<lead_id>
        if path.startswith("/api/us/blueprint/"):
            parts = path.split("/")
            if len(parts) >= 5:
                try:
                    lead_id = int(parts[4])
                except ValueError:
                    return 400, {"error": "Invalid lead ID"}

                lead = None
                if hasattr(self.lead_storage, "get_lead"):
                    lead = self.lead_storage.get_lead(lead_id)
                else:
                    raw_leads = []
                    if hasattr(self.lead_storage, "list_leads"):
                        raw_leads = self.lead_storage.list_leads()
                    elif hasattr(self.lead_storage, "get_all_leads"):
                        raw_leads = self.lead_storage.get_all_leads()
                    for l in raw_leads:
                        lid = l.get("id") if isinstance(l, dict) else getattr(l, "id", None)
                        if lid == lead_id:
                            lead = l
                            break
                if not lead:
                    return 404, {"error": "Lead not found"}

                from ai_swarm_execution_blueprint import blueprint_to_dict, build_ai_swarm_blueprint

                if isinstance(lead, dict):
                    title = str(lead.get("title") or lead.get("project_title") or "")
                    text = str(lead.get("text") or lead.get("description") or "")
                    budget = lead.get("budget_usd")
                    client = str(lead.get("author") or lead.get("company") or "")
                    url = str(lead.get("msg_link") or lead.get("url") or "")
                else:
                    title = str(getattr(lead, "title", getattr(lead, "project_title", "")) or "")
                    text = str(getattr(lead, "text", getattr(lead, "description", "")) or "")
                    budget = getattr(lead, "budget_usd", None)
                    client = str(getattr(lead, "author", getattr(lead, "company", "")) or "")
                    url = str(getattr(lead, "msg_link", getattr(lead, "url", "")) or "")

                bp = build_ai_swarm_blueprint(
                    title=title,
                    text=text,
                    budget_usd=budget,
                    client_name=client,
                    source_url=url,
                )
                return 200, {
                    "status": "success",
                    "lead_id": lead_id,
                    "blueprint": blueprint_to_dict(bp),
                    "swarm_plan": bp.to_swarm_plan_dict(),
                }

        # 5. GET /api/us/pitch/<lead_id>
        if path.startswith("/api/us/pitch/"):
            parts = path.split("/")
            if len(parts) >= 5:
                try:
                    lead_id = int(parts[4])
                except ValueError:
                    return 400, {"error": "Invalid lead ID"}

                lead = None
                if hasattr(self.lead_storage, "get_lead"):
                    lead = self.lead_storage.get_lead(lead_id)
                else:
                    raw_leads = []
                    if hasattr(self.lead_storage, "list_leads"):
                        raw_leads = self.lead_storage.list_leads()
                    elif hasattr(self.lead_storage, "get_all_leads"):
                        raw_leads = self.lead_storage.get_all_leads()
                    for l in raw_leads:
                        lid = l.get("id") if isinstance(l, dict) else getattr(l, "id", None)
                        if lid == lead_id:
                            lead = l
                            break

                if not lead:
                    return 404, {"error": "Lead not found"}

                if isinstance(lead, dict):
                    title = str(lead.get("title") or lead.get("project_title") or "")
                    text = str(lead.get("description") or lead.get("text") or "")
                    company = str(lead.get("company") or lead.get("client_name") or "")
                    contact = str(lead.get("contact") or "")
                    budget = lead.get("budget_usd")
                else:
                    title = getattr(lead, "title", getattr(lead, "project_title", ""))
                    text = getattr(lead, "description", getattr(lead, "text", ""))
                    company = getattr(
                        lead, "company", getattr(lead, "client_name", "")
                    )
                    contact = getattr(lead, "contact", "")
                    budget = getattr(lead, "budget_usd", None)

                pack = us_outreach_composer.compose_us_outreach(
                    title=title,
                    text=text,
                    company=company,
                    contact=contact,
                    budget_usd=budget,
                )
                return 200, dataclasses.asdict(pack)

        return None

    def handle_post(
        self, path: str, body: dict[str, Any]
    ) -> tuple[int, dict[str, Any]] | None:
        if not path.startswith("/api/us/"):
            return None

        # POST /api/us/payouts
        if path == "/api/us/payouts":
            try:
                client_name = body.get("client_name")
                project_title = body.get("project_title")
                gross_usd = body.get("gross_usd")

                if (
                    not client_name
                    or not project_title
                    or gross_usd is None
                ):
                    return 400, {
                        "error": "Missing required fields: client_name, project_title, gross_usd"
                    }

                gross_val = float(gross_usd)
                if not math.isfinite(gross_val) or gross_val <= 0:
                    return 400, {"error": "gross_usd must be a positive finite number"}

                deal = self.payout_store.create_deal(
                    client_name=str(client_name),
                    project_title=str(project_title),
                    gross_usd=gross_val,
                    payout_rail=body.get("payout_rail", ""),
                    kz_bank=body.get("kz_bank", "Freedom Bank USD"),
                    contact=body.get("contact", ""),
                    source_key=body.get("source_key", ""),
                    lead_id=body.get("lead_id"),
                    milestone_split=body.get("milestone_split", "50/50"),
                    notes=body.get("notes", ""),
                )
                return 201, {
                    "id": deal.id,
                    "lead_id": deal.lead_id,
                    "client_name": deal.client_name,
                    "project_title": deal.project_title,
                    "source_key": deal.source_key,
                    "contact": deal.contact,
                    "gross_usd": deal.gross_usd,
                    "payout_rail": deal.payout_rail,
                    "kz_bank": deal.kz_bank,
                    "fee_usd": deal.fee_usd,
                    "net_usd": deal.net_usd,
                    "net_kzt": deal.net_kzt,
                    "stage": deal.stage,
                    "milestone_split": deal.milestone_split,
                    "notes": deal.notes,
                    "created_at": deal.created_at,
                    "updated_at": deal.updated_at,
                    "paid_at": deal.paid_at,
                }
            except Exception as e:
                return 400, {"error": str(e)}

        # POST /api/us/payouts/<deal_id>/stage
        if path.startswith("/api/us/payouts/") and path.endswith("/stage"):
            parts = path.split("/")
            if len(parts) >= 6:
                try:
                    deal_id = int(parts[4])
                except ValueError:
                    return 400, {"error": "Invalid deal ID"}

                new_stage = body.get("stage", body.get("new_stage"))
                notes = body.get("notes")

                if not new_stage:
                    return 400, {"error": "Missing stage field"}

                try:
                    deal = self.payout_store.update_stage(
                        deal_id, str(new_stage), notes=notes
                    )
                    return 200, {
                        "id": deal.id,
                        "stage": deal.stage,
                        "updated_at": deal.updated_at,
                        "paid_at": deal.paid_at,
                        "notes": deal.notes,
                    }
                except Exception as e:
                    return 400, {"error": str(e)}

        return None


def render_us_panel_snippet() -> str:
    """Returns a clean HTML/JS widget snippet for the US USD-to-Card mode toggle & KZ card payout calculator."""
    return """
<div id="us-dashboard-panel" class="card p-4 mb-4 bg-dark text-light border-secondary">
    <div class="d-flex justify-content-between align-items-center mb-3">
        <h3 class="h5 m-0">🇺🇸 US USD-to-Card & Payout Hub</h3>
        <div class="form-check form-switch">
            <input class="form-check-input" type="checkbox" id="usModeToggle" checked onchange="toggleUSMode()">
            <label class="form-check-label" for="usModeToggle">US USD Card Mode</label>
        </div>
    </div>
    
    <div class="row g-3">
        <div class="col-md-6">
            <div class="p-3 bg-secondary bg-opacity-10 rounded border border-secondary">
                <h4 class="h6 mb-2">⚡ KZ Card Payout Calculator</h4>
                <div class="mb-2">
                    <label class="form-label small">Gross USD Amount ($)</label>
                    <input type="number" id="calcAmount" class="form-control form-control-sm bg-dark text-light border-secondary" value="1000" min="10" step="50">
                </div>
                <div class="mb-2">
                    <label class="form-label small">Target Currency</label>
                    <select id="calcCurrency" class="form-select form-select-sm bg-dark text-light border-secondary">
                        <option value="USD_CARD">USD Card (USD)</option>
                        <option value="KZT_CARD">KZT Card (Converted)</option>
                    </select>
                </div>
                <div class="mb-2">
                    <label class="form-label small">USD/KZT Rate</label>
                    <input type="number" id="calcRate" class="form-control form-control-sm bg-dark text-light border-secondary" value="505" step="0.5">
                </div>
                <button class="btn btn-sm btn-primary w-100 mt-2" onclick="runUSCalc()">Calculate Best Rail</button>
            </div>
        </div>
        
        <div class="col-md-6">
            <div class="p-3 bg-secondary bg-opacity-10 rounded border border-secondary h-100 d-flex flex-column justify-content-between">
                <div>
                    <h4 class="h6 mb-2">📊 Calculation Result</h4>
                    <div id="calcResultContainer" class="small text-muted">
                        Click calculate to evaluate best rails (Wise, Paysend, Visa Direct, SWIFT).
                    </div>
                </div>
                <button class="btn btn-sm btn-success w-100 mt-3" onclick="loadUSLeads()">Refresh US Leads & Pipeline</button>
            </div>
        </div>
    </div>
</div>

<script>
function escHtml(s) {
    return String(s ?? '').replace(/[&<>"']/g, function (c) {
        return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
    });
}

function toggleUSMode() {
    const active = document.getElementById('usModeToggle').checked;
    console.log("US USD Card Mode toggled:", active);
    if (typeof loadLeads === 'function') {
        loadLeads();
    }
}

async function runUSCalc() {
    const amount = document.getElementById('calcAmount').value;
    const currency = document.getElementById('calcCurrency').value;
    const rate = document.getElementById('calcRate').value;
    
    const container = document.getElementById('calcResultContainer');
    container.textContent = "Calculating...";
    
    try {
        const qs = `amount=${encodeURIComponent(amount)}&currency=${encodeURIComponent(currency)}&rate=${encodeURIComponent(rate)}`;
        const resp = await fetch(`/api/us/payout-calc?${qs}`);
        const data = await resp.json();
        if (resp.ok && data.best_option) {
            const best = data.best_option;
            const netUsd = Number(best.net_usd || 0).toLocaleString();
            const netKzt = Number(best.net_kzt || 0).toLocaleString();
            const totalFeeUsd = Number(best.total_fee_usd || 0).toLocaleString();
            container.innerHTML = `
                <div class="text-success fw-bold">Best Rail: ${escHtml(best.display_name)}</div>
                <div>Net USD: $${escHtml(netUsd)} (${escHtml(netKzt)} KZT)</div>
                <div>Total Fee: $${escHtml(totalFeeUsd)} (${escHtml(best.effective_fee_pct)}%)</div>
                <div>ETA: ${escHtml(best.eta_label)} | Friction: ${escHtml(best.docs_friction)}</div>
            `;
        } else {
            container.innerHTML = `<span class="text-danger">Error: ${escHtml(data.error || 'Calculation failed')}</span>`;
        }
    } catch (err) {
        container.innerHTML = `<span class="text-danger">Request failed: ${escHtml(err && err.message ? err.message : err)}</span>`;
    }
}

async function loadUSLeads() {
    try {
        const resp = await fetch('/api/us/leads');
        const data = await resp.json();
        console.log("US Leads loaded:", data);
        if (typeof renderLeadsTable === 'function' && data.leads) {
            renderLeadsTable(data.leads);
        }
    } catch (err) {
        console.error("Failed to load US leads:", err);
    }
}
</script>
    """
