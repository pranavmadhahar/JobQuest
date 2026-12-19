"""Disposable PostgreSQL integration tests for migrations 0001-0005.

These tests are skipped unless JOBQUEST_IT_DATABASE_URL points at a disposable
database with migrations 0001-0005 applied. They never create, drop, or repair
the operational database. Prepare a disposable database and run:

    createdb jobquest_it_stage3
    JOBQUEST_DATABASE_URL=... python -m scripts.migrate
    JOBQUEST_IT_DATABASE_URL=... pytest tests/test_jobquest_postgres_integration.py -q
"""

from __future__ import annotations

import importlib.util
import os
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import psycopg
import pytest

DSN = os.environ.get("JOBQUEST_IT_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DSN,
    reason="set JOBQUEST_IT_DATABASE_URL to a disposable migrated database",
)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = str((ROOT / "references/manifest.yaml").resolve())


def _load_offline_helpers():
    spec = importlib.util.spec_from_file_location(
        "jq_offline_helpers", ROOT / "tests/test_jobquest_run_offline.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


helpers = _load_offline_helpers()


def _connect() -> psycopg.Connection:
    assert DSN is not None
    return psycopg.connect(DSN)


def _scalar(conn: psycopg.Connection, sql: str, params: tuple[Any, ...] = ()) -> Any:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()[0]


def _pg_raw(index: str) -> dict[str, Any]:
    # Keep each integration case isolated even when reusing a disposable
    # database that already contains earlier fixtures.
    index = f"{index}-{uuid.uuid4().hex[:8]}"
    raw = helpers._raw(index)
    raw["retrieved_at"] = "2026-12-17T00:00:00Z"
    raw["first_seen_at"] = "2026-12-17T00:00:00Z"
    raw["last_seen_at"] = "2026-12-17T00:00:00Z"
    suffix = uuid.uuid4().hex[:8]
    raw["ingest_key"] = f"posting:jooble:it-{suffix}"
    raw["source_job_id"] = f"it-{suffix}"
    raw["source_posting_id"] = f"it-{suffix}"
    raw["raw_listing_id"] = f"raw_it_{suffix}"
    return raw


def _deps(conn: psycopg.Connection, **overrides: Any):
    dependencies = helpers.PipelineDependencies(
        opportunity_repository=helpers.PostgresOpportunityRepository(conn),
        run_checkpoint_repository=helpers.PostgresRunCheckpointRepository(conn),
        ledger=helpers.PostgresLLMCallLedger(conn),
        connection=conn,
        owns_connection=False,
        default_research={"basis": "integration"},
        default_verification_attempts=helpers._verification_attempts(),
    )
    return replace(dependencies, **overrides)


def _run(
    conn: psycopg.Connection,
    *,
    run_id: str,
    raw: dict[str, Any],
    l2_handler: Any,
    evaluation_handler: Any = helpers._approved_evaluation_handler,
    **dependencies_overrides: Any,
):
    from scripts.pipeline import run_pipeline

    dependencies = _deps(conn, **dependencies_overrides)
    return run_pipeline(
        run_id=run_id,
        raw_listings=[raw],
        candidate={"schema_version": 1},
        preferences={},
        manifest=MANIFEST,
        dependencies=dependencies,
        l2_handler=l2_handler,
        evaluation_handler=evaluation_handler,
        allow_offline_handlers=True,
    )


def test_schema_and_migrations_0008() -> None:
    from scripts.jobquest_db import assert_schema_version

    with _connect() as conn:
        assert assert_schema_version(conn) == "0008"
        with conn.cursor() as cur:
            cur.execute(
                "SELECT to_regclass('public.llm_calls') IS NOT NULL"
            )
            assert cur.fetchone()[0]
            cur.execute(
                "SELECT count(*) FROM pg_indexes "
                "WHERE schemaname='public' "
                "AND indexname='llm_calls_logical_attempt_unique'"
            )
            assert cur.fetchone()[0] == 1
            cur.execute(
                "SELECT to_regclass('public.run_completion_ledgers') IS NOT NULL"
            )
            assert cur.fetchone()[0]


def test_durable_commit_and_reopen() -> None:
    from scripts.jobquest_db import commit

    run_id = f"it-durable-{uuid.uuid4().hex[:8]}"
    raw = _pg_raw("durable")
    conn = _connect()
    try:
        result = _run(
            conn,
            run_id=run_id,
            raw=raw,
            l2_handler=helpers._approved_l2_handler,
        )
        assert result.status == "Completed", result.errors
        commit(conn)
    finally:
        conn.close()

    with _connect() as conn:
        assert _scalar(
            conn,
            "SELECT count(*) FROM raw_listings WHERE ingest_key=%s",
            (raw["ingest_key"],),
        ) == 1
        assert _scalar(
            conn,
            "SELECT count(*) FROM opportunities WHERE canonical_url=%s",
            (raw["canonical_url"],),
        ) == 1
        assert _scalar(
            conn,
            "SELECT count(*) FROM llm_calls WHERE scope=%s "
            "AND position('l2:' in logical_call_id) = 1",
            (run_id,),
        ) >= 1
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM runs WHERE run_id=%s", (run_id,))
            row = cur.fetchone()
        assert row is not None and row[0] == "Completed", row


def test_deferred_resume_on_postgres() -> None:
    from scripts.jobquest_db import commit

    run_id = f"it-deferred-{uuid.uuid4().hex[:8]}"
    raw = _pg_raw("deferred")
    attempts = {"n": 0}

    def deferred_l2(opportunity: Any, l1: Any) -> dict[str, Any]:
        attempts["n"] += 1
        raise helpers.LLMCallRateLimited(
            "rate limited",
            http_status=429,
            headers={"Retry-After": "60"},
            body={"error": {"code": "rate_limited"}},
            provider="nous",
            model="upstage/solar-mini-4-5:free",
        )

    conn = _connect()
    try:
        first = _run(
            conn,
            run_id=run_id,
            raw=raw,
            l2_handler=deferred_l2,
        )
        assert first.status == "Partial", first.errors
        assert len(first.coverage["deferred_llm_calls"]) == 1
        commit(conn)
    finally:
        conn.close()

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE llm_calls SET next_eligible_at=now() - interval '1 hour' "
                "WHERE scope=%s AND status='DEFERRED'",
                (run_id,),
            )
            assert cur.rowcount == 1
        commit(conn)

    conn = _connect()
    try:
        second = _run(
            conn,
            run_id=run_id,
            raw=raw,
            l2_handler=helpers._approved_l2_handler,
        )
        assert second.status == "Completed", second.errors
        commit(conn)
    finally:
        conn.close()

    with _connect() as conn:
        logical = first.coverage["deferred_llm_calls"][0]["logical_call_id"]
        assert _scalar(
            conn,
            "SELECT count(*) FROM llm_calls WHERE scope=%s AND logical_call_id=%s",
            (run_id, logical),
        ) == 2
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status FROM llm_calls WHERE scope=%s AND logical_call_id=%s "
                "ORDER BY attempt",
                (run_id, logical),
            )
            statuses = [row[0] for row in cur.fetchall()]
        assert statuses == ["DEFERRED", "SUCCEEDED"], statuses


