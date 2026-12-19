"""Focused offline tests for PostgreSQL helper fixes and schema version.

These tests use fake connections; they do not open PostgreSQL.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from scripts.jobquest_db import (
    SCHEMA_VERSION,
    DatabaseError,
    acquire_run_lock,
    assert_schema_version,
    commit,
    rollback,
)
from scripts.llm_calls import LLMCallError
from scripts.postgres_ledger import PostgresLLMCallLedger
from scripts.run_checkpoint import (
    RunCheckpointError,
    PostgresRunCheckpointRepository,
)
from scripts.migrate import discover_migrations

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "migrations"


class _LockCursor:
    def __init__(self, connection: "_LockConnection") -> None:
        self.connection = connection
        self._one = None

    def execute(self, sql: str, params: tuple = ()) -> None:
        self.connection.statements.append((sql, params))
        normalized = " ".join(sql.split())

        if normalized.startswith("SET lock_timeout"):
            raise AssertionError("acquire_run_lock must not use parameterized SET")

        if "set_config('lock_timeout'" in normalized:
            self._one = (None,)
        elif "pg_try_advisory_lock" in normalized:
            self._one = (True,)
        elif "pg_advisory_unlock" in normalized:
            self._one = (True,)
        else:
            raise AssertionError(f"unexpected lock SQL: {normalized[:120]}")

    def fetchone(self):
        return self._one

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class _LockConnection:
    def __init__(self) -> None:
        self.statements: list[tuple[str, tuple]] = []

    def cursor(self) -> _LockCursor:
        return _LockCursor(self)


def test_acquire_run_lock_uses_set_config_not_parameterized_set() -> None:
    connection = _LockConnection()

    assert acquire_run_lock(connection, "run-1") is True

    sql_text = " ".join(sql for sql, _ in connection.statements)
    assert "set_config('lock_timeout'" in sql_text
    assert "SET lock_timeout" not in sql_text
    assert "pg_try_advisory_lock" in sql_text


def test_schema_version_matches_final_migration() -> None:
    versions = [version for version, _ in discover_migrations(MIGRATIONS)]

    assert SCHEMA_VERSION == "0006"
    assert SCHEMA_VERSION == max(versions)


class _VersionCursor:
    def __init__(self, connection: "_VersionConnection") -> None:
        self.connection = connection

    def execute(self, sql: str, params: tuple = ()) -> None:
        if "SELECT version FROM schema_migrations" not in sql:
            raise AssertionError(f"unexpected version SQL: {sql[:120]}")

    def fetchone(self):
        return (self.connection.version,)

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class _VersionConnection:
    def __init__(self, version: str) -> None:
        self.version = version

    def cursor(self) -> _VersionCursor:
        return _VersionCursor(self)


def test_assert_schema_version_accepts_final_and_rejects_stale() -> None:
    assert assert_schema_version(_VersionConnection("0006")) == "0006"

    with pytest.raises(DatabaseError):
        assert_schema_version(_VersionConnection("0005"))


def test_commit_and_rollback_require_connection_methods() -> None:
    with pytest.raises(DatabaseError, match="commit"):
        commit(_VersionConnection("0003"))
    with pytest.raises(DatabaseError, match="rollback"):
        rollback(_VersionConnection("0003"))


class _RecordingLedgerCursor:
    def __init__(self, connection: "_RecordingLedgerConnection") -> None:
        self.connection = connection
        self.description = [type("Name", (), {"name": "call_id"})()]
        self.rowcount = 0
        self._rows: list[tuple[str]] = []

    def execute(self, sql: str, params: tuple = ()) -> None:
        normalized = " ".join(sql.split())
        if normalized.startswith("SELECT call_id, stage, scope, purpose"):
            self._rows = []
            self.rowcount = 0
        elif normalized.startswith("INSERT INTO llm_calls"):
            self.connection.inserts.append(params)
            self._rows = [(params[0],)]
            self.rowcount = 1
        else:
            raise AssertionError(f"unexpected ledger SQL: {normalized[:120]}")

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return None


class _RecordingLedgerConnection:
    def __init__(self) -> None:
        self.inserts: list[tuple] = []

    def cursor(self) -> _RecordingLedgerCursor:
        return _RecordingLedgerCursor(self)


def test_postgres_ledger_empty_idempotency_key_is_stored_as_null() -> None:
    connection = _RecordingLedgerConnection()
    ledger = PostgresLLMCallLedger(connection)
    base = {
        "call_id": "call-1",
        "stage": "L2",
        "scope": "run-1",
        "purpose": "contextual_screening",
        "prompt_hash": "prompt-hash",
        "input_hash": "input-hash",
        "idempotency_key": "",
        "request_snapshot": {},
    }

    ledger.record_intent(**base)
    ledger.record_intent(**{**base, "call_id": "call-2"})

    assert len(connection.inserts) == 2
    assert all(params[10] is None for params in connection.inserts)


class _CheckpointCursor:
    def __init__(self, connection: "_CheckpointConnection") -> None:
        self.connection = connection
        self.description: list[object] = []
        self.rowcount = 0
        self._rows: list[dict[str, object]] = []

    def execute(self, sql: str, params: tuple = ()) -> None:
        normalized = " ".join(sql.split())
        if normalized.startswith("INSERT INTO runs") or normalized.startswith(
            "UPDATE runs"
        ):
            self.connection.run_row = {
                "run_id": params[0],
                "candidate_id": params[1],
                "policy_id": params[2],
                "status": params[3],
                "current_stage": params[4],
                "checkpoint": json.loads(params[5])
                if isinstance(params[5], str)
                else params[5],
                "finished_at": params[6],
            }
            self.rowcount = 1
        elif normalized.startswith("INSERT INTO run_stages") or normalized.startswith(
            "UPDATE run_stages"
        ):
            self.connection.stage_rows.append(
                (params[0], params[1], 1, params[2])
            )
            self.rowcount = 1
        elif normalized.startswith("SELECT status, checkpoint FROM runs"):
            self._rows = [self.connection.run_row] if self.connection.run_row else []
            self.rowcount = len(self._rows)
        else:
            raise AssertionError(f"unexpected checkpoint SQL: {normalized[:120]}")

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return None


class _CheckpointConnection:
    def __init__(self) -> None:
        self.run_row: dict[str, object] | None = None
        self.stage_rows: list[tuple[str, str, int, str]] = []

    def cursor(self) -> _CheckpointCursor:
        return _CheckpointCursor(self)


def test_postgres_checkpoint_round_trip() -> None:
    connection = _CheckpointConnection()
    repository = PostgresRunCheckpointRepository(connection)
    payload = {
        "run_id": "run-1",
        "status": "Partial",
        "stages": {"L1": "completed", "L2": "running"},
        "evaluations": [{"opportunity_id": "opp-1"}],
        "decisions": [],
        "tracker_rows": [],
        "opportunity_states": {"opp-1": {}},
        "result": None,
    }

    repository.put(
        "run-1",
        payload,
        candidate_id="candidate-1",
        policy_id="policy-1",
    )
    restored = repository.get("run-1")

    assert restored is not None
    assert restored["status"] == "Partial"
    assert restored["stages"] == payload["stages"]
    assert restored["evaluations"] == payload["evaluations"]
    assert connection.run_row is not None
    assert connection.run_row["candidate_id"] == "candidate-1"
    assert connection.run_row["policy_id"] == "policy-1"
    assert ("run-1", "L2", 1, "running") in connection.stage_rows


def test_postgres_checkpoint_rejects_non_object_checkpoint() -> None:
    connection = _CheckpointConnection()
    connection.run_row = {
        "status": "Partial",
        "checkpoint": "not-json-object",
    }
    repository = PostgresRunCheckpointRepository(connection)

    with pytest.raises(RunCheckpointError, match="not a JSON object"):
        repository.get("run-1")


class _TransitionCursor:
    def __init__(self, connection: "_TransitionConnection") -> None:
        self.connection = connection
        self.description: list[object] = []
        self.rowcount = 0
        self._rows: list[object] = []

    def execute(self, sql: str, params: tuple = ()) -> None:
        normalized = " ".join(sql.split())
        if normalized.startswith("INSERT INTO llm_calls"):
            self.connection.rows[str(params[0])] = {
                "call_id": params[0],
                "stage": params[1],
                "scope": params[2],
                "purpose": params[3],
                "model": params[4],
                "prompt_hash": params[5],
                "input_hash": params[6],
                "output_hash": "",
                "status": "INTENT_PERSISTED",
                "tokens_input": None,
                "tokens_output": None,
                "cost": None,
                "cost_known": False,
                "error_category": "",
                "error_message": "",
                "idempotency_key": params[7],
                "started_at": "",
                "completed_at": "",
                "request_snapshot": params[8],
                "response_snapshot": {},
            }
            self.rowcount = 1
            self._rows = [(params[0],)]
            self.description = [type("Name", (), {"name": "call_id"})()]
        elif normalized.startswith("UPDATE llm_calls"):
            self.connection.updates.append(normalized)
            call_id = str(params[-1])
            row = self.connection.rows.get(call_id)
            if row is None:
                self.rowcount = 0
                return
            where = normalized.split(" WHERE ", 1)[1]
            if not _status_guard_allows(str(row.get("status")), where):
                self.rowcount = 0
                return
            self.rowcount = 1
            self._rows = [row]
        elif normalized.startswith("SELECT"):
            if "WHERE call_id = %s" in normalized:
                row = self.connection.rows.get(str(params[0]))
                self._rows = [row] if row else []
            elif "FROM llm_calls" in normalized:
                self._rows = list(self.connection.rows.values())
            else:
                self._rows = []
            self.rowcount = len(self._rows)
        else:
            raise AssertionError(f"unexpected ledger SQL: {normalized[:120]}")

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return None


class _TransitionConnection:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, object]] = {}
        self.updates: list[str] = []

    def cursor(self) -> _TransitionCursor:
        return _TransitionCursor(self)


def _status_guard_allows(status: str, where: str) -> bool:
    match = re.search(r"status\s+(NOT\s+)?IN\s*\(([^)]*)\)|status\s*=\s*'([^']*)'", where)
    if match is None:
        return False
    if match.group(1) is not None:
        excluded = {part.strip().strip("'") for part in match.group(2).split(",")}
        return status not in excluded
    if match.group(2) is not None:
        allowed = {part.strip().strip("'") for part in match.group(2).split(",")}
        return status in allowed
    return status == match.group(3)


def _seed_transition_row(
    connection: "_TransitionConnection",
    call_id: str,
    status: str,
) -> None:
    connection.rows[call_id] = {
        "call_id": call_id,
        "stage": "L2",
        "scope": "run-1",
        "purpose": "contextual_screening",
        "model": "",
        "prompt_hash": "prompt-hash",
        "input_hash": "input-hash",
        "output_hash": "",
        "status": status,
        "tokens_input": None,
        "tokens_output": None,
        "cost": None,
        "cost_known": False,
        "error_category": "",
        "error_message": "",
        "idempotency_key": "",
        "started_at": "",
        "completed_at": "",
        "request_snapshot": {},
        "response_snapshot": {},
    }


def test_postgres_ledger_transitions_guard_invalid_states() -> None:
    connection = _TransitionConnection()
    _seed_transition_row(connection, "call-in-flight", "SUCCEEDED")
    _seed_transition_row(connection, "call-succeeded", "SUCCEEDED")
    _seed_transition_row(connection, "call-failed", "SUCCEEDED")
    _seed_transition_row(connection, "call-interrupted", "SUCCEEDED")
    _seed_transition_row(connection, "call-invalid-output", "FAILED_KNOWN")
    _seed_transition_row(connection, "call-rejected", "FAILED_KNOWN")
    _seed_transition_row(connection, "call-cached", "SUCCEEDED")
    _seed_transition_row(connection, "call-correction", "SUCCEEDED")
    ledger = PostgresLLMCallLedger(connection)

    invalid_actions = [
        ("call-in-flight", lambda: ledger.mark_in_flight("call-in-flight")),
        ("call-succeeded", lambda: ledger.mark_succeeded("call-succeeded", output_hash="output-hash")),
        ("call-failed", lambda: ledger.mark_failed("call-failed", error_category="provider")),
        ("call-interrupted", lambda: ledger.mark_interrupted("call-interrupted", reason="restart")),
        ("call-invalid-output", lambda: ledger.mark_invalid_output("call-invalid-output", reason="bad")),
        ("call-rejected", lambda: ledger.mark_rejected("call-rejected", reason="bad")),
        ("call-cached", lambda: ledger.mark_cached_reused("call-cached", output_hash="output-hash")),
        ("call-correction", lambda: ledger.mark_correction_succeeded("call-correction", output_hash="output-hash")),
    ]

    for call_id, action in invalid_actions:
        with pytest.raises(LLMCallError, match="unknown or stale LLM call"):
            action()

    guards = [
        "status IN ('INTENT_PERSISTED', 'IN_FLIGHT')",
        "status IN ('IN_FLIGHT', 'INTENT_PERSISTED')",
        "status NOT IN ('SUCCEEDED', 'CACHED_REUSED')",
        "status NOT IN ('SUCCEEDED', 'CACHED_REUSED')",
        "status IN ('INTENT_PERSISTED', 'IN_FLIGHT', 'SUCCEEDED')",
        "status = 'SUCCEEDED'",
        "status = 'INTENT_PERSISTED'",
        "status = 'INVALID_OUTPUT'",
    ]
    assert len(connection.updates) == len(invalid_actions)
    for update, expected in zip(connection.updates, guards):
        assert f"AND ({expected})" in update
