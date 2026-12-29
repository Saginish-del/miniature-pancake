"""Pytest suite for Web Dashboard v2 endpoints and Anti-Docs v3 lead enrichment."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Any

from bounty_claim_tracker import BountyClaim
from contracts import Lead
from storage import LeadStorage
from web_dashboard import create_dashboard_server


def _http_json(url: str, *, method: str = "GET", body: dict[str, Any] | None = None) -> tuple[int, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_dashboard_v2_enriched_leads_and_endpoints() -> None:
    storage = LeadStorage(":memory:")
    storage.save_lead(
        Lead(
            chat_id="kzfreelance",
            message_id=501,
            title="Python бот на aiogram 3 (Kaspi)",
            text="Нужен бот на Python. Без ИП и договора, оплата 180 000 тенге на Kaspi Gold. Пишите @client_kz",
            budget="180 000 ₸",
            budget_usd=360.0,
            stack=["python", "aiogram"],
            relevance_score=91,
            is_kzt_payment=True,
            contact="@client_kz",
            msg_link="https://t.me/kzfreelance/501",
            source_type="tg_web",
            source_key="tg_web:kzfreelance",
        )
    )
    server = create_dashboard_server(storage, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        # 1. Enriched GET /api/leads
        st, leads = _http_json(f"{base}/api/leads")
        assert st == 200
        assert len(leads) == 1
        lead = leads[0]
        assert lead["is_verified_no_docs"] is True
        assert lead["docs_free_score"] == 100
        assert "Без доков" in lead["docs_badge"]
        assert lead["payment_rail"] == "direct_kzt_kaspi"
        assert lead["payment_friction"] == 0
        assert lead["has_direct_contact"] is True
        assert "telegram_dm" in lead["direct_channels"]
        assert lead["reachability_score"] > 0

        # 2. CRM endpoints
        st, crm_empty = _http_json(f"{base}/api/crm")
        assert st == 200
        assert crm_empty["total_deals"] == 0

        st, created_deal = _http_json(
            f"{base}/api/leads/{lead['id']}/crm",
            method="POST",
            body={
                "stage": "negotiation",
                "agreed_usd": 360.0,
                "agreed_kzt": 180000,
                "payment_rail": "kaspi",
                "notes": "Direct client in Almaty",
            },
        )
        assert st == 200
        assert created_deal["ok"] is True
        assert created_deal["stage"] == "negotiation"
        assert created_deal["agreed_kzt"] == 180000

        st, crm_after = _http_json(f"{base}/api/crm")
        assert st == 200
        assert crm_after["total_deals"] == 1
        assert crm_after["deals"][0]["payment_rail"] == "kaspi"

        st, bad_stage = _http_json(
            f"{base}/api/leads/{lead['id']}/crm",
            method="POST",
            body={"stage": "invalid_stage_xyz"},
        )
        assert st == 400
        assert "error" in bad_stage

        # 3. Watchlist endpoints
        st, wl_empty = _http_json(f"{base}/api/watchlist")
        assert st == 200
        assert wl_empty == []

        st, wl_created = _http_json(
            f"{base}/api/watchlist",
            method="POST",
            body={"expression": "python+kaspi min:100 -wordpress"},
        )
        assert st == 201
        assert wl_created["ok"] is True
        assert "python" in wl_created["keywords"]

        st, wl_list = _http_json(f"{base}/api/watchlist")
        assert st == 200
        assert len(wl_list) == 1

        st, wl_bad = _http_json(f"{base}/api/watchlist", method="POST", body={})
        assert st == 400

        # 4. Bounties endpoint
        server.get_bounty_store().upsert_claim(
            BountyClaim(
                external_id="gh:ton#1216",
                platform="github",
                title="TON Tolk MCP Server",
                reward_token="100 TON",
                reward_usd=550.0,
                status="building",
            )
        )
        st, bounties = _http_json(f"{base}/api/bounties")
        assert st == 200
        assert len(bounties["claims"]) == 1
        assert bounties["claims"][0]["title"] == "TON Tolk MCP Server"
        assert bounties["summary"]["in_flight_usd"] == 550.0
    finally:
        server.shutdown()
        server.server_close()
        storage.close()
