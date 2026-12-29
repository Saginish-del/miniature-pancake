"""Full lifecycle integration test across LeadStorage, CRM, BountyClaimStore, WatchlistStore, and DashboardHTTPServer."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import urllib.request
from typing import Any

from bounty_claim_tracker import BountyClaim
from contracts import Lead
from storage import LeadStorage
from web_dashboard import create_dashboard_server


def _req(url: str, *, method: str = "GET", payload: dict[str, Any] | None = None) -> tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_redteam_crm_bounty_dashboard_full_lifecycle(tmp_path: Path) -> None:
    db_path = tmp_path / "radar_lifecycle.db"
    storage = LeadStorage(db_path)
    storage.init_db()

    lead_kzt, _ = storage.save_lead(
        Lead(
            chat_id="kzfreelance",
            message_id=1,
            title="Python бот на Kaspi",
            text="Нужен Python бот (aiogram). Без ИП и договора, оплата 200 000 тенге на Kaspi Gold. Пишите @almaty_buyer",
            budget="200 000 ₸",
            budget_usd=400.0,
            stack=["python", "aiogram"],
            relevance_score=94,
            is_kzt_payment=True,
            contact="@almaty_buyer",
            msg_link="https://t.me/kzfreelance/1",
            source_type="tg_web",
            source_key="tg_web:kzfreelance",
        )
    )
    storage.save_lead(
        Lead(
            chat_id="superteam:bounty",
            message_id=2,
            title="Solana Security Audit Bounty",
            text="Security audit for Solana smart contract. Paying 1500 USDC, no KYC required.",
            budget="1500 USDC",
            budget_usd=1500.0,
            stack=["solana", "security"],
            relevance_score=96,
            is_crypto_payment=True,
            contact="https://earn.superteam.fun/listings/bounty/audit-1",
            msg_link="https://earn.superteam.fun/listings/bounty/audit-1",
            source_type="superteam",
            source_key="superteam:bounty",
        )
    )
    storage.save_lead(
        Lead(
            chat_id="github:ton-society/grants-and-bounties",
            message_id=3,
            title="TON Compiler MCP Server",
            text="Build Python MCP server for TON Tolk compiler. Reward 100 TON.",
            budget="100 TON",
            budget_usd=550.0,
            stack=["python", "ton"],
            relevance_score=90,
            is_crypto_payment=True,
            contact="https://github.com/ton-society/grants-and-bounties/issues/1216",
            msg_link="https://github.com/ton-society/grants-and-bounties/issues/1216",
            source_type="github",
            source_key="github:ton-society/grants-and-bounties",
        )
    )

    server = create_dashboard_server(storage, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    try:
        # 1. Verify all 3 leads enriched with v3 shields & payment rails
        st, leads = _req(f"{base}/api/leads")
        assert st == 200
        assert len(leads) == 3
        for item in leads:
            assert item["docs_badge"]
            assert item["payment_rail"] in ("direct_kzt_kaspi", "direct_crypto_nokyc")
            assert item["has_direct_contact"] is True

        # 2. Add & list watchlist rule
        st, created_rule = _req(
            f"{base}/api/watchlist",
            method="POST",
            payload={"expression": "python+kaspi min:100"},
        )
        assert st == 201
        assert created_rule["ok"] is True

        st, rules = _req(f"{base}/api/watchlist")
        assert st == 200
        assert len(rules) == 1

        # 3. Record won CRM deal and verify pipeline aggregation
        st, deal = _req(
            f"{base}/api/leads/{lead_kzt.id}/crm",
            method="POST",
            payload={
                "stage": "won",
                "agreed_usd": 400.0,
                "agreed_kzt": 200000,
                "payment_rail": "kaspi",
                "notes": "Paid directly to Kaspi Gold",
            },
        )
        assert st == 200
        assert deal["stage"] == "won"

        st, crm = _req(f"{base}/api/crm")
        assert st == 200
        assert crm["total_deals"] == 1
        assert crm["won_usd"] == 400.0
        assert crm["won_kzt"] == 200000

        # 4. Upsert paid bounty claim and verify /api/bounties
        server.get_bounty_store().upsert_claim(
            BountyClaim(
                external_id="st:audit-1",
                platform="superteam",
                title="Solana Security Audit Bounty",
                reward_token="1500 USDC",
                reward_usd=1500.0,
                wallet_network="Solana",
                status="paid",
            )
        )
        st, bounties = _req(f"{base}/api/bounties")
        assert st == 200
        assert bounties["summary"]["paid_usd"] == 1500.0
        assert len(bounties["claims"]) == 1
    finally:
        server.shutdown()
        server.server_close()
        storage.close()
