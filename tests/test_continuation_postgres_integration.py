"""PostgreSQL integration regressions for the audited continuation submit path.

Set JOBQUEST_IT_DATABASE_URL to a disposable database with migrations 0001-0009
applied.  The test never targets production and uses unique run identifiers per
invocation.  It never calls a model, discovery, import or L1 evaluation.
"""

from __future__ import annotations

import os
import uuid
from typing import Any

import psycopg
import pytest

from scripts.assessment_repository import PostgresAssessmentRepository
from scripts.assessment_workflow import (
    _build_dependencies,
    finalize_assessment,
    prepare_assessment,
    reconcile_assessment_scope,
    submit_continuation_assessment,
)
from scripts.jobquest_db import close as close_connection
from tests.commit5_support import (
    MANIFEST,
    l2_exclude,
    l2_retain,
    payload,
    raw,
)


DSN = os.environ.get("JOBQUEST_IT_DATABASE_URL") or ""
pytestmark = pytest.mark.skipif(
    not DSN,
    reason="set JOBQUEST_IT_DATABASE_URL to a disposable migrated database",
)


@pytest.fixture(autouse=True)
def _postgres_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    monkeypatch.setenv("JOBQUEST_DATABASE_URL", DSN)


def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _five_raws(run_id: str) -> list[dict[str, Any]]:
    return [
        raw(f"{run_id}-1", title="Backend Engineer", company="Alpha"),
        raw(f"{run_id}-2", title="Data Engineer", company="Beta"),
        raw(f"{run_id}-3", title="Platform Engineer", company="Gamma"),
        raw(f"{run_id}-4", title="Security Engineer", company="Delta"),
        raw(f"{run_id}-5", title="Infrastructure Engineer", company="Epsilon"),
    ]


def _prepare_five(run_id: str) -> None:
    prepared = prepare_assessment(payload(run_id, _five_raws(run_id)))
    assert prepared.get("ok"), prepared


def _dependencies() -> tuple[Any, Any, Any]:
    connection, dependencies = _build_dependencies(
        research=None,
        verification_attempts=None,
        optional_verification_opportunities=None,
    )
    repository = dependencies.assessment_repository
    opportunity_repository = dependencies.opportunity_repository
    assert repository is not None
    assert opportunity_repository is not None
    return connection, repository, opportunity_repository


def _scope_metrics(
    repository: Any, run_id: str
) -> dict[str, Any]:
    reconciliation = repository.get_reconciliation(run_id)
    assert reconciliation is not None
    return dict(reconciliation.metrics or {})


def _test_context(
    metrics: dict[str, Any],
) -> tuple[list[str], list[str], str, str, str]:
    raw_ids = [str(item) for item in metrics["raw_listing_ids"]]
    opportunity_ids = [str(item) for item in metrics["opportunity_ids"]]
    candidate_id = str(metrics["candidate_id"])
    policy_id = str(metrics["policy_id"])
    context_fingerprint = str(metrics["context_fingerprint"])
    return raw_ids, opportunity_ids, candidate_id, policy_id, context_fingerprint


def _l1_ids(
    repository: Any,
    candidate_id: str,
    policy_id: str,
    opportunity_ids: list[str],
) -> dict[str, int]:
    ids: dict[str, int] = {}
    for opportunity_id in opportunity_ids:
        l1 = repository.current_l1(opportunity_id, candidate_id, policy_id)
        assert l1 is not None, opportunity_id
        assert l1.result == "PASSED", opportunity_id
        assert l1.id is not None
        ids[opportunity_id] = int(l1.id)
    return ids


def _reconcile(
    *,
    run_id: str,
    metrics: dict[str, Any],
    repository: Any,
) -> dict[str, Any]:
    raw_ids, opportunity_ids, candidate_id, policy_id, context_fingerprint = (
        _test_context(metrics)
    )
    l1_ids = _l1_ids(repository, candidate_id, policy_id, opportunity_ids)
    return reconcile_assessment_scope(
        {
            "run_id": run_id,
            "expected_scope_id": str(metrics["scope_id"]),
            "reason": "audited five-opportunity continuation",
            "candidate": {"schema_version": 1},
            "preferences": {},
            "manifest": MANIFEST,
            "expected_context_fingerprint": context_fingerprint,
            "expected_raw_listing_ids": raw_ids,
            "expected_opportunity_ids": opportunity_ids,
            "expected_l1_ids": l1_ids,
        }
    )