def test_advisory_lock_contention() -> None:
    from scripts.jobquest_db import acquire_run_lock, release_run_lock

    run_id = f"it-lock-{uuid.uuid4().hex[:8]}"
    first = _connect()
    second = _connect()
    try:
        assert acquire_run_lock(first, run_id) is True
        assert acquire_run_lock(second, run_id) is False
    finally:
        release_run_lock(first, run_id)
        first.close()
        second.close()


def test_invalid_output_correction_on_postgres() -> None:
    from scripts.jobquest_db import commit

    run_id = f"it-invalid-{uuid.uuid4().hex[:8]}"
    raw = _pg_raw("invalid")
    state = {"invalid": True}

    def invalid_l2(opportunity: Any, l1: Any) -> dict[str, Any]:
        if state["invalid"]:
            state["invalid"] = False
            return {"outcome": "bogus"}
        return helpers._approved_l2_handler(opportunity, l1)

    def correction(opportunity: Any, l1: Any, reason: str) -> dict[str, Any]:
        return helpers._approved_l2_handler(opportunity, l1)

    conn = _connect()
    try:
        result = _run(
            conn,
            run_id=run_id,
            raw=raw,
            l2_handler=invalid_l2,
            l2_correction_handler=correction,
        )
        assert result.status == "Completed", result.errors
        commit(conn)
    finally:
        conn.close()

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, count(*) FROM llm_calls WHERE scope=%s "
                "AND position('l2:' in logical_call_id) = 1 "
                "GROUP BY status",
                (run_id,),
            )
            rows = cur.fetchall()
        assert ("INVALID_OUTPUT", 1) in rows, rows
        with conn.cursor() as cur:
            cur.execute(
                "SELECT logical_call_id FROM llm_calls "
                "WHERE scope=%s AND status='SUCCEEDED'",
                (run_id,),
            )
            call_ids = [str(call_id) for (call_id,) in cur.fetchall()]
        assert any(call_id.endswith(":correction:1") for call_id in call_ids)


def test_provider_error_recorded_without_retry() -> None:
    from scripts.jobquest_db import commit

    run_id = f"it-error-{uuid.uuid4().hex[:8]}"
    raw = _pg_raw("error")

    def failing_l2(opportunity: Any, l1: Any) -> dict[str, Any]:
        raise helpers.LLMCallProviderError(
            "provider failure",
            http_status=500,
            provider="nous",
            model="upstage/solar-mini-4-5:free",
        )

    conn = _connect()
    try:
        dependencies = _deps(conn)
        from scripts.pipeline import run_pipeline

        with pytest.raises(Exception):
            run_pipeline(
                run_id=run_id,
                raw_listings=[raw],
                candidate={"schema_version": 1},
                preferences={},
                manifest=MANIFEST,
                dependencies=dependencies,
                l2_handler=failing_l2,
                evaluation_handler=helpers._approved_evaluation_handler,
                allow_offline_handlers=True,
            )
        commit(conn)
    finally:
        conn.close()

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, count(*) FROM llm_calls WHERE scope=%s "
                "AND position('l2:' in logical_call_id) = 1 "
                "GROUP BY status",
                (run_id,),
            )
            rows = cur.fetchall()
        assert ("FAILED_KNOWN", 1) in rows, rows
        assert all(status != "DEFERRED" for status, _ in rows), rows
