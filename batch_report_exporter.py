"""Standalone self-contained dark-mode HTML report exporter for scan batches.

Uses only the Python standard library plus local radar modules
(``contracts``, ``proposal_generator``, ``budget_intelligence``,
``kzt_kz_sources``). Zero third-party dependencies and zero external CDNs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import html
from pathlib import Path
from typing import Any
import urllib.parse

from budget_intelligence import format_budget_badge, parse_budget_insight
from contracts import Lead, ScanReport
from kzt_kz_sources import detect_kz_market_signal, format_kz_badge
from proposal_generator import generate_proposal_pack

__all__ = [
    "export_scan_report_html",
    "write_html_report",
]

_NO_CONTACT_VALUES: frozenset[str] = frozenset(
    {"", "не указан", "не указано", "none", "n/a", "unknown", "-", "—"}
)
_NO_BUDGET_VALUES: frozenset[str] = frozenset(
    {"", "не указан", "не указано", "none", "n/a", "unknown", "-", "—"}
)

_SOURCE_LABELS: dict[str, str] = {
    "telegram": "Telegram",
    "tg_web": "TG Web",
    "reddit": "Reddit",
    "github": "GitHub",
    "rss": "RSS",
    "superteam": "Superteam",
}


def _esc(value: Any) -> str:
    """Strictly escape any user-supplied value for HTML text and attribute safety."""
    return html.escape("" if value is None else str(value), quote=True)


def _safe_http_url(raw_url: str | None) -> str:
    """Allow only http/https URLs to prevent javascript:/data: XSS in href attributes."""
    candidate = (raw_url or "").strip()
    if not candidate:
        return ""
    parsed = urllib.parse.urlsplit(candidate)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ""
    return candidate


def _has_direct_contact(contact: str | None, sender_username: str | None = None) -> bool:
    c = (contact or "").strip().lower()
    if c and c not in _NO_CONTACT_VALUES:
        return True
    s = (sender_username or "").strip().lower()
    return bool(s and s not in _NO_CONTACT_VALUES)


def _display_contact(lead: Lead) -> str:
    c = (lead.contact or "").strip()
    if c and c.lower() not in _NO_CONTACT_VALUES:
        return c
    s = (lead.sender_username or "").strip()
    if s and s.lower() not in _NO_CONTACT_VALUES:
        return s if s.startswith("@") else f"@{s}"
    return ""


def _report_to_dict(report: Mapping[str, Any] | ScanReport) -> dict[str, Any]:
    if isinstance(report, ScanReport):
        return {
            "scanned_sources": report.scanned_sources + report.scanned_chats,
            "fetched_items": report.fetched_items + report.fetched_messages,
            "legal_docs_rejected": report.legal_docs_rejected,
            "prefiltered_out": report.prefiltered_out,
            "matched_orders": report.matched_orders,
        }
    return dict(report)


def _int_from(data: Mapping[str, Any], *keys: str, default: int = 0) -> int:
    for key in keys:
        if key in data and data[key] is not None:
            try:
                return int(data[key])
            except (TypeError, ValueError):
                continue
    return default


def _extract_kpis(report: Mapping[str, Any] | ScanReport, leads: Sequence[Lead]) -> dict[str, int]:
    data = _report_to_dict(report)
    scanned = _int_from(data, "scanned_sources", "sources_scanned", default=0)
    if scanned == 0 and "scanned_chats" in data:
        scanned = _int_from(data, "scanned_chats", default=0)

    fetched = _int_from(data, "fetched_items", "fetched", default=0)
    if fetched == 0 and "fetched_messages" in data:
        fetched = _int_from(data, "fetched_messages", default=0)

    blocked_docs = _int_from(
        data,
        "legal_docs_rejected",
        "anti_docs_blocked",
        "kyc_blocked",
        "docs_blocked",
        default=0,
    )
    prefiltered = _int_from(data, "prefiltered_out", "prefiltered", default=0)
    matched = _int_from(data, "matched_orders", "matched", "clean_leads", default=len(leads))

    return {
        "scanned": max(0, scanned),
        "fetched": max(0, fetched),
        "blocked_docs": max(0, blocked_docs),
        "prefiltered": max(0, prefiltered),
        "matched": max(0, matched if matched >= len(leads) else len(leads)),
    }


def _score_class(score: int) -> str:
    if score >= 85:
        return "score-high"
    if score >= 70:
        return "score-mid"
    return "score-low"


def _render_lead_card(lead: Lead, index: int) -> tuple[str, dict[str, bool]]:
    haystack = f"{lead.title}\n{lead.text}\n{' '.join(lead.payment_methods)}"
    kz_signal = detect_kz_market_signal(haystack, source_key=lead.source_key)
    kz_badge = format_kz_badge(kz_signal)

    is_kzt = bool(lead.is_kzt_payment or kz_signal.is_kzt)
    is_crypto = bool(lead.is_crypto_payment)
    contact_text = _display_contact(lead)
    has_contact = _has_direct_contact(lead.contact, lead.sender_username)

    budget_insight = parse_budget_insight(f"{lead.budget} {lead.title} {lead.text}")
    budget_badge = format_budget_badge(budget_insight)
    if not budget_badge:
        raw_budget = (lead.budget or "").strip()
        if raw_budget and raw_budget.lower() not in _NO_BUDGET_VALUES:
            budget_badge = raw_budget

    pack = generate_proposal_pack(lead)
    dm_pitch = pack.short_dm

    title_raw = (lead.title or "").strip() or (lead.text or "").strip().splitlines()[0][:100] if (lead.title or lead.text) else "Untitled Lead"
    if len(title_raw) > 120:
        title_raw = title_raw[:117].rstrip() + "..."

    excerpt_raw = (lead.text or "").strip()
    if len(excerpt_raw) > 420:
        excerpt_raw = excerpt_raw[:417].rstrip() + "..."

    source_label = _SOURCE_LABELS.get(lead.source_type, lead.source_type.upper())
    source_meta = f"{source_label} · {lead.source_key}" if lead.source_key else source_label
    safe_url = _safe_http_url(lead.msg_link)

    # Payment rail badge(s)
    rail_badges: list[str] = []
    if is_kzt:
        rail_badges.append('<span class="badge badge-kzt">🔥 KZT / Kaspi</span>')
    if is_crypto:
        methods_txt = "/" .join(m.upper() for m in lead.payment_methods[:3] if m)
        label = f"🪙 Crypto ({_esc(methods_txt)})" if methods_txt else "🪙 Crypto"
        rail_badges.append(f'<span class="badge badge-crypto">{label}</span>')
    if not rail_badges:
        rail_badges.append('<span class="badge badge-neutral">Direct / Unspecified</span>')

    badges_html = "".join(rail_badges)
    if budget_badge:
        budget_cls = "badge-high" if budget_insight.tier == "high_value" else "badge-budget"
        badges_html += f'<span class="badge {budget_cls}">{_esc(budget_badge)}</span>'
    if kz_badge:
        badges_html += f'<span class="badge badge-kz">{_esc(kz_badge)}</span>'

    stack_html = ""
    if lead.stack:
        tags = "".join(f'<span class="tag">{_esc(item)}</span>' for item in lead.stack[:8] if item)
        if tags:
            stack_html = f'<div class="tags">{tags}</div>'

    url_html = (
        f'<a class="link-btn" href="{_esc(safe_url)}" target="_blank" rel="noopener noreferrer">Open Post ↗</a>'
        if safe_url
        else ""
    )
    contact_html = (
        f'<span class="contact-pill" title="Direct Contact">✉ {_esc(contact_text)}</span>'
        if has_contact
        else '<span class="contact-muted">No direct contact</span>'
    )

    published_html = (
        f'<span class="meta-time">{_esc(lead.published_at)}</span>'
        if lead.published_at
        else ""
    )

    score_val = max(0, min(100, int(lead.relevance_score)))
    score_cls = _score_class(score_val)

    card_html = f"""
    <article class="lead-card" data-kzt="{'1' if is_kzt else '0'}" data-crypto="{'1' if is_crypto else '0'}" data-contact="{'1' if has_contact else '0'}">
      <div class="card-top">
        <div class="card-heading">
          <div class="source-line">
            <span class="source-chip">{_esc(source_meta)}</span>
            {published_html}
          </div>
          <h3 class="lead-title">{_esc(title_raw)}</h3>
        </div>
        <div class="score-badge {score_cls}" title="Relevance Score">
          <span class="score-num">{score_val}</span>
          <span class="score-lbl">SCORE</span>
        </div>
      </div>
      <div class="badge-row">{badges_html}</div>
      <p class="lead-excerpt">{_esc(excerpt_raw)}</p>
      {stack_html}
      <div class="pitch-preview">
        <details>
          <summary>Preview DM Pitch ({_esc(pack.language.upper())} · {_esc(pack.niche)})</summary>
          <pre class="pitch-box">{_esc(dm_pitch)}</pre>
        </details>
      </div>
      <div class="card-footer">
        <div class="footer-left">
          {contact_html}
        </div>
        <div class="footer-actions">
          <button type="button" class="copy-btn" id="copy-btn-{index}" data-pitch="{_esc(dm_pitch)}">Copy DM Pitch</button>
          {url_html}
        </div>
      </div>
    </article>"""
    flags = {
        "kzt": is_kzt,
        "crypto": is_crypto,
        "contact": has_contact,
    }
    return card_html, flags


def export_scan_report_html(
    report: Mapping[str, Any] | ScanReport,
    leads: Sequence[Lead],
) -> str:
    """Generate a standalone self-contained dark-mode HTML report string."""
    kpis = _extract_kpis(report, leads)
    sorted_leads = sorted(leads, key=lambda item: int(item.relevance_score), reverse=True)

    cards: list[str] = []
    kzt_count = 0
    crypto_count = 0
    contact_count = 0
    for idx, lead in enumerate(sorted_leads):
        card_html, flags = _render_lead_card(lead, idx)
        cards.append(card_html)
        if flags["kzt"]:
            kzt_count += 1
        if flags["crypto"]:
            crypto_count += 1
        if flags["contact"]:
            contact_count += 1

    total_cards = len(sorted_leads)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    cards_section = (
        "\n".join(cards)
        if cards
        else '<div class="empty-state">No clean no-docs leads matched this scan batch.</div>'
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>TG-Scout Radar — Batch Report</title>
  <style>
    :root {{
      --bg: #0b0f17;
      --bg-elev: #111827;
      --bg-card: #131c2e;
      --border: #24324a;
      --text: #e5edf8;
      --text-muted: #94a3b8;
      --accent: #38bdf8;
      --green: #22c55e;
      --amber: #f59e0b;
      --rose: #f43f5e;
      --purple: #a78bfa;
      --cyan: #06b6d4;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, Arial, sans-serif;
      background: radial-gradient(circle at top right, #162238 0%, var(--bg) 50%);
      color: var(--text);
      line-height: 1.5;
      min-height: 100vh;
    }}
    .container {{
      max-width: 1180px;
      margin: 0 auto;
      padding: 28px 20px 60px;
    }}
    header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: flex-end;
      gap: 12px;
      margin-bottom: 24px;
      padding-bottom: 16px;
      border-bottom: 1px solid var(--border);
    }}
    h1 {{
      margin: 0;
      font-size: 1.6rem;
      font-weight: 700;
      letter-spacing: -0.02em;
    }}
    .subtitle {{
      margin: 4px 0 0;
      color: var(--text-muted);
      font-size: 0.92rem;
    }}
    .generated {{
      font-size: 0.82rem;
      color: var(--text-muted);
      background: var(--bg-elev);
      border: 1px solid var(--border);
      padding: 6px 12px;
      border-radius: 999px;
    }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(185px, 1fr));
      gap: 14px;
      margin-bottom: 24px;
    }}
    .kpi-card {{
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 16px 18px;
    }}
    .kpi-label {{
      font-size: 0.78rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--text-muted);
      margin-bottom: 8px;
    }}
    .kpi-value {{
      font-size: 1.85rem;
      font-weight: 800;
      line-height: 1.1;
    }}
    .kpi-accent {{ color: var(--accent); }}
    .kpi-green {{ color: var(--green); }}
    .kpi-rose {{ color: var(--rose); }}
    .kpi-amber {{ color: var(--amber); }}
    .filter-bar {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      align-items: center;
      margin-bottom: 20px;
    }}
    .filter-pill {{
      appearance: none;
      border: 1px solid var(--border);
      background: var(--bg-elev);
      color: var(--text);
      padding: 8px 14px;
      border-radius: 999px;
      font-size: 0.88rem;
      font-weight: 600;
      cursor: pointer;
      transition: border-color 0.15s ease, background 0.15s ease, transform 0.1s ease;
    }}
    .filter-pill:hover {{
      border-color: var(--accent);
    }}
    .filter-pill.active {{
      background: #0ea5e9;
      border-color: #38bdf8;
      color: #06131f;
    }}
    .pill-count {{
      opacity: 0.78;
      font-weight: 500;
      margin-left: 4px;
    }}
    .leads-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
      gap: 16px;
    }}
    .lead-card {{
      display: flex;
      flex-direction: column;
      gap: 12px;
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 18px;
    }}
    .lead-card[hidden] {{ display: none !important; }}
    .card-top {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 12px;
    }}
    .source-line {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      margin-bottom: 6px;
    }}
    .source-chip {{
      font-size: 0.75rem;
      font-weight: 600;
      color: var(--accent);
      background: rgba(56, 189, 248, 0.12);
      border: 1px solid rgba(56, 189, 248, 0.28);
      padding: 2px 8px;
      border-radius: 6px;
    }}
    .meta-time {{
      font-size: 0.75rem;
      color: var(--text-muted);
    }}
    .lead-title {{
      margin: 0;
      font-size: 1.02rem;
      font-weight: 700;
      line-height: 1.35;
      word-break: break-word;
    }}
    .score-badge {{
      min-width: 56px;
      text-align: center;
      border-radius: 10px;
      padding: 6px 8px;
      border: 1px solid transparent;
      flex-shrink: 0;
    }}
    .score-num {{
      display: block;
      font-size: 1.15rem;
      font-weight: 800;
      line-height: 1.1;
    }}
    .score-lbl {{
      display: block;
      font-size: 0.62rem;
      letter-spacing: 0.08em;
      opacity: 0.85;
    }}
    .score-high {{
      background: rgba(34, 197, 94, 0.14);
      border-color: rgba(34, 197, 94, 0.45);
      color: #4ade80;
    }}
    .score-mid {{
      background: rgba(245, 158, 11, 0.14);
      border-color: rgba(245, 158, 11, 0.45);
      color: #fbbf24;
    }}
    .score-low {{
      background: rgba(148, 163, 184, 0.12);
      border-color: rgba(148, 163, 184, 0.35);
      color: #cbd5e1;
    }}
    .badge-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 7px;
    }}
    .badge {{
      font-size: 0.76rem;
      font-weight: 600;
      padding: 3px 9px;
      border-radius: 999px;
      border: 1px solid var(--border);
    }}
    .badge-kzt {{
      background: rgba(244, 63, 94, 0.14);
      border-color: rgba(244, 63, 94, 0.45);
      color: #fb7185;
    }}
    .badge-crypto {{
      background: rgba(167, 139, 250, 0.15);
      border-color: rgba(167, 139, 250, 0.45);
      color: #c4b5fd;
    }}
    .badge-budget {{
      background: rgba(6, 182, 212, 0.14);
      border-color: rgba(6, 182, 212, 0.4);
      color: #67e8f9;
    }}
    .badge-high {{
      background: rgba(34, 197, 94, 0.16);
      border-color: rgba(34, 197, 94, 0.45);
      color: #86efac;
    }}
    .badge-kz {{
      background: rgba(56, 189, 248, 0.14);
      border-color: rgba(56, 189, 248, 0.42);
      color: #7dd3fc;
    }}
    .badge-neutral {{
      background: rgba(148, 163, 184, 0.1);
      color: var(--text-muted);
    }}
    .lead-excerpt {{
      margin: 0;
      font-size: 0.88rem;
      color: #cbd5e1;
      white-space: pre-wrap;
      word-break: break-word;
    }}
    .tags {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }}
    .tag {{
      font-size: 0.72rem;
      color: var(--text-muted);
      background: var(--bg-elev);
      border: 1px solid var(--border);
      padding: 2px 7px;
      border-radius: 5px;
    }}
    .pitch-preview details {{
      background: var(--bg-elev);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 8px 10px;
    }}
    .pitch-preview summary {{
      cursor: pointer;
      font-size: 0.78rem;
      font-weight: 600;
      color: var(--accent);
    }}
    .pitch-box {{
      margin: 8px 0 0;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 0.78rem;
      white-space: pre-wrap;
      word-break: break-word;
      color: #e2e8f0;
    }}
    .card-footer {{
      margin-top: auto;
      padding-top: 10px;
      border-top: 1px solid rgba(36, 50, 74, 0.75);
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
    }}
    .contact-pill {{
      font-size: 0.8rem;
      font-weight: 600;
      color: #86efac;
      word-break: break-all;
    }}
    .contact-muted {{
      font-size: 0.78rem;
      color: var(--text-muted);
    }}
    .footer-actions {{
      display: flex;
      gap: 8px;
      align-items: center;
    }}
    .copy-btn, .link-btn {{
      appearance: none;
      text-decoration: none;
      font-size: 0.8rem;
      font-weight: 600;
      padding: 7px 12px;
      border-radius: 8px;
      cursor: pointer;
      border: 1px solid var(--border);
      transition: background 0.15s ease, border-color 0.15s ease;
    }}
    .copy-btn {{
      background: #0ea5e9;
      border-color: #38bdf8;
      color: #06131f;
    }}
    .copy-btn:hover {{ background: #38bdf8; }}
    .copy-btn.copied {{
      background: #22c55e;
      border-color: #4ade80;
      color: #052e16;
    }}
    .link-btn {{
      background: var(--bg-elev);
      color: var(--text);
    }}
    .link-btn:hover {{ border-color: var(--accent); color: var(--accent); }}
    .empty-state {{
      grid-column: 1 / -1;
      text-align: center;
      color: var(--text-muted);
      padding: 40px 20px;
      background: var(--bg-card);
      border: 1px dashed var(--border);
      border-radius: 14px;
    }}
    @media (max-width: 640px) {{
      .leads-grid {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>TG-Scout Radar — Batch Report</h1>
        <p class="subtitle">Self-contained freelance &amp; crypto-bounty radar snapshot</p>
      </div>
      <div class="generated">Generated {_esc(generated_at)}</div>
    </header>

    <section class="kpi-grid" aria-label="Executive KPIs">
      <div class="kpi-card">
        <div class="kpi-label">Sources Scanned</div>
        <div class="kpi-value kpi-accent">{kpis['scanned']}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Fetched</div>
        <div class="kpi-value">{kpis['fetched']}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Anti-Docs/KYC Blocked</div>
        <div class="kpi-value kpi-rose">{kpis['blocked_docs']}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Prefiltered</div>
        <div class="kpi-value kpi-amber">{kpis['prefiltered']}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Clean No-Docs Leads Matched</div>
        <div class="kpi-value kpi-green">{kpis['matched']}</div>
      </div>
    </section>

    <nav class="filter-bar" aria-label="Lead Filters">
      <button type="button" class="filter-pill active" data-filter="all">All <span class="pill-count">({total_cards})</span></button>
      <button type="button" class="filter-pill" data-filter="kzt">🔥 KZT <span class="pill-count">({kzt_count})</span></button>
      <button type="button" class="filter-pill" data-filter="crypto">🪙 Crypto <span class="pill-count">({crypto_count})</span></button>
      <button type="button" class="filter-pill" data-filter="contact">Direct Contact <span class="pill-count">({contact_count})</span></button>
    </nav>

    <main class="leads-grid" id="leads-grid">
      {cards_section}
      <div class="empty-state" id="filter-empty" hidden>No leads match the selected filter.</div>
    </main>
  </div>

  <script>
    (function () {{
      const pills = document.querySelectorAll('.filter-pill');
      const cards = document.querySelectorAll('.lead-card');
      const emptyBanner = document.getElementById('filter-empty');

      function applyFilter(filterName) {{
        let visibleCount = 0;
        cards.forEach(function (card) {{
          let show = true;
          if (filterName === 'kzt') show = card.dataset.kzt === '1';
          else if (filterName === 'crypto') show = card.dataset.crypto === '1';
          else if (filterName === 'contact') show = card.dataset.contact === '1';
          card.hidden = !show;
          if (show) visibleCount += 1;
        }});
        if (emptyBanner) {{
          emptyBanner.hidden = cards.length === 0 || visibleCount > 0;
        }}
      }}

      pills.forEach(function (pill) {{
        pill.addEventListener('click', function () {{
          pills.forEach(function (p) {{ p.classList.remove('active'); }});
          pill.classList.add('active');
          applyFilter(pill.dataset.filter || 'all');
        }});
      }});

      function fallbackCopy(text) {{
        const area = document.createElement('textarea');
        area.value = text;
        area.setAttribute('readonly', '');
        area.style.position = 'fixed';
        area.style.opacity = '0';
        document.body.appendChild(area);
        area.select();
        try {{
          document.execCommand('copy');
        }} finally {{
          document.body.removeChild(area);
        }}
      }}

      document.querySelectorAll('.copy-btn').forEach(function (btn) {{
        btn.addEventListener('click', function () {{
          const pitch = btn.dataset.pitch || '';
          const done = function () {{
            const prev = btn.textContent;
            btn.textContent = 'Copied!';
            btn.classList.add('copied');
            setTimeout(function () {{
              btn.textContent = prev;
              btn.classList.remove('copied');
            }}, 1400);
          }};
          if (navigator.clipboard && navigator.clipboard.writeText) {{
            navigator.clipboard.writeText(pitch).then(done).catch(function () {{
              fallbackCopy(pitch);
              done();
            }});
          }} else {{
            fallbackCopy(pitch);
            done();
          }}
        }});
      }});
    }})();
  </script>
</body>
</html>
"""


def write_html_report(
    report: Mapping[str, Any] | ScanReport,
    leads: Sequence[Lead],
    path: str | Path,
) -> Path:
    """Render and write the standalone HTML batch report to ``path``."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    html_content = export_scan_report_html(report, leads)
    out_path.write_text(html_content, encoding="utf-8")
    return out_path
