"""Lightweight freelance CRM deal tracker backed by SQLite (stdlib only).

Can share the existing ``leads.db`` SQLite connection/file or use its own
dedicated SQLite database.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import html
import math
from pathlib import Path
import sqlite3

CRM_STAGES: tuple[str, ...] = (
    "new",
    "applied",
    "replied",
    "negotiation",
    "won",
    "lost",
    "skipped",
)
_CRM_STAGES_SET: frozenset[str] = frozenset(CRM_STAGES)
_TERMINAL_STAGES: frozenset[str] = frozenset({"won", "lost", "skipped"})
_TERMINAL_STAGES_SORTED: tuple[str, ...] = tuple(sorted(_TERMINAL_STAGES))
_FUNNEL_STAGES: tuple[str, ...] = ("applied", "replied", "negotiation", "won", "lost")

_STAGE_LABELS: dict[str, str] = {
    "new": "New",
    "applied": "Applied",
    "replied": "Replied",
    "negotiation": "Negotiation",
    "won": "Won",
    "lost": "Lost",
    "skipped": "Skipped",
}

_SQLITE_CONNECT_TIMEOUT_SECONDS = 10.0
_SQLITE_BUSY_TIMEOUT_MS = 5000

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS lead_crm (
    lead_id INTEGER PRIMARY KEY,
    stage TEXT NOT NULL DEFAULT 'applied',
    agreed_usd REAL,
    agreed_kzt INTEGER,
    payment_rail TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    follow_up_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
)
"""

_CREATE_STAGE_IDX_SQL = """
CREATE INDEX IF NOT EXISTS idx_lead_crm_stage ON lead_crm (stage)
"""

_CREATE_FOLLOWUP_IDX_SQL = """
CREATE INDEX IF NOT EXISTS idx_lead_crm_follow_up ON lead_crm (follow_up_at)
WHERE follow_up_at != ''
"""

_ALLOWED_SELECT_COLUMNS: tuple[str, ...] = (
    "lead_id",
    "stage",
    "agreed_usd",
    "agreed_kzt",
    "payment_rail",
    "notes",
    "follow_up_at",
    "updated_at",
)
_SELECT_COLS = ", ".join(_ALLOWED_SELECT_COLUMNS)
_TERMINAL_PLACEHOLDERS = ", ".join("?" for _ in _TERMINAL_STAGES_SORTED)

_SELECT_BY_LEAD_ID_SQL = (
    "SELECT " + _SELECT_COLS + " FROM lead_crm WHERE lead_id = ?"
)
_SELECT_ALL_DEALS_SQL = (
    "SELECT " + _SELECT_COLS + " FROM lead_crm "
    "ORDER BY updated_at DESC, lead_id DESC LIMIT ?"
)
_SELECT_DEALS_BY_STAGE_SQL = (
    "SELECT " + _SELECT_COLS + " FROM lead_crm "
    "WHERE stage = ? ORDER BY updated_at DESC, lead_id DESC LIMIT ?"
)
_SELECT_DUE_FOLLOWUPS_SQL = (
    "SELECT " + _SELECT_COLS + " FROM lead_crm "
    "WHERE follow_up_at != '' AND stage NOT IN (" + _TERMINAL_PLACEHOLDERS + ") "
    "ORDER BY follow_up_at ASC, lead_id ASC"
)


def _is_file_backed_target(target: str) -> bool:
    stripped = target.strip()
    if not stripped or stripped == ":memory:":
        return False
    lowered = stripped.lower()
    if lowered.startswith("file::memory:") or "mode=memory" in lowered:
        return False
    return True


