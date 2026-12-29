"""Comprehensive pytest suite for bounty_claim_tracker."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from bounty_claim_tracker import (
    CLAIM_STATUSES,
    BountyClaim,
    BountyClaimStore,
    _parse_iso_utc,
    _sanitize_usd,
    _validate_status,
)


class TestHelpersAndDataclass:
    """Tests for module helpers and BountyClaim normalization/validation."""

    def test_claim_statuses_constant(self) -> None:
        assert CLAIM_STATUSES == (
            "watching",
            "building",
            "pr_open",
            "paid",
            "expired",
            "dropped",
        )

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("watching", "watching"),
            ("  BUILDING  ", "building"),
            ("Pr_Open", "pr_open"),
            ("PAID", "paid"),
            ("expired", "expired"),
            ("dropped", "dropped"),
        ],
    )
    def test_validate_status_accepts_valid(self, raw: str, expected: str) -> None:
        assert _validate_status(raw) == expected

    @pytest.mark.parametrize("bad_status", ["", "   ", "discovered", "claimed", "pr_submitted", "rejected"])
    def test_validate_status_rejects_invalid(self, bad_status: str) -> None:
        with pytest.raises(ValueError, match="Invalid bounty claim status"):
            _validate_status(bad_status)

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (100, 100.0),
            ("250.5", 250.5),
            (0, 0.0),
            (-15.0, 0.0),
            (float("nan"), 0.0),
            (float("inf"), 0.0),
            (float("-inf"), 0.0),
            ("not-a-number", 0.0),
            (None, 0.0),
        ],
    )
    def test_sanitize_usd(self, value: object, expected: float) -> None:
        assert _sanitize_usd(value) == expected

    def test_parse_iso_utc_variants(self) -> None:
        dt_z = _parse_iso_utc("2026-05-01T12:00:00Z")
        dt_naive = _parse_iso_utc("2026-05-01T12:00:00")
        dt_offset = _parse_iso_utc("2026-05-01T17:00:00+05:00")

        assert dt_z is not None and dt_naive is not None and dt_offset is not None
        assert dt_z == dt_naive == dt_offset
        assert _parse_iso_utc("") is None
        assert _parse_iso_utc("   ") is None
        assert _parse_iso_utc("invalid-timestamp") is None

    def test_bounty_claim_normalizes_fields(self) -> None:
        claim = BountyClaim(
            external_id="  gh-123  ",
            platform="  GitHub  ",
            title="  Fix RPC timeout  ",
            url="  https://github.com/org/repo/issues/123  ",
            reward_token="  USDC  ",
            reward_usd=-50.0,
            wallet_network="  Base  ",
            pr_url="  https://github.com/org/repo/pull/456  ",
            deadline_iso="  2026-06-01T00:00:00Z  ",
            status="  PR_OPEN  ",
            notes="  Ready for review  ",
            updated_at="  2026-05-01T10:00:00+00:00  ",
        )
        assert claim.external_id == "gh-123"
        assert claim.platform == "github"
        assert claim.title == "Fix RPC timeout"
        assert claim.url == "https://github.com/org/repo/issues/123"
        assert claim.reward_token == "USDC"
        assert claim.reward_usd == 0.0
        assert claim.wallet_network == "Base"
        assert claim.pr_url == "https://github.com/org/repo/pull/456"
        assert claim.deadline_iso == "2026-06-01T00:00:00Z"
        assert claim.status == "pr_open"
        assert claim.notes == "Ready for review"
        assert claim.updated_at == "2026-05-01T10:00:00+00:00"
        assert claim.id is None


class TestSchemaAndLifecycle:
    """Tests for SQLite schema initialization, WAL mode, close(), and context manager."""

    def test_schema_creation_parent_dirs_and_wal_mode(self, tmp_path: Path) -> None:
        db_path = tmp_path / "nested" / "dir" / "claims.db"
        store = BountyClaimStore(db_path)
        try:
            assert db_path.exists()
            journal_mode = store._conn.execute("PRAGMA journal_mode;").fetchone()[0]
            assert str(journal_mode).lower() == "wal"

            tables = {
                row[0]
                for row in store._conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            assert "bounty_claims" in tables

            indexes = {
                row[0]
                for row in store._conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                ).fetchall()
            }
            assert "idx_bounty_claims_status" in indexes
            assert "idx_bounty_claims_deadline" in indexes
        finally:
            store.close()

    def test_context_manager_and_close(self, tmp_path: Path) -> None:
        db_path = tmp_path / "ctx.db"
        with BountyClaimStore(db_path) as store:
            saved = store.upsert_claim(
                BountyClaim(
                    external_id="gh-1",
                    platform="github",
                    title="Initial claim",
                )
            )
            assert saved.id is not None

        with pytest.raises(sqlite3.ProgrammingError):
            store.list_claims()

    def test_in_memory_store(self) -> None:
        with BountyClaimStore(":memory:") as store:
            assert store.list_claims() == []

    def test_data_persists_across_reopen(self, tmp_path: Path) -> None:
        db_path = tmp_path / "persist.db"
        with BountyClaimStore(db_path) as store:
            created = store.upsert_claim(
                BountyClaim(
                    external_id="ton-42",
                    platform="ton",
                    title="TON indexer grant",
                    reward_token="TON",
                    reward_usd=1500.0,
                    wallet_network="TON",
                )
            )
            created_id = created.id

        assert created_id is not None
        with BountyClaimStore(db_path) as reopened:
            fetched = reopened.get_claim(created_id)
            assert fetched is not None
            assert fetched.external_id == "ton-42"
            assert fetched.reward_usd == 1500.0


class TestUpsertAndDeduplication:
    """Tests for creating/upserting claims across GitHub, Superteam, and TON."""

    def test_upsert_multiple_platforms(self, tmp_path: Path) -> None:
        with BountyClaimStore(tmp_path / "bounties.db") as store:
            gh = store.upsert_claim(
                BountyClaim(
                    external_id="gh:org/repo#101",
                    platform="GitHub",
                    title="Add retry middleware",
                    url="https://github.com/org/repo/issues/101",
                    reward_token="USDC",
                    reward_usd=500.0,
                    wallet_network="Base",
                    status="watching",
                )
            )
            superteam = store.upsert_claim(
                BountyClaim(
                    external_id="st:earn-77",
                    platform="Superteam",
                    title="Build Solana analytics widget",
                    url="https://earn.superteam.fun/listings/77",
                    reward_token="SOL",
                    reward_usd=1200.0,
                    wallet_network="Solana",
                    status="building",
                )
            )
            ton = store.upsert_claim(
                BountyClaim(
                    external_id="ton:grant-9",
                    platform="TON",
                    title="TON wallet webhook verifier",
                    url="https://grants.ton.org/9",
                    reward_token="TON",
                    reward_usd=3000.0,
                    wallet_network="TON",
                    status="pr_open",
                )
            )

            assert gh.id is not None and superteam.id is not None and ton.id is not None
            assert gh.platform == "github"
            assert superteam.platform == "superteam"
            assert ton.platform == "ton"
            assert len(store.list_claims()) == 3

    def test_upsert_is_idempotent_and_preserves_existing_optional_fields(
        self, tmp_path: Path
    ) -> None:
        with BountyClaimStore(tmp_path / "dedup.db") as store:
            first = store.upsert_claim(
                BountyClaim(
                    external_id="gh:org/repo#202",
                    platform="github",
                    title="Original title",
                    url="https://github.com/org/repo/issues/202",
                    reward_token="USDT",
                    reward_usd=400.0,
                    wallet_network="Polygon",
                    pr_url="https://github.com/org/repo/pull/205",
                    deadline_iso="2026-06-15T12:00:00Z",
                    status="building",
                    notes="tx pending",
                    updated_at="2026-05-01T10:00:00+00:00",
                )
            )
            second = store.upsert_claim(
                BountyClaim(
                    external_id="gh:org/repo#202",
                    platform="github",
                    title="Updated title",
                    reward_usd=450.0,
                    status="pr_open",
                    updated_at="2026-05-02T10:00:00+00:00",
                )
            )

            assert second.id == first.id
            assert len(store.list_claims()) == 1
            assert second.title == "Updated title"
            assert second.reward_usd == 450.0
            assert second.status == "pr_open"
            assert second.updated_at == "2026-05-02T10:00:00+00:00"
            # Empty incoming optional fields preserve existing values.
            assert second.url == "https://github.com/org/repo/issues/202"
            assert second.reward_token == "USDT"
            assert second.wallet_network == "Polygon"
            assert second.pr_url == "https://github.com/org/repo/pull/205"
            assert second.deadline_iso == "2026-06-15T12:00:00Z"
            assert second.notes == "tx pending"

    @pytest.mark.parametrize(
        ("field_kwargs", "match"),
        [
            (
                {"external_id": "", "platform": "github", "title": "Valid"},
                "external_id must not be empty",
            ),
            (
                {"external_id": "id-1", "platform": "   ", "title": "Valid"},
                "platform must not be empty",
            ),
            (
                {"external_id": "id-1", "platform": "github", "title": ""},
                "title must not be empty",
            ),
        ],
    )
    def test_upsert_rejects_empty_required_fields(
        self, tmp_path: Path, field_kwargs: dict[str, str], match: str
    ) -> None:
        with BountyClaimStore(tmp_path / "validation.db") as store:
            with pytest.raises(ValueError, match=match):
                store.upsert_claim(BountyClaim(**field_kwargs))


class TestStatusTransitionsAndPayouts:
    """Tests for claim lifecycle transitions, payout notes/tx hashes, and closing."""

    def test_full_status_lifecycle_with_pr_and_tx_hash(self, tmp_path: Path) -> None:
        with BountyClaimStore(tmp_path / "lifecycle.db") as store:
            claim = store.upsert_claim(
                BountyClaim(
                    external_id="st:payout-1",
                    platform="superteam",
                    title="CLI integration bounty",
                    reward_token="USDC",
                    reward_usd=750.0,
                    wallet_network="Solana",
                    status="watching",
                )
            )
            assert claim.id is not None

            building = store.update_status(
                claim.id, "building", notes="Started local prototype"
            )
            assert building is not None
            assert building.status == "building"
            assert building.notes == "Started local prototype"

            pr_open = store.update_status(
                claim.id,
                "pr_open",
                pr_url="https://github.com/org/repo/pull/88",
                notes="Submitted PR with unit tests",
            )
            assert pr_open is not None
            assert pr_open.status == "pr_open"
            assert pr_open.pr_url == "https://github.com/org/repo/pull/88"
            assert pr_open.notes == "Submitted PR with unit tests"

            paid = store.update_status(
                claim.id,
                "paid",
                notes="tx_hash=5xSolSigExample123456 paid in USDC",
            )
            assert paid is not None
            assert paid.status == "paid"
            assert paid.pr_url == "https://github.com/org/repo/pull/88"
            assert "tx_hash=5xSolSigExample123456" in paid.notes

    def test_close_claims_as_expired_and_dropped(self, tmp_path: Path) -> None:
        with BountyClaimStore(tmp_path / "close.db") as store:
            c1 = store.upsert_claim(
                BountyClaim(
                    external_id="gh-exp",
                    platform="github",
                    title="Missed deadline",
                    status="watching",
                )
            )
            c2 = store.upsert_claim(
                BountyClaim(
                    external_id="ton-drop",
                    platform="ton",
                    title="Scope changed",
                    status="building",
                )
            )
            assert c1.id is not None and c2.id is not None

            expired = store.update_status(c1.id, "expired", notes="Deadline passed")
            dropped = store.update_status(c2.id, "dropped", notes="Abandoned by sponsor")

            assert expired is not None and expired.status == "expired"
            assert dropped is not None and dropped.status == "dropped"
            assert len(store.list_claims(status="expired")) == 1
            assert len(store.list_claims(status="dropped")) == 1

    def test_update_status_unknown_id_returns_none(self, tmp_path: Path) -> None:
        with BountyClaimStore(tmp_path / "missing.db") as store:
            assert store.update_status(99999, "paid") is None
            assert store.get_claim(99999) is None

    def test_update_status_invalid_raises(self, tmp_path: Path) -> None:
        with BountyClaimStore(tmp_path / "bad_status.db") as store:
            claim = store.upsert_claim(
                BountyClaim(external_id="c1", platform="github", title="Test")
            )
            assert claim.id is not None
            with pytest.raises(ValueError, match="Invalid bounty claim status"):
                store.update_status(claim.id, "rejected")

    def test_payout_currencies_recorded(self, tmp_path: Path) -> None:
        currencies = ["USDT", "USDC", "SOL", "TON", "KZT"]
        with BountyClaimStore(tmp_path / "currencies.db") as store:
            for idx, token in enumerate(currencies):
                saved = store.upsert_claim(
                    BountyClaim(
                        external_id=f"cur-{token.lower()}",
                        platform="superteam" if token == "SOL" else "github",
                        title=f"Payout in {token}",
                        reward_token=token,
                        reward_usd=100.0 * (idx + 1),
                        status="paid",
                        notes=f"tx_hash=0x{idx:04x}",
                    )
                )
                assert saved.reward_token == token
                assert saved.reward_usd == 100.0 * (idx + 1)
                assert saved.notes == f"tx_hash=0x{idx:04x}"

            summary = store.get_earnings_summary()
            assert summary["paid_usd"] == 1500.0
            assert summary["counts_by_status"]["paid"] == 5


class TestListingFilteringAndExpiring:
    """Tests for list_claims ordering/filtering/limit and list_expiring_soon."""

    def test_list_claims_ordering_status_filter_and_limit(self, tmp_path: Path) -> None:
        with BountyClaimStore(tmp_path / "list.db") as store:
            store.upsert_claim(
                BountyClaim(
                    external_id="c1",
                    platform="github",
                    title="Oldest",
                    status="watching",
                    updated_at="2026-05-01T08:00:00+00:00",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="c2",
                    platform="ton",
                    title="Middle",
                    status="building",
                    updated_at="2026-05-01T09:00:00+00:00",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="c3",
                    platform="superteam",
                    title="Newest",
                    status="watching",
                    updated_at="2026-05-01T10:00:00+00:00",
                )
            )

            all_claims = store.list_claims()
            assert [c.external_id for c in all_claims] == ["c3", "c2", "c1"]

            watching = store.list_claims(status="watching")
            assert [c.external_id for c in watching] == ["c3", "c1"]

            limited = store.list_claims(limit=2)
            assert [c.external_id for c in limited] == ["c3", "c2"]

            # Limit < 1 is clamped to 1.
            assert len(store.list_claims(limit=0)) == 1

            with pytest.raises(ValueError, match="Invalid bounty claim status"):
                store.list_claims(status="unknown")

    def test_list_expiring_soon(self, tmp_path: Path) -> None:
        with BountyClaimStore(tmp_path / "expiring.db") as store:
            now_iso = "2026-05-10T12:00:00Z"
            store.upsert_claim(
                BountyClaim(
                    external_id="soon-24h",
                    platform="github",
                    title="Due in 24h",
                    status="building",
                    deadline_iso="2026-05-11T12:00:00Z",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="soon-6h",
                    platform="superteam",
                    title="Due in 6h",
                    status="watching",
                    deadline_iso="2026-05-10T18:00:00Z",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="paid-soon",
                    platform="ton",
                    title="Already paid",
                    status="paid",
                    deadline_iso="2026-05-10T15:00:00Z",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="past",
                    platform="github",
                    title="Already past",
                    status="watching",
                    deadline_iso="2026-05-10T11:59:59Z",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="far",
                    platform="github",
                    title="Due in 72h",
                    status="pr_open",
                    deadline_iso="2026-05-13T12:00:00Z",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="bad-deadline",
                    platform="github",
                    title="Bad date",
                    status="watching",
                    deadline_iso="not-a-date",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="no-deadline",
                    platform="github",
                    title="No deadline",
                    status="watching",
                    deadline_iso="",
                )
            )

            expiring = store.list_expiring_soon(within_hours=48, now_iso=now_iso)
            assert [c.external_id for c in expiring] == ["soon-6h", "soon-24h"]

            with pytest.raises(ValueError, match="Invalid now_iso timestamp"):
                store.list_expiring_soon(now_iso="not-a-date")


class TestEarningsSummaryAndFormatting:
    """Tests for earnings summary aggregation and Telegram-safe HTML formatting."""

    def test_get_earnings_summary_empty(self, tmp_path: Path) -> None:
        with BountyClaimStore(tmp_path / "empty_summary.db") as store:
            summary = store.get_earnings_summary()
            assert summary == {
                "paid_usd": 0.0,
                "in_flight_usd": 0.0,
                "by_platform": {},
                "counts_by_status": {status: 0 for status in CLAIM_STATUSES},
            }

    def test_get_earnings_summary_aggregation(self, tmp_path: Path) -> None:
        with BountyClaimStore(tmp_path / "summary.db") as store:
            store.upsert_claim(
                BountyClaim(
                    external_id="g1",
                    platform="github",
                    title="GH paid",
                    reward_usd=100.255,
                    status="paid",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="g2",
                    platform="github",
                    title="GH pr open",
                    reward_usd=200.1,
                    status="pr_open",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="g3",
                    platform="github",
                    title="GH watching",
                    reward_usd=999.0,
                    status="watching",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="s1",
                    platform="superteam",
                    title="ST building",
                    reward_usd=350.0,
                    status="building",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="t1",
                    platform="ton",
                    title="TON paid",
                    reward_usd=500.5,
                    status="paid",
                )
            )
            store.upsert_claim(
                BountyClaim(
                    external_id="t2",
                    platform="ton",
                    title="TON dropped",
                    reward_usd=700.0,
                    status="dropped",
                )
            )

            summary = store.get_earnings_summary()
            assert summary["paid_usd"] == 600.75
            assert summary["in_flight_usd"] == 550.1
            assert summary["by_platform"] == {
                "github": {"paid_usd": 100.25, "in_flight_usd": 200.1, "count": 3},
                "superteam": {"paid_usd": 0.0, "in_flight_usd": 350.0, "count": 1},
                "ton": {"paid_usd": 500.5, "in_flight_usd": 0.0, "count": 2},
            }
            assert summary["counts_by_status"] == {
                "watching": 1,
                "building": 1,
                "pr_open": 1,
                "paid": 2,
                "expired": 0,
                "dropped": 1,
            }

    def test_format_claims_html_empty(self) -> None:
        assert (
            BountyClaimStore.format_claims_html([])
            == "<i>No bounty claims tracked.</i>"
        )

    def test_format_claims_html_escapes_and_renders_fields(self) -> None:
        claim_full = BountyClaim(
            id=7,
            external_id="gh-7",
            platform="github",
            title="Fix <script> & bug",
            url="https://example.com/bounty?a=1&b=2",
            reward_token="USDC",
            reward_usd=1250.5,
            wallet_network="Base",
            pr_url="https://github.com/org/repo/pull/9",
            deadline_iso="2026-06-01T00:00:00Z",
            status="pr_open",
            notes="Check <tag>",
        )
        claim_minimal = BountyClaim(
            external_id="ton-1",
            platform="ton",
            title="Plain bounty",
            status="watching",
        )

        rendered = BountyClaimStore.format_claims_html([claim_full, claim_minimal])
        assert "#7 [<b>PR OPEN</b>]" in rendered
        assert "Fix &lt;script&gt; &amp; bug" in rendered
        assert 'href="https://example.com/bounty?a=1&amp;b=2"' in rendered
        assert "$1,250.50 USDC" in rendered
        assert "Network: Base | Deadline: 2026-06-01T00:00:00Z" in rendered
        assert 'PR: <a href="https://github.com/org/repo/pull/9">' in rendered
        assert "Notes: Check &lt;tag&gt;" in rendered
        assert "[<b>WATCHING</b>] <b>Plain bounty</b>" in rendered
        assert "Reward: <b>unspecified</b>" in rendered
        assert "<script>" not in rendered
