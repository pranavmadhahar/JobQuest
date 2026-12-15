"""Offline tests for PostgreSQL ledger persistence and operational selection.

These tests use a deterministic fake connection. They do not open PostgreSQL,
apply migrations, or call a provider.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

import pytest

from scripts.llm_calls import (
    JsonLLMCallLedger,
    LLMCallError,
    LLMCallUncertain,
)
from scripts.opportunity_repository import (
    JsonOpportunityRepository,
    PostgresOpportunityRepository,
)
from scripts.pipeline import (
    PROJECT_ROOT,
    PersistenceConfigurationError,
    PipelineDependencies,
    _default_pipeline_dependencies,
    _ledger_invoke,
    _offline_data_dir,
    run_pipeline,
)
from scripts.postgres_ledger import PostgresLLMCallLedger
from scripts.run_checkpoint import (
    JsonRunCheckpointRepository,
    PostgresRunCheckpointRepository,
)


class _LedgerCursor:
    def __init__(self, connection: "_LedgerConnection") -> None:
        self.connection = connection
        self.description: list[Any] = []
        self.rowcount = 0
        self._rows: list[dict[str, Any] | tuple[Any, ...]] = []

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self.rowcount = 0
        self._rows = []
        statement = " ".join(sql.split())

        if statement.startswith("INSERT INTO llm_calls"):
            row = {
                "call_id": params[0],
                "stage": params[1],
                "scope": params[2],
                "purpose": params[3],
                "model": params[4],
                "prompt_hash": params[5],
                "input_hash": params[6],
                "status": "INTENT_PERSISTED",
                "cost_known": False,
                "idempotency_key": params[7],
                "request_snapshot": params[8],
            }
            call_id = str(row["call_id"])
            if call_id in self.connection.calls:
                self.rowcount = 0
                return
            self.connection.calls[call_id] = row
            self.rowcount = 1
            self._rows = [(call_id,)]
            self.description = [type("Name", (), {"name": "call_id"})()]
            return

        if statement.startswith("UPDATE llm_calls"):
            set_clause = statement.split(" SET ", 1)[1].split(" WHERE ", 1)[0]
            where_clause = statement.split(" WHERE ", 1)[1]
            if "scope = %s" in where_clause:
                target = params[0]
                updated = 0
                for row in self.connection.calls.values():
                    if (
                        row.get("scope") == target
                        and row.get("status") in {"IN_FLIGHT", "INTERRUPTED/UNCERTAIN"}
                    ):
                        row["status"] = "INTERRUPTED/UNCERTAIN"
                        row["completed_at"] = "2026-12-11T00:00:00Z"
                        updated += 1
                self.rowcount = updated
                return
            match = re.search(r"call_id\s*=\s*%s", where_clause)
            if match is None:
                raise AssertionError(f"unsupported UPDATE where clause: {statement}")
            call_id = params[-1]
            assignment_values = list(params[:-1])
            updates: dict[str, Any] = {}
            value_index = 0
            pattern = re.compile(
                r"(\w+)\s*=\s*(%s(?:::jsonb)?|now\(\)|'[^']*')"
            )
            for assignment in pattern.finditer(set_clause):
                field, expression = assignment.group(1), assignment.group(2)
                if expression == "%s" or expression.startswith("%s::jsonb"):
                    updates[field] = assignment_values[value_index]
                    value_index += 1
                elif expression == "now()":
                    updates[field] = "2026-12-11T00:00:00Z"
                elif expression.startswith("'") and expression.endswith("'"):
                    updates[field] = expression[1:-1]
            if call_id not in self.connection.calls:
                self.rowcount = 0
                return
            self.connection.calls[call_id].update(updates)
            self.rowcount = 1
            return

        if statement.startswith("SELECT"):
            rows = list(self.connection.calls.values())
            if "WHERE call_id = %s" in statement:
                rows = [
                    row
                    for row in rows
                    if row.get("call_id") == params[0]
                ]
            elif "WHERE scope = %s" in statement:
                rows = [
                    row
                    for row in rows
                    if row.get("scope") == params[0]
                ]
            self._rows = rows
            self.rowcount = len(rows)
            if rows and not isinstance(rows[0], dict):
                self.description = [
                    type("Name", (), {"name": name})()
                    for name in ("call_id", "stage", "scope", "status")
                ]
            return

        raise AssertionError(f"unsupported SQL in ledger fake: {statement[:120]}")

    def fetchone(self) -> dict[str, Any] | tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[dict[str, Any] | tuple[Any, ...]]:
        return list(self._rows)

    def close(self) -> None:
        return None


class _LedgerConnection:
    def __init__(self) -> None:
        self.calls: dict[str, dict[str, Any]] = {}
        self.closed = False

    def cursor(self) -> _LedgerCursor:
        return _LedgerCursor(self)

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


def _ledger_kwargs(
    *,
    call_id: str = "call-1",
    run_id: str = "run-1",
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    return {
        "call_id": call_id,
        "stage": "L2",
        "scope": run_id,
        "purpose": "contextual_screening",
        "prompt_hash": "prompt-hash",
        "input_hash": "input-hash",
        "idempotency_key": call_id if idempotency_key is None else idempotency_key,
        "request_snapshot": {"opportunity_id": "opp-1"},
    }


def test_postgres_ledger_restart_persists_and_deduplicates() -> None:
    connection = _LedgerConnection()
    ledger = PostgresLLMCallLedger(connection)
    ledger.record_intent(**_ledger_kwargs())
    ledger.mark_in_flight("call-1")
    ledger.mark_succeeded(
        "call-1",
        output_hash="output-hash",
        tokens_input=11,
        tokens_output=7,
        cost=0.25,
        cost_known=True,
        response_snapshot={"outcome": "DEFER"},
    )

    restarted = PostgresLLMCallLedger(connection)
    assert restarted.get("call-1").status == "SUCCEEDED"
    assert restarted.get_by_idempotency("call-1").call_id == "call-1"
    assert restarted.unknown_cost_calls() == []

    with pytest.raises(LLMCallError):
        restarted.record_intent(**_ledger_kwargs())

    with pytest.raises(LLMCallError, match="idempotency_key"):
        restarted.record_intent(
            **_ledger_kwargs(call_id="call-2", idempotency_key="call-1")
        )

    invocations: list[dict[str, Any]] = []

    def invoke() -> dict[str, Any]:
        invocations.append({"should_not_run": True})
        return {"outcome": "SECOND"}

    payload = _ledger_invoke(
        restarted,
        None,
        call_id="call-1",
        stage="L2",
        scope="run-1",
        purpose="contextual_screening",
        input_value={"opportunity_id": "opp-1"},
        invoke=invoke,
    )
    assert payload == {"outcome": "DEFER"}
    assert invocations == []


def test_postgres_ledger_uncertain_call_is_reconciled_not_retried() -> None:
    connection = _LedgerConnection()
    ledger = PostgresLLMCallLedger(connection)
    ledger.record_intent(**_ledger_kwargs())
    ledger.mark_in_flight("call-1")

    reconciled = ledger.reconcile(run_id="run-1")
    assert [call.call_id for call in reconciled] == ["call-1"]
    assert ledger.get("call-1").status == "INTERRUPTED/UNCERTAIN"

    invoked: list[bool] = []

    def invoke() -> dict[str, Any]:
        invoked.append(True)
        return {"outcome": "SHOULD_NOT_HAPPEN"}

    with pytest.raises(LLMCallUncertain):
        _ledger_invoke(
            ledger,
            None,
            call_id="call-1",
            stage="L2",
            scope="run-1",
            purpose="contextual_screening",
            input_value={},
            invoke=invoke,
        )
    assert invoked == []


def test_postgres_ledger_keeps_unknown_cost_as_null() -> None:
    connection = _LedgerConnection()
    ledger = PostgresLLMCallLedger(connection)
    ledger.record_intent(**_ledger_kwargs())
    ledger.mark_in_flight("call-1")
    ledger.mark_succeeded("call-1", output_hash="output-hash", cost=None, cost_known=False)

    row = connection.calls["call-1"]
    assert row["cost"] is None
    assert row["cost_known"] is False
    assert [call.call_id for call in ledger.unknown_cost_calls()] == ["call-1"]

    restarted = PostgresLLMCallLedger(connection)
    assert restarted.get("call-1").cost is None
    assert restarted.get("call-1").cost_known is False
    assert restarted.unknown_cost_calls()[0].call_id == "call-1"


def test_default_operational_dependencies_use_postgres(
    monkeypatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    monkeypatch.setenv("JOBQUEST_DATABASE_URL", "postgresql://jobquest@localhost/jobquest")
    connection = _LedgerConnection()
    monkeypatch.setattr(
        "scripts.pipeline.connect",
        lambda settings: connection,
    )

    dependencies = _default_pipeline_dependencies()

    assert isinstance(
        dependencies.opportunity_repository, PostgresOpportunityRepository
    )
    assert isinstance(
        dependencies.run_checkpoint_repository, PostgresRunCheckpointRepository
    )
    assert isinstance(dependencies.ledger, PostgresLLMCallLedger)
    assert dependencies.owns_connection is True
    assert dependencies.opportunity_repository.connection is connection
    assert dependencies.run_checkpoint_repository.connection is connection
    assert dependencies.ledger.connection is connection


def test_offline_data_dir_is_stable_for_relative_paths(
    monkeypatch,
    tmp_path,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JOBQUEST_DATA_DIR", "relative-offline")

    assert _offline_data_dir() == PROJECT_ROOT / "relative-offline"


def test_missing_database_configuration_fails_closed(
    monkeypatch,
    tmp_path,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    for name in (
        "JOBQUEST_DATABASE_URL",
        "JOBQUEST_DB_HOST",
        "JOBQUEST_DB_NAME",
        "JOBQUEST_DB_USER",
        "JOBQUEST_DB_PASSWORD",
    ):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(Exception, match="required"):
        run_pipeline(
            run_id="run-missing-db",
            raw_listings=[{"job_title": "Engineer", "company": "Acme"}],
            candidate={"schema_version": 1},
            preferences={},
            manifest="references/manifest.yaml",
        )


def test_postgres_mode_refuses_json_fallback(
    monkeypatch,
    tmp_path,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")

    dependencies = PipelineDependencies(
        opportunity_repository=JsonOpportunityRepository(tmp_path / "opportunities.json"),
        run_checkpoint_repository=JsonRunCheckpointRepository(tmp_path / "checkpoint.json"),
        ledger=JsonLLMCallLedger(tmp_path / "ledger.json"),
    )

    with pytest.raises(PersistenceConfigurationError, match="refusing to silently"):
        run_pipeline(
            run_id="run-json-fallback",
            raw_listings=[{"job_title": "Engineer", "company": "Acme"}],
            candidate={"schema_version": 1},
            preferences={},
            manifest="references/manifest.yaml",
            dependencies=dependencies,
        )


def test_json_mode_uses_explicit_json_repositories(
    monkeypatch,
    tmp_path,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")
    monkeypatch.setenv("JOBQUEST_DATA_DIR", str(tmp_path))

    dependencies = _default_pipeline_dependencies()

    assert isinstance(
        dependencies.opportunity_repository, JsonOpportunityRepository
    )
    assert isinstance(
        dependencies.run_checkpoint_repository, JsonRunCheckpointRepository
    )
    assert isinstance(dependencies.ledger, JsonLLMCallLedger)
