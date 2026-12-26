"""Offline tests for the migration runner and schema file inventory.

No database is created, connected to, or migrated. A fake connection records
runner behavior so checksums, ordering, dry runs, and guarded downgrades can
be exercised without touching persistent PostgreSQL.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from scripts.migrate import (
    apply,
    check,
    checksum,
    checksum_matches,
    discover_migrations,
    downgrade,
)
from scripts.jobquest_db import DatabaseError

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "migrations"


class FakeCursor:
    def __init__(self, connection: "FakeMigrationConnection") -> None:
        self.connection = connection
        self.rowcount = 0
        self.description: list[Any] = []

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        stripped = " ".join(sql.split())
        if stripped.startswith("CREATE TABLE IF NOT EXISTS schema_migrations"):
            self.rowcount = 0
            self.connection.created_schema_migrations += 1
        elif stripped.startswith("INSERT INTO schema_migrations"):
            version = params[0]
            self.connection.applied[version] = {
                "name": params[1],
                "checksum": params[2],
            }
            self.connection.executed_migrations.append(version)
            self.rowcount = 1
        elif stripped.startswith("SELECT version, name, checksum FROM schema_migrations"):
            self.fetchall_result = [
                (version, values["name"], values["checksum"])
                for version, values in self.connection.applied.items()
            ]
        elif stripped.startswith("DELETE FROM schema_migrations"):
            self.connection.applied.pop(params[0], None)
            self.rowcount = 1
        else:
            self.rowcount = 0

    def fetchall(self) -> list[tuple[str, str, str]]:
        return getattr(self, "fetchall_result", [])

    def fetchone(self) -> tuple[str, str, str] | None:
        rows = self.fetchall()
        return rows[0] if rows else None

    def close(self) -> None:
        return None

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


class FakeMigrationConnection:
    def __init__(self) -> None:
        self.applied: dict[str, dict[str, str]] = {}
        self.executed: list[str] = []
        self.executed_migrations: list[str] = []
        self.created_schema_migrations = 0

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


from typing import Any  # noqa: E402


def test_discover_migrations_includes_init_and_excludes_down() -> None:
    migrations = discover_migrations(MIGRATIONS)
    assert migrations
    versions = [version for version, _ in migrations]
    assert "0001" in versions
    assert all(not path.name.endswith("_down.sql") for _, path in migrations)
    assert versions == sorted(versions)


def test_completion_ledger_migration_is_additive_and_constrained() -> None:
    migration = MIGRATIONS / "0008_run_completion_ledger.sql"
    sql = migration.read_text(encoding="utf-8").lower()
    assert "create table if not exists run_completion_ledgers" in sql
    assert "run_id text primary key" in sql
    assert "check (status = 'complete')" in sql
    assert "declared_unique_count" in sql
    assert "preserved_count" in sql
    assert "newly_assessed_count" in sql
    assert "unresolved_identity_count" in sql
    assert "dimensions jsonb" in sql
    assert "drop table" not in sql
    assert "update assessment_results" not in sql


def test_apply_then_check_is_clean_offline() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)

    assert apply(connection, migrations) == 0
    assert "0001" in connection.applied
    assert check(connection, migrations) == 0
    assert apply(connection, migrations) == 0


def test_dry_run_does_not_apply_or_create_schema_migrations() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)
    assert apply(connection, migrations, dry_run=True) == 0
    assert connection.applied == {}
    assert connection.created_schema_migrations == 0


def test_check_on_missing_schema_migrations_does_not_create() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)
    assert check(connection, migrations) == 2
    assert connection.applied == {}
    assert connection.created_schema_migrations == 0


def test_fresh_install_applies_0001_to_0010() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)

    assert apply(connection, migrations) == 0
    assert connection.executed_migrations == [
        "0001",
        "0002",
        "0003",
        "0004",
        "0005",
        "0006",
        "0007",
        "0008",
        "0009",
        "0010",
    ]
    assert set(connection.applied) == {
        "0001",
        "0002",
        "0003",
        "0004",
        "0005",
        "0006",
        "0007",
        "0008",
        "0009",
        "0010",
    }
    assert connection.applied["0002"]["checksum"] == checksum(
        MIGRATIONS / "0002_linked_opportunity_fk.sql"
    )
    assert connection.applied["0003"]["checksum"] == checksum(
        MIGRATIONS / "0003_screening_superseded_by_nullable.sql"
    )


def test_resume_intelligence_results_migration_is_append_only_and_constrained() -> None:
    sql = (MIGRATIONS / "0010_resume_intelligence_results.sql").read_text(
        encoding="utf-8"
    ).lower()
    assert "create table if not exists resume_intelligence_results" in sql
    assert "primary key (run_id, execution_id)" in sql
    assert "unique (run_id, completion_hash)" in sql
    assert "result_payload jsonb" in sql
    assert "result_sha256" in sql
    assert "completion_hash" in sql
    assert "execution_sha256" in sql
    assert "ledger_sha256" in sql
    assert "drop table" not in sql
    assert "truncate" not in sql
    assert "update resume_intelligence_results" not in sql
    assert "delete from resume_intelligence_results" not in sql


def test_recorded_0001_applies_remaining_migrations() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)
    initial = [migration for migration in migrations if migration[0] == "0001"]

    assert apply(connection, initial) == 0
    assert connection.executed_migrations == ["0001"]

    assert apply(connection, migrations) == 0
    assert connection.executed_migrations == [
        "0001",
        "0002",
        "0003",
        "0004",
        "0005",
        "0006",
        "0007",
        "0008",
        "0009",
        "0010",
    ]
    assert set(connection.applied) == {
        "0001",
        "0002",
        "0003",
        "0004",
        "0005",
        "0006",
        "0007",
        "0008",
        "0009",
        "0010",
    }


def test_legacy_single_trailing_newline_checksum_is_accepted() -> None:
    # Production recorded 0001-0003 with an older runner that stripped the
    # final newline before hashing. The files now contain that newline.
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)
    assert apply(connection, migrations) == 0

    path = MIGRATIONS / "0001_init.sql"
    raw = path.read_bytes()
    legacy = hashlib.sha256(
        raw[:-1] if raw.endswith(b"\n") else raw
    ).hexdigest()
    assert checksum_matches(legacy, path)
    connection.applied["0001"]["checksum"] = legacy

    assert check(connection, migrations) == 0
    assert apply(connection, migrations) == 0
    assert connection.executed_migrations == [
        "0001",
        "0002",
        "0003",
        "0004",
        "0005",
        "0006",
        "0007",
        "0008",
        "0009",
        "0010",
    ]


def test_0002_is_forward_only_and_has_no_down_file() -> None:
    sql = (MIGRATIONS / "0002_linked_opportunity_fk.sql").read_text(
        encoding="utf-8"
    ).upper()

    assert "PG_CONSTRAINT" in sql
    assert "NOT VALID" in sql
    assert "VALIDATE CONSTRAINT" in sql
    assert "DROP" not in sql
    assert "INSERT INTO SCHEMA_MIGRATIONS" not in sql
    assert not (MIGRATIONS / "0002_down.sql").exists()


def test_0002_checksum_recorded_and_change_detected() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)
    assert apply(connection, migrations) == 0

    version, path = next(
        migration for migration in migrations if migration[0] == "0002"
    )
    tampered = path.with_suffix(".tampered.sql")
    tampered.write_text(path.read_text(encoding="utf-8") + "\n-- changed\n", encoding="utf-8")
    try:
        changed = [
            migration for migration in migrations if migration[0] != "0002"
        ] + [(version, tampered)]
        assert check(connection, changed) == 2
    finally:
        tampered.unlink(missing_ok=True)


def test_0001_init_checksum_is_unchanged() -> None:
    # Frozen hash for the current 0001 content. Do not edit an applied
    # migration in place; add a new migration and update this hash only with
    # an explicit schema-change approval.
    digest = hashlib.sha256(
        (MIGRATIONS / "0001_init.sql").read_bytes()
    ).hexdigest()
    assert digest == "428da16e3ea59fbeeac8e5bc0d466c761ed457cf99e1b94ae72a730d73e54400"


def test_0002_checksum_is_unchanged() -> None:
    # Frozen hash for the current 0002 content. Do not edit an applied
    # migration in place; add a new migration and update this hash only with
    # an explicit schema-change approval.
    digest = hashlib.sha256(
        (MIGRATIONS / "0002_linked_opportunity_fk.sql").read_bytes()
    ).hexdigest()
    assert digest == "4f4d940957f5b98cd4a3652beca1a48f482e3d5e4764b8aab7722e5017ab52c8"


def test_0003_corrects_superseded_by_columns() -> None:
    sql = (MIGRATIONS / "0003_screening_superseded_by_nullable.sql").read_text(
        encoding="utf-8"
    )

    assert sql.count("ALTER COLUMN superseded_by DROP DEFAULT") == 3
    assert sql.count("ALTER COLUMN superseded_by DROP NOT NULL") == 3
    assert "superseded_by <> l1_id" in sql
    assert "superseded_by <> l2_id" in sql
    assert "superseded_by <> decision_id" in sql
    assert "is_current = (superseded_by IS NULL)" in sql
    assert "do not have exactly one current row" in sql
    assert "do not reach a current row" in sql
    assert "cross-scope supersession link" in sql
    assert "0001_init.sql" not in sql
    assert "0002_linked_opportunity_fk.sql" not in sql


def test_0004_records_attempts_and_deferred_retry_state() -> None:
    sql = (MIGRATIONS / "0004_llm_call_attempts_and_deferred.sql").read_text(
        encoding="utf-8"
    ).lower()

    for required in (
        "logical_call_id",
        "attempt integer",
        "provider text",
        "error_details jsonb",
        "retry_after_seconds",
        "next_eligible_at",
        "'deferred'",
        "llm_calls_logical_attempt_unique",
    ):
        assert required in sql
    assert "truncate" not in sql
    assert "drop table" not in sql


def test_0005_adds_complete_assessment_foundation() -> None:
    sql = (MIGRATIONS / "0005_complete_assessment_work_items_and_results.sql").read_text(
        encoding="utf-8"
    ).lower()

    for required in (
        "assessment_work_items",
        "assessment_results",
        "run_protections",
        "run_reconciliations",
        "preserved_count",
        "newly_assessed_count",
        "supersedes_id",
        "is_current",
        "missing_information",
        "evidence",
        "completed_at",
        "assessment_results_current_scope_uidx",
        "assessment_results_ensure_same_scope_supersession",
    ):
        assert required in sql
    assert "drop table" not in sql
    assert "truncate" not in sql
    assert "insert into assessment_results" not in sql
    assert "update assessment_results" not in sql


def test_scope_revision_migration_is_append_only_and_constrained() -> None:
    sql = (MIGRATIONS / "0009_assessment_scope_revisions.sql").read_text(
        encoding="utf-8"
    ).lower()
    assert "create table if not exists assessment_scope_revisions" in sql
    assert "create table if not exists assessment_scope_revision_heads" in sql
    assert "raw_batch_fingerprint" in sql
    assert "context_fingerprint" in sql
    assert "raw_listing_provenance jsonb" in sql
    assert "l1_rows jsonb" in sql
    assert "parent_scope_id" in sql
    assert "drop table" not in sql
    assert "truncate" not in sql
    assert "update raw_listings" not in sql
    assert "update opportunities" not in sql
    assert "update screening_l1_results" not in sql


def test_dry_run_does_not_execute_0002() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)
    assert apply(connection, migrations, dry_run=True) == 0
    assert connection.executed_migrations == []
    assert connection.applied == {}
    assert connection.created_schema_migrations == 0


def test_changed_checksum_fails_check() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)
    apply(connection, migrations)

    version, path = migrations[0]
    tampered = path.with_suffix(".tampered.sql")
    tampered.write_text(path.read_text(encoding="utf-8") + "\n-- changed\n", encoding="utf-8")
    try:
        changed = [(version, tampered)] + migrations[1:]
        assert check(connection, changed) == 2
    finally:
        tampered.unlink(missing_ok=True)


def test_check_detects_extra_applied_version() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)
    assert apply(connection, migrations) == 0

    # 0001 is recorded but no longer present in the supplied migration set.
    reduced = migrations[1:]
    assert check(connection, reduced) == 2


def test_apply_fails_closed_on_changed_applied_checksum() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)
    assert apply(connection, migrations) == 0

    version, path = migrations[0]
    tampered = path.with_suffix(".tampered.sql")
    tampered.write_text(path.read_text(encoding="utf-8") + "\n-- changed\n", encoding="utf-8")
    try:
        changed = [(version, tampered)] + migrations[1:]
        assert apply(connection, changed) == 2
        assert connection.executed_migrations == [
        "0001",
        "0002",
        "0003",
        "0004",
        "0005",
        "0006",
        "0007",
        "0008",
        "0009",
        "0010",
    ]
    finally:
        tampered.unlink(missing_ok=True)


def test_apply_fails_closed_on_extra_applied_version() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)
    assert apply(connection, migrations) == 0

    reduced = migrations[1:]
    assert apply(connection, reduced) == 2
    assert connection.executed_migrations == [
        "0001",
        "0002",
        "0003",
        "0004",
        "0005",
        "0006",
        "0007",
        "0008",
        "0009",
        "0010",
    ]


def test_downgrade_requires_confirmation() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)
    apply(connection, migrations)

    with pytest.raises(DatabaseError):
        downgrade(
            connection,
            migrations,
            directory=MIGRATIONS,
            confirm_destructive=False,
        )
    assert "0001" in connection.applied


def test_downgrade_with_confirmation_removes_version() -> None:
    connection = FakeMigrationConnection()
    migrations = discover_migrations(MIGRATIONS)
    initial = [migration for migration in migrations if migration[0] == "0001"]
    apply(connection, initial)

    assert (
        downgrade(
            connection,
            migrations,
            directory=MIGRATIONS,
            confirm_destructive=True,
        )
        == 0
    )
    assert "0001" not in connection.applied


def test_schema_files_define_core_tables_and_columns() -> None:
    sql = (MIGRATIONS / "0001_init.sql").read_text(encoding="utf-8")
    required_tables = {
        "schema_migrations",
        "raw_listings",
        "opportunities",
        "opportunity_aliases",
        "opportunity_sources",
        "identity_reviews",
        "screening_l1_results",
        "screening_l2_results",
        "screening_decisions",
        "detailed_evaluations",
        "evaluation_dimensions",
        "employer_research",
        "url_verifications",
        "llm_calls",
        "assessment_cache",
        "idempotency_keys",
        "runs",
        "run_stages",
        "checklist_results",
        "reference_packs",
        "reference_pack_sections",
    }
    for table in required_tables:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql

    required_columns = {
        "raw_listings": "ingest_key",
        "opportunities": "ambiguity_flag",
        "opportunity_aliases": "alias_type",
        "opportunity_sources": "link_status",
        "identity_reviews": "candidate_opportunity_id",
        "screening_l1_results": "superseded_by",
        "screening_l2_results": "exclusion_rule_id",
        "screening_decisions": "derivation_rule",
        "detailed_evaluations": "finalization_status",
        "evaluation_dimensions": "dimension_name",
        "employer_research": "employer_flexibility_evidence",
        "url_verifications": "application_destination",
        "llm_calls": "idempotency_key",
        "assessment_cache": "cache_key",
        "idempotency_keys": "entity_id",
        "runs": "checkpoint",
        "run_stages": "attempt",
        "checklist_results": "check_id",
        "reference_packs": "packet_hash",
        "reference_pack_sections": "section_id",
    }
    for table, column in required_columns.items():
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql
        assert column in sql
