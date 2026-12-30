"""Zero-dependency local dark-mode Web Dashboard for tg-scout radar.

Serves a responsive single-file HTML/CSS/JS UI and REST JSON API powered by
Python's stdlib ``http.server.ThreadingHTTPServer``.

Usage:
    python web_dashboard.py --db leads.db --port 8787
"""

from __future__ import annotations

import argparse
from collections import Counter
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import threading
from typing import Any
import urllib.parse

from budget_intelligence import format_budget_badge, parse_budget_insight
from contracts import (
    DEFAULT_DB_PATH,
    Lead,
    LeadStatus,
    STATUS_APPLIED,
    STATUS_NEW,
    STATUS_SKIPPED,
    VALID_STATUSES,
)
from direct_contact_verifier import verify_direct_contact
from docs_and_kyc_shield import format_docs_shield_badge, inspect_docs_and_kyc
from kzt_kz_sources import detect_kz_market_signal, format_kz_badge
from payment_rails_classifier import classify_payment_rail
from proposal_generator import generate_proposal_pack
from storage import LeadStorage

__all__ = ["DashboardHTTPServer", "create_dashboard_server", "main"]

_MAX_BODY_BYTES = 64 * 1024
_LEAD_STATUS_RE = re.compile(r"^/api/leads/(\d+)/status$")
_LEAD_PITCH_RE = re.compile(r"^/api/leads/(\d+)/pitch$")
_LEAD_CRM_RE = re.compile(r"^/api/leads/(\d+)/crm$")


def _parse_int(raw: str | None, default: int, *, minimum: int, maximum: int) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


def _serialize_enriched_lead(lead: Lead) -> dict[str, Any]:
    budget_text = f"{lead.title} {lead.text}"
    if lead.budget and lead.budget != "не указан":
        budget_text = f"{lead.budget} {budget_text}"
    budget_insight = parse_budget_insight(budget_text)
    budget_badge = format_budget_badge(budget_insight)
    if not budget_badge and lead.budget_usd is not None and lead.budget_usd > 0:
        budget_badge = f"~${lead.budget_usd:,.0f}"

    kz_signal = detect_kz_market_signal(
        f"{lead.title} {lead.text} {' '.join(lead.payment_methods)}",
        source_key=lead.source_key,
    )
    kz_badge = format_kz_badge(kz_signal)
    if not kz_badge and lead.is_kzt_payment:
        kz_badge = "🇰🇿 KZ (KZT)"

    docs_verdict = inspect_docs_and_kyc(
        lead.text,
        title=lead.title,
        url=lead.msg_link,
        contact=lead.contact,
        source_key=lead.source_key,
    )
    rail_profile = classify_payment_rail(
        f"{lead.title}\n{lead.text}",
        url=lead.msg_link,
        source_key=lead.source_key,
    )
    contact_report = verify_direct_contact(
        lead.text,
        url=lead.msg_link,
        contact=lead.contact,
        source_type=lead.source_type,
        source_key=lead.source_key,
    )

    pack = generate_proposal_pack(lead)

    return {
        "id": lead.id,
        "chat_id": lead.chat_id,
        "message_id": lead.message_id,
        "chat_title": lead.chat_title,
        "title": lead.title,
        "text": lead.text,
        "msg_link": lead.msg_link,
        "published_at": lead.published_at,
        "created_at": lead.created_at,
        "sender_username": lead.sender_username,
        "contact": lead.contact,
        "budget": lead.budget,
        "budget_usd": lead.budget_usd if lead.budget_usd is not None else budget_insight.usd_estimate,
        "budget_tier": budget_insight.tier,
        "budget_badge": budget_badge,
        "stack": list(lead.stack),
        "relevance_score": lead.relevance_score,
        "status": lead.status,
        "category": lead.category,
        "niche": pack.niche,
        "reason": lead.reason,
        "source_type": lead.source_type,
        "source_key": lead.source_key,
        "author": lead.author,
        "is_kzt_payment": bool(lead.is_kzt_payment or kz_signal.is_kzt),
        "is_crypto_payment": bool(lead.is_crypto_payment),
        "is_kz_local": bool(kz_signal.is_kz_local or lead.is_kzt_payment),
        "kz_badge": kz_badge,
        "docs_badge": format_docs_shield_badge(docs_verdict),
        "docs_free_score": docs_verdict.docs_free_score,
        "is_verified_no_docs": docs_verdict.is_verified_no_docs,
        "payment_rail": rail_profile.rail,
        "payment_rail_badge": rail_profile.badge,
        "payment_friction": rail_profile.friction_score,
        "has_direct_contact": contact_report.has_direct_contact,
        "direct_channels": list(contact_report.direct_channels),
        "reachability_score": contact_report.reachability_score,
        "payment_methods": list(lead.payment_methods),
        "language": pack.language,
        "short_dm": pack.short_dm,
    }


