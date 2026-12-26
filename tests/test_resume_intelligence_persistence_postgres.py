"""Live PostgreSQL integration tests for Resume Intelligence persistence.

Run only against an explicitly designated disposable database with migration
0010 applied, for example::

    export JOBQUEST_IT_DATABASE_URL='postgresql://jobquest@127.0.0.1:5432/jobquest_it_disposable_20261221t162000z'
    export PGPASSFILE="$PWD/disposable.pgpass"
    export JOBQUEST_IT_RESUME_TEST_DB=jobquest_it_disposable_20261221t162000z
    pytest tests/test_resume_intelligence_persistence_postgres.py -q

For the execution 08 controlled test, additionally set::

    export JOBQUEST_IT_RESUME_STATE_DIR=/path/to/wp2-resume-recovery-20261225-08
    export JOBQUEST_IT_DOWNSTREAM_PAYLOAD=/path/to/wp2-..._downstream_payload.json

The tests are non-destructive: they never truncate or delete existing rows.
Synthetic tests use unique run IDs and intentionally leave their rows in the
disposable database so the append-only table remains auditable.
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg.rows import dict_row

from scripts import (
    resume_intelligence_integration as integration,
    resume_intelligence_persistence as persistence,
)
from scripts.resume_access import DocumentIdentity, DocumentStructure, ExtractionResult
from tests.test_resume_intelligence_core_offline import (
    CANDIDATE,
    FOUR_JOBS,
    RESUME,
)
from tests.test_resume_intelligence_persistence_offline import (
    _prepare_recovery,
    _submit,
    _valid_completion,
)

DSN = os.environ.get("JOBQUEST_IT_DATABASE_URL")
DESIGNATED = os.environ.get("JOBQUEST_IT_RESUME_TEST_DB")
STATE_DIR = os.environ.get("JOBQUEST_IT_RESUME_STATE_DIR")
DOWNSTREAM_PAYLOAD = os.environ.get(
    "JOBQUEST_IT_DOWNSTREAM_PAYLOAD",
    "wp2-resume-recovery-20261225-08_downstream_payload.json",
)

pytestmark = pytest.mark.skipif(
    not DSN or not DESIGNATED,
    reason="set JOBQUEST_IT_DATABASE_URL and JOBQUEST_IT_RESUME_TEST_DB to a disposable database",
)


def _new_run_id() -> str:
    return f"it-resume-pg-{uuid.uuid4().hex}"


def _pg_recovery(
    tmp_path: Path,
    *,
    run_id: str,
    execution_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a correction-exhausted parent/child state and persist the child."""

    data_dir = tmp_path / "data"
    _prepare_recovery(
        data_dir,
        run_id=run_id,
        child_execution_id=execution_id,
    )
    completion = _valid_completion()
    submitted = _submit(
        data_dir,
        run_id=run_id,
        execution_id=execution_id,
        completion=completion,
        postgres=True,
    )
    assert submitted["ok"], submitted.get("error")
    return completion, submitted


