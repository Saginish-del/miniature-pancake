"""SQLite storage implementation for multi-source leads, channels, sources, and dedup."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from typing import Sequence

from contracts import (
    DEFAULT_CONTENT_DEDUP_HOURS,
    DEFAULT_DB_PATH,
    DiscoveredChannel,
    ExternalSource,
    Lead,
    LeadStatus,
    SOURCE_TELEGRAM,
    STATUS_APPLIED,
    STATUS_NEW,
    STATUS_SKIPPED,
    SourceType,
    StorageStats,
    VALID_SOURCES,
    VALID_STATUSES,
    compute_token_jaccard,
    normalize_author,
    normalize_chat_id,
    normalize_source_target,
)

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL,
    message_id INTEGER NOT NULL,
    chat_title TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    msg_link TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    sender_username TEXT,
    sender_id INTEGER,
    contact TEXT NOT NULL DEFAULT 'не указан',
    budget TEXT NOT NULL DEFAULT 'не указан',
    stack_json TEXT NOT NULL DEFAULT '[]',
    relevance_score INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'new',
    draft_reply TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    is_kzt_payment INTEGER NOT NULL DEFAULT 0,
    source_type TEXT NOT NULL DEFAULT 'telegram',
    source_key TEXT NOT NULL DEFAULT '',
    external_id TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    is_crypto_payment INTEGER NOT NULL DEFAULT 0,
    payment_methods_json TEXT NOT NULL DEFAULT '[]',
    budget_usd REAL,
    language TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(chat_id, message_id)
);
"""

_CREATE_STATUS_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_leads_status ON leads (status);
"""

_CREATE_SOURCE_TYPE_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_leads_source_type ON leads (source_type);
"""

_CREATE_SOURCE_EXT_ID_INDEX_SQL = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_leads_source_ext_id
ON leads (source_type, external_id)
WHERE external_id != '';
"""

_CREATE_CHANNELS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS channels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    url TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    subscribers INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    is_validated INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    discovered_at TEXT NOT NULL,
    last_checked_at TEXT NOT NULL DEFAULT ''
);
"""

_CREATE_CHANNELS_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_channels_active ON channels (is_active);
"""

_CREATE_CONTENT_HASHES_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS content_hashes (
    content_hash TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL DEFAULT '',
    message_id INTEGER NOT NULL DEFAULT 0,
    author TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""

_CREATE_CONTENT_HASHES_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_content_hashes_created_at ON content_hashes (created_at);
"""

_CREATE_CONTENT_HASHES_AUTHOR_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_content_hashes_author ON content_hashes (author, created_at);
"""

_CREATE_SOURCES_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type TEXT NOT NULL,
    target TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    last_checked_at TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    UNIQUE(source_type, target)
);
"""

