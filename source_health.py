"""Per-source yield and health tracking for tg-scout radar."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import html
from pathlib import Path
import sqlite3
from typing import Sequence

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS source_health (
    source_type TEXT NOT NULL,
    target TEXT NOT NULL,
    runs INTEGER NOT NULL DEFAULT 0,
    fetched_total INTEGER NOT NULL DEFAULT 0,
    leads_yielded INTEGER NOT NULL DEFAULT 0,
    legal_docs_blocked INTEGER NOT NULL DEFAULT 0,
    error_streak INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    last_run_at TEXT NOT NULL DEFAULT '',
    health_score INTEGER NOT NULL DEFAULT 50,
    PRIMARY KEY (source_type, target)
);
"""

_SELECT_COLS = (
    "source_type, target, runs, fetched_total, leads_yielded, "
    "legal_docs_blocked, error_streak, last_error, last_run_at, health_score"
)

_SELECT_ONE_SQL = (
    "SELECT source_type, target, runs, fetched_total, leads_yielded, "
    "legal_docs_blocked, error_streak, last_error, last_run_at, health_score "
    "FROM source_health WHERE source_type = ? AND target = ?"
)

_SELECT_ALL_SQL = (
    "SELECT source_type, target, runs, fetched_total, leads_yielded, "
    "legal_docs_blocked, error_streak, last_error, last_run_at, health_score "
    "FROM source_health "
    "ORDER BY health_score DESC, leads_yielded DESC, runs DESC LIMIT ?"
)

_SELECT_UNHEALTHY_SQL = (
    "SELECT source_type, target, runs, fetched_total, leads_yielded, "
    "legal_docs_blocked, error_streak, last_error, last_run_at, health_score "
    "FROM source_health "
    "WHERE runs >= ? AND (error_streak >= ? OR health_score <= ?) "
    "ORDER BY health_score ASC, error_streak DESC, runs DESC"
)


@dataclass(slots=True)
class SourceHealthMetrics:
    """Aggregated yield and reliability metrics for a single monitored source."""

    source_type: str
    target: str
    runs: int = 0
    fetched_total: int = 0
    leads_yielded: int = 0
    legal_docs_blocked: int = 0
    error_streak: int = 0
    last_error: str = ""
    last_run_at: str = ""
    health_score: int = 50