def _is_file_backed_connection(conn: sqlite3.Connection) -> bool:
    try:
        rows = conn.execute("PRAGMA database_list").fetchall()
    except sqlite3.Error:
        return False
    for row in rows:
        if len(row) >= 3 and row[1] == "main":
            return bool(str(row[2] or "").strip())
    return False


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _parse_iso_dt(value: str) -> datetime | None:
    raw = (value or "").strip()
    if not raw:
        return None
    if raw.endswith("Z") or raw.endswith("z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_stage(stage: str) -> str:
    normalized = str(stage or "").strip().lower()
    if normalized not in _CRM_STAGES_SET:
        raise ValueError(
            f"Invalid CRM stage: {stage!r} (expected one of {CRM_STAGES})"
        )
    return normalized


def _normalize_usd(value: float | None) -> float | None:
    if value is None:
        return None
    val = float(value)
    if not math.isfinite(val) or val < 0:
        raise ValueError(f"agreed_usd must be a non-negative number, got {value!r}")
    return round(val, 2)


def _normalize_kzt(value: int | None) -> int | None:
    if value is None:
        return None
    val = int(value)
    if val < 0:
        raise ValueError(f"agreed_kzt must be a non-negative integer, got {value!r}")
    return val


@dataclass(slots=True)
class DealRecord:
    """Single CRM deal record associated with a lead_id."""

    lead_id: int
    stage: str
    agreed_usd: float | None = None
    agreed_kzt: int | None = None
    payment_rail: str = ""
    notes: str = ""
    follow_up_at: str = ""
    updated_at: str = ""


@dataclass(slots=True)
class PipelineSummary:
    """Aggregated CRM pipeline metrics."""

    counts_by_stage: dict[str, int]
    won_total_usd: float
    won_total_kzt: int
    conversion_rate_pct: float
    due_followups: int


def _row_to_deal(row: tuple[object, ...]) -> DealRecord:
    return DealRecord(
        lead_id=int(row[0]),
        stage=str(row[1]),
        agreed_usd=float(row[2]) if row[2] is not None else None,
        agreed_kzt=int(row[3]) if row[3] is not None else None,
        payment_rail=str(row[4] or ""),
        notes=str(row[5] or ""),
        follow_up_at=str(row[6] or ""),
        updated_at=str(row[7] or ""),
    )


class LeadCRMStore:
    """SQLite-backed freelance CRM deal tracker."""

    def __init__(self, db: sqlite3.Connection | Path | str = ":memory:") -> None:
        if isinstance(db, sqlite3.Connection):
            self._conn = db
            self._owns_conn = False
            is_file_backed = _is_file_backed_connection(self._conn)
        else:
            target = str(db)
            self._conn = sqlite3.connect(
                target,
                timeout=_SQLITE_CONNECT_TIMEOUT_SECONDS,
            )
            self._owns_conn = True
            is_file_backed = _is_file_backed_target(target)
        self._configure_connection(is_file_backed=is_file_backed)
        self._init_schema()

    def _configure_connection(self, *, is_file_backed: bool) -> None:
        try:
            self._conn.execute(f"PRAGMA busy_timeout={_SQLITE_BUSY_TIMEOUT_MS}")
            if is_file_backed:
                self._conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            if self._owns_conn:
                raise

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.execute(_CREATE_TABLE_SQL)
            self._conn.execute(_CREATE_STAGE_IDX_SQL)
            self._conn.execute(_CREATE_FOLLOWUP_IDX_SQL)

    def upsert_deal(
        self,
        lead_id: int,
        *,
        stage: str = "applied",
        agreed_usd: float | None = None,
        agreed_kzt: int | None = None,
        payment_rail: str = "",
        notes: str = "",
        follow_up_at: str = "",
    ) -> DealRecord:
        """Insert or update a CRM deal record for ``lead_id``."""
        lid = int(lead_id)
        valid_stage = _validate_stage(stage)
        norm_usd = _normalize_usd(agreed_usd)
        norm_kzt = _normalize_kzt(agreed_kzt)
        rail = str(payment_rail or "").strip()
        clean_notes = str(notes or "")
        clean_followup = str(follow_up_at or "").strip()
        now_iso = _utc_now_iso()

        with self._conn:
            self._conn.execute(
                """
                INSERT INTO lead_crm (
                    lead_id, stage, agreed_usd, agreed_kzt,
                    payment_rail, notes, follow_up_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(lead_id) DO UPDATE SET
                    stage = excluded.stage,
                    agreed_usd = excluded.agreed_usd,
                    agreed_kzt = excluded.agreed_kzt,
                    payment_rail = excluded.payment_rail,
                    notes = excluded.notes,
                    follow_up_at = excluded.follow_up_at,
                    updated_at = excluded.updated_at
                """,
                (
                    lid,
                    valid_stage,
                    norm_usd,
                    norm_kzt,
                    rail,
                    clean_notes,
                    clean_followup,
                    now_iso,
                ),
            )
        return DealRecord(
            lead_id=lid,
            stage=valid_stage,
            agreed_usd=norm_usd,
            agreed_kzt=norm_kzt,
            payment_rail=rail,
            notes=clean_notes,
            follow_up_at=clean_followup,
            updated_at=now_iso,
        )

    def advance_stage(
        self,
        lead_id: int,
        stage: str,
        *,
        notes: str | None = None,
    ) -> DealRecord:
        """Validate and transition a deal to ``stage``, creating it if absent."""
        lid = int(lead_id)
        valid_stage = _validate_stage(stage)
        existing = self.get_deal(lid)
        if existing is None:
            return self.upsert_deal(
                lid,
                stage=valid_stage,
                notes="" if notes is None else notes,
            )

        updated_notes = existing.notes if notes is None else str(notes)
        now_iso = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                UPDATE lead_crm
                SET stage = ?, notes = ?, updated_at = ?
                WHERE lead_id = ?
                """,
                (valid_stage, updated_notes, now_iso, lid),
            )
        return DealRecord(
            lead_id=existing.lead_id,
            stage=valid_stage,
            agreed_usd=existing.agreed_usd,
            agreed_kzt=existing.agreed_kzt,
            payment_rail=existing.payment_rail,
            notes=updated_notes,
            follow_up_at=existing.follow_up_at,
            updated_at=now_iso,
        )

    def get_deal(self, lead_id: int) -> DealRecord | None:
        """Return the deal record for ``lead_id``, or None if not found."""
        cur = self._conn.execute(_SELECT_BY_LEAD_ID_SQL, (int(lead_id),))
        row = cur.fetchone()
        return _row_to_deal(row) if row is not None else None

    def list_deals(
        self,
        *,
        stage: str | None = None,
        limit: int = 100,
    ) -> list[DealRecord]:
        """List deals, optionally filtered by stage, ordered most recently updated first."""
        lim = max(1, int(limit))
        if stage is not None:
            valid_stage = _validate_stage(stage)
            cur = self._conn.execute(_SELECT_DEALS_BY_STAGE_SQL, (valid_stage, lim))
        else:
            cur = self._conn.execute(_SELECT_ALL_DEALS_SQL, (lim,))
        return [_row_to_deal(row) for row in cur.fetchall()]

    def list_due_followups(self, *, now_iso: str | None = None) -> list[DealRecord]:
        """Return active deals whose ``follow_up_at`` is at or before ``now_iso``."""
        cutoff = _parse_iso_dt(now_iso) if now_iso else datetime.now(timezone.utc)
        if cutoff is None:
            raise ValueError(f"Invalid now_iso timestamp: {now_iso!r}")

        cur = self._conn.execute(_SELECT_DUE_FOLLOWUPS_SQL, _TERMINAL_STAGES_SORTED)
        due: list[DealRecord] = []
        for row in cur.fetchall():
            deal = _row_to_deal(row)
            follow_dt = _parse_iso_dt(deal.follow_up_at)
            if follow_dt is not None:
                if follow_dt <= cutoff:
                    due.append(deal)
            elif deal.follow_up_at <= cutoff.isoformat():
                due.append(deal)
        return due

    def get_pipeline_summary(self, *, now_iso: str | None = None) -> PipelineSummary:
        """Compute stage counts, won revenue totals, conversion rate, and due follow-ups."""
        counts: dict[str, int] = {stage: 0 for stage in CRM_STAGES}
        cur = self._conn.execute(
            "SELECT stage, COUNT(*) FROM lead_crm GROUP BY stage"
        )
        for stage_val, cnt in cur.fetchall():
            stage_key = str(stage_val)
            if stage_key in counts:
                counts[stage_key] = int(cnt)

        rev_cur = self._conn.execute(
            "SELECT COALESCE(SUM(agreed_usd), 0.0), COALESCE(SUM(agreed_kzt), 0) "
            "FROM lead_crm WHERE stage = 'won'"
        )
        rev_row = rev_cur.fetchone()
        won_usd = round(float(rev_row[0] or 0.0), 2) if rev_row else 0.0
        won_kzt = int(rev_row[1] or 0) if rev_row else 0

        funnel_total = sum(counts.get(s, 0) for s in _FUNNEL_STAGES)
        won_count = counts.get("won", 0)
        conversion_pct = round((won_count / funnel_total) * 100.0, 2) if funnel_total > 0 else 0.0

        due_count = len(self.list_due_followups(now_iso=now_iso))

        return PipelineSummary(
            counts_by_stage=counts,
            won_total_usd=won_usd,
            won_total_kzt=won_kzt,
            conversion_rate_pct=conversion_pct,
            due_followups=due_count,
        )

    @staticmethod
    def format_pipeline_html(summary: PipelineSummary) -> str:
        """Format a ``PipelineSummary`` as Telegram-safe HTML."""
        lines = ["<b>CRM Pipeline</b>"]
        total_deals = sum(summary.counts_by_stage.values())
        lines.append(f"Total deals: <code>{total_deals}</code>")
        lines.append("")

        for stage in CRM_STAGES:
            label = html.escape(_STAGE_LABELS.get(stage, stage.capitalize()))
            count = summary.counts_by_stage.get(stage, 0)
            lines.append(f"• {label}: <code>{count}</code>")

        lines.append("")
        lines.append(f"Won (USD): <code>${summary.won_total_usd:,.2f}</code>")
        lines.append(f"Won (KZT): <code>{summary.won_total_kzt:,} KZT</code>")
        lines.append(f"Conversion: <code>{summary.conversion_rate_pct:.2f}%</code>")
        lines.append(f"Due follow-ups: <code>{summary.due_followups}</code>")
        return "\n".join(lines)

    def close(self) -> None:
        """Close the underlying SQLite connection if owned by this store."""
        if self._owns_conn:
            self._conn.close()


__all__ = [
    "CRM_STAGES",
    "DealRecord",
    "PipelineSummary",
    "LeadCRMStore",
]
