from __future__ import annotations

import html
from typing import Any

import usd_card_payout_calculator as calc
from us_outreach_composer import compose_us_outreach, format_us_outreach_html
from us_payout_tracker import USPayoutStore

# Placeholder imports for modules requested in spec, assume they exist in environment
try:
    import us_pipeline_runner
    import us_digest_builder
except ImportError:
    us_pipeline_runner = None
    us_digest_builder = None


def handle_usmode_command(args: str, *, current_enabled: bool) -> tuple[bool, str]:
    arg = args.strip().lower()
    if arg == 'on':
        new_state = True
    elif arg == 'off':
        new_state = False
    else:
        new_state = current_enabled

    state_str = "ENABLED" if new_state else "DISABLED"
    msg = (
        f"<b>US Mode: {state_str}</b>\n"
        "Direct USD-to-Card payouts only. Crypto, W-2, and legacy US-only payroll "
        "orders are strictly blocked."
    )
    return new_state, msg


def handle_uscalc_command(args: str, *, default_rate: float = 505.0) -> str:
    parts = args.split()
    if not parts:
        return "Usage: /uscalc <amount> [kzt|usd]"
    
    try:
        gross = float(parts[0])
    except ValueError:
        return "Invalid amount."

    target = "KZT_CARD" if (len(parts) > 1 and parts[1].lower() == 'kzt') else "USD_CARD"
    
    try:
        report = calc.compare_usd_card_payouts(gross, target_currency=target, usd_kzt_rate=default_rate)
        return calc.format_payout_summary_html(report)
    except Exception as e:
        return f"Calculation error: {html.escape(str(e))}"


def handle_uspayouts_command(args: str, *, store: USPayoutStore) -> str:
    parts = args.split()
    if not parts:
        return store.format_summary_html()

    cmd = parts[0].lower()
    if cmd == 'add':
        # Format: /uspayouts add client | project | amount | rail
        content = " ".join(parts[1:])
        bits = [b.strip() for b in content.split('|')]
        if len(bits) < 3:
            return "Usage: /uspayouts add <client> | <title> | <usd> | [rail]"
        
        try:
            deal = store.create_deal(
                client_name=bits[0],
                project_title=bits[1],
                gross_usd=float(bits[2]),
                payout_rail=bits[3] if len(bits) > 3 else ''
            )
            return f"✅ Deal added: <b>{html.escape(deal.client_name)}</b> (ID: {deal.id})"
        except Exception as e:
            return f"Error adding deal: {html.escape(str(e))}"

    if cmd == 'stage':
        if len(parts) < 3:
            return "Usage: /uspayouts stage <id> <stage>"
        try:
            store.update_stage(int(parts[1]), parts[2])
            return f"✅ Deal {parts[1]} updated to stage <b>{html.escape(parts[2])}</b>."
        except Exception as e:
            return f"Error updating stage: {html.escape(str(e))}"

    return "Unknown /uspayouts command."


def handle_uspitch_command(lead_or_dict: Any, *, developer_name: str = 'Alex') -> str:
    try:
        # Expect dict or object with title, text, company, contact, budget_usd, stack
        # Adapting to dictionary access if possible
        data = lead_or_dict if isinstance(lead_or_dict, dict) else vars(lead_or_dict)
        pack = compose_us_outreach(
            title=data.get('title', ''),
            text=data.get('text', ''),
            company=data.get('company', ''),
            contact=data.get('contact', ''),
            budget_usd=data.get('budget_usd'),
            stack=data.get('stack', []),
            developer_name=developer_name
        )
        return format_us_outreach_html(pack)
    except Exception as e:
        return f"Pitch composition error: {html.escape(str(e))}"


async def handle_usscan_command(args: str, *, limit: int = 8) -> str:
    if not us_pipeline_runner or not us_digest_builder:
        return "Error: Pipeline module not configured."
    
    try:
        scan_results = await us_pipeline_runner.run_us_usd_card_scan(limit=limit)
        return us_digest_builder.render_us_digest_telegram_html(scan_results)
    except Exception as e:
        return f"Scan error: {html.escape(str(e))}"