def _revision_l1_rows(
    repository: Any, run_id: str
) -> list[dict[str, Any]]:
    revision = repository.get_active_scope_revision(run_id)
    assert revision is not None
    return list(revision.l1_rows)


def _continuation_payload(
    *,
    run_id: str,
    metrics: dict[str, Any],
    repository: Any,
    l2_by_opportunity: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    raw_ids, opportunity_ids, candidate_id, policy_id, context_fingerprint = (
        _test_context(metrics)
    )
    l1_ids = {
        str(row["opportunity_id"]): int(row["l1_id"])
        for row in _revision_l1_rows(repository, run_id)
    }
    assert len(l1_ids) == 5
    return {
        "run_id": run_id,
        "expected_scope_id": str(metrics["scope_id"]),
        "expected_context_fingerprint": context_fingerprint,
        "expected_raw_listing_ids": raw_ids,
        "expected_opportunity_ids": opportunity_ids,
        "expected_l1_ids": l1_ids,
        "candidate": {"schema_version": 1},
        "preferences": {},
        "manifest": MANIFEST,
        "submissions": [
            {"opportunity_id": opportunity_id, "l2": l2_by_opportunity[opportunity_id]}
            for opportunity_id in opportunity_ids
        ],
    }


def _snapshot(
    connection: psycopg.Connection,
    raw_ids: list[str],
    opportunity_ids: list[str],
) -> dict[str, Any]:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT raw_listing_id, content_hash, description, source_posting_id,
                   canonical_url, identity_status, linked_opportunity_id
            FROM raw_listings
            WHERE raw_listing_id = ANY(%s)
            ORDER BY raw_listing_id
            """,
            (raw_ids,),
        )
        raws = cursor.fetchall()
        cursor.execute(
            """
            SELECT provenance_id, raw_listing_id, opportunity_id, source_id,
                   source_job_id, source_url, is_primary, link_status
            FROM opportunity_sources
            WHERE raw_listing_id = ANY(%s)
            ORDER BY provenance_id
            """,
            (raw_ids,),
        )
        provenance = cursor.fetchall()
        cursor.execute(
            """
            SELECT l1_id, opportunity_id, candidate_id, policy_id, result,
                   rule_version, evidence, is_current
            FROM screening_l1_results
            WHERE opportunity_id = ANY(%s)
            ORDER BY l1_id
            """,
            (opportunity_ids,),
        )
        l1_rows = cursor.fetchall()
        cursor.execute(
            "SELECT count(*) FROM screening_l2_results WHERE opportunity_id = ANY(%s)",
            (opportunity_ids,),
        )
        l2_row = cursor.fetchone()
        assert l2_row is not None
        l2_count = int(l2_row[0])
        cursor.execute(
            "SELECT count(*) FROM screening_decisions WHERE opportunity_id = ANY(%s)",
            (opportunity_ids,),
        )
        decision_row = cursor.fetchone()
        assert decision_row is not None
        decision_count = int(decision_row[0])
        cursor.execute(
            "SELECT count(*) FROM assessment_results WHERE opportunity_id = ANY(%s)",
            (opportunity_ids,),
        )
        result_row = cursor.fetchone()
        assert result_row is not None
        result_count = int(result_row[0])
    return {
        "raws": raws,
        "provenance": provenance,
        "l1_rows": l1_rows,
        "l2_count": l2_count,
        "decision_count": decision_count,
        "result_count": result_count,
    }


def _scope_rows(
    connection: psycopg.Connection, run_id: str
) -> list[tuple[Any, ...]]:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT revision, revision_kind, scope_id, parent_scope_id,
                   raw_batch_fingerprint, context_fingerprint
            FROM assessment_scope_revisions
            WHERE run_id = %s
            ORDER BY revision
            """,
            (run_id,),
        )
        return cursor.fetchall()


