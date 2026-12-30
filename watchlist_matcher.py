"""Persistent custom user alert-rules engine for tg-scout radar."""

from __future__ import annotations

from dataclasses import dataclass, field
import html
import json
from pathlib import Path
import re
import sqlite3
from typing import Sequence

from contracts import Lead
from order_heuristics import classify_order_niche
from payment_policy import detect_crypto_payment_extended, detect_kzt_payment_extended

__all__ = [
    "WatchlistRule",
    "WatchlistMatch",
    "WatchlistStore",
    "parse_watch_expression",
    "format_watchlist_html",
]

_W_START = r"(?<![\wа-яё])"
_W_END = r"(?![\wа-яё])"
_MIN_BUDGET_RE = re.compile(r"^min:\$?(\d+(?:[.,]\d+)?)$", re.IGNORECASE)
_BOOST_RE = re.compile(r"^boost:([+-]?\d+)$", re.IGNORECASE)
_NICHE_RE = re.compile(r"^niche:([a-z0-9_]+)$", re.IGNORECASE)
_NAME_RE = re.compile(r"^name:(.+)$", re.IGNORECASE)


def _normalize_str_list(values: Sequence[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    if not values:
        return out
    for item in values:
        cleaned = str(item or "").strip().lower()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def _keyword_matches(text: str, keyword: str) -> bool:
    if not text or not keyword:
        return False
    kw = keyword.strip()
    if not kw:
        return False
    if len(kw) <= 3 and kw.isalnum():
        pattern = re.compile(rf"{_W_START}{re.escape(kw)}{_W_END}", re.IGNORECASE)
    else:
        pattern = re.compile(rf"{_W_START}{re.escape(kw)}", re.IGNORECASE)
    return bool(pattern.search(text))


@dataclass(slots=True)
class WatchlistRule:
    """Custom alert rule for matching and boosting freelance order leads."""

    id: int | None = None
    name: str = ""
    include_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)
    niches: list[str] = field(default_factory=list)
    require_crypto: bool = False
    require_kzt: bool = False
    min_budget_usd: float = 0.0
    score_boost: int = 10
    is_active: bool = True
    created_at: str = ""

    def __post_init__(self) -> None:
        self.name = (self.name or "").strip()
        self.include_keywords = _normalize_str_list(self.include_keywords)
        self.exclude_keywords = _normalize_str_list(self.exclude_keywords)
        self.niches = _normalize_str_list(self.niches)
        self.require_crypto = bool(self.require_crypto)
        self.require_kzt = bool(self.require_kzt)
        try:
            self.min_budget_usd = max(0.0, float(self.min_budget_usd or 0.0))
        except (TypeError, ValueError):
            self.min_budget_usd = 0.0
        self.score_boost = int(self.score_boost)
        self.is_active = bool(self.is_active)
        if not self.name:
            parts: list[str] = []
            if self.include_keywords:
                parts.append("+".join(self.include_keywords))
            if self.niches:
                parts.extend(f"niche:{n}" for n in self.niches)
            if self.require_crypto:
                parts.append("crypto")
            if self.require_kzt:
                parts.append("kzt")
            if self.min_budget_usd > 0:
                val = int(self.min_budget_usd) if self.min_budget_usd.is_integer() else self.min_budget_usd
                parts.append(f"min:{val}")
            if self.exclude_keywords:
                parts.extend(f"-{kw}" for kw in self.exclude_keywords)
            self.name = " ".join(parts) if parts else "rule"


@dataclass(slots=True)
class WatchlistMatch:
    """Result of a WatchlistRule matching a Lead."""

    rule_name: str
    matched_terms: list[str] = field(default_factory=list)
    score_boost: int = 0


class WatchlistStore:
    """SQLite-backed store for custom WatchlistRule alert rules."""

    def __init__(self, db: sqlite3.Connection | Path | str = ":memory:") -> None:
        if isinstance(db, sqlite3.Connection):
            self._conn = db
            self._owns_conn = False
        else:
            db_str = str(db)
            is_file_backed = db_str != ":memory:"
            if is_file_backed:
                Path(db_str).parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(db_str, timeout=10.0)
            self._owns_conn = True
            self._conn.execute("PRAGMA busy_timeout=5000")
            if is_file_backed:
                self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.row_factory = sqlite3.Row
        self.init_db()

    def init_db(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS watchlist_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                include_keywords TEXT NOT NULL DEFAULT '[]',
                exclude_keywords TEXT NOT NULL DEFAULT '[]',
                niches TEXT NOT NULL DEFAULT '[]',
                require_crypto INTEGER NOT NULL DEFAULT 0,
                require_kzt INTEGER NOT NULL DEFAULT 0,
                min_budget_usd REAL NOT NULL DEFAULT 0.0,
                score_boost INTEGER NOT NULL DEFAULT 10,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        self._conn.commit()

    @staticmethod
    def _row_to_rule(row: sqlite3.Row) -> WatchlistRule:
        return WatchlistRule(
            id=int(row["id"]),
            name=str(row["name"]),
            include_keywords=json.loads(row["include_keywords"] or "[]"),
            exclude_keywords=json.loads(row["exclude_keywords"] or "[]"),
            niches=json.loads(row["niches"] or "[]"),
            require_crypto=bool(row["require_crypto"]),
            require_kzt=bool(row["require_kzt"]),
            min_budget_usd=float(row["min_budget_usd"] or 0.0),
            score_boost=int(row["score_boost"]),
            is_active=bool(row["is_active"]),
            created_at=str(row["created_at"] or ""),
        )

    def add_rule(self, rule: WatchlistRule) -> WatchlistRule:
        """Insert or update a WatchlistRule by name and return the persisted rule."""
        self._conn.execute(
            """
            INSERT INTO watchlist_rules (
                name,
                include_keywords,
                exclude_keywords,
                niches,
                require_crypto,
                require_kzt,
                min_budget_usd,
                score_boost,
                is_active
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                include_keywords = excluded.include_keywords,
                exclude_keywords = excluded.exclude_keywords,
                niches = excluded.niches,
                require_crypto = excluded.require_crypto,
                require_kzt = excluded.require_kzt,
                min_budget_usd = excluded.min_budget_usd,
                score_boost = excluded.score_boost,
                is_active = excluded.is_active
            """,
            (
                rule.name,
                json.dumps(rule.include_keywords, ensure_ascii=False),
                json.dumps(rule.exclude_keywords, ensure_ascii=False),
                json.dumps(rule.niches, ensure_ascii=False),
                int(rule.require_crypto),
                int(rule.require_kzt),
                float(rule.min_budget_usd),
                int(rule.score_boost),
                int(rule.is_active),
            ),
        )
        self._conn.commit()
        row = self._conn.execute(
            "SELECT * FROM watchlist_rules WHERE name = ? COLLATE NOCASE",
            (rule.name,),
        ).fetchone()
        assert row is not None
        return self._row_to_rule(row)

    def get_rule(self, name_or_id: str | int) -> WatchlistRule | None:
        """Fetch a single rule by integer ID or case-insensitive name."""
        row: sqlite3.Row | None = None
        if isinstance(name_or_id, int) or str(name_or_id).strip().isdigit():
            row = self._conn.execute(
                "SELECT * FROM watchlist_rules WHERE id = ?",
                (int(str(name_or_id).strip()),),
            ).fetchone()
        if row is None:
            key = str(name_or_id).strip()
            if key:
                row = self._conn.execute(
                    "SELECT * FROM watchlist_rules WHERE name = ? COLLATE NOCASE",
                    (key,),
                ).fetchone()
        return self._row_to_rule(row) if row is not None else None

    def remove_rule(self, name_or_id: str | int) -> bool:
        """Delete a rule by ID or case-insensitive name. Returns True if deleted."""
        deleted = 0
        if isinstance(name_or_id, int) or str(name_or_id).strip().isdigit():
            cur = self._conn.execute(
                "DELETE FROM watchlist_rules WHERE id = ?",
                (int(str(name_or_id).strip()),),
            )
            deleted = cur.rowcount
        if deleted == 0:
            key = str(name_or_id).strip()
            if key:
                cur = self._conn.execute(
                    "DELETE FROM watchlist_rules WHERE name = ? COLLATE NOCASE",
                    (key,),
                )
                deleted = cur.rowcount
        self._conn.commit()
        return deleted > 0

    def list_rules(self, active_only: bool = True) -> list[WatchlistRule]:
        """List stored watchlist rules ordered by ID."""
        if active_only:
            rows = self._conn.execute(
                "SELECT * FROM watchlist_rules WHERE is_active = 1 ORDER BY id ASC"
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM watchlist_rules ORDER BY id ASC"
            ).fetchall()
        return [self._row_to_rule(r) for r in rows]

    def toggle_rule(self, name_or_id: str | int) -> bool:
        """Toggle is_active for a rule by ID or name. Returns True if rule existed."""
        existing = self.get_rule(name_or_id)
        if existing is None or existing.id is None:
            return False
        new_state = 0 if existing.is_active else 1
        self._conn.execute(
            "UPDATE watchlist_rules SET is_active = ? WHERE id = ?",
            (new_state, existing.id),
        )
        self._conn.commit()
        return True

    def match_lead(self, lead: Lead) -> list[WatchlistMatch]:
        """Evaluate all active rules against a Lead and return matching WatchlistMatch items."""
        rules = self.list_rules(active_only=True)
        if not rules:
            return []

        searchable = "\n".join(
            part for part in (lead.title, lead.text, " ".join(lead.stack)) if part
        )
        searchable_lower = searchable.lower()

        detected_niche = classify_order_niche(
            f"{lead.title}\n{lead.text}", stack=lead.stack
        ).lower()
        lead_category = (lead.category or "").strip().lower()

        is_crypto = bool(lead.is_crypto_payment) or detect_crypto_payment_extended(
            searchable, source_key=lead.source_key
        )[0]
        is_kzt = bool(lead.is_kzt_payment) or detect_kzt_payment_extended(searchable)[0]

        matches: list[WatchlistMatch] = []
        for rule in rules:
            has_criteria = bool(
                rule.include_keywords
                or rule.niches
                or rule.require_crypto
                or rule.require_kzt
                or rule.min_budget_usd > 0
            )
            if not has_criteria:
                continue

            if any(_keyword_matches(searchable_lower, ex) for ex in rule.exclude_keywords):
                continue

            if rule.require_crypto and not is_crypto:
                continue

            if rule.require_kzt and not is_kzt:
                continue

            if rule.min_budget_usd > 0:
                if lead.budget_usd is None or lead.budget_usd < rule.min_budget_usd:
                    continue

            matched_terms: list[str] = []

            if rule.niches:
                niche_hit = ""
                if detected_niche in rule.niches:
                    niche_hit = detected_niche
                elif lead_category and lead_category in rule.niches:
                    niche_hit = lead_category
                if not niche_hit:
                    continue
                matched_terms.append(f"niche:{niche_hit}")

            if rule.include_keywords:
                all_matched = True
                for kw in rule.include_keywords:
                    if _keyword_matches(searchable_lower, kw):
                        matched_terms.append(kw)
                    else:
                        all_matched = False
                        break
                if not all_matched:
                    continue

            if rule.require_crypto and "crypto" not in matched_terms:
                matched_terms.append("crypto")
            if rule.require_kzt and "kzt" not in matched_terms:
                matched_terms.append("kzt")
            if rule.min_budget_usd > 0:
                budget_val = (
                    int(rule.min_budget_usd)
                    if rule.min_budget_usd.is_integer()
                    else rule.min_budget_usd
                )
                matched_terms.append(f"min:${budget_val}")

            matches.append(
                WatchlistMatch(
                    rule_name=rule.name,
                    matched_terms=matched_terms,
                    score_boost=rule.score_boost,
                )
            )

        return matches

    def close(self) -> None:
        if self._owns_conn:
            self._conn.close()


def parse_watch_expression(raw: str) -> WatchlistRule:
    """Parse compact Telegram /watch syntax into a WatchlistRule.

    Examples:
        "python+kaspi min:100 -wordpress" -> include=['python'], require_kzt=True,
            min_budget_usd=100.0, exclude=['wordpress']
        "appsec+usdc" -> include=['appsec', 'usdc']
    """
    cleaned = (raw or "").strip()
    if not cleaned:
        raise ValueError("Watch expression cannot be empty")

    include_keywords: list[str] = []
    exclude_keywords: list[str] = []
    niches: list[str] = []
    require_crypto = False
    require_kzt = False
    min_budget_usd = 0.0
    score_boost = 10
    explicit_name = ""

    for token in cleaned.split():
        low = token.lower()

        m_min = _MIN_BUDGET_RE.match(token)
        if m_min:
            min_budget_usd = float(m_min.group(1).replace(",", "."))
            continue

        m_boost = _BOOST_RE.match(token)
        if m_boost:
            score_boost = int(m_boost.group(1))
            continue

        m_name = _NAME_RE.match(token)
        if m_name:
            explicit_name = m_name.group(1).strip()
            continue

        m_niche = _NICHE_RE.match(token)
        if m_niche:
            niches.append(m_niche.group(1).lower())
            continue

        if token.startswith("-") and len(token) > 1:
            for sub in token[1:].split("+"):
                sub_clean = sub.strip().lower()
                if sub_clean:
                    exclude_keywords.append(sub_clean)
            continue

        for sub in low.split("+"):
            sub_clean = sub.strip()
            if not sub_clean:
                continue
            if sub_clean in ("crypto", "usdt", "usdc", "usdg", "ton", "sol", "btc", "eth"):
                require_crypto = True
            elif sub_clean in ("kzt", "kaspi", "halyk", "tenge", "тенге"):
                require_kzt = True
            else:
                include_keywords.append(sub_clean)

    if (
        not include_keywords
        and not niches
        and not require_crypto
        and not require_kzt
        and min_budget_usd <= 0
    ):
        raise ValueError(f"Watch expression has no positive criteria: {raw!r}")

    rule_name = explicit_name or " ".join(cleaned.split())
    return WatchlistRule(
        name=rule_name,
        include_keywords=include_keywords,
        exclude_keywords=exclude_keywords,
        niches=niches,
        require_crypto=require_crypto,
        require_kzt=require_kzt,
        min_budget_usd=min_budget_usd,
        score_boost=score_boost,
        is_active=True,
    )


def format_watchlist_html(rules: Sequence[WatchlistRule]) -> str:
    """Format a list of WatchlistRule objects as Telegram-safe HTML."""
    if not rules:
        return "<b>Watchlist</b>\n<i>Нет сохранённых правил.</i>"

    lines: list[str] = [f"<b>Watchlist ({len(rules)})</b>"]
    for idx, rule in enumerate(rules, start=1):
        status_icon = "✅" if rule.is_active else "⏸"
        rid = f"#{rule.id}" if rule.id is not None else f"#{idx}"
        boost_str = f"+{rule.score_boost}" if rule.score_boost >= 0 else str(rule.score_boost)

        details: list[str] = []
        if rule.include_keywords:
            details.append("+".join(html.escape(k) for k in rule.include_keywords))
        if rule.niches:
            details.append(" ".join(f"niche:{html.escape(n)}" for n in rule.niches))
        if rule.require_crypto:
            details.append("crypto")
        if rule.require_kzt:
            details.append("KZT")
        if rule.min_budget_usd > 0:
            val = int(rule.min_budget_usd) if rule.min_budget_usd.is_integer() else rule.min_budget_usd
            details.append(f"min:${val}")
        if rule.exclude_keywords:
            details.append(" ".join(f"-{html.escape(k)}" for k in rule.exclude_keywords))

        detail_text = " | ".join(details) if details else "—"
        lines.append(
            f"{status_icon} <code>{rid}</code> <b>{html.escape(rule.name)}</b> ({boost_str})\n"
            f"   <code>{detail_text}</code>"
        )

    return "\n".join(lines)
