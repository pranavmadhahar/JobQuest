"""Disposable PostgreSQL integration tests for the assessment foundation.

Set JOBQUEST_IT_DATABASE_URL to a disposable database with migrations
0001-0007 applied. The test never targets the production jobquest database and
does not ingest historical data.
"""

from __future__ import annotations

import os
import uuid

import psycopg
import pytest

from scripts.assessment_repository import PostgresAssessmentRepository
from scripts.assessment_work_items import (
    AssessmentResult,
    AssessmentValidationError,
    AssessmentWorkItem,
    RunProtection,
    RunReconciliation,
    validate_work_item_assessment,
)

DSN = os.environ.get("JOBQUEST_IT_DATABASE_URL") or ""
pytestmark = pytest.mark.skipif(
    not DSN,
    reason="set JOBQUEST_IT_DATABASE_URL to a disposable migrated database",
)


def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _ensure_opportunity(connection: psycopg.Connection, opportunity_id: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO opportunities (
                opportunity_id, canonical_url, job_title, company
            )
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (opportunity_id) DO NOTHING
            """,
            (
                opportunity_id,
                f"https://example.com/{opportunity_id}",
                "Engineer",
                "Acme",
            ),
        )


def _result(
    opportunity_id: str,
    *,
    outcome: str | None = "SUITABLE",
    status: str = "ASSESSED",
    evidence: dict[str, object] | None = None,
    missing_information: list[str] | None = None,
    assessed_at: str = "2026-12-19T00:00:00Z",
    supersedes_id: int | None = None,
) -> AssessmentResult:
    return AssessmentResult(
        opportunity_id=opportunity_id,
        candidate_id="candidate-1",
        policy_id="policy-1",
        assessment_status=status,
        assessment_outcome=outcome,
        missing_information=list(missing_information or [])
        if status == "ASSESSED"
        else [],
        evidence=dict(evidence or {"basis": "integration_test"})
        if status == "ASSESSED"
        else {},
        assessed_at=assessed_at if status == "ASSESSED" else "",
        supersedes_id=supersedes_id,
    )


@pytest.fixture(autouse=True)
def _clean_foundation_tables() -> None:
    with psycopg.connect(DSN) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                TRUNCATE assessment_work_items, assessment_results,
                         run_protections, run_reconciliations
                RESTART IDENTITY CASCADE
                """
            )
        connection.commit()


def test_work_item_and_terminal_result_are_independent_in_postgres() -> None:
    run_id = _unique("run")
    opportunity_id = _unique("opportunity")
    with psycopg.connect(DSN) as connection:
        _ensure_opportunity(connection, opportunity_id)
        connection.commit()
        repo = PostgresAssessmentRepository(connection)

        item = AssessmentWorkItem(
            run_id=run_id,
            opportunity_id=opportunity_id,
            stage="L2",
            status="ASSESSED",
            completed_at="2026-12-19T00:00:00Z",
            raw_listing_ids=["raw-a", "raw-b"],
        )
        repo.record_work_item(item)
        stored_item = repo.get_work_item(run_id, opportunity_id, "L2")
        assert stored_item is not None
        assert stored_item.status == "ASSESSED"
        assert stored_item.raw_listing_ids == ["raw-a", "raw-b"]
        assert repo.current_assessment_result(
            opportunity_id, "candidate-1", "policy-1"
        ) is None
        with pytest.raises(AssessmentValidationError, match="no terminal assessment"):
            validate_work_item_assessment(
                item,
                repo.current_assessment_result(
                    opportunity_id, "candidate-1", "policy-1"
                ),
            )

        result = _result(opportunity_id, outcome="NOT_SUITABLE")
        repo.record_assessment_result(result)
        current = repo.current_assessment_result(
            opportunity_id, "candidate-1", "policy-1"
        )
        assert current is not None
        assert current.assessment_id == result.assessment_id
        assert current.assessment_outcome == "NOT_SUITABLE"
        validate_work_item_assessment(item, current)