def test_continuation_reuses_raw_and_l1_without_writes():
    run_id = _unique("cont-reuse")
    _prepare_five(run_id)
    connection, repository, _opportunities = _dependencies()
    try:
        metrics = _scope_metrics(repository, run_id)
        raw_ids, opportunity_ids, candidate_id, policy_id, context_fingerprint = (
            _test_context(metrics)
        )
        original_scope_id = str(metrics["scope_id"])
        assert len(set(raw_ids)) == 5
        assert len(set(opportunity_ids)) == 5

        reconciled = _reconcile(
            run_id=run_id, metrics=metrics, repository=repository
        )
        assert reconciled.get("ok"), reconciled
        continuation = repository.get_active_scope_revision(run_id)
        assert continuation is not None
        assert continuation.revision == 1
        assert continuation.parent_scope_id == original_scope_id
        assert continuation.context_fingerprint == context_fingerprint
        assert len(continuation.raw_listing_provenance) == 5
        for entry in continuation.raw_listing_provenance:
            assert entry["raw_listing_id"] in set(raw_ids)
            assert entry["opportunity_id"] in set(opportunity_ids)
            assert entry["identity_status"] == "linked"
        assert _scope_rows(connection, run_id) == [
            (
                0,
                "ORIGINAL",
                original_scope_id,
                None,
                str(metrics["raw_batch_fingerprint"]),
                context_fingerprint,
            ),
            (
                1,
                "CONTINUATION",
                continuation.scope_id,
                original_scope_id,
                continuation.raw_batch_fingerprint,
                context_fingerprint,
            ),
        ]

        before = _snapshot(connection, raw_ids, opportunity_ids)
        submissions = {
            opportunity_id: l2_retain(opportunity_id)
            for opportunity_id in opportunity_ids
        }
        payload = _continuation_payload(
            run_id=run_id,
            metrics=metrics,
            repository=repository,
            l2_by_opportunity=submissions,
        )

        result = submit_continuation_assessment(payload)
        assert result.get("ok"), result
        assert result["written_l2"] == opportunity_ids
        assert result["idempotent_replay"] is False
        assert result["l1_reused"] == 5
        assert result["raw_records_reused"] == 5

        after = _snapshot(connection, raw_ids, opportunity_ids)
        assert after["raws"] == before["raws"], "raw listings changed"
        assert after["provenance"] == before["provenance"], "provenance changed"
        assert after["l1_rows"] == before["l1_rows"], "L1 rows changed"
        assert after["l2_count"] == before["l2_count"] + 5
        assert after["decision_count"] == before["decision_count"] + 5
        # RETAIN has no canonical opportunity-level result yet.
        assert after["result_count"] == before["result_count"]

        items = repository.list_work_items(run_id)
        assert len(items) == 5
        assert all(
            item.stage == "L2"
            and item.status == "ASSESSED"
            and item.attempt_count == 1
            for item in items
        )
        updated = _scope_metrics(repository, run_id)
        assert updated["scope_id"] == continuation.scope_id
        assert updated["scope_revision"] == 1
        assert updated["terminal_assessment_count"] == 0
        assert updated["remaining_assessment_count"] == 5

        replay = submit_continuation_assessment(payload)
        assert replay.get("ok"), replay
        assert replay["idempotent_replay"] is True
        assert replay["written_l2"] == []
        replay_snapshot = _snapshot(connection, raw_ids, opportunity_ids)
        assert replay_snapshot["l2_count"] == before["l2_count"] + 5
        assert replay_snapshot["decision_count"] == before["decision_count"] + 5
        assert replay_snapshot["raws"] == before["raws"]
        assert replay_snapshot["l1_rows"] == before["l1_rows"]

        l1_ids = _l1_ids(repository, candidate_id, policy_id, opportunity_ids)

        # Unapproved scope changes are rejected before any write.
        unapproved_cases = [
            (
                "continuation scope id",
                {"expected_scope_id": continuation.scope_id},
                "SCOPE_MISMATCH",
            ),
            (
                "wrong context fingerprint",
                {"expected_context_fingerprint": "0" * 64},
                "SCOPE_MISMATCH",
            ),
            (
                "wrong raw ids",
                {"expected_raw_listing_ids": list(reversed(raw_ids))},
                "SCOPE_MISMATCH",
            ),
            (
                "wrong L1 id",
                {
                    "expected_l1_ids": {
                        **{opp: l1_ids[opp] for opp in opportunity_ids},
                        opportunity_ids[0]: l1_ids[opportunity_ids[0]] + 999999,
                    }
                },
                "L1_MISMATCH",
            ),
        ]
        for label, overrides, expected_code in unapproved_cases:
            tampered = dict(payload)
            tampered.update(overrides)
            rejected = submit_continuation_assessment(tampered)
            assert not rejected.get("ok"), (label, rejected)
            assert rejected["error"]["code"] == expected_code, (label, rejected)
        after_rejections = _snapshot(connection, raw_ids, opportunity_ids)
        assert after_rejections["l2_count"] == before["l2_count"] + 5
        assert after_rejections["decision_count"] == before["decision_count"] + 5
        assert after_rejections["raws"] == before["raws"]
        assert after_rejections["l1_rows"] == before["l1_rows"]
    finally:
        close_connection(connection)