def _row(
    connection: psycopg.Connection[Any],
    *,
    run_id: str,
    execution_id: str,
) -> dict[str, Any] | None:
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT run_id, execution_id, result_sha256, completion_hash,
                   result_payload, opportunity_ids, supersedes_execution
            FROM resume_intelligence_results
            WHERE run_id = %s AND execution_id = %s
            """,
            (run_id, execution_id),
        )
        return cursor.fetchone()


@pytest.fixture(autouse=True)
def _pg_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    assert DSN is not None and DESIGNATED is not None
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    monkeypatch.setenv("JOBQUEST_DATABASE_URL", DSN)
    with psycopg.connect(DSN) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user")
            database, user = cursor.fetchone()
            assert database == DESIGNATED
            assert database.startswith("jobquest_it_disposable_")
            assert user == "jobquest"
            cursor.execute(
                "SELECT to_regclass('public.resume_intelligence_results') IS NOT NULL"
            )
            assert cursor.fetchone()[0] is True
            cursor.execute(
                "SELECT count(*) FROM schema_migrations WHERE version = '0010'"
            )
            assert cursor.fetchone()[0] == 1


def test_persist_readback_hash_provenance_and_downstream(
    tmp_path: Path,
) -> None:
    run_id = _new_run_id()
    execution_id = "it-exec-1"
    _, submitted = _pg_recovery(
        tmp_path, run_id=run_id, execution_id=execution_id
    )
    source = submitted["result"]
    assert submitted["persistence"]["stored"] is True
    assert submitted["persistence"]["readback_verified"] is True

    with psycopg.connect(DSN) as connection:
        persisted = persistence.read_result(
            connection, run_id=run_id, execution_id=execution_id
        )
        summary = persisted.verify()
        assert summary["ok"] is True
        assert summary["run_id"] == run_id
        assert summary["execution_id"] == execution_id
        assert summary["completion_hash"] == source["execution"]["completion_hash"]
        assert summary["result_sha256"] == persistence._result_sha256(source)
        assert summary["request_manifest_sha256"] == (
            source["execution"]["request_binding"]["request_manifest_sha256"]
        )
        assert summary["prompt_sha256"] == source["execution"]["request_binding"][
            "prompt_sha256"
        ]
        assert summary["evidence_fingerprint"] == (
            source["execution"]["request_binding"]["evidence_fingerprint"]
        )
        assert summary["opportunity_ids"] == source["opportunity_ids"]
        assert persisted.supersedes_execution == source["execution"][
            "supersedes_execution"
        ]

        analysis = persisted.analysis()
        assert len(analysis.evidence) == len(source["evidence"])
        assert len(analysis.recommendations) == len(source["recommendations"])
        assert len(analysis.ats_assessment.findings) == len(
            source["ats_assessment"]["findings"]
        )
        assert analysis.opportunity_ids == source["opportunity_ids"]

        report = integration.build_report(
            analysis,
            opportunities=FOUR_JOBS,
            resume_source="pg integration test",
            resume_evidence=integration.load_resume_for_integration(
                CANDIDATE,
                resume_text=RESUME,
                resume_reference="resume.txt",
            ),
            opportunity_source="pg integration test",
            level=str(source["level"]),
        )
        assert source["recommendations"][0]["recommendation_id"] in report

        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT count(*) AS count
                FROM resume_intelligence_results
                WHERE run_id = %s AND execution_id = %s
                """,
                (run_id, execution_id),
            )
            assert cursor.fetchone()["count"] == 1