def compute_health_score(
    fetched: int,
    yielded: int,
    legal_blocked: int,
    error_streak: int,
) -> int:
    """Compute a deterministic 0..100 health score from yield, HR noise, and error streak."""
    f = max(0, int(fetched))
    y = max(0, int(yielded))
    lb = max(0, int(legal_blocked))
    errs = max(0, int(error_streak))

    score = 50
    if f > 0:
        if y > 0:
            yield_ratio = min(1.0, y / f)
            score += int(round(yield_ratio * 40)) + min(10, y)
        elif f >= 10:
            score -= min(20, f // 5)
    elif y > 0:
        score += 35 + min(15, y)

    noise_denom = max(1, f, lb + y)
    if lb > 0:
        noise_ratio = min(1.0, lb / noise_denom)
        score -= int(round(noise_ratio * 45))
        if lb >= 3 and lb > y * 2:
            score -= 10

    if errs == 1:
        score -= 15
    elif errs == 2:
        score -= 30
    elif errs >= 3:
        score -= 55 + (errs - 3) * 15
        score = min(score, 20)

    return max(0, min(100, score))


def format_health_report_html(metrics: Sequence[SourceHealthMetrics]) -> str:
    """Render an HTML-escaped Telegram summary of source health metrics."""
    if not metrics:
        return "<b>Source Health</b>\n<i>No source metrics recorded yet.</i>"

    lines = ["<b>Source Health Report</b>"]
    for item in metrics:
        if item.health_score >= 60:
            badge = "🟢"
        elif item.health_score > 25:
            badge = "🟡"
        else:
            badge = "🔴"
        src = html.escape(f"{item.source_type}:{item.target}")
        line = (
            f"{badge} <code>{src}</code> — <b>{item.health_score}/100</b> "
            f"(leads {item.leads_yielded}/{item.fetched_total}, runs {item.runs}"
        )
        if item.legal_docs_blocked > 0:
            line += f", hr_blocked {item.legal_docs_blocked}"
        line += ")"
        if item.error_streak > 0 or item.last_error:
            err_txt = html.escape((item.last_error or "error")[:80])
            line += f"\n   ↳ err×{item.error_streak}: <i>{err_txt}</i>"
        lines.append(line)
    return "\n".join(lines)


def _row_to_metrics(row: tuple[object, ...]) -> SourceHealthMetrics:
    return SourceHealthMetrics(
        source_type=str(row[0]),
        target=str(row[1]),
        runs=int(row[2]),
        fetched_total=int(row[3]),
        leads_yielded=int(row[4]),
        legal_docs_blocked=int(row[5]),
        error_streak=int(row[6]),
        last_error=str(row[7] or ""),
        last_run_at=str(row[8] or ""),
        health_score=int(row[9]),
    )


class SourceHealthTracker:
    """SQLite-backed tracker for per-source fetch yield, HR-noise blocks, and errors."""

    def __init__(self, db: sqlite3.Connection | Path | str = ":memory:") -> None:
        if isinstance(db, sqlite3.Connection):
            self._conn = db
            self._owns_conn = False
        else:
            db_str = str(db)
            is_file_backed = db_str != ":memory:" and bool(db_str.strip())
            if is_file_backed:
                Path(db_str).parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(db_str, timeout=10.0)
            self._owns_conn = True
            self._conn.execute("PRAGMA busy_timeout=5000")
            if is_file_backed:
                self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(_CREATE_TABLE_SQL)
        self._conn.commit()

    def record_run(
        self,
        source_type: str,
        target: str,
        *,
        fetched: int = 0,
        yielded: int = 0,
        legal_docs_blocked: int = 0,
        error: str = "",
    ) -> SourceHealthMetrics:
        """Record one fetch/scan run for a source and return updated health metrics."""
        stype = str(source_type or "").strip().lower()
        tgt = str(target or "").strip()
        if not stype or not tgt:
            raise ValueError("source_type and target must be non-empty")

        prev = self.get_metrics(stype, tgt)
        runs = (prev.runs if prev else 0) + 1
        fetched_total = (prev.fetched_total if prev else 0) + max(0, int(fetched))
        leads_yielded = (prev.leads_yielded if prev else 0) + max(0, int(yielded))
        legal_total = (prev.legal_docs_blocked if prev else 0) + max(0, int(legal_docs_blocked))

        err_clean = (error or "").strip()
        if err_clean:
            error_streak = (prev.error_streak if prev else 0) + 1
            last_error = err_clean[:500]
        else:
            error_streak = 0
            last_error = ""

        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        score = compute_health_score(fetched_total, leads_yielded, legal_total, error_streak)

        self._conn.execute(
            """
            INSERT INTO source_health (
                source_type, target, runs, fetched_total, leads_yielded,
                legal_docs_blocked, error_streak, last_error, last_run_at, health_score
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_type, target) DO UPDATE SET
                runs = excluded.runs,
                fetched_total = excluded.fetched_total,
                leads_yielded = excluded.leads_yielded,
                legal_docs_blocked = excluded.legal_docs_blocked,
                error_streak = excluded.error_streak,
                last_error = excluded.last_error,
                last_run_at = excluded.last_run_at,
                health_score = excluded.health_score
            """,
            (
                stype,
                tgt,
                runs,
                fetched_total,
                leads_yielded,
                legal_total,
                error_streak,
                last_error,
                now_iso,
                score,
            ),
        )
        self._conn.commit()
        return SourceHealthMetrics(
            source_type=stype,
            target=tgt,
            runs=runs,
            fetched_total=fetched_total,
            leads_yielded=leads_yielded,
            legal_docs_blocked=legal_total,
            error_streak=error_streak,
            last_error=last_error,
            last_run_at=now_iso,
            health_score=score,
        )

    def get_metrics(self, source_type: str, target: str) -> SourceHealthMetrics | None:
        """Fetch health metrics for a specific source_type and target."""
        stype = str(source_type or "").strip().lower()
        tgt = str(target or "").strip()
        row = self._conn.execute(_SELECT_ONE_SQL, (stype, tgt)).fetchone()
        return _row_to_metrics(row) if row is not None else None

    def list_all(self, limit: int = 100) -> list[SourceHealthMetrics]:
        """List tracked sources ordered by health_score descending."""
        lim = max(1, int(limit))
        rows = self._conn.execute(_SELECT_ALL_SQL, (lim,)).fetchall()
        return [_row_to_metrics(r) for r in rows]

    def find_unhealthy_sources(
        self,
        min_runs: int = 3,
        max_error_streak: int = 3,
        max_health_score: int = 25,
    ) -> list[SourceHealthMetrics]:
        """Identify sources with repeated errors or persistently low health scores."""
        rows = self._conn.execute(
            _SELECT_UNHEALTHY_SQL,
            (max(1, int(min_runs)), max(1, int(max_error_streak)), int(max_health_score)),
        ).fetchall()
        return [_row_to_metrics(r) for r in rows]

    @staticmethod
    def format_health_report_html(metrics: Sequence[SourceHealthMetrics]) -> str:
        """Render an HTML-escaped Telegram summary of source health metrics."""
        return format_health_report_html(metrics)

    def close(self) -> None:
        """Close the SQLite connection if this tracker created it."""
        if self._owns_conn:
            self._conn.close()
