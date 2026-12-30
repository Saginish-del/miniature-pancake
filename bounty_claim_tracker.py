"""SQLite-backed tracker for active no-KYC Crypto, GitHub, Superteam, and TON bounty claims."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import html
import math
from pathlib import Path
import sqlite3
from typing import Any, Sequence

CLAIM_STATUSES: tuple[str, ...] = (
    "watching",
    "building",
    "pr_open",
    "paid",
    "expired",
    "dropped",
)
_VALID_STATUSES: frozenset[str] = frozenset(CLAIM_STATUSES)
_ACTIVE_STATUSES: tuple[str, ...] = ("watching", "building", "pr_open")
_IN_FLIGHT_STATUSES: frozenset[str] = frozenset({"building", "pr_open"})
_UPDATABLE_CLAIM_COLUMNS: frozenset[str] = frozenset(
    {"status", "updated_at", "pr_url", "notes"}
)

_STATUS_BADGES: dict[str, str] = {
    "watching": "WATCHING",
    "building": "BUILDING",
    "pr_open": "PR OPEN",
    "paid": "PAID",
    "expired": "EXPIRED",
    "dropped": "DROPPED",
}


def _utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_iso_utc(raw: str) -> datetime | None:
    """Parse an ISO-8601 timestamp into a timezone-aware UTC datetime."""
    text = (raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_status(status: str) -> str:
    normalized = str(status or "").strip().lower()
    if normalized not in _VALID_STATUSES:
        raise ValueError(
            f"Invalid bounty claim status: {status!r} "
            f"(expected one of {', '.join(CLAIM_STATUSES)})"
        )
    return normalized


def _sanitize_usd(value: Any) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(num) or num < 0.0:
        return 0.0
    return num


@dataclass(slots=True)
class BountyClaim:
    """Tracked bounty claim record."""

    external_id: str
    platform: str
    title: str
    url: str = ""
    reward_token: str = ""
    reward_usd: float = 0.0
    wallet_network: str = ""
    pr_url: str = ""
    deadline_iso: str = ""
    status: str = "watching"
    notes: str = ""
    updated_at: str = ""
    id: int | None = None

    def __post_init__(self) -> None:
        self.external_id = str(self.external_id or "").strip()
        self.platform = str(self.platform or "").strip().lower()
        self.title = str(self.title or "").strip()
        self.url = str(self.url or "").strip()
        self.reward_token = str(self.reward_token or "").strip()
        self.reward_usd = _sanitize_usd(self.reward_usd)
        self.wallet_network = str(self.wallet_network or "").strip()
        self.pr_url = str(self.pr_url or "").strip()
        self.deadline_iso = str(self.deadline_iso or "").strip()
        self.status = _validate_status(self.status)
        self.notes = str(self.notes or "").strip()
        self.updated_at = str(self.updated_at or "").strip()


class BountyClaimStore:
    """SQLite persistence layer for tracking bounty claims and payouts."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path_str = str(db_path)
        self._is_memory = self._db_path_str == ":memory:"
        if not self._is_memory:
            path = Path(self._db_path_str)
            path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(
                str(path), check_same_thread=False, timeout=10.0
            )
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute("PRAGMA journal_mode=WAL;")
        else:
            self._conn = sqlite3.connect(
                ":memory:", check_same_thread=False, timeout=10.0
            )
            self._conn.execute("PRAGMA busy_timeout=5000;")
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._init_schema()

    def __enter__(self) -> BountyClaimStore:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS bounty_claims (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                external_id TEXT NOT NULL UNIQUE,
                platform TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT NOT NULL DEFAULT '',
                reward_token TEXT NOT NULL DEFAULT '',
                reward_usd REAL NOT NULL DEFAULT 0.0,
                wallet_network TEXT NOT NULL DEFAULT '',
                pr_url TEXT NOT NULL DEFAULT '',
                deadline_iso TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'watching',
                notes TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_bounty_claims_status
                ON bounty_claims (status);
            CREATE INDEX IF NOT EXISTS idx_bounty_claims_deadline
                ON bounty_claims (deadline_iso);
            """
        )
        self._conn.commit()

    @staticmethod
    def _row_to_claim(row: sqlite3.Row) -> BountyClaim:
        return BountyClaim(
            id=int(row["id"]),
            external_id=str(row["external_id"]),
            platform=str(row["platform"]),
            title=str(row["title"]),
            url=str(row["url"]),
            reward_token=str(row["reward_token"]),
            reward_usd=float(row["reward_usd"]),
            wallet_network=str(row["wallet_network"]),
            pr_url=str(row["pr_url"]),
            deadline_iso=str(row["deadline_iso"]),
            status=str(row["status"]),
            notes=str(row["notes"]),
            updated_at=str(row["updated_at"]),
        )

    def upsert_claim(self, claim: BountyClaim) -> BountyClaim:
        """Insert or update a bounty claim keyed by external_id."""
        if not claim.external_id:
            raise ValueError("BountyClaim.external_id must not be empty")
        if not claim.platform:
            raise ValueError("BountyClaim.platform must not be empty")
        if not claim.title:
            raise ValueError("BountyClaim.title must not be empty")

        status = _validate_status(claim.status)
        reward_usd = _sanitize_usd(claim.reward_usd)
        updated_at = claim.updated_at or _utc_now_iso()

        self._conn.execute(
            """
            INSERT INTO bounty_claims (
                external_id,
                platform,
                title,
                url,
                reward_token,
                reward_usd,
                wallet_network,
                pr_url,
                deadline_iso,
                status,
                notes,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(external_id) DO UPDATE SET
                platform = excluded.platform,
                title = excluded.title,
                url = CASE WHEN excluded.url != '' THEN excluded.url ELSE bounty_claims.url END,
                reward_token = CASE WHEN excluded.reward_token != '' THEN excluded.reward_token ELSE bounty_claims.reward_token END,
                reward_usd = excluded.reward_usd,
                wallet_network = CASE WHEN excluded.wallet_network != '' THEN excluded.wallet_network ELSE bounty_claims.wallet_network END,
                pr_url = CASE WHEN excluded.pr_url != '' THEN excluded.pr_url ELSE bounty_claims.pr_url END,
                deadline_iso = CASE WHEN excluded.deadline_iso != '' THEN excluded.deadline_iso ELSE bounty_claims.deadline_iso END,
                status = excluded.status,
                notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE bounty_claims.notes END,
                updated_at = excluded.updated_at
            """,
            (
                claim.external_id,
                claim.platform,
                claim.title,
                claim.url,
                claim.reward_token,
                reward_usd,
                claim.wallet_network,
                claim.pr_url,
                claim.deadline_iso,
                status,
                claim.notes,
                updated_at,
            ),
        )
        self._conn.commit()
        row = self._conn.execute(
            "SELECT * FROM bounty_claims WHERE external_id = ?",
            (claim.external_id,),
        ).fetchone()
        assert row is not None
        return self._row_to_claim(row)

    def update_status(
        self,
        claim_id: int,
        status: str,
        *,
        pr_url: str | None = None,
        notes: str | None = None,
    ) -> BountyClaim | None:
        """Update status (and optionally pr_url / notes) for a claim by ID."""
        valid_status = _validate_status(status)
        updates: dict[str, Any] = {
            "status": valid_status,
            "updated_at": _utc_now_iso(),
        }
        if pr_url is not None:
            updates["pr_url"] = str(pr_url).strip()
        if notes is not None:
            updates["notes"] = str(notes).strip()

        assignments: list[str] = []
        params: list[Any] = []
        for col, val in updates.items():
            if col not in _UPDATABLE_CLAIM_COLUMNS:
                raise ValueError(f"Unsupported column for update: {col!r}")
            assignments.append(f"{col} = ?")
            params.append(val)

        params.append(int(claim_id))
        cursor = self._conn.execute(
            f"UPDATE bounty_claims SET {', '.join(assignments)} WHERE id = ?",
            params,
        )
        self._conn.commit()
        if cursor.rowcount == 0:
            return None
        return self.get_claim(int(claim_id))

    def get_claim(self, claim_id: int) -> BountyClaim | None:
        """Fetch a single bounty claim by primary key ID."""
        row = self._conn.execute(
            "SELECT * FROM bounty_claims WHERE id = ?",
            (int(claim_id),),
        ).fetchone()
        return self._row_to_claim(row) if row is not None else None

    def list_claims(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[BountyClaim]:
        """List bounty claims ordered by most recently updated."""
        safe_limit = max(1, int(limit))
        if status is not None:
            valid_status = _validate_status(status)
            rows = self._conn.execute(
                """
                SELECT * FROM bounty_claims
                WHERE status = ?
                ORDER BY updated_at DESC, id DESC
                LIMIT ?
                """,
                (valid_status, safe_limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT * FROM bounty_claims
                ORDER BY updated_at DESC, id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [self._row_to_claim(row) for row in rows]

    def list_expiring_soon(
        self,
        *,
        within_hours: float = 48,
        now_iso: str | None = None,
    ) -> list[BountyClaim]:
        """Return active claims whose deadline falls within the next `within_hours`."""
        if now_iso is not None:
            now_dt = _parse_iso_utc(now_iso)
            if now_dt is None:
                raise ValueError(f"Invalid now_iso timestamp: {now_iso!r}")
        else:
            now_dt = datetime.now(timezone.utc)

        window_end = now_dt + timedelta(hours=max(0.0, float(within_hours)))
        placeholders = ",".join("?" for _ in _ACTIVE_STATUSES)
        rows = self._conn.execute(
            f"""
            SELECT * FROM bounty_claims
            WHERE status IN ({placeholders}) AND deadline_iso != ''
            """,
            _ACTIVE_STATUSES,
        ).fetchall()

        expiring: list[tuple[datetime, BountyClaim]] = []
        for row in rows:
            deadline_dt = _parse_iso_utc(str(row["deadline_iso"]))
            if deadline_dt is None:
                continue
            if now_dt <= deadline_dt <= window_end:
                expiring.append((deadline_dt, self._row_to_claim(row)))

        expiring.sort(key=lambda pair: (pair[0], pair[1].id or 0))
        return [claim for _, claim in expiring]

    def get_earnings_summary(self) -> dict[str, Any]:
        """Compute aggregated paid, in-flight, per-platform, and status counts."""
        rows = self._conn.execute(
            "SELECT platform, reward_usd, status FROM bounty_claims"
        ).fetchall()

        paid_usd = 0.0
        in_flight_usd = 0.0
        counts_by_status: dict[str, int] = {status: 0 for status in CLAIM_STATUSES}
        by_platform: dict[str, dict[str, float | int]] = {}

        for row in rows:
            platform = str(row["platform"])
            usd = _sanitize_usd(row["reward_usd"])
            status = str(row["status"])

            counts_by_status[status] = counts_by_status.get(status, 0) + 1
            entry = by_platform.setdefault(
                platform,
                {"paid_usd": 0.0, "in_flight_usd": 0.0, "count": 0},
            )
            entry["count"] = int(entry["count"]) + 1

            if status == "paid":
                paid_usd += usd
                entry["paid_usd"] = float(entry["paid_usd"]) + usd
            elif status in _IN_FLIGHT_STATUSES:
                in_flight_usd += usd
                entry["in_flight_usd"] = float(entry["in_flight_usd"]) + usd

        for entry in by_platform.values():
            entry["paid_usd"] = round(float(entry["paid_usd"]), 2)
            entry["in_flight_usd"] = round(float(entry["in_flight_usd"]), 2)

        return {
            "paid_usd": round(paid_usd, 2),
            "in_flight_usd": round(in_flight_usd, 2),
            "by_platform": by_platform,
            "counts_by_status": counts_by_status,
        }

    @staticmethod
    def format_claims_html(claims: Sequence[BountyClaim]) -> str:
        """Format bounty claims as Telegram-safe HTML."""
        if not claims:
            return "<i>No bounty claims tracked.</i>"

        blocks: list[str] = []
        for claim in claims:
            badge = _STATUS_BADGES.get(claim.status, claim.status.upper())
            title_escaped = html.escape(claim.title)
            if claim.url:
                url_escaped = html.escape(claim.url, quote=True)
                title_html = f'<a href="{url_escaped}">{title_escaped}</a>'
            else:
                title_html = f"<b>{title_escaped}</b>"

            reward_parts: list[str] = []
            if claim.reward_usd > 0:
                reward_parts.append(f"${claim.reward_usd:,.2f}")
            if claim.reward_token:
                reward_parts.append(html.escape(claim.reward_token))
            reward_str = " ".join(reward_parts) if reward_parts else "unspecified"

            id_prefix = f"#{claim.id} " if claim.id is not None else ""
            lines = [
                f"{id_prefix}[<b>{html.escape(badge)}</b>] {title_html}",
                f"Platform: <code>{html.escape(claim.platform)}</code> | Reward: <b>{reward_str}</b>",
            ]

            meta_parts: list[str] = []
            if claim.wallet_network:
                meta_parts.append(f"Network: {html.escape(claim.wallet_network)}")
            if claim.deadline_iso:
                meta_parts.append(f"Deadline: {html.escape(claim.deadline_iso)}")
            if meta_parts:
                lines.append(" | ".join(meta_parts))

            if claim.pr_url:
                pr_escaped = html.escape(claim.pr_url, quote=True)
                lines.append(f'PR: <a href="{pr_escaped}">{pr_escaped}</a>')

            if claim.notes:
                lines.append(f"Notes: {html.escape(claim.notes)}")

            blocks.append("\n".join(lines))

        return "\n\n".join(blocks)

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self._conn.close()