def test_identical_submission_is_idempotent(tmp_path: Path) -> None:
    run_id = _new_run_id()
    execution_id = "it-exec-idempotent"
    completion, _ = _pg_recovery(
        tmp_path, run_id=run_id, execution_id=execution_id
    )

    with psycopg.connect(DSN) as connection:
        before = persistence.read_result(
            connection, run_id=run_id, execution_id=execution_id
        )
        before_sha = before.result_sha256
        before_completion = before.completion_hash

    second = _submit(
        tmp_path / "data",
        run_id=run_id,
        execution_id=execution_id,
        completion=completion,
        postgres=True,
    )
    assert second["ok"] is True
    assert second["reused"] is True

    with psycopg.connect(DSN) as connection:
        after = persistence.read_result(
            connection, run_id=run_id, execution_id=execution_id
        )
        assert after.result_sha256 == before_sha
        assert after.completion_hash == before_completion
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT count(*) AS count
                FROM resume_intelligence_results
                WHERE run_id = %s AND execution_id = %s
                """,
                (run_id, execution_id),
            )
            assert cursor.fetchone()["count"] == 1


def test_conflicting_submission_is_rejected_without_overwrite(
    tmp_path: Path,
) -> None:
    run_id = _new_run_id()
    execution_id = "it-exec-conflict"
    _, first = _pg_recovery(
        tmp_path, run_id=run_id, execution_id=execution_id
    )
    source = first["result"]

    state_dir = tmp_path / "data" / "resume_intelligence" / run_id / "executions" / execution_id
    result_path = state_dir / "result.json"
    before_bytes = result_path.read_bytes()
    with psycopg.connect(DSN) as connection:
        before_row = _row(
            connection, run_id=run_id, execution_id=execution_id
        )
        assert before_row is not None
        before_sha = before_row["result_sha256"]
        before_completion = before_row["completion_hash"]

    second_completion = _valid_completion(
        recommendation_id="ri-002",
        wording="A different suggested wording",
        claim_id="c-002",
    )
    second = _submit(
        tmp_path / "data",
        run_id=run_id,
        execution_id=execution_id,
        completion=second_completion,
        postgres=True,
    )
    assert second["ok"] is False
    assert "successful result already exists" in second["error"]["message"].lower()
    assert result_path.read_bytes() == before_bytes

    with psycopg.connect(DSN) as connection:
        after_row = _row(connection, run_id=run_id, execution_id=execution_id)
        assert after_row is not None
        assert after_row["result_sha256"] == before_sha
        assert after_row["completion_hash"] == before_completion
        assert after_row["result_payload"] == before_row["result_payload"]
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT count(*) AS count
                FROM resume_intelligence_results
                WHERE run_id = %s AND execution_id = %s
                """,
                (run_id, execution_id),
            )
            assert cursor.fetchone()["count"] == 1

    # Directly exercise the persistence conflict guard with a valid but different
    # payload for the same execution key. The existing row must not be updated.
    altered = json.loads(json.dumps(source))
    altered["recommendations"][0]["suggested_wording"] = "Tampered wording"
    altered["execution"]["completion_hash"] = "f" * 64
    altered_result_sha = persistence._result_sha256(altered)
    with psycopg.connect(DSN) as connection:
        with pytest.raises(persistence.ConflictingResult):
            persistence.persist_result(
                connection,
                run_id=run_id,
                execution_id=execution_id,
                result_payload=altered,
                result_sha256=altered_result_sha,
                completion_hash="f" * 64,
                completion_canonicalization="v2",
                request_binding=source["execution"]["request_binding"],
                supersedes_execution=source["execution"]["supersedes_execution"],
                execution_sha256="1" * 64,
                ledger_sha256="2" * 64,
            )
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT result_sha256, completion_hash
                FROM resume_intelligence_results
                WHERE run_id = %s AND execution_id = %s
                """,
                (run_id, execution_id),
            )
            row = cursor.fetchone()
        assert row["result_sha256"] == before_sha
        assert row["completion_hash"] == before_completion


def test_missing_record_raises_result_not_found(tmp_path: Path) -> None:
    run_id = _new_run_id()
    execution_id = "missing-exec"
    with psycopg.connect(DSN) as connection:
        with pytest.raises(persistence.ResultNotFound):
            persistence.read_result(
                connection, run_id=run_id, execution_id=execution_id
            )


def test_malformed_record_is_rejected(tmp_path: Path) -> None:
    run_id = _new_run_id()
    execution_id = "it-exec-malformed-base"
    _, submitted = _pg_recovery(
        tmp_path, run_id=run_id, execution_id=execution_id
    )
    source = submitted["result"]

    malformed_execution = "it-exec-malformed"
    with psycopg.connect(DSN) as connection:
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                INSERT INTO resume_intelligence_results (
                    run_id, execution_id, schema_version, result_payload,
                    result_sha256, completion_hash, completion_canonicalization,
                    request_manifest_sha256, prompt_sha256, evidence_fingerprint,
                    opportunity_ids, candidate_id, resume_reference,
                    supersedes_execution, execution_sha256, ledger_sha256
                )
                SELECT
                    run_id, %s, schema_version, result_payload,
                    repeat('0', 64), repeat('f', 64),
                    completion_canonicalization, request_manifest_sha256,
                    prompt_sha256, evidence_fingerprint, opportunity_ids,
                    candidate_id, resume_reference, supersedes_execution,
                    repeat('1', 64), repeat('2', 64)
                FROM resume_intelligence_results
                WHERE run_id = %s AND execution_id = %s
                """,
                (malformed_execution, run_id, execution_id),
            )
        with pytest.raises(persistence.PersistenceError):
            persistence.read_result(
                connection, run_id=run_id, execution_id=malformed_execution
            )