def test_continuation_rolls_back_on_write_failure(monkeypatch: pytest.MonkeyPatch):
    run_id = _unique("cont-rollback")
    _prepare_five(run_id)
    connection, repository, _opportunities = _dependencies()
    try:
        metrics = _scope_metrics(repository, run_id)
        raw_ids, opportunity_ids, _candidate_id, _policy_id, _context = (
            _test_context(metrics)
        )
        assert _reconcile(
            run_id=run_id, metrics=metrics, repository=repository
        ).get("ok")

        before = _snapshot(connection, raw_ids, opportunity_ids)
        submissions = {
            opportunity_id: l2_retain(opportunity_id)
            for opportunity_id in opportunity_ids
        }
        payload = _continuation_payload(
            run_id=run_id,
            metrics=metrics,
            repository=repository,
            l2_by_opportunity=submissions,
        )

        def failing_record_work_item(self: Any, item: Any) -> Any:
            raise RuntimeError("injected continuation failure")

        monkeypatch.setattr(
            PostgresAssessmentRepository,
            "record_work_item",
            failing_record_work_item,
        )
        result = submit_continuation_assessment(payload)
        assert not result.get("ok"), result
        assert result["error"]["code"] == "CONTINUATION_FAILED"

        after = _snapshot(connection, raw_ids, opportunity_ids)
        assert after["l2_count"] == before["l2_count"], "L2 row survived rollback"
        assert after["decision_count"] == before["decision_count"], (
            "decision survived rollback"
        )
        assert after["result_count"] == before["result_count"]
        assert after["raws"] == before["raws"]
        assert after["l1_rows"] == before["l1_rows"]

        updated = _scope_metrics(repository, run_id)
        assert updated["scope_id"] == str(metrics["scope_id"])
        assert updated.get("scope_revision") in (None, 0)
        active = repository.get_active_scope_revision(run_id)
        assert active is not None
        assert active.scope_id != str(metrics["scope_id"])
        assert len(repository.list_scope_revisions(run_id)) == 2
    finally:
        close_connection(connection)


def test_continuation_preserves_finalization_safeguards():
    # RETAIN-only continuation must remain non-finalizable: it has no detailed
    # FINAL work items or canonical opportunity-level results yet.
    retain_run = _unique("cont-final-retain")
    _prepare_five(retain_run)
    connection, repository, _opportunities = _dependencies()
    try:
        metrics = _scope_metrics(repository, retain_run)
        assert _reconcile(
            run_id=retain_run, metrics=metrics, repository=repository
        ).get("ok")
        submissions = {
            opportunity_id: l2_retain(opportunity_id)
            for opportunity_id in metrics["opportunity_ids"]
        }
        submitted = submit_continuation_assessment(
            _continuation_payload(
                run_id=retain_run,
                metrics=metrics,
                repository=repository,
                l2_by_opportunity=submissions,
            )
        )
        assert submitted.get("ok"), submitted
        finalized = finalize_assessment({"run_id": retain_run})
        assert not finalized.get("ok"), finalized
        assert finalized["error"]["code"] == "COMPLETION_REJECTED"
        assert (
            "missing or invalid terminal assessment" in finalized["error"]["message"]
            or "missing or invalid FINAL work item" in finalized["error"]["message"]
            or "pending or retryable work items" in finalized["error"]["message"]
        ), finalized
    finally:
        close_connection(connection)

    # A complete EXCLUDE-only continuation must still pass the existing
    # canonical finalization gate unchanged.
    exclude_run = _unique("cont-final-exclude")
    _prepare_five(exclude_run)
    connection, repository, _opportunities = _dependencies()
    try:
        metrics = _scope_metrics(repository, exclude_run)
        assert _reconcile(
            run_id=exclude_run, metrics=metrics, repository=repository
        ).get("ok")
        submissions = {
            opportunity_id: l2_exclude(opportunity_id)
            for opportunity_id in metrics["opportunity_ids"]
        }
        submitted = submit_continuation_assessment(
            _continuation_payload(
                run_id=exclude_run,
                metrics=metrics,
                repository=repository,
                l2_by_opportunity=submissions,
            )
        )
        assert submitted.get("ok"), submitted
        assert submitted["counts"]["terminal_assessments"] == 5
        assert submitted["counts"]["remaining_assessments"] == 0
        assert submitted["status"] == "ReadyToFinalize"
        finalized = finalize_assessment({"run_id": exclude_run})
        assert finalized.get("ok"), finalized
        assert finalized["status"] == "Completed"
        assert finalized["ledger"]["status"] == "COMPLETE"
    finally:
        close_connection(connection)
