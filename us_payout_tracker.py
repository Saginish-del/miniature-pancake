from __future__ import annotations

from dataclasses import dataclass
import datetime
import html
from pathlib import Path
import sqlite3
import threading
from typing import Any, Sequence

import usd_card_payout_calculator as calc

VALID_DEAL_STAGES: tuple[str, ...] = (
    'pitched',
    'call_booked',
    'deposit_sent',
    'in_progress',
    'paid_to_card',
    'lost',
)


@dataclass(slots=True, frozen=True)
class USPayoutDeal:
    id: int
    lead_id: int | None
    client_name: str
    project_title: str
    source_key: str
    contact: str
    gross_usd: float
    payout_rail: str
    kz_bank: str
    fee_usd: float
    net_usd: float
    net_kzt: float
    stage: str
    milestone_split: str
    notes: str
    created_at: str
    updated_at: str
    paid_at: str


@dataclass(slots=True, frozen=True)
class USPayoutSummary:
    total_deals: int
    active_pipeline_usd: float
    paid_gross_usd: float
    paid_net_usd: float
    paid_net_kzt: float
    total_fees_usd: float
    counts_by_stage: dict[str, int]
    by_rail: dict[str, float]


class USPayoutStore:
    def __init__(self, db_path: str | Path = 'us_payouts.db') -> None:
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute("PRAGMA busy_timeout=5000;")
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS deals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id INTEGER,
                    client_name TEXT NOT NULL,
                    project_title TEXT NOT NULL,
                    source_key TEXT NOT NULL DEFAULT '',
                    contact TEXT NOT NULL DEFAULT '',
                    gross_usd REAL NOT NULL,
                    payout_rail TEXT NOT NULL,
                    kz_bank TEXT NOT NULL,
                    fee_usd REAL NOT NULL,
                    net_usd REAL NOT NULL,
                    net_kzt REAL NOT NULL,
                    stage TEXT NOT NULL,
                    milestone_split TEXT NOT NULL DEFAULT '50/50',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    paid_at TEXT NOT NULL DEFAULT ''
                );
                """
            )

    def __enter__(self) -> USPayoutStore:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def create_deal(
        self,
        *,
        client_name: str,
        project_title: str,
        gross_usd: float,
        payout_rail: str = '',
        kz_bank: str = 'Freedom Bank USD',
        contact: str = '',
        source_key: str = '',
        lead_id: int | None = None,
        milestone_split: str = '50/50',
        notes: str = '',
    ) -> USPayoutDeal:
        gross = calc._validate_positive_finite(gross_usd, "gross_usd")
        rail = str(payout_rail or "").strip().lower()
        
        if not rail:
            best_opt = calc.recommend_best_rail_for_amount(gross)
            rail = best_opt.rail_id
            payout_option = best_opt
        else:
            rail = calc._normalize_rail_id(rail)
            payout_option = calc.calculate_rail_payout(gross, rail)

        fee_usd = payout_option.total_fee_usd
        net_usd = payout_option.net_usd
        net_kzt = payout_option.net_kzt

        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        stage = 'pitched'

        with self._lock:
            with self._conn:
                cursor = self._conn.execute(
                    """
                    INSERT INTO deals (
                        lead_id, client_name, project_title, source_key, contact,
                        gross_usd, payout_rail, kz_bank, fee_usd, net_usd, net_kzt,
                        stage, milestone_split, notes, created_at, updated_at, paid_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        lead_id,
                        str(client_name).strip(),
                        str(project_title).strip(),
                        str(source_key).strip(),
                        str(contact).strip(),
                        round(gross, 2),
                        rail,
                        str(kz_bank).strip(),
                        round(fee_usd, 2),
                        round(net_usd, 2),
                        round(net_kzt, 2),
                        stage,
                        str(milestone_split).strip(),
                        str(notes).strip(),
                        now,
                        now,
                        "",
                    ),
                )
                deal_id = cursor.lastrowid

        deal = self.get_deal(deal_id)
        if not deal:
            raise RuntimeError(f"Failed to retrieve created deal {deal_id}")
        return deal

    def get_deal(self, deal_id: int) -> USPayoutDeal | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM deals WHERE id = ?", (int(deal_id),)
            ).fetchone()
            if not row:
                return None
            return self._row_to_deal(row)

    def update_stage(self, deal_id: int, new_stage: str, *, notes: str | None = None) -> USPayoutDeal:
        stage = str(new_stage or "").strip().lower()
        if stage not in VALID_DEAL_STAGES:
            raise ValueError(f"Invalid stage {new_stage!r}; expected one of {VALID_DEAL_STAGES}")

        with self._lock:
            existing = self.get_deal(deal_id)
            if not existing:
                raise ValueError(f"Deal ID {deal_id} not found.")

            now = datetime.datetime.now(datetime.timezone.utc).isoformat()
            paid_at = existing.paid_at
            if stage == 'paid_to_card' and not paid_at:
                paid_at = now

            updated_notes = existing.notes
            if notes is not None:
                updated_notes = str(notes).strip()

            with self._conn:
                self._conn.execute(
                    """
                    UPDATE deals
                    SET stage = ?, updated_at = ?, paid_at = ?, notes = ?
                    WHERE id = ?
                    """,
                    (stage, now, paid_at, updated_notes, int(deal_id)),
                )

        deal = self.get_deal(deal_id)
        if not deal:
            raise RuntimeError(f"Failed to fetch updated deal {deal_id}")
        return deal

    def list_deals(self, *, stage: str | None = None, limit: int = 50) -> list[USPayoutDeal]:
        with self._lock:
            if stage:
                norm_stage = str(stage).strip().lower()
                rows = self._conn.execute(
                    "SELECT * FROM deals WHERE stage = ? ORDER BY id DESC LIMIT ?",
                    (norm_stage, int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM deals ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [self._row_to_deal(r) for r in rows]

    def delete_deal(self, deal_id: int) -> bool:
        with self._lock:
            with self._conn:
                cursor = self._conn.execute("DELETE FROM deals WHERE id = ?", (int(deal_id),))
                return cursor.rowcount > 0

    def summarize(self) -> USPayoutSummary:
        deals = self.list_deals(limit=1000000)
        total_deals = len(deals)
        active_pipeline_usd = 0.0
        paid_gross_usd = 0.0
        paid_net_usd = 0.0
        paid_net_kzt = 0.0
        total_fees_usd = 0.0

        counts_by_stage: dict[str, int] = {s: 0 for s in VALID_DEAL_STAGES}
        by_rail: dict[str, float] = {}

        for d in deals:
            if d.stage in counts_by_stage:
                counts_by_stage[d.stage] += 1

            if d.stage != 'lost':
                active_pipeline_usd += d.gross_usd

            if d.stage == 'paid_to_card':
                paid_gross_usd += d.gross_usd
                paid_net_usd += d.net_usd
                paid_net_kzt += d.net_kzt
                total_fees_usd += d.fee_usd

            rail = d.payout_rail or 'unknown'
            by_rail[rail] = by_rail.get(rail, 0.0) + d.gross_usd

        return USPayoutSummary(
            total_deals=total_deals,
            active_pipeline_usd=round(active_pipeline_usd, 2),
            paid_gross_usd=round(paid_gross_usd, 2),
            paid_net_usd=round(paid_net_usd, 2),
            paid_net_kzt=round(paid_net_kzt, 2),
            total_fees_usd=round(total_fees_usd, 2),
            counts_by_stage=counts_by_stage,
            by_rail={k: round(v, 2) for k, v in by_rail.items()},
        )

    def format_summary_html(self) -> str:
        s = self.summarize()
        esc = html.escape
        lines = [
            "<b>🇺🇸 US Freelance Payout Tracker Summary</b>",
            f"<b>Total Deals:</b> <code>{s.total_deals}</code>",
            f"<b>Active Pipeline:</b> <code>${s.active_pipeline_usd:,.2f}</code>",
            f"<b>Paid Gross:</b> <code>${s.paid_gross_usd:,.2f}</code>",
            f"<b>Paid Net (USD):</b> <code>${s.paid_net_usd:,.2f}</code>",
            f"<b>Paid Net (KZT):</b> <code>{s.paid_net_kzt:,.2f} KZT</code>",
            f"<b>Total Fees:</b> <code>${s.total_fees_usd:,.2f}</code>",
            "",
            "<b>Stages:</b>",
        ]
        for stage, count in s.counts_by_stage.items():
            lines.append(f"• <code>{esc(stage)}</code>: {count}")

        if s.by_rail:
            lines.append("")
            lines.append("<b>Volume by Rail (Gross USD):</b>")
            for rail, vol in s.by_rail.items():
                lines.append(f"• <code>{esc(rail)}</code>: <code>${vol:,.2f}</code>")

        return "\n".join(lines)

    @staticmethod
    def _row_to_deal(row: sqlite3.Row) -> USPayoutDeal:
        return USPayoutDeal(
            id=row["id"],
            lead_id=row["lead_id"],
            client_name=row["client_name"],
            project_title=row["project_title"],
            source_key=row["source_key"],
            contact=row["contact"],
            gross_usd=row["gross_usd"],
            payout_rail=row["payout_rail"],
            kz_bank=row["kz_bank"],
            fee_usd=row["fee_usd"],
            net_usd=row["net_usd"],
            net_kzt=row["net_kzt"],
            stage=row["stage"],
            milestone_split=row["milestone_split"],
            notes=row["notes"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            paid_at=row["paid_at"],
        )