async def handle_swarmscan_command(args: str = "", *, limit: int = 8) -> str:
    """Run direct-client 20-agent AI-Swarm US USD-to-KZ-Card scan (zero exchanges, zero PayPal-only)."""
    if not us_pipeline_runner:
        return "Error: Pipeline module not configured."
    try:
        parts = (args or "").split()
        if parts and parts[0].isdigit():
            limit = max(1, min(20, int(parts[0])))
        report = await us_pipeline_runner.run_us_usd_card_scan(
            limit=limit,
            direct_swarm_mode=True,
            gigs_only=True,
            no_exchanges=True,
            no_paypal_only=True,
            swarm_niche_only=True,
        )
        if not report.matched:
            return (
                "🤖 <b>AI-Swarm Direct Scan (0 бирж, 0 PayPal-only)</b>\n"
                f"Просканировано источников: {report.sources_scanned} | "
                f"Проверено постов: {report.total_fetched}\n"
                "Подходящих прямых заказов сейчас не найдено."
            )
        lines = [
            "🤖 <b>AI-Swarm Direct Scan (0 бирж • Wise/Paysend → карта KZ)</b>",
            f"Источников: {report.sources_scanned} | Проверено: {report.total_fetched} | Топ: {len(report.matched)}",
        ]
        for idx, m in enumerate(report.matched[:limit], start=1):
            badge = html.escape(getattr(m.swarm_fit, "badge", "") or "⚡ SWARM")
            title = html.escape((m.item.title or "Untitled")[:90])
            src = html.escape(m.lead.source_key or "")
            raw_budget = str(m.lead.budget or "").strip()
            budget = "Бюджет не указан" if (not raw_budget or "unspecified" in raw_budget.lower()) else html.escape(raw_budget)
            url = html.escape(m.item.url or "")
            bp_line = ""
            if m.blueprint is not None:
                if getattr(m.blueprint, "budget_is_estimated", False) or "unspecified" in raw_budget.lower():
                    bp_line = (
                        f"\n   ⚡ {m.blueprint.total_agents} агентов (~{m.blueprint.estimated_delivery_hours}ч) | "
                        f"Бюджет не указан (оплата: {html.escape(m.blueprint.recommended_rail)})"
                    )
                else:
                    bp_line = (
                        f"\n   ⚡ {m.blueprint.total_agents} агентов (~{m.blueprint.estimated_delivery_hours}ч) | "
                        f"${m.blueprint.recommended_quote_usd:,.0f} via {html.escape(m.blueprint.recommended_rail)} "
                        f"(на карту ~${m.blueprint.net_usd_on_card:,.0f} / {m.blueprint.net_kzt_on_card:,.0f} ₸)"
                    )
            lines.append(
                f"\n<b>{idx}. [{m.lead.relevance_score}] {title}</b>\n"
                f"   {badge} | <code>{src}</code> | {budget}"
                f"{bp_line}\n"
                f"   🔗 {url}"
            )
        return "\n".join(lines)
    except Exception as e:
        return f"Swarm scan error: {html.escape(str(e))}"


def handle_blueprint_command(lead_or_dict: Any, *, usd_kzt_rate: float = 505.0) -> str:
    """Build a 20-agent AI-Swarm execution blueprint and direct Wise/Paysend pitch for a lead."""
    try:
        from ai_swarm_execution_blueprint import build_ai_swarm_blueprint, format_blueprint_markdown

        if isinstance(lead_or_dict, dict):
            data = lead_or_dict
        elif hasattr(lead_or_dict, "__dict__"):
            data = vars(lead_or_dict)
        else:
            data = {
                "title": getattr(lead_or_dict, "title", ""),
                "text": getattr(lead_or_dict, "text", ""),
                "budget_usd": getattr(lead_or_dict, "budget_usd", None),
                "author": getattr(lead_or_dict, "author", ""),
                "msg_link": getattr(lead_or_dict, "msg_link", ""),
            }
        bp = build_ai_swarm_blueprint(
            title=str(data.get("title") or "Direct client project"),
            text=str(data.get("text") or data.get("description") or ""),
            budget_usd=data.get("budget_usd"),
            client_name=str(data.get("author") or data.get("company") or ""),
            source_url=str(data.get("msg_link") or data.get("url") or ""),
            usd_kzt_rate=usd_kzt_rate,
        )
        return html.escape(format_blueprint_markdown(bp))
    except Exception as e:
        return f"Blueprint error: {html.escape(str(e))}"