def test_append_only_rejects_update_and_delete(tmp_path: Path) -> None:
    run_id = _new_run_id()
    execution_id = "it-exec-append-only"
    _, submitted = _pg_recovery(
        tmp_path, run_id=run_id, execution_id=execution_id
    )
    source = submitted["result"]

    with psycopg.connect(DSN) as connection:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(
                """
                UPDATE resume_intelligence_results
                SET result_sha256 = result_sha256
                WHERE run_id = %s AND execution_id = %s
                """,
                (run_id, execution_id),
            )

    with psycopg.connect(DSN) as connection:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(
                """
                DELETE FROM resume_intelligence_results
                WHERE run_id = %s AND execution_id = %s
                """,
                (run_id, execution_id),
            )

    with psycopg.connect(DSN) as connection:
        row = _row(connection, run_id=run_id, execution_id=execution_id)
        assert row is not None
        assert row["result_sha256"] == persistence._result_sha256(source)
        assert row["completion_hash"] == source["execution"]["completion_hash"]


@pytest.mark.skipif(
    not STATE_DIR,
    reason="set JOBQUEST_IT_RESUME_STATE_DIR to the execution 08 state directory",
)
def test_execution_08_persist_readback_and_downstream() -> None:
    state_dir = Path(STATE_DIR)
    execution = json.loads((state_dir / "execution.json").read_text(encoding="utf-8"))
    run_id = execution["run_id"]
    execution_id = execution["execution_id"]

    with psycopg.connect(DSN) as connection:
        persisted = persistence.persist_result_from_state(
            connection,
            state_dir=state_dir,
            run_id=run_id,
            execution_id=execution_id,
        )
        again = persistence.persist_result_from_state(
            connection,
            state_dir=state_dir,
            run_id=run_id,
            execution_id=execution_id,
        )
        assert again.result_sha256 == persisted.result_sha256
        assert again.completion_hash == persisted.completion_hash

        read = persistence.read_result(
            connection, run_id=run_id, execution_id=execution_id
        )
        assert read.result_sha256 == persisted.result_sha256
        assert read.completion_hash == persisted.completion_hash
        assert read.supersedes_execution == persisted.supersedes_execution
        assert read.result_sha256 == (
            "e8c15324bf6d0791ccab9d7dccb1a9c2bbd3a35f8a6352f9b178522c3ee298e3"
        )
        assert read.completion_hash == (
            "269bd8e0edf82173723708fd1faabdbee2121974898878d97d50c002d70472e4"
        )

        analysis = read.analysis()
        assert len(analysis.evidence) == 158
        assert len(analysis.recommendations) == 2
        assert len(analysis.ats_assessment.findings) == 6
        assert len(analysis.opportunity_ids) == 4

        source_execution = json.loads(
            (state_dir / "execution.json").read_text(encoding="utf-8")
        )
        assert read.supersedes_execution == source_execution["supersedes_execution"]

        payload = json.loads(
            Path(DOWNSTREAM_PAYLOAD).read_text(encoding="utf-8")
        )
        context = json.loads(
            (state_dir / "context.json").read_text(encoding="utf-8")
        )
        resume_evidence_source = payload["resume_evidence"]
        resume_evidence = ExtractionResult(
            text=resume_evidence_source["text"],
            status=resume_evidence_source["status"],
            source_type=resume_evidence_source["source_type"],
            input_format=resume_evidence_source["input_format"],
            identity=DocumentIdentity(**resume_evidence_source["identity"]),
            structure=DocumentStructure(**resume_evidence_source["structure"]),
            extractor=resume_evidence_source.get("extractor", ""),
            extracted_at=resume_evidence_source.get("extracted_at", ""),
            warnings=tuple(resume_evidence_source.get("warnings", [])),
            errors=tuple(resume_evidence_source.get("errors", [])),
            cache_key=resume_evidence_source.get("cache_key", ""),
        )
        report = integration.build_report(
            analysis,
            opportunities=context["opportunities"],
            resume_source=payload["resume_source"],
            resume_evidence=resume_evidence,
            opportunity_source="execution 08 context",
            level=analysis.level,
        )
        assert analysis.recommendations[0].recommendation_id in report
        assert analysis.recommendations[1].recommendation_id in report

        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT count(*) AS count
                FROM resume_intelligence_results
                WHERE run_id = %s AND execution_id = %s
                """,
                (run_id, execution_id),
            )
            assert cursor.fetchone()["count"] == 1