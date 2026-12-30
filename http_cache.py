"""Zero-dependency SQLite-backed HTTP conditional GET & 429 backoff cache."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import time


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(slots=True)
class HttpCacheEntry:
    """Cached HTTP validators and rate-limit backoff state for a single URL."""

    url: str
    etag: str = ""
    last_modified: str = ""
    cooldown_until: float = 0.0
    consecutive_429: int = 0
    updated_at: str = ""


class PersistentHttpCache:
    """Persistent SQLite store for ETag/Last-Modified headers and 429 cooldowns."""

    def __init__(self, db_path: Path | str = ":memory:") -> None:
        raw_path = str(db_path)
        is_memory = raw_path == ":memory:"
        if not is_memory:
            Path(raw_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(raw_path, timeout=10.0)
        try:
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA busy_timeout=5000")
            if not is_memory:
                self._conn.execute("PRAGMA journal_mode=WAL")
            self._init_schema()
        except Exception:
            self.close()
            raise

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS http_cache (
                    url TEXT PRIMARY KEY,
                    etag TEXT NOT NULL DEFAULT '',
                    last_modified TEXT NOT NULL DEFAULT '',
                    cooldown_until REAL NOT NULL DEFAULT 0.0,
                    consecutive_429 INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT ''
                )
                """
            )

    def get_entry(self, url: str) -> HttpCacheEntry | None:
        """Return the stored HttpCacheEntry for `url`, or None if missing."""
        key = (url or "").strip()
        if not key:
            return None
        row = self._conn.execute(
            """
            SELECT url, etag, last_modified, cooldown_until, consecutive_429, updated_at
            FROM http_cache
            WHERE url = ?
            """,
            (key,),
        ).fetchone()
        if row is None:
            return None
        return HttpCacheEntry(
            url=str(row["url"]),
            etag=str(row["etag"]),
            last_modified=str(row["last_modified"]),
            cooldown_until=float(row["cooldown_until"]),
            consecutive_429=int(row["consecutive_429"]),
            updated_at=str(row["updated_at"]),
        )

    def get_conditional_headers(self, url: str) -> dict[str, str]:
        """Return `If-None-Match` and/or `If-Modified-Since` headers if cached."""
        entry = self.get_entry(url)
        if entry is None:
            return {}
        headers: dict[str, str] = {}
        if entry.etag:
            headers["If-None-Match"] = entry.etag
        if entry.last_modified:
            headers["If-Modified-Since"] = entry.last_modified
        return headers

    def save_validators(
        self,
        url: str,
        *,
        etag: str = "",
        last_modified: str = "",
    ) -> None:
        """Persist ETag/Last-Modified headers and reset 429 backoff state."""
        key = (url or "").strip()
        if not key:
            return
        now_iso = _utc_now_iso()
        clean_etag = (etag or "").strip()
        clean_lm = (last_modified or "").strip()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO http_cache (url, etag, last_modified, cooldown_until, consecutive_429, updated_at)
                VALUES (?, ?, ?, 0.0, 0, ?)
                ON CONFLICT(url) DO UPDATE SET
                    etag = excluded.etag,
                    last_modified = excluded.last_modified,
                    cooldown_until = 0.0,
                    consecutive_429 = 0,
                    updated_at = excluded.updated_at
                """,
                (key, clean_etag, clean_lm, now_iso),
            )

    def record_rate_limit(
        self,
        url: str,
        *,
        retry_after_sec: float | None = None,
        base_backoff_sec: float = 15.0,
        max_backoff_sec: float = 600.0,
    ) -> float:
        """Increment consecutive 429 counter, persist exponential cooldown, and return wait seconds."""
        key = (url or "").strip()
        if not key:
            return 0.0
        existing = self.get_entry(key)
        count = (existing.consecutive_429 if existing is not None else 0) + 1
        base = max(0.0, float(base_backoff_sec))
        cap = max(base, float(max_backoff_sec))
        retry_after = max(0.0, float(retry_after_sec)) if retry_after_sec is not None else 0.0
        exp_wait = base * (2 ** (count - 1))
        wait = min(cap, max(retry_after, exp_wait))
        cooldown_until = time.time() + wait
        now_iso = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO http_cache (url, etag, last_modified, cooldown_until, consecutive_429, updated_at)
                VALUES (?, '', '', ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    cooldown_until = excluded.cooldown_until,
                    consecutive_429 = excluded.consecutive_429,
                    updated_at = excluded.updated_at
                """,
                (key, cooldown_until, count, now_iso),
            )
        return wait

    def remaining_cooldown(self, url: str, *, now: float | None = None) -> float:
        """Return remaining cooldown seconds for `url`, or 0.0 if ready to fetch."""
        entry = self.get_entry(url)
        if entry is None:
            return 0.0
        current = time.time() if now is None else float(now)
        remaining = entry.cooldown_until - current
        return remaining if remaining > 0.0 else 0.0

    def prune_stale(self, older_than_days: int = 30) -> int:
        """Delete cache entries not updated within `older_than_days` and return removed count."""
        days = max(0, int(older_than_days))
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._conn:
            if days == 0:
                cur = self._conn.execute(
                    "DELETE FROM http_cache WHERE updated_at != '' AND updated_at <= ?",
                    (cutoff,),
                )
            else:
                cur = self._conn.execute(
                    "DELETE FROM http_cache WHERE updated_at != '' AND updated_at < ?",
                    (cutoff,),
                )
        return max(0, int(cur.rowcount))

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self._conn.close()

    def __enter__(self) -> PersistentHttpCache:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()