def _matches_query(lead: Lead, query: str) -> bool:
    if not query:
        return True
    q = query.lower()
    haystack = " ".join(
        [
            lead.title,
            lead.text,
            lead.budget,
            lead.source_key,
            lead.chat_title,
            lead.category,
            " ".join(lead.stack),
            " ".join(lead.payment_methods),
        ]
    ).lower()
    return q in haystack


def _build_niche_breakdown(leads: list[Lead]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for lead in leads:
        niche = generate_proposal_pack(lead).niche
        counts[niche] += 1
    return dict(counts.most_common())


_DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>tg-scout Radar</title>
<style>
  :root {
    --bg: #0b0f17;
    --surface: #121826;
    --surface-2: #182133;
    --border: #25324a;
    --text: #e6edf7;
    --muted: #93a4bd;
    --accent: #3b82f6;
    --accent-hover: #2563eb;
    --green: #22c55e;
    --green-bg: rgba(34, 197, 94, 0.14);
    --amber: #f59e0b;
    --amber-bg: rgba(245, 158, 11, 0.15);
    --purple: #a78bfa;
    --purple-bg: rgba(167, 139, 250, 0.15);
    --red: #ef4444;
    --red-bg: rgba(239, 68, 68, 0.14);
    --radius: 12px;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    background: var(--bg);
    color: var(--text);
    font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    line-height: 1.45;
  }
  .container {
    max-width: 1180px;
    margin: 0 auto;
    padding: 20px 18px 48px;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 18px;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .brand-dot {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: var(--green);
    box-shadow: 0 0 12px var(--green);
  }
  h1 {
    margin: 0;
    font-size: 1.35rem;
    letter-spacing: -0.02em;
  }
  .subtitle {
    color: var(--muted);
    font-size: 0.86rem;
  }
  .stats-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
    gap: 10px;
    margin-bottom: 16px;
  }
  .stat-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 12px 14px;
  }
  .stat-label {
    color: var(--muted);
    font-size: 0.75rem;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
  .stat-val {
    font-size: 1.35rem;
    font-weight: 700;
    margin-top: 2px;
  }
  .controls {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 14px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 12px;
    margin-bottom: 18px;
  }
  .pills {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .pill {
    background: var(--surface-2);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 7px 14px;
    font-size: 0.86rem;
    cursor: pointer;
    transition: background 0.15s, border-color 0.15s;
  }
  .pill:hover { border-color: var(--accent); }
  .pill.active {
    background: var(--accent);
    border-color: var(--accent);
    color: #fff;
    font-weight: 600;
  }
  .search-input {
    flex: 1 1 220px;
    min-width: 180px;
    background: var(--bg);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 0.9rem;
    outline: none;
  }
  .search-input:focus { border-color: var(--accent); }
  .slider-wrap {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 0.84rem;
    color: var(--muted);
    white-space: nowrap;
  }
  .slider-wrap input[type="range"] {
    width: 110px;
    accent-color: var(--accent);
  }
  .slider-val {
    color: var(--text);
    font-weight: 600;
    min-width: 24px;
    text-align: right;
  }
  .btn {
    background: var(--surface-2);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 7px 12px;
    font-size: 0.83rem;
    cursor: pointer;
    text-decoration: none;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    transition: background 0.15s, border-color 0.15s;
  }
  .btn:hover { border-color: var(--accent); background: #1e293b; }
  .btn-primary { background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 600; }
  .btn-primary:hover { background: var(--accent-hover); }
  .btn-success { background: var(--green-bg); border-color: rgba(34, 197, 94, 0.35); color: #86efac; }
  .btn-danger { background: var(--red-bg); border-color: rgba(239, 68, 68, 0.35); color: #fca5a5; }
  .leads-list {
    display: grid;
    grid-template-columns: 1fr;
    gap: 14px;
  }
  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .card.status-applied { border-color: rgba(34, 197, 94, 0.45); }
  .card.status-skipped { opacity: 0.65; }
  .card-top {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: flex-start;
    gap: 10px;
  }
  .card-title {
    margin: 0;
    font-size: 1.02rem;
    font-weight: 650;
    color: var(--text);
    flex: 1 1 280px;
  }
  .badges {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
  }
  .badge {
    font-size: 0.74rem;
    font-weight: 600;
    padding: 3px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--muted);
  }
  .badge-score { background: rgba(59, 130, 246, 0.16); border-color: rgba(59, 130, 246, 0.4); color: #93c5fd; }
  .badge-kzt { background: var(--amber-bg); border-color: rgba(245, 158, 11, 0.4); color: #fcd34d; }
  .badge-crypto { background: var(--purple-bg); border-color: rgba(167, 139, 250, 0.4); color: #ddd6fe; }
  .badge-budget { background: var(--green-bg); border-color: rgba(34, 197, 94, 0.35); color: #86efac; }
  .badge-status-applied { background: var(--green-bg); border-color: rgba(34, 197, 94, 0.4); color: #86efac; }
  .badge-status-skipped { background: var(--red-bg); border-color: rgba(239, 68, 68, 0.35); color: #fca5a5; }
  .card-text {
    margin: 0;
    color: #cbd5e1;
    font-size: 0.9rem;
    white-space: pre-wrap;
    word-break: break-word;
  }
  .stack-row {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .chip {
    font-size: 0.73rem;
    padding: 2px 7px;
    border-radius: 6px;
    background: var(--bg);
    border: 1px solid var(--border);
    color: var(--muted);
  }
  .meta-row {
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    padding-top: 4px;
  }
  .empty {
    background: var(--surface);
    border: 1px dashed var(--border);
    border-radius: var(--radius);
    padding: 36px 20px;
    text-align: center;
    color: var(--muted);
  }
  .modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(2, 6, 23, 0.78);
    display: none;
    align-items: center;
    justify-content: center;
    padding: 16px;
    z-index: 50;
  }
  .modal-backdrop.open { display: flex; }
  .modal {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    width: min(680px, 100%);
    max-height: 88vh;
    overflow-y: auto;
    padding: 18px;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .modal-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
  }
  .modal-title { margin: 0; font-size: 1.05rem; }
  .pitch-block {
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 12px;
  }
  .pitch-block-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 8px;
    font-size: 0.8rem;
    color: var(--muted);
    font-weight: 600;
  }
  .pitch-pre {
    margin: 0;
    white-space: pre-wrap;
    word-break: break-word;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 0.82rem;
    color: var(--text);
  }
  .toast {
    position: fixed;
    right: 18px;
    bottom: 18px;
    background: #1e293b;
    border: 1px solid var(--accent);
    color: var(--text);
    padding: 10px 14px;
    border-radius: 8px;
    font-size: 0.84rem;
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.2s;
    z-index: 60;
  }
  .toast.show { opacity: 1; }
</style>
</head>
<body>
<div class="container">
  <header>
    <div class="brand">
      <span class="brand-dot" aria-hidden="true"></span>
      <div>
        <h1>tg-scout Radar</h1>
        <div class="subtitle">Multi-source freelance &amp; crypto bounty dashboard</div>
      </div>
    </div>
    <button type="button" class="btn" id="refreshBtn">↻ Refresh</button>
  </header>

  <section class="stats-grid" id="statsGrid">
    <div class="stat-card"><div class="stat-label">Total</div><div class="stat-val" id="statTotal">0</div></div>
    <div class="stat-card"><div class="stat-label">New</div><div class="stat-val" id="statNew">0</div></div>
    <div class="stat-card"><div class="stat-label">Applied</div><div class="stat-val" id="statApplied">0</div></div>
    <div class="stat-card"><div class="stat-label">KZT</div><div class="stat-val" id="statKzt">0</div></div>
    <div class="stat-card"><div class="stat-label">Crypto</div><div class="stat-val" id="statCrypto">0</div></div>
  </section>

  <section class="controls">
    <div class="pills" id="filterPills">
      <button type="button" class="pill active" data-filter="all">All</button>
      <button type="button" class="pill" data-filter="kzt">🔥 KZT</button>
      <button type="button" class="pill" data-filter="crypto">🪙 Crypto</button>
      <button type="button" class="pill" data-filter="applied">Applied</button>
    </div>
    <input type="search" class="search-input" id="searchInput" placeholder="Search title, stack, source, budget…" aria-label="Search leads">
    <label class="slider-wrap" for="minScore">
      <span>Min score</span>
      <input type="range" id="minScore" min="0" max="100" step="5" value="0">
      <span class="slider-val" id="minScoreVal">0</span>
    </label>
  </section>

  <main class="leads-list" id="leadsList"></main>
</div>

<div class="modal-backdrop" id="pitchModal" role="dialog" aria-modal="true" aria-labelledby="pitchModalTitle">
  <div class="modal">
    <div class="modal-head">
      <h2 class="modal-title" id="pitchModalTitle">Pitch Pack</h2>
      <button type="button" class="btn" id="closeModalBtn">✕ Close</button>
    </div>
    <div id="pitchModalBody"></div>
  </div>
</div>

<div class="toast" id="toast" role="status" aria-live="polite"></div>

<script>
(function () {
  "use strict";

  const state = {
    filter: "all",
    q: "",
    minScore: 0,
    timer: null,
  };

  const el = {
    statTotal: document.getElementById("statTotal"),
    statNew: document.getElementById("statNew"),
    statApplied: document.getElementById("statApplied"),
    statKzt: document.getElementById("statKzt"),
    statCrypto: document.getElementById("statCrypto"),
    filterPills: document.getElementById("filterPills"),
    searchInput: document.getElementById("searchInput"),
    minScore: document.getElementById("minScore"),
    minScoreVal: document.getElementById("minScoreVal"),
    leadsList: document.getElementById("leadsList"),
    refreshBtn: document.getElementById("refreshBtn"),
    pitchModal: document.getElementById("pitchModal"),
    pitchModalBody: document.getElementById("pitchModalBody"),
    closeModalBtn: document.getElementById("closeModalBtn"),
    toast: document.getElementById("toast"),
  };

  let toastTimer = null;

  function showToast(msg) {
    el.toast.textContent = msg;
    el.toast.classList.add("show");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      el.toast.classList.remove("show");
    }, 1800);
  }

  function node(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function safeHttpUrl(raw) {
    if (typeof raw !== "string") return "";
    const trimmed = raw.trim();
    if (trimmed.startsWith("https://") || trimmed.startsWith("http://")) {
      return trimmed;
    }
    return "";
  }

  async function copyText(text, label) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.left = "-9999px";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      showToast(label || "Copied to clipboard");
    } catch (err) {
      showToast("Copy failed");
    }
  }

  async function loadStats() {
    const res = await fetch("/api/stats");
    if (!res.ok) return;
    const data = await res.json();
    el.statTotal.textContent = String(data.total || 0);
    el.statNew.textContent = String(data.new || 0);
    el.statApplied.textContent = String(data.applied || 0);
    el.statKzt.textContent = String(data.kzt_leads || 0);
    el.statCrypto.textContent = String(data.crypto_leads || 0);
  }

  function buildLeadsUrl() {
    const params = new URLSearchParams();
    if (state.q) params.set("q", state.q);
    if (state.minScore > 0) params.set("min_score", String(state.minScore));
    if (state.filter === "kzt") {
      params.set("payment", "kzt");
      params.set("status", "all");
    } else if (state.filter === "crypto") {
      params.set("payment", "crypto");
      params.set("status", "all");
    } else if (state.filter === "applied") {
      params.set("payment", "all");
      params.set("status", "applied");
    } else {
      params.set("payment", "all");
      params.set("status", "all");
    }
    params.set("limit", "50");
    return "/api/leads?" + params.toString();
  }

  async function updateLeadStatus(leadId, status) {
    const res = await fetch("/api/leads/" + encodeURIComponent(String(leadId)) + "/status", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: status }),
    });
    if (!res.ok) {
      showToast("Failed to update status");
      return;
    }
    showToast("Marked " + status);
    await Promise.all([loadStats(), loadLeads()]);
  }

  async function openPitchModal(leadId) {
    el.pitchModalBody.textContent = "";
    el.pitchModalBody.appendChild(node("div", "subtitle", "Loading pitch pack…"));
    el.pitchModal.classList.add("open");
    try {
      const res = await fetch("/api/leads/" + encodeURIComponent(String(leadId)) + "/pitch");
      if (!res.ok) {
        el.pitchModalBody.textContent = "";
        el.pitchModalBody.appendChild(node("div", "subtitle", "Could not load pitch pack."));
        return;
      }
      const pack = await res.json();
      el.pitchModalBody.textContent = "";
      const sections = [
        ["Short DM", pack.short_dm],
        ["Detailed Bid", pack.detailed_bid],
        ["GitHub / Bounty Claim", pack.github_claim],
      ];
      sections.forEach(function (pair) {
        const block = node("div", "pitch-block");
        const head = node("div", "pitch-block-head");
        head.appendChild(node("span", "", pair[0]));
        const copyBtn = node("button", "btn", "Copy");
        copyBtn.type = "button";
        copyBtn.addEventListener("click", function () {
          copyText(pair[1] || "", pair[0] + " copied");
        });
        head.appendChild(copyBtn);
        block.appendChild(head);
        block.appendChild(node("pre", "pitch-pre", pair[1] || ""));
        el.pitchModalBody.appendChild(block);
      });
    } catch (err) {
      el.pitchModalBody.textContent = "";
      el.pitchModalBody.appendChild(node("div", "subtitle", "Network error loading pitch."));
    }
  }

  function renderLeadCard(lead) {
    const card = node("article", "card status-" + (lead.status || "new"));

    const top = node("div", "card-top");
    const rawTitle = (lead.title || "").trim() || (lead.text || "").slice(0, 96);
    top.appendChild(node("h3", "card-title", rawTitle));

    const badges = node("div", "badges");
    badges.appendChild(node("span", "badge badge-score", "Score " + String(lead.relevance_score || 0)));
    if (lead.kz_badge) badges.appendChild(node("span", "badge badge-kzt", lead.kz_badge));
    if (lead.is_crypto_payment) badges.appendChild(node("span", "badge badge-crypto", "🪙 Crypto"));
    if (lead.budget_badge) badges.appendChild(node("span", "badge badge-budget", lead.budget_badge));
    if (lead.source_type) badges.appendChild(node("span", "badge", lead.source_type));
    if (lead.status && lead.status !== "new") {
      badges.appendChild(node("span", "badge badge-status-" + lead.status, lead.status));
    }
    top.appendChild(badges);
    card.appendChild(top);

    const textPreview = (lead.text || "").length > 360
      ? lead.text.slice(0, 360) + "…"
      : (lead.text || "");
    card.appendChild(node("p", "card-text", textPreview));

    if (Array.isArray(lead.stack) && lead.stack.length > 0) {
      const stackRow = node("div", "stack-row");
      lead.stack.slice(0, 8).forEach(function (tech) {
        stackRow.appendChild(node("span", "chip", tech));
      });
      card.appendChild(stackRow);
    }

    const meta = node("div", "meta-row");
    meta.appendChild(node("span", "", "Source: " + (lead.source_key || lead.chat_title || lead.chat_id || "unknown")));
    meta.appendChild(node("span", "", "Budget: " + (lead.budget || "не указан")));
    if (lead.contact && lead.contact !== "не указан") {
      meta.appendChild(node("span", "", "Contact: " + lead.contact));
    }
    if (lead.niche) {
      meta.appendChild(node("span", "", "Niche: " + lead.niche));
    }
    card.appendChild(meta);

    const actions = node("div", "actions");
    const copyBtn = node("button", "btn btn-primary", "Copy DM Pitch");
    copyBtn.type = "button";
    copyBtn.addEventListener("click", function () {
      copyText(lead.short_dm || "", "DM pitch copied");
    });
    actions.appendChild(copyBtn);

    const pitchBtn = node("button", "btn", "Full Pitch");
    pitchBtn.type = "button";
    pitchBtn.addEventListener("click", function () {
      openPitchModal(lead.id);
    });
    actions.appendChild(pitchBtn);

    const link = safeHttpUrl(lead.msg_link);
    if (link) {
      const openA = node("a", "btn", "Open Link ↗");
      openA.href = link;
      openA.target = "_blank";
      openA.rel = "noopener noreferrer";
      actions.appendChild(openA);
    }

    if (lead.status !== "applied") {
      const applyBtn = node("button", "btn btn-success", "Mark Applied");
      applyBtn.type = "button";
      applyBtn.addEventListener("click", function () {
        updateLeadStatus(lead.id, "applied");
      });
      actions.appendChild(applyBtn);
    }

    if (lead.status !== "skipped") {
      const skipBtn = node("button", "btn btn-danger", "Skip");
      skipBtn.type = "button";
      skipBtn.addEventListener("click", function () {
        updateLeadStatus(lead.id, "skipped");
      });
      actions.appendChild(skipBtn);
    } else {
      const restoreBtn = node("button", "btn", "Restore New");
      restoreBtn.type = "button";
      restoreBtn.addEventListener("click", function () {
        updateLeadStatus(lead.id, "new");
      });
      actions.appendChild(restoreBtn);
    }

    card.appendChild(actions);
    return card;
  }

  async function loadLeads() {
    const res = await fetch(buildLeadsUrl());
    el.leadsList.textContent = "";
    if (!res.ok) {
      el.leadsList.appendChild(node("div", "empty", "Failed to load leads from API."));
      return;
    }
    const leads = await res.json();
    if (!Array.isArray(leads) || leads.length === 0) {
      el.leadsList.appendChild(node("div", "empty", "No leads match the current filters."));
      return;
    }
    const frag = document.createDocumentFragment();
    leads.forEach(function (lead) {
      frag.appendChild(renderLeadCard(lead));
    });
    el.leadsList.appendChild(frag);
  }

  el.filterPills.addEventListener("click", function (ev) {
    const btn = ev.target.closest(".pill");
    if (!btn) return;
    state.filter = btn.dataset.filter || "all";
    Array.from(el.filterPills.querySelectorAll(".pill")).forEach(function (p) {
      p.classList.toggle("active", p === btn);
    });
    loadLeads();
  });

  el.searchInput.addEventListener("input", function () {
    state.q = el.searchInput.value.trim();
    if (state.timer) clearTimeout(state.timer);
    state.timer = setTimeout(loadLeads, 180);
  });

  el.minScore.addEventListener("input", function () {
    state.minScore = parseInt(el.minScore.value, 10) || 0;
    el.minScoreVal.textContent = String(state.minScore);
    if (state.timer) clearTimeout(state.timer);
    state.timer = setTimeout(loadLeads, 120);
  });

  el.refreshBtn.addEventListener("click", function () {
    Promise.all([loadStats(), loadLeads()]);
  });

  el.closeModalBtn.addEventListener("click", function () {
    el.pitchModal.classList.remove("open");
  });

  el.pitchModal.addEventListener("click", function (ev) {
    if (ev.target === el.pitchModal) el.pitchModal.classList.remove("open");
  });

  Promise.all([loadStats(), loadLeads()]);
})();
</script>
</body>
</html>
"""


class DashboardHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying a shared LeadStorage instance and lock."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        storage: LeadStorage,
    ) -> None:
        self.storage = storage
        self.storage_lock = threading.Lock()
        self._crm_store: Any = None
        self._watchlist_store: Any = None
        self._bounty_store: Any = None
        super().__init__(server_address, _DashboardRequestHandler)

    def get_crm_store(self) -> Any:
        if self._crm_store is None:
            from lead_crm import LeadCRMStore

            conn = getattr(self.storage, "_conn", None)
            self._crm_store = LeadCRMStore(conn if conn is not None else ":memory:")
        return self._crm_store

    def get_watchlist_store(self) -> Any:
        if self._watchlist_store is None:
            from watchlist_matcher import WatchlistStore

            conn = getattr(self.storage, "_conn", None)
            self._watchlist_store = WatchlistStore(conn if conn is not None else ":memory:")
        return self._watchlist_store

    def get_bounty_store(self) -> Any:
        if self._bounty_store is None:
            from bounty_claim_tracker import BountyClaimStore

            db_path = getattr(self.storage, "db_path", None)
            if db_path and str(db_path) != ":memory:":
                self._bounty_store = BountyClaimStore(Path(str(db_path)).with_name("bounty_claims.db"))
            else:
                self._bounty_store = BountyClaimStore(":memory:")
        return self._bounty_store

    def server_close(self) -> None:
        if self._bounty_store is not None:
            try:
                self._bounty_store.close()
            except Exception:
                pass
            self._bounty_store = None
        super().server_close()


class _DashboardRequestHandler(BaseHTTPRequestHandler):
    """HTTP handler for tg-scout dashboard HTML and REST JSON API."""

    server: DashboardHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep stdout/stderr clean during tests and local runs unless overridden.
        return

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, status: int, html_text: str) -> None:
        body = html_text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> tuple[dict[str, Any] | None, str]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return None, "Missing Content-Length header"
        try:
            length = int(raw_len)
        except ValueError:
            return None, "Invalid Content-Length header"
        if length < 0 or length > _MAX_BODY_BYTES:
            return None, "Request body size out of bounds"
        raw_body = self.rfile.read(length)
        try:
            parsed = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, "Invalid JSON body"
        if not isinstance(parsed, dict):
            return None, "JSON body must be an object"
        return parsed, ""

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)

        if path in ("/", "/index.html"):
            self._send_html(HTTPStatus.OK, _DASHBOARD_HTML)
            return

        if path.startswith("/api/us/"):
            from us_dashboard_routes import USDashboardHandler

            us_handler = getattr(self.server, "_us_dashboard_handler", None)
            if us_handler is None:
                us_handler = USDashboardHandler(self.server.storage)
                self.server._us_dashboard_handler = us_handler
            with self.server.storage_lock:
                res = us_handler.handle_get(path, qs)
            if res is not None:
                status_code, body = res
                self._send_json(HTTPStatus(status_code), body)
                return

        if path == "/api/health":
            with self.server.storage_lock:
                stats = self.server.storage.get_stats()
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "total_leads": stats.total,
                    "crypto_leads": stats.crypto_leads,
                    "kzt_leads": stats.kzt_leads,
                },
            )
            return

        if path == "/api/stats":
            with self.server.storage_lock:
                stats = self.server.storage.get_stats()
                leads = self.server.storage.list_leads(limit=500)
            by_niche = _build_niche_breakdown(leads)
            self._send_json(
                HTTPStatus.OK,
                {
                    "total": stats.total,
                    "new": stats.new,
                    "applied": stats.applied,
                    "skipped": stats.skipped,
                    "crypto_leads": stats.crypto_leads,
                    "kzt_leads": stats.kzt_leads,
                    "by_source": stats.by_source,
                    "by_niche": by_niche,
                },
            )
            return

        if path == "/api/crm":
            with self.server.storage_lock:
                crm = self.server.get_crm_store()
                summary = crm.get_pipeline_summary()
                deals = crm.list_deals(limit=100)
            self._send_json(
                HTTPStatus.OK,
                {
                    "total_deals": sum(summary.counts_by_stage.values()),
                    "by_stage": dict(summary.counts_by_stage),
                    "won_usd": summary.won_total_usd,
                    "won_kzt": summary.won_total_kzt,
                    "conversion_rate_pct": summary.conversion_rate_pct,
                    "due_followups": summary.due_followups,
                    "deals": [
                        {
                            "lead_id": d.lead_id,
                            "stage": d.stage,
                            "agreed_usd": d.agreed_usd,
                            "agreed_kzt": d.agreed_kzt,
                            "payment_rail": d.payment_rail,
                            "notes": d.notes,
                            "follow_up_at": d.follow_up_at,
                            "updated_at": d.updated_at,
                        }
                        for d in deals
                    ],
                },
            )
            return

        if path == "/api/watchlist":
            with self.server.storage_lock:
                rules = self.server.get_watchlist_store().list_rules(active_only=False)
            self._send_json(
                HTTPStatus.OK,
                [
                    {
                        "id": r.id,
                        "name": r.name,
                        "keywords": list(r.include_keywords),
                        "include_keywords": list(r.include_keywords),
                        "exclude_keywords": list(r.exclude_keywords),
                        "niches": list(r.niches),
                        "require_crypto": bool(r.require_crypto),
                        "require_kzt": bool(r.require_kzt),
                        "min_budget_usd": r.min_budget_usd,
                        "score_boost": r.score_boost,
                        "is_active": bool(r.is_active),
                    }
                    for r in rules
                ],
            )
            return

        if path == "/api/bounties":
            with self.server.storage_lock:
                store = self.server.get_bounty_store()
                summary = store.get_earnings_summary()
                claims = store.list_claims(limit=100)
            self._send_json(
                HTTPStatus.OK,
                {
                    "summary": summary,
                    "claims": [
                        {
                            "id": c.id,
                            "external_id": c.external_id,
                            "platform": c.platform,
                            "title": c.title,
                            "url": c.url,
                            "reward_token": c.reward_token,
                            "reward_usd": c.reward_usd,
                            "wallet_network": c.wallet_network,
                            "status": c.status,
                            "deadline_iso": c.deadline_iso,
                            "pr_url": c.pr_url,
                        }
                        for c in claims
                    ],
                },
            )
            return

        if path == "/api/leads":
            query = (qs.get("q", [""])[0] or "").strip()
            payment = (qs.get("payment", ["all"])[0] or "all").strip().lower()
            status_param = (qs.get("status", ["all"])[0] or "all").strip().lower()
            min_score = _parse_int(qs.get("min_score", ["0"])[0], 0, minimum=0, maximum=100)
            limit = _parse_int(qs.get("limit", ["50"])[0], 50, minimum=1, maximum=200)

            if payment not in ("all", "crypto", "kzt"):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid payment filter: {payment}"})
                return
            if status_param != "all" and status_param not in VALID_STATUSES:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid status filter: {status_param}"})
                return

            db_status: LeadStatus | None = None if status_param == "all" else status_param  # type: ignore[assignment]
            fetch_limit = max(limit * 5, 500)
            with self.server.storage_lock:
                rows = self.server.storage.list_leads(
                    status=db_status,
                    limit=fetch_limit,
                    crypto_only=(payment == "crypto"),
                )

            filtered: list[dict[str, Any]] = []
            for lead in rows:
                if lead.relevance_score < min_score:
                    continue
                if query and not _matches_query(lead, query):
                    continue
                if payment == "kzt":
                    kz_sig = detect_kz_market_signal(
                        f"{lead.title} {lead.text} {' '.join(lead.payment_methods)}",
                        source_key=lead.source_key,
                    )
                    if not (lead.is_kzt_payment or kz_sig.is_kzt):
                        continue
                filtered.append(_serialize_enriched_lead(lead))
                if len(filtered) >= limit:
                    break

            self._send_json(HTTPStatus.OK, filtered)
            return

        pitch_match = _LEAD_PITCH_RE.match(path)
        if pitch_match:
            lead_id = int(pitch_match.group(1))
            with self.server.storage_lock:
                lead = self.server.storage.get_lead(lead_id)
            if lead is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Lead not found"})
                return
            pack = generate_proposal_pack(lead)
            self._send_json(
                HTTPStatus.OK,
                {
                    "lead_id": lead.id,
                    "short_dm": pack.short_dm,
                    "detailed_bid": pack.detailed_bid,
                    "github_claim": pack.github_claim,
                    "language": pack.language,
                    "niche": pack.niche,
                    "payment_hook": pack.payment_hook,
                },
            )
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path

        if path.startswith("/api/us/"):
            payload, err = self._read_json_body()
            if payload is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": err})
                return
            from us_dashboard_routes import USDashboardHandler

            us_handler = getattr(self.server, "_us_dashboard_handler", None)
            if us_handler is None:
                us_handler = USDashboardHandler(self.server.storage)
                self.server._us_dashboard_handler = us_handler
            with self.server.storage_lock:
                res = us_handler.handle_post(path, payload)
            if res is not None:
                status_code, body = res
                self._send_json(HTTPStatus(status_code), body)
                return

        if path == "/api/watchlist":
            payload, err = self._read_json_body()
            if payload is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": err})
                return
            expr = str(payload.get("expression", "")).strip()
            if not expr:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing 'expression' field"})
                return
            from watchlist_matcher import parse_watch_expression

            try:
                rule = parse_watch_expression(expr)
                with self.server.storage_lock:
                    saved = self.server.get_watchlist_store().add_rule(rule)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._send_json(
                HTTPStatus.CREATED,
                {
                    "ok": True,
                    "id": saved.id,
                    "name": saved.name,
                    "keywords": list(saved.include_keywords),
                    "include_keywords": list(saved.include_keywords),
                    "exclude_keywords": list(saved.exclude_keywords),
                },
            )
            return

        crm_match = _LEAD_CRM_RE.match(path)
        if crm_match:
            lead_id = int(crm_match.group(1))
            payload, err = self._read_json_body()
            if payload is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": err})
                return
            stage = str(payload.get("stage", "applied")).strip().lower()
            try:
                with self.server.storage_lock:
                    deal = self.server.get_crm_store().upsert_deal(
                        lead_id=lead_id,
                        stage=stage,
                        agreed_usd=payload.get("agreed_usd"),
                        agreed_kzt=payload.get("agreed_kzt"),
                        payment_rail=str(payload.get("payment_rail", "") or ""),
                        notes=str(payload.get("notes", "") or ""),
                        follow_up_at=str(payload.get("follow_up_at", "") or ""),
                    )
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "lead_id": deal.lead_id,
                    "stage": deal.stage,
                    "agreed_usd": deal.agreed_usd,
                    "agreed_kzt": deal.agreed_kzt,
                    "payment_rail": deal.payment_rail,
                    "notes": deal.notes,
                },
            )
            return

        status_match = _LEAD_STATUS_RE.match(path)
        if not status_match:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return

        lead_id = int(status_match.group(1))
        payload, err = self._read_json_body()
        if payload is None:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": err})
            return

        raw_status = str(payload.get("status", "")).strip().lower()
        if raw_status not in (STATUS_NEW, STATUS_APPLIED, STATUS_SKIPPED):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"Invalid status {raw_status!r}; expected 'new', 'applied', or 'skipped'"},
            )
            return

        new_status: LeadStatus = raw_status  # type: ignore[assignment]
        with self.server.storage_lock:
            updated = self.server.storage.update_status(lead_id, new_status)
        if not updated:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Lead not found"})
            return

        self._send_json(
            HTTPStatus.OK,
            {"ok": True, "id": lead_id, "status": new_status},
        )


def create_dashboard_server(
    storage: LeadStorage,
    host: str = "127.0.0.1",
    port: int = 8787,
) -> ThreadingHTTPServer:
    """Create a bound ThreadingHTTPServer serving the tg-scout dashboard."""
    return DashboardHTTPServer((host, int(port)), storage)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint: python web_dashboard.py --db leads.db --port 8787."""
    parser = argparse.ArgumentParser(description="Run the local tg-scout web dashboard.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="Path to SQLite leads DB")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8787, help="Bind port (default: 8787)")
    args = parser.parse_args(argv)

    storage = LeadStorage(args.db)
    server = create_dashboard_server(storage, host=args.host, port=args.port)
    bound_host, bound_port = server.server_address[:2]
    print(f"tg-scout dashboard listening on http://{bound_host}:{bound_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        storage.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