_CREATE_SOURCES_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_sources_type_active ON sources (source_type, is_active);
"""

_CREATE_MUTED_AUTHORS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS muted_authors (
    author TEXT PRIMARY KEY,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""

_CREATE_SETTINGS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

_LEADS_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("title", "TEXT NOT NULL DEFAULT ''"),
    ("category", "TEXT NOT NULL DEFAULT ''"),
    ("reason", "TEXT NOT NULL DEFAULT ''"),
    ("is_kzt_payment", "INTEGER NOT NULL DEFAULT 0"),
    ("source_type", "TEXT NOT NULL DEFAULT 'telegram'"),
    ("source_key", "TEXT NOT NULL DEFAULT ''"),
    ("external_id", "TEXT NOT NULL DEFAULT ''"),
    ("author", "TEXT NOT NULL DEFAULT ''"),
    ("is_crypto_payment", "INTEGER NOT NULL DEFAULT 0"),
    ("payment_methods_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("budget_usd", "REAL"),
    ("language", "TEXT NOT NULL DEFAULT ''"),
)

_CONTENT_HASHES_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("chat_id", "TEXT NOT NULL DEFAULT ''"),
    ("message_id", "INTEGER NOT NULL DEFAULT 0"),
    ("author", "TEXT NOT NULL DEFAULT ''"),
    ("fingerprint", "TEXT NOT NULL DEFAULT ''"),
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now().isoformat()


def _parse_iso_utc(raw: str) -> datetime | None:
    if not raw:
        return None
    normalized = raw.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_status(status: str) -> None:
    if status not in VALID_STATUSES:
        raise ValueError(
            f"Invalid status: {status!r} (expected one of {sorted(VALID_STATUSES)})"
        )


def _validate_source_type(source_type: str) -> str:
    stype = str(source_type or "").strip().lower()
    if stype not in VALID_SOURCES:
        raise ValueError(
            f"Invalid source_type: {source_type!r} (expected one of {sorted(VALID_SOURCES)})"
        )
    return stype


def _parse_str_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if isinstance(data, list):
        return [str(item) for item in data]
    return []


def _row_to_lead(row: sqlite3.Row) -> Lead:
    raw_source = str(row["source_type"] or SOURCE_TELEGRAM).strip().lower()
    source_type: SourceType = raw_source if raw_source in VALID_SOURCES else SOURCE_TELEGRAM  # type: ignore[assignment]
    raw_budget_usd = row["budget_usd"]
    budget_usd = float(raw_budget_usd) if raw_budget_usd is not None else None
    return Lead(
        id=int(row["id"]),
        chat_id=str(row["chat_id"]),
        message_id=int(row["message_id"]),
        chat_title=str(row["chat_title"] or ""),
        text=str(row["text"]),
        msg_link=str(row["msg_link"] or ""),
        published_at=str(row["published_at"] or ""),
        sender_username=row["sender_username"],
        sender_id=int(row["sender_id"]) if row["sender_id"] is not None else None,
        contact=str(row["contact"] or "не указан"),
        budget=str(row["budget"] or "не указан"),
        stack=_parse_str_list(row["stack_json"]),
        relevance_score=int(row["relevance_score"]),
        status=row["status"],
        draft_reply=str(row["draft_reply"] or ""),
        title=str(row["title"] or ""),
        category=str(row["category"] or ""),
        reason=str(row["reason"] or ""),
        is_kzt_payment=bool(row["is_kzt_payment"]),
        created_at=str(row["created_at"] or ""),
        source_type=source_type,
        source_key=str(row["source_key"] or ""),
        external_id=str(row["external_id"] or ""),
        author=str(row["author"] or ""),
        is_crypto_payment=bool(row["is_crypto_payment"]),
        payment_methods=_parse_str_list(row["payment_methods_json"]),
        budget_usd=budget_usd,
        language=str(row["language"] or ""),
    )


def _row_to_channel(row: sqlite3.Row) -> DiscoveredChannel:
    return DiscoveredChannel(
        id=int(row["id"]),
        username=str(row["username"]),
        url=str(row["url"] or ""),
        title=str(row["title"] or ""),
        source=str(row["source"] or "manual"),
        subscribers=int(row["subscribers"] or 0),
        is_active=bool(row["is_active"]),
        is_validated=bool(row["is_validated"]),
        notes=str(row["notes"] or ""),
        discovered_at=str(row["discovered_at"] or ""),
        last_checked_at=str(row["last_checked_at"] or ""),
    )


def _row_to_source(row: sqlite3.Row) -> ExternalSource:
    return ExternalSource(
        id=int(row["id"]),
        source_type=row["source_type"],
        target=str(row["target"]),
        label=str(row["label"] or ""),
        is_active=bool(row["is_active"]),
        notes=str(row["notes"] or ""),
        created_at=str(row["created_at"] or ""),
        last_checked_at=str(row["last_checked_at"] or ""),
        last_error=str(row["last_error"] or ""),
    )


class LeadStorage:
    """SQLite-backed repository for leads, channels, external sources, dedup, and settings."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        if isinstance(db_path, str) and db_path == ":memory:":
            target: str = ":memory:"
            self.db_path: Path | str = target
        else:
            resolved = Path(db_path)
            resolved.parent.mkdir(parents=True, exist_ok=True)
            target = str(resolved)
            self.db_path = resolved

        self._conn: sqlite3.Connection = sqlite3.connect(
            target,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout=5000")
        if target != ":memory:":
            try:
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
            except sqlite3.Error:
                pass
        self.init_db()

    def init_db(self) -> None:
        """Create tables/indexes if missing and apply safe schema migrations."""
        with self._conn:
            self._conn.execute(_CREATE_TABLE_SQL)
            self._migrate_table_columns("leads", _LEADS_MIGRATION_COLUMNS)
            self._conn.execute(_CREATE_STATUS_INDEX_SQL)
            self._conn.execute(_CREATE_SOURCE_TYPE_INDEX_SQL)
            self._conn.execute(_CREATE_SOURCE_EXT_ID_INDEX_SQL)

            self._conn.execute(_CREATE_CHANNELS_TABLE_SQL)
            self._conn.execute(_CREATE_CHANNELS_INDEX_SQL)

            self._conn.execute(_CREATE_CONTENT_HASHES_TABLE_SQL)
            self._migrate_table_columns("content_hashes", _CONTENT_HASHES_MIGRATION_COLUMNS)
            self._conn.execute(_CREATE_CONTENT_HASHES_INDEX_SQL)
            self._conn.execute(_CREATE_CONTENT_HASHES_AUTHOR_INDEX_SQL)

            self._conn.execute(_CREATE_SOURCES_TABLE_SQL)
            self._conn.execute(_CREATE_SOURCES_INDEX_SQL)
            self._conn.execute(_CREATE_MUTED_AUTHORS_TABLE_SQL)
            self._conn.execute(_CREATE_SETTINGS_TABLE_SQL)

    def _migrate_table_columns(
        self,
        table_name: str,
        columns: Sequence[tuple[str, str]],
    ) -> None:
        rows = self._conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        existing_cols = {str(row["name"]) for row in rows}
        for col_name, col_def in columns:
            if col_name not in existing_cols:
                self._conn.execute(
                    f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}"
                )

    def save_lead(self, lead: Lead) -> tuple[Lead, bool]:
        """Insert a new lead or return the existing duplicate row."""
        chat_id = normalize_chat_id(lead.chat_id)
        message_id = int(lead.message_id)
        _validate_status(lead.status)
        source_type = _validate_source_type(lead.source_type)
        source_key = (lead.source_key or chat_id).strip()
        external_id = (lead.external_id or "").strip()
        author = (lead.author or "").strip()
        created_at = lead.created_at or _utc_now_iso()
        stack_json = json.dumps(lead.stack, ensure_ascii=False)
        payment_methods_json = json.dumps(lead.payment_methods, ensure_ascii=False)
        budget_usd = float(lead.budget_usd) if lead.budget_usd is not None else None
        language = (lead.language or "").strip()

        with self._conn:
            cursor = self._conn.execute(
                """
                INSERT OR IGNORE INTO leads (
                    chat_id,
                    message_id,
                    chat_title,
                    text,
                    msg_link,
                    published_at,
                    sender_username,
                    sender_id,
                    contact,
                    budget,
                    stack_json,
                    relevance_score,
                    status,
                    draft_reply,
                    title,
                    category,
                    reason,
                    is_kzt_payment,
                    source_type,
                    source_key,
                    external_id,
                    author,
                    is_crypto_payment,
                    payment_methods_json,
                    budget_usd,
                    language,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chat_id,
                    message_id,
                    lead.chat_title,
                    lead.text,
                    lead.msg_link,
                    lead.published_at,
                    lead.sender_username,
                    lead.sender_id,
                    lead.contact,
                    lead.budget,
                    stack_json,
                    int(lead.relevance_score),
                    lead.status,
                    lead.draft_reply,
                    lead.title,
                    lead.category,
                    lead.reason,
                    int(lead.is_kzt_payment),
                    source_type,
                    source_key,
                    external_id,
                    author,
                    int(lead.is_crypto_payment),
                    payment_methods_json,
                    budget_usd,
                    language,
                    created_at,
                ),
            )

        if cursor.rowcount == 1:
            lead.chat_id = chat_id
            lead.message_id = message_id
            lead.source_type = source_type  # type: ignore[assignment]
            lead.source_key = source_key
            lead.external_id = external_id
            lead.author = author
            lead.language = language
            lead.id = int(cursor.lastrowid) if cursor.lastrowid is not None else None
            lead.created_at = created_at
            return lead, True

        existing = self.get_lead_by_message(chat_id, message_id)
        if existing is None and external_id:
            existing = self.get_lead_by_external_id(source_type, external_id)  # type: ignore[arg-type]
        if existing is None:
            raise RuntimeError(
                f"Failed to fetch duplicate lead for ({chat_id!r}, {message_id}) / ({source_type!r}, {external_id!r})"
            )
        return existing, False

    def save_leads(self, leads: Sequence[Lead]) -> list[Lead]:
        """Save multiple leads and return only the newly inserted ones."""
        inserted: list[Lead] = []
        for lead in leads:
            saved, is_new = self.save_lead(lead)
            if is_new:
                inserted.append(saved)
        return inserted

    def get_lead(self, lead_id: int) -> Lead | None:
        """Fetch a lead by primary key id."""
        row = self._conn.execute(
            "SELECT * FROM leads WHERE id = ?",
            (int(lead_id),),
        ).fetchone()
        return _row_to_lead(row) if row is not None else None

    def get_lead_by_message(self, chat_id: str | int, message_id: int) -> Lead | None:
        """Fetch a lead by normalized (chat_id, message_id)."""
        norm_chat_id = normalize_chat_id(chat_id)
        row = self._conn.execute(
            "SELECT * FROM leads WHERE chat_id = ? AND message_id = ?",
            (norm_chat_id, int(message_id)),
        ).fetchone()
        return _row_to_lead(row) if row is not None else None

    def get_lead_by_external_id(self, source_type: SourceType, external_id: str) -> Lead | None:
        """Fetch a lead by (source_type, external_id)."""
        cleaned_ext = (external_id or "").strip()
        if not cleaned_ext:
            return None
        stype = _validate_source_type(source_type)
        row = self._conn.execute(
            "SELECT * FROM leads WHERE source_type = ? AND external_id = ?",
            (stype, cleaned_ext),
        ).fetchone()
        return _row_to_lead(row) if row is not None else None

    def update_status(self, lead_id: int, status: LeadStatus) -> bool:
        """Update a lead's workflow status."""
        _validate_status(status)
        with self._conn:
            cursor = self._conn.execute(
                "UPDATE leads SET status = ? WHERE id = ?",
                (status, int(lead_id)),
            )
        return cursor.rowcount > 0

    def save_draft_reply(self, lead_id: int, draft_reply: str) -> bool:
        """Store generated draft reply text for a lead."""
        with self._conn:
            cursor = self._conn.execute(
                "UPDATE leads SET draft_reply = ? WHERE id = ?",
                (draft_reply, int(lead_id)),
            )
        return cursor.rowcount > 0

    def list_leads(
        self,
        status: LeadStatus | None = None,
        limit: int = 50,
        *,
        source_type: SourceType | None = None,
        crypto_only: bool = False,
    ) -> list[Lead]:
        """List leads ordered newest-first, optionally filtered by status, source_type, or crypto."""
        lim = max(0, int(limit))
        clauses: list[str] = []
        params: list[object] = []
        if status is not None:
            _validate_status(status)
            clauses.append("status = ?")
            params.append(status)
        if source_type is not None:
            stype = _validate_source_type(source_type)
            clauses.append("source_type = ?")
            params.append(stype)
        if crypto_only:
            clauses.append("is_crypto_payment = 1")
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(lim)
        rows = self._conn.execute(
            f"SELECT * FROM leads{where_sql} ORDER BY id DESC LIMIT ?",
            tuple(params),
        ).fetchall()
        return [_row_to_lead(row) for row in rows]

    def search_leads(
        self,
        query: str,
        *,
        limit: int = 10,
        crypto_or_kzt_only: bool = False,
    ) -> list[Lead]:
        """Case-insensitive parameterized search across title, text, stack, budget, and source."""
        cleaned = (query or "").strip()
        if not cleaned:
            return []
        lim = max(1, min(100, int(limit)))
        escaped = cleaned.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like_pattern = f"%{escaped}%"
        extra = " AND (is_crypto_payment = 1 OR is_kzt_payment = 1)" if crypto_or_kzt_only else ""
        rows = self._conn.execute(
            f"""
            SELECT * FROM leads
            WHERE (
                title LIKE ? ESCAPE '\\'
                OR text LIKE ? ESCAPE '\\'
                OR stack_json LIKE ? ESCAPE '\\'
                OR budget LIKE ? ESCAPE '\\'
                OR source_key LIKE ? ESCAPE '\\'
            ){extra}
            ORDER BY is_kzt_payment DESC, is_crypto_payment DESC, relevance_score DESC, id DESC
            LIMIT ?
            """,
            (like_pattern, like_pattern, like_pattern, like_pattern, like_pattern, lim),
        ).fetchall()
        return [_row_to_lead(row) for row in rows]

    def list_recent_top_leads(
        self,
        *,
        hours: int = 24,
        limit: int = 10,
        status: LeadStatus | None = None,
    ) -> list[Lead]:
        """Return top recent leads from the last `hours` prioritized by KZT -> Crypto -> score."""
        cutoff_iso = (_utc_now() - timedelta(hours=max(1, int(hours)))).isoformat()
        lim = max(1, min(100, int(limit)))
        clauses = ["created_at >= ?"]
        params: list[object] = [cutoff_iso]
        if status is not None:
            _validate_status(status)
            clauses.append("status = ?")
            params.append(status)
        params.append(lim)
        where_sql = " AND ".join(clauses)
        rows = self._conn.execute(
            f"""
            SELECT * FROM leads
            WHERE {where_sql}
            ORDER BY is_kzt_payment DESC, is_crypto_payment DESC, relevance_score DESC, id DESC
            LIMIT ?
            """,
            tuple(params),
        ).fetchall()
        return [_row_to_lead(row) for row in rows]

    def get_stats(self) -> StorageStats:
        """Return aggregated lead counts by status, source type, and payment type."""
        status_rows = self._conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM leads GROUP BY status"
        ).fetchall()
        counts: dict[str, int] = {str(row["status"]): int(row["cnt"]) for row in status_rows}

        source_rows = self._conn.execute(
            "SELECT source_type, COUNT(*) AS cnt FROM leads GROUP BY source_type"
        ).fetchall()
        by_source: dict[str, int] = {
            str(row["source_type"] or SOURCE_TELEGRAM): int(row["cnt"])
            for row in source_rows
        }

        pay_row = self._conn.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN is_crypto_payment = 1 THEN 1 ELSE 0 END), 0) AS crypto_cnt,
                COALESCE(SUM(CASE WHEN is_kzt_payment = 1 THEN 1 ELSE 0 END), 0) AS kzt_cnt
            FROM leads
            """
        ).fetchone()
        crypto_leads = int(pay_row["crypto_cnt"]) if pay_row is not None else 0
        kzt_leads = int(pay_row["kzt_cnt"]) if pay_row is not None else 0

        return StorageStats(
            total=sum(counts.values()),
            new=counts.get(STATUS_NEW, 0),
            applied=counts.get(STATUS_APPLIED, 0),
            skipped=counts.get(STATUS_SKIPPED, 0),
            by_source=by_source,
            crypto_leads=crypto_leads,
            kzt_leads=kzt_leads,
        )

    def save_channel(self, channel: DiscoveredChannel) -> tuple[DiscoveredChannel, bool]:
        """Insert a new channel or return the existing duplicate row."""
        username = normalize_chat_id(channel.username)
        if not username:
            raise ValueError("Channel username cannot be empty")
        url = channel.url.strip() or f"https://t.me/{username}"
        discovered_at = channel.discovered_at.strip() or _utc_now_iso()
        is_active = 1 if channel.is_active else 0
        is_validated = 1 if channel.is_validated else 0
        subscribers = int(channel.subscribers or 0)
        title = channel.title or ""
        source = channel.source or "manual"
        notes = channel.notes or ""

        with self._conn:
            cursor = self._conn.execute(
                """
                INSERT OR IGNORE INTO channels (
                    username,
                    url,
                    title,
                    source,
                    subscribers,
                    is_active,
                    is_validated,
                    notes,
                    discovered_at,
                    last_checked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    username,
                    url,
                    title,
                    source,
                    subscribers,
                    is_active,
                    is_validated,
                    notes,
                    discovered_at,
                    channel.last_checked_at,
                ),
            )

        if cursor.rowcount == 1:
            channel.username = username
            channel.url = url
            channel.discovered_at = discovered_at
            channel.id = int(cursor.lastrowid) if cursor.lastrowid is not None else None
            return channel, True

        existing = self.get_channel(username)
        if existing is None:
            raise RuntimeError(f"Failed to fetch duplicate channel for {username!r}")
        return existing, False

    def save_channels(self, channels: Sequence[DiscoveredChannel]) -> list[DiscoveredChannel]:
        """Save multiple channels and return only the newly inserted ones."""
        inserted: list[DiscoveredChannel] = []
        for ch in channels:
            if not normalize_chat_id(ch.username):
                continue
            saved, is_new = self.save_channel(ch)
            if is_new:
                inserted.append(saved)
        return inserted

    def get_channel(self, username: str) -> DiscoveredChannel | None:
        """Fetch a channel by normalized username."""
        norm_username = normalize_chat_id(username)
        if not norm_username:
            return None
        row = self._conn.execute(
            "SELECT * FROM channels WHERE username = ?",
            (norm_username,),
        ).fetchone()
        return _row_to_channel(row) if row is not None else None

    def list_channels(self, active_only: bool = True, limit: int = 200) -> list[DiscoveredChannel]:
        """List channels ordered newest-first, optionally filtered by active status."""
        lim = max(0, int(limit))
        if active_only:
            rows = self._conn.execute(
                "SELECT * FROM channels WHERE is_active = 1 ORDER BY id DESC LIMIT ?",
                (lim,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM channels ORDER BY id DESC LIMIT ?",
                (lim,),
            ).fetchall()
        return [_row_to_channel(row) for row in rows]

    def set_channel_active(self, username: str, is_active: bool) -> bool:
        """Update channel active status and last_checked_at timestamp."""
        norm_username = normalize_chat_id(username)
        if not norm_username:
            return False
        active_val = 1 if is_active else 0
        now = _utc_now_iso()
        with self._conn:
            cursor = self._conn.execute(
                "UPDATE channels SET is_active = ?, last_checked_at = ? WHERE username = ?",
                (active_val, now, norm_username),
            )
        return cursor.rowcount > 0

    def delete_channel(self, username: str) -> bool:
        """Delete a channel by normalized username."""
        norm_username = normalize_chat_id(username)
        if not norm_username:
            return False
        with self._conn:
            cursor = self._conn.execute(
                "DELETE FROM channels WHERE username = ?",
                (norm_username,),
            )
        return cursor.rowcount > 0

    def count_channels(self, active_only: bool = False) -> int:
        """Return total count of channels, optionally filtering by active status."""
        if active_only:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM channels WHERE is_active = 1"
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM channels"
            ).fetchone()
        return int(row["cnt"]) if row is not None else 0

    def has_recent_content_hash(
        self,
        content_hash: str,
        *,
        within_hours: int = DEFAULT_CONTENT_DEDUP_HOURS,
    ) -> bool:
        """Return True if content_hash was recorded within the last `within_hours` hours."""
        cleaned = (content_hash or "").strip()
        if not cleaned:
            return False
        hours = max(0, int(within_hours))
        if hours == 0:
            return False
        row = self._conn.execute(
            "SELECT created_at FROM content_hashes WHERE content_hash = ?",
            (cleaned,),
        ).fetchone()
        if row is None:
            return False
        recorded_at = _parse_iso_utc(str(row["created_at"] or ""))
        if recorded_at is None:
            return False
        cutoff = _utc_now() - timedelta(hours=hours)
        return recorded_at >= cutoff

    def record_content_hash(
        self,
        content_hash: str,
        *,
        chat_id: str = "",
        message_id: int = 0,
        author: str = "",
        fingerprint: str = "",
    ) -> bool:
        """Insert or refresh a content hash timestamp. Returns True if newly inserted, False if updated."""
        cleaned = (content_hash or "").strip()
        if not cleaned:
            return False
        norm_chat_id = normalize_chat_id(chat_id) if chat_id else ""
        msg_id = int(message_id)
        norm_author = normalize_author(author) if author else ""
        fp = (fingerprint or "").strip()
        now_iso = _utc_now_iso()

        with self._conn:
            cursor = self._conn.execute(
                """
                INSERT OR IGNORE INTO content_hashes (
                    content_hash,
                    chat_id,
                    message_id,
                    author,
                    fingerprint,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (cleaned, norm_chat_id, msg_id, norm_author, fp, now_iso),
            )
            if cursor.rowcount == 1:
                return True
            self._conn.execute(
                """
                UPDATE content_hashes
                SET
                    chat_id = ?,
                    message_id = ?,
                    author = CASE WHEN ? != '' THEN ? ELSE author END,
                    fingerprint = CASE WHEN ? != '' THEN ? ELSE fingerprint END,
                    created_at = ?
                WHERE content_hash = ?
                """,
                (norm_chat_id, msg_id, norm_author, norm_author, fp, fp, now_iso, cleaned),
            )
            return False

    def find_similar_content_hash(
        self,
        *,
        content_hash: str = "",
        body_hash: str = "",
        author: str = "",
        fingerprint: str = "",
        within_hours: int = DEFAULT_CONTENT_DEDUP_HOURS,
        author_similarity_threshold: float = 0.50,
        global_similarity_threshold: float = 0.78,
    ) -> bool:
        """Check exact hash matches and author/global Jaccard near-duplicates within window."""
        hours = max(0, int(within_hours))
        if hours == 0:
            return False

        if content_hash and self.has_recent_content_hash(content_hash, within_hours=hours):
            return True
        if body_hash and body_hash != content_hash and self.has_recent_content_hash(body_hash, within_hours=hours):
            return True

        fp = (fingerprint or "").strip()
        if not fp:
            return False
        fp_token_count = len(fp.split())
        cutoff = _utc_now() - timedelta(hours=hours)
        cutoff_iso = cutoff.isoformat()

        norm_author = normalize_author(author) if author else ""
        if norm_author and fp_token_count >= 4:
            rows = self._conn.execute(
                """
                SELECT fingerprint, created_at FROM content_hashes
                WHERE author = ? AND created_at >= ? AND fingerprint != ''
                ORDER BY created_at DESC
                LIMIT 200
                """,
                (norm_author, cutoff_iso),
            ).fetchall()
            for row in rows:
                recorded_at = _parse_iso_utc(str(row["created_at"] or ""))
                if recorded_at is None or recorded_at < cutoff:
                    continue
                if compute_token_jaccard(fp, str(row["fingerprint"])) >= author_similarity_threshold:
                    return True

        if fp_token_count >= 6:
            rows = self._conn.execute(
                """
                SELECT fingerprint, created_at FROM content_hashes
                WHERE created_at >= ? AND fingerprint != ''
                ORDER BY created_at DESC
                LIMIT 2000
                """,
                (cutoff_iso,),
            ).fetchall()
            for row in rows:
                recorded_at = _parse_iso_utc(str(row["created_at"] or ""))
                if recorded_at is None or recorded_at < cutoff:
                    continue
                if compute_token_jaccard(fp, str(row["fingerprint"])) >= global_similarity_threshold:
                    return True

        return False

    def prune_content_hashes(
        self,
        *,
        older_than_hours: int = DEFAULT_CONTENT_DEDUP_HOURS,
    ) -> int:
        """Delete content hashes older than `older_than_hours` and return deleted row count."""
        hours = max(0, int(older_than_hours))
        cutoff_iso = (_utc_now() - timedelta(hours=hours)).isoformat()
        with self._conn:
            cursor = self._conn.execute(
                "DELETE FROM content_hashes WHERE created_at < ?",
                (cutoff_iso,),
            )
        return int(cursor.rowcount)

    # --- External sources management ---

    def save_source(self, source: ExternalSource) -> tuple[ExternalSource, bool]:
        """Insert a new external source or return the existing duplicate row."""
        stype = _validate_source_type(source.source_type)
        target = normalize_source_target(stype, source.target)
        if not target:
            raise ValueError(f"Invalid or empty target for source_type={stype!r}: {source.target!r}")
        label = (source.label or "").strip()
        if not label:
            normalized_obj = ExternalSource(source_type=stype, target=target)  # type: ignore[arg-type]
            label = normalized_obj.label
        is_active = 1 if source.is_active else 0
        notes = source.notes or ""
        created_at = source.created_at.strip() or _utc_now_iso()
        last_checked_at = source.last_checked_at or ""
        last_error = source.last_error or ""

        with self._conn:
            cursor = self._conn.execute(
                """
                INSERT OR IGNORE INTO sources (
                    source_type,
                    target,
                    label,
                    is_active,
                    notes,
                    created_at,
                    last_checked_at,
                    last_error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (stype, target, label, is_active, notes, created_at, last_checked_at, last_error),
            )

        if cursor.rowcount == 1:
            source.source_type = stype  # type: ignore[assignment]
            source.target = target
            source.label = label
            source.created_at = created_at
            source.id = int(cursor.lastrowid) if cursor.lastrowid is not None else None
            return source, True

        existing = self.get_source(stype, target)  # type: ignore[arg-type]
        if existing is None:
            raise RuntimeError(f"Failed to fetch duplicate source for ({stype!r}, {target!r})")
        return existing, False

    def get_source(self, source_type: SourceType, target: str) -> ExternalSource | None:
        """Fetch an external source by normalized (source_type, target)."""
        stype = _validate_source_type(source_type)
        norm_target = normalize_source_target(stype, target)
        if not norm_target:
            return None
        row = self._conn.execute(
            "SELECT * FROM sources WHERE source_type = ? AND target = ?",
            (stype, norm_target),
        ).fetchone()
        return _row_to_source(row) if row is not None else None

    def get_source_by_id(self, source_id: int) -> ExternalSource | None:
        """Fetch an external source by primary key id."""
        row = self._conn.execute(
            "SELECT * FROM sources WHERE id = ?",
            (int(source_id),),
        ).fetchone()
        return _row_to_source(row) if row is not None else None

    def list_sources(
        self,
        *,
        source_type: SourceType | None = None,
        active_only: bool = False,
        limit: int = 200,
    ) -> list[ExternalSource]:
        """List external sources ordered newest-first with optional filters."""
        lim = max(0, int(limit))
        clauses: list[str] = []
        params: list[object] = []
        if source_type is not None:
            stype = _validate_source_type(source_type)
            clauses.append("source_type = ?")
            params.append(stype)
        if active_only:
            clauses.append("is_active = 1")
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(lim)
        rows = self._conn.execute(
            f"SELECT * FROM sources{where_sql} ORDER BY id DESC LIMIT ?",
            tuple(params),
        ).fetchall()
        return [_row_to_source(row) for row in rows]

    def set_source_active(self, source_id: int, is_active: bool) -> bool:
        """Enable or disable an external source by id."""
        active_val = 1 if is_active else 0
        with self._conn:
            cursor = self._conn.execute(
                "UPDATE sources SET is_active = ? WHERE id = ?",
                (active_val, int(source_id)),
            )
        return cursor.rowcount > 0

    def update_source_check_status(
        self,
        source_type: SourceType,
        target: str,
        *,
        error: str = "",
    ) -> bool:
        """Record the last check timestamp and error string for an external source."""
        stype = _validate_source_type(source_type)
        norm_target = normalize_source_target(stype, target)
        if not norm_target:
            return False
        now_iso = _utc_now_iso()
        with self._conn:
            cursor = self._conn.execute(
                """
                UPDATE sources
                SET last_checked_at = ?, last_error = ?
                WHERE source_type = ? AND target = ?
                """,
                (now_iso, error or "", stype, norm_target),
            )
        return cursor.rowcount > 0

    def delete_source(self, source_id: int) -> bool:
        """Delete an external source by id."""
        with self._conn:
            cursor = self._conn.execute(
                "DELETE FROM sources WHERE id = ?",
                (int(source_id),),
            )
        return cursor.rowcount > 0

    def count_sources(
        self,
        *,
        source_type: SourceType | None = None,
        active_only: bool = False,
    ) -> int:
        """Return total count of external sources matching optional filters."""
        clauses: list[str] = []
        params: list[object] = []
        if source_type is not None:
            stype = _validate_source_type(source_type)
            clauses.append("source_type = ?")
            params.append(stype)
        if active_only:
            clauses.append("is_active = 1")
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        row = self._conn.execute(
            f"SELECT COUNT(*) AS cnt FROM sources{where_sql}",
            tuple(params),
        ).fetchone()
        return int(row["cnt"]) if row is not None else 0

    # --- Muted authors blacklist ---

    def mute_author(self, author: str, *, reason: str = "") -> bool:
        """Add or update an author in the muted_authors blacklist."""
        norm = normalize_author(author)
        if not norm:
            return False
        now_iso = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO muted_authors (author, reason, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(author) DO UPDATE SET
                    reason = excluded.reason,
                    created_at = excluded.created_at
                """,
                (norm, reason or "", now_iso),
            )
        return True

    def unmute_author(self, author: str) -> bool:
        """Remove an author from the muted_authors blacklist."""
        norm = normalize_author(author)
        if not norm:
            return False
        with self._conn:
            cursor = self._conn.execute(
                "DELETE FROM muted_authors WHERE author = ?",
                (norm,),
            )
        return cursor.rowcount > 0

    def is_author_muted(self, author: str, *, source_type: SourceType | str = "") -> bool:
        """Check whether either 'source:author' or bare 'author' is muted."""
        if not author:
            return False
        candidates: list[str] = []
        seen: set[str] = set()

        def _add(val: str) -> None:
            if val and val not in seen:
                seen.add(val)
                candidates.append(val)

        norm_with_source = normalize_author(author, source_type=source_type) if source_type else ""
        _add(norm_with_source)
        norm_plain = normalize_author(author)
        _add(norm_plain)
        if ":" in norm_with_source:
            _add(norm_with_source.split(":", 1)[1])
        if ":" in norm_plain:
            _add(norm_plain.split(":", 1)[1])

        if not candidates:
            return False
        placeholders = ", ".join("?" for _ in candidates)
        row = self._conn.execute(
            f"SELECT 1 FROM muted_authors WHERE author IN ({placeholders}) LIMIT 1",
            tuple(candidates),
        ).fetchone()
        return row is not None

    def list_muted_authors(self, limit: int = 100) -> list[str]:
        """List muted author keys ordered newest-first."""
        lim = max(0, int(limit))
        rows = self._conn.execute(
            "SELECT author FROM muted_authors ORDER BY created_at DESC, author ASC LIMIT ?",
            (lim,),
        ).fetchall()
        return [str(row["author"]) for row in rows]

    # --- Persistent runtime bot settings ---

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        """Read a persistent setting value or return `default` if absent."""
        cleaned = (key or "").strip()
        if not cleaned:
            return default
        row = self._conn.execute(
            "SELECT value FROM settings WHERE key = ?",
            (cleaned,),
        ).fetchone()
        return str(row["value"]) if row is not None else default

    def set_setting(self, key: str, value: str) -> None:
        """Insert or update a persistent setting key/value pair."""
        cleaned = (key or "").strip()
        if not cleaned:
            raise ValueError("Setting key cannot be empty")
        now_iso = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (cleaned, str(value), now_iso),
            )

    def list_settings(self) -> dict[str, str]:
        """Return all persistent settings as a dictionary."""
        rows = self._conn.execute(
            "SELECT key, value FROM settings ORDER BY key ASC"
        ).fetchall()
        return {str(row["key"]): str(row["value"]) for row in rows}

    def close(self) -> None:
        """Safely close the underlying SQLite connection."""
        try:
            self._conn.close()
        except sqlite3.Error:
            pass