def test_assessment_supersession_is_scope_scoped_and_unique() -> None:
    run_id = _unique("run")
    first_opportunity = _unique("opportunity")
    second_opportunity = _unique("opportunity")
    with psycopg.connect(DSN) as connection:
        _ensure_opportunity(connection, first_opportunity)
        _ensure_opportunity(connection, second_opportunity)
        connection.commit()
        repo = PostgresAssessmentRepository(connection)

        old = repo.record_assessment_result(
            _result(first_opportunity, outcome="NOT_SUITABLE")
        )
        replacement = repo.record_assessment_result(
            _result(
                first_opportunity,
                outcome="SUITABLE",
                supersedes_id=old.assessment_id,
            )
        )
        current = repo.current_assessment_result(
            first_opportunity, "candidate-1", "policy-1"
        )
        assert current is not None
        assert current.assessment_id == replacement.assessment_id
        assert current.assessment_outcome == "SUITABLE"
        assert current.is_current is True
        connection.commit()

        with pytest.raises(psycopg.errors.RaiseException, match="crosses candidate/scope"):
            repo.record_assessment_result(
                _result(
                    second_opportunity,
                    supersedes_id=old.assessment_id,
                )
            )
        connection.rollback()

        with pytest.raises(psycopg.errors.UniqueViolation):
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO assessment_results (
                        opportunity_id, candidate_id, policy_id,
                        assessment_status, assessment_outcome,
                        missing_information, evidence, assessed_at,
                        supersedes_id, is_current
                    )
                    VALUES (
                        %s, 'candidate-1', 'policy-1',
                        'ASSESSED', 'SUITABLE',
                        '["missing"]'::jsonb, '{"basis":"direct"}'::jsonb,
                        now(), NULL, true
                    )
                    """,
                    (first_opportunity,),
                )
        connection.rollback()


def test_protected_assessment_is_preserved_not_newly_assessed_in_postgres() -> None:
    run_id = _unique("run")
    opportunity_id = _unique("opportunity")
    with psycopg.connect(DSN) as connection:
        _ensure_opportunity(connection, opportunity_id)
        connection.commit()
        repo = PostgresAssessmentRepository(connection)

        result = repo.record_assessment_result(
            _result(opportunity_id, outcome="NOT_SUITABLE")
        )
        repo.protect_assessment(
            RunProtection(
                run_id=run_id,
                opportunity_id=opportunity_id,
                assessment_id=result.assessment_id,
                reason="historical protected assessment",
            )
        )
        repo.record_reconciliation(
            RunReconciliation(
                run_id=run_id,
                declared_unique_count=1138,
                preserved_count=1,
                newly_assessed_count=1137,
                terminal_assessed_count=1138,
                status="COMPLETE",
            )
        )

        loaded = repo.get_reconciliation(run_id)
        assert loaded is not None
        assert loaded.declared_unique_count == 1138
        assert loaded.preserved_count == 1
        assert loaded.newly_assessed_count == 1137
        assert loaded.terminal_assessed_count == 1138
        assert len(repo.list_protections(run_id)) == 1


def test_work_item_reopen_clears_completed_at_in_postgres() -> None:
    run_id = _unique("run")
    opportunity_id = _unique("opportunity")
    with psycopg.connect(DSN) as connection:
        _ensure_opportunity(connection, opportunity_id)
        connection.commit()
        repo = PostgresAssessmentRepository(connection)

        assessed = AssessmentWorkItem(
            run_id=run_id,
            opportunity_id=opportunity_id,
            stage="L2",
            status="ASSESSED",
            completed_at="2026-12-19T00:00:00Z",
        )
        repo.record_work_item(assessed)
        stored = repo.get_work_item(run_id, opportunity_id, "L2")
        assert stored is not None and stored.completed_at

        reopened = AssessmentWorkItem(
            run_id=run_id,
            opportunity_id=opportunity_id,
            stage="L2",
            status="PENDING",
        )
        repo.record_work_item(reopened)
        stored = repo.get_work_item(run_id, opportunity_id, "L2")
        assert stored is not None
        assert stored.status == "PENDING"
        assert stored.completed_at is None


def test_identity_reconciliation_work_item_persists_raw_scope_in_postgres() -> None:
    run_id = _unique("run")
    opportunity_id = _unique("opportunity")
    with psycopg.connect(DSN) as connection:
        _ensure_opportunity(connection, opportunity_id)
        repo = PostgresAssessmentRepository(connection)
        item = AssessmentWorkItem(
            run_id=run_id,
            opportunity_id=opportunity_id,
            stage="IDENTITY_RECONCILIATION",
            status="UNRESOLVED_IDENTITY",
            raw_listing_ids=["raw-1", "raw-2"],
        )
        repo.record_work_item(item)
        stored = repo.get_work_item(
            run_id, opportunity_id, "IDENTITY_RECONCILIATION"
        )
        assert stored is not None
        assert stored.status == "UNRESOLVED_IDENTITY"
        assert stored.raw_listing_ids == ["raw-1", "raw-2"]

        resolved = AssessmentWorkItem(
            run_id=run_id,
            opportunity_id=opportunity_id,
            stage="IDENTITY_RECONCILIATION",
            status="RESOLVED",
            completed_at="2026-12-19T01:00:00Z",
            raw_listing_ids=["raw-1", "raw-2"],
        )
        repo.record_work_item(resolved)
        stored = repo.get_work_item(
            run_id, opportunity_id, "IDENTITY_RECONCILIATION"
        )
        assert stored is not None
        assert stored.status == "RESOLVED"
        assert stored.completed_at


def test_database_constraints_reject_invalid_terminal_rows() -> None:
    opportunity_id = _unique("opportunity")
    with psycopg.connect(DSN) as connection:
        _ensure_opportunity(connection, opportunity_id)
        with pytest.raises(psycopg.errors.CheckViolation):
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO assessment_results (
                        opportunity_id, candidate_id, policy_id,
                        assessment_status, assessment_outcome,
                        missing_information, evidence, assessed_at,
                        supersedes_id, is_current
                    )
                    VALUES (
                        %s, 'candidate-1', 'policy-1',
                        'ASSESSED', 'SUITABLE',
                        '[]'::jsonb, '{}'::jsonb, now(),
                        NULL, true
                    )
                    """,
                    (opportunity_id,),
                )
        connection.rollback()

        run_id = _unique("run")
        with psycopg.connect(DSN) as connection:
            _ensure_opportunity(connection, opportunity_id)
            with pytest.raises(psycopg.errors.CheckViolation):
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        INSERT INTO assessment_work_items (
                            run_id, opportunity_id, stage, status,
                            attempt_count, updated_at
                        )
                        VALUES (%s, %s, 'L2', 'ASSESSED', 0, now())
                        """,
                        (run_id, opportunity_id),
                    )
            connection.rollback()