"""Disposable PostgreSQL integration tests for Hermes-supplied assessments.

Set JOBQUEST_IT_DATABASE_URL to a disposable database with migrations 0001-0004
applied. The test never targets the production jobquest database.
"""

from __future__ import annotations

import os
import uuid
from typing import Any, LiteralString

import psycopg
from psycopg import sql
import pytest

from scripts.assessment_workflow import (
    finalize_assessment,
    prepare_assessment,
    protect_historical_assessments,
    submit_assessment,
)


DSN = os.environ.get("JOBQUEST_IT_DATABASE_URL") or ""
pytestmark = pytest.mark.skipif(
    not DSN,
    reason="set JOBQUEST_IT_DATABASE_URL to a disposable migrated database",
)

MANIFEST = os.path.join(os.path.dirname(__file__), "..", "references", "manifest.yaml")


def _raw(job_id: str) -> dict[str, Any]:
    return {
        "source_id": "jooble",
        "source_job_id": job_id,
        "job_url": f"https://example.com/jobs/{job_id}",
        "canonical_url": f"https://example.com/jobs/{job_id}",
        "job_title": "Engineer",
        "company": "Acme",
        "location": "Remote",
        "description": "Python FastAPI PostgreSQL",
        "employment_type": "Full-time",
        "technical_alignment": "Strong",
        "experience_eligibility": "Strong",
        "experience_flexibility": "Confirmed Flexible",
        "employer_attribution": "Direct employer",
        "confidence": "High",
        "retrieved_at": "2026-12-18T00:00:00Z",
    }


def _payload(run_id: str) -> dict[str, Any]:
    return {
        "run_id": run_id,
        # A unique listing identity per run prevents a reused canonical URL
        # from inheriting a prior test's current preliminary/final rows.
        "raw_listings": [_raw(run_id)],
        "candidate": {"schema_version": 1},
        "preferences": {},
        "manifest": MANIFEST,
    }


def _payload_raws(
    run_id: str, raw_listings: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "raw_listings": raw_listings,
        "candidate": {"schema_version": 1},
        "preferences": {},
        "manifest": MANIFEST,
    }


def _l2_exclude(opportunity_id: str, rule_id: str) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "outcome": "EXCLUDE",
        "exclusion_rule_id": rule_id,
        "exclusion_reason_codes": ["synthetic_pg_test"],
        "evidence": {"basis": "synthetic_pg_test"},
    }


def _attempts() -> list[dict[str, Any]]:
    return [
        {"dimension": "accessibility", "attempted": True, "outcome": "reachable"},
        {"dimension": "listing_activity", "attempted": True, "outcome": "active"},
        {
            "dimension": "application_destination",
            "attempted": True,
            "outcome": "verified_accepting",
        },
    ]


def _evaluation(opportunity_id: str, *, stage: str) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "technical_alignment": "Strong",
        "experience_eligibility": "Strong",
        "overall_suitability": "Strong Match",
        "recommendation": "Recommended",
        "confidence": "High",
        "experience_flexibility": "Confirmed Flexible",
        "employer_attribution": "Direct employer",
        "mandatory_barrier": False,
        "reason_codes": [],
        "evidence": {"basis": "synthetic_pg_test"},
        "professional_summary": "summary",
        "project_summary": "projects",
        "explanation": "explanation",
        "key_gaps": "none",
        "stage": stage,
    }


def _l2(opportunity_id: str) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "outcome": "RETAIN",
        "exclusion_rule_id": "",
        "exclusion_reason_codes": [],
        "evidence": {"basis": "synthetic_pg_test"},
    }


def _submit(
    payload: dict[str, Any],
    submissions: list[dict[str, Any]],
) -> dict[str, Any]:
    return submit_assessment({**payload, "submissions": submissions})


@pytest.fixture(autouse=True)
def _postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    monkeypatch.setenv("JOBQUEST_DATABASE_URL", DSN)
    monkeypatch.setenv("HERMES_HOME", "/tmp/jobquest-no-active-hermes")


@pytest.fixture(autouse=True)
def _clean_database() -> None:
    """Isolate each test with a disposable, empty schema state.

    The integration database is disposable. Truncating every application table
    (except the migration ledger) prevents a reused opportunity/URL from
    inheriting another test's current rows.
    """

    with psycopg.connect(DSN) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT tablename
                FROM pg_tables
                WHERE schemaname = 'public'
                  AND tablename <> 'schema_migrations'
                """
            )
            tables = [row[0] for row in cursor.fetchall()]
            if tables:
                cursor.execute(
                    sql.SQL("TRUNCATE {} RESTART IDENTITY CASCADE").format(
                        sql.SQL(", ").join(sql.Identifier(table) for table in tables)
                    )
                )
        connection.commit()


def _query(query: LiteralString, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    with psycopg.connect(DSN) as connection:
        with connection.cursor() as cursor:
            cursor.execute(query, params)
            return cursor.fetchall()


def test_pg_full_workflow_supersession_and_ledger() -> None:
    run_id = f"it-assessment-{uuid.uuid4().hex}"
    payload = _payload(run_id)
    prepared = prepare_assessment(payload)
    assert prepared["ok"], prepared.get("error")
    opportunity_id = prepared["coverage"]["missing_l2_for_passed"][0]
    common = {
        "verification_attempts": {opportunity_id: _attempts()},
        "research": {opportunity_id: {"basis": "synthetic_pg_test"}},
    }

    prelim = _submit(
        {**payload, **common},
        [
            {
                "opportunity_id": opportunity_id,
                "l2": _l2(opportunity_id),
                "preliminary": _evaluation(opportunity_id, stage="PRELIMINARY"),
                "final": None,
                "correction_attempt": 0,
            }
        ],
    )
    assert prelim["ok"], prelim.get("error")
    assert prelim["status"] == "Partial"

    final = _submit(
        {**payload, **common},
        [
            {
                "opportunity_id": opportunity_id,
                "l2": None,
                "preliminary": None,
                "final": _evaluation(opportunity_id, stage="FINAL"),
                "correction_attempt": 0,
            }
        ],
    )
    assert final["ok"], final.get("error")
    assert final["status"] == "ReadyToFinalize"
    finalized = finalize_assessment({"run_id": run_id})
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["declared_unique_count"] == 1
    assert finalized["counts"]["newly_assessed_opportunities"] == 1
    assert finalized["counts"]["protected_assessments"] == 0
    ledger_rows = _query(
        "SELECT status, declared_unique_count, terminal_assessed_count "
        "FROM run_completion_ledgers WHERE run_id = %s",
        (run_id,),
    )
    assert ledger_rows == [("COMPLETE", 1, 1)]
    run_rows = _query("SELECT status FROM runs WHERE run_id = %s", (run_id,))
    assert run_rows == [("Completed",)]

    evaluations = _query(
        """
        SELECT evaluation_id, stage, version, is_current, is_final,
               finalization_status, supersedes_id
        FROM detailed_evaluations
        WHERE opportunity_id = %s
        ORDER BY evaluation_id
        """,
        (opportunity_id,),
    )
    final_row = next(
        row for row in evaluations if row[1] == "FINAL" and row[3] is True
    )
    preliminary = next(row for row in evaluations if row[0] == final_row[6])
    assert preliminary is not None
    assert preliminary[1] == "PRELIMINARY"
    assert preliminary[3] is False
    assert final_row[3] is True
    assert final_row[5] == "FINALIZED"
    assert final_row[6] == preliminary[0]

    ledger = _query(
        """
        SELECT attempt, status
        FROM llm_calls
        WHERE scope = %s AND logical_call_id = %s
        ORDER BY attempt
        """,
        (run_id, f"eval:{opportunity_id}:FINAL:policy"),
    )
    assert [row[0] for row in ledger] == [1]
    assert ledger[0][1] == "SUCCEEDED"


def test_pg_invalid_final_then_correction_leaves_no_in_flight() -> None:
    run_id = f"it-assessment-correction-{uuid.uuid4().hex}"
    payload = _payload(run_id)
    prepared = prepare_assessment(payload)
    assert prepared["ok"], prepared.get("error")
    opportunity_id = prepared["coverage"]["missing_l2_for_passed"][0]
    common = {
        "verification_attempts": {opportunity_id: _attempts()},
        "research": {opportunity_id: {"basis": "synthetic_pg_test"}},
    }

    assert _submit(
        {**payload, **common},
        [
            {
                "opportunity_id": opportunity_id,
                "l2": _l2(opportunity_id),
                "preliminary": _evaluation(opportunity_id, stage="PRELIMINARY"),
                "final": None,
                "correction_attempt": 0,
            }
        ],
    )["ok"]

    invalid = _submit(
        {**payload, **common},
        [
            {
                "opportunity_id": opportunity_id,
                "l2": None,
                "preliminary": None,
                "final": {"technical_alignment": "Strong"},
                "correction_attempt": 0,
            }
        ],
    )
    assert invalid["ok"] is False
    assert invalid["error"]["code"] == "INVALID_OUTPUT"
    assert invalid["error"]["correction_required"] is True

    corrected = _submit(
        {**payload, **common},
        [
            {
                "opportunity_id": opportunity_id,
                "l2": None,
                "preliminary": None,
                "final": _evaluation(opportunity_id, stage="FINAL"),
                "correction_attempt": 1,
            }
        ],
    )
    assert corrected["ok"], corrected.get("error")
    assert corrected["status"] == "ReadyToFinalize"
    finalized = finalize_assessment({"run_id": run_id})
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"

    ledger = _query(
        """
        SELECT attempt, status
        FROM llm_calls
        WHERE scope = %s AND logical_call_id = %s
        ORDER BY attempt
        """,
        (run_id, f"eval:{opportunity_id}:FINAL:policy"),
    )
    assert [(row[0], row[1]) for row in ledger] == [
        (1, "INVALID_OUTPUT"),
        (2, "SUCCEEDED"),
    ]
    assert not any(row[1] == "IN_FLIGHT" for row in ledger)

def test_pg_submit_replay_is_idempotent_and_adds_no_attempt() -> None:
    run_id = f"it-assessment-replay-{uuid.uuid4().hex}"
    payload = _payload(run_id)
    prepared = prepare_assessment(payload)
    assert prepared["ok"], prepared.get("error")
    opportunity_id = prepared["coverage"]["missing_l2_for_passed"][0]
    common = {
        "verification_attempts": {opportunity_id: _attempts()},
        "research": {opportunity_id: {"basis": "synthetic_pg_test"}},
    }
    assert _submit(
        {**payload, **common},
        [
            {
                "opportunity_id": opportunity_id,
                "l2": _l2(opportunity_id),
                "preliminary": _evaluation(opportunity_id, stage="PRELIMINARY"),
                "final": None,
                "correction_attempt": 0,
            }
        ],
    )["ok"]

    final_submission = {
        "opportunity_id": opportunity_id,
        "l2": None,
        "preliminary": None,
        "final": _evaluation(opportunity_id, stage="FINAL"),
        "correction_attempt": 0,
    }
    first_final = _submit({**payload, **common}, [final_submission])
    assert first_final["ok"], first_final.get("error")
    assert first_final["status"] == "ReadyToFinalize"
    finalized = finalize_assessment({"run_id": run_id})
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    final_rows = _query(
        """
        SELECT evaluation_id, is_current, is_final
        FROM detailed_evaluations
        WHERE opportunity_id = %s AND stage = 'FINAL'
        """,
        (opportunity_id,),
    )
    assert len(final_rows) == 1

    replay = _submit({**payload, **common}, [final_submission])
    assert replay["ok"], replay.get("error")
    assert replay["status"] == "Completed"
    assert replay["idempotent_replay"] is True
    assert len(_query(
        "SELECT evaluation_id FROM detailed_evaluations "
        "WHERE opportunity_id = %s AND stage = 'FINAL'",
        (opportunity_id,),
    )) == 1
    ledger = _query(
        """
        SELECT attempt, status
        FROM llm_calls
        WHERE scope = %s AND logical_call_id = %s
        ORDER BY attempt
        """,
        (run_id, f"eval:{opportunity_id}:FINAL:policy"),
    )
    assert [(row[0], row[1]) for row in ledger] == [(1, "SUCCEEDED")]


def test_pg_second_invalid_correction_is_exhausted_without_in_flight() -> None:
    run_id = f"it-assessment-exhausted-{uuid.uuid4().hex}"
    payload = _payload(run_id)
    prepared = prepare_assessment(payload)
    assert prepared["ok"], prepared.get("error")
    opportunity_id = prepared["coverage"]["missing_l2_for_passed"][0]
    common = {
        "verification_attempts": {opportunity_id: _attempts()},
        "research": {opportunity_id: {"basis": "synthetic_pg_test"}},
    }
    preliminary = _submit(
        {**payload, **common},
        [
            {
                "opportunity_id": opportunity_id,
                "l2": _l2(opportunity_id),
                "preliminary": _evaluation(opportunity_id, stage="PRELIMINARY"),
                "final": None,
                "correction_attempt": 0,
            }
        ],
    )
    assert preliminary["ok"], preliminary.get("error")

    def submit(final: dict[str, Any] | None, correction_attempt: int) -> dict[str, Any]:
        return _submit(
            {**payload, **common},
            [
                {
                    "opportunity_id": opportunity_id,
                    "l2": None,
                    "preliminary": None,
                    "final": final,
                    "correction_attempt": correction_attempt,
                }
            ],
        )

    invalid = submit({"technical_alignment": "Strong"}, 0)
    assert invalid["ok"] is False
    assert invalid["error"]["code"] == "INVALID_OUTPUT"
    exhausted = submit({"technical_alignment": "Strong"}, 1)
    assert exhausted["ok"] is False
    assert exhausted["error"]["code"] in {"CORRECTION_EXHAUSTED", "INVALID_OUTPUT"}

    ledger = _query(
        """
        SELECT attempt, status
        FROM llm_calls
        WHERE scope = %s AND logical_call_id = %s
        ORDER BY attempt
        """,
        (run_id, f"eval:{opportunity_id}:FINAL:policy"),
    )
    assert not any(row[1] == "IN_FLIGHT" for row in ledger)
    assert [(row[0], row[1]) for row in ledger] == [(1, "INVALID_OUTPUT")]


def test_pg_advisory_run_lock_contention_and_release() -> None:
    from scripts.jobquest_db import acquire_run_lock, release_run_lock

    run_id = f"it-lock-{uuid.uuid4().hex}"
    with psycopg.connect(DSN) as first:
        with psycopg.connect(DSN) as second:
            assert acquire_run_lock(first, run_id) is True
            assert acquire_run_lock(second, run_id) is False
            release_run_lock(first, run_id)


def test_pg_protected_plus_new_finalize_readback_and_idempotent_replay() -> None:
    historical_run = f"it-assessment-historical-{uuid.uuid4().hex}"
    historical_raws = [_raw(f"{historical_run}-h-0"), _raw(f"{historical_run}-h-1")]
    historical_payload = _payload_raws(historical_run, historical_raws)
    historical_prepared = prepare_assessment(historical_payload)
    assert historical_prepared["ok"], historical_prepared.get("error")
    historical_ids = historical_prepared["scope"]["opportunity_ids"]
    assert len(historical_ids) == 2
    historical_submissions = [
        {
            "opportunity_id": opportunity_id,
            "l2": _l2_exclude(opportunity_id, "PG_HISTORICAL_RULE"),
            "preliminary": None,
            "final": None,
            "correction_attempt": 0,
        }
        for opportunity_id in historical_ids
    ]
    historical_submitted = _submit(
        historical_payload, historical_submissions
    )
    assert historical_submitted["ok"], historical_submitted.get("error")
    assert historical_submitted["status"] == "ReadyToFinalize"
    historical_final = finalize_assessment({"run_id": historical_run})
    assert historical_final["ok"], historical_final.get("error")
    assert historical_final["status"] == "Completed"
    assert historical_final["counts"]["terminal_assessments"] == 2

    run_id = f"it-assessment-protected-new-{uuid.uuid4().hex}"
    new_raws = [_raw(f"{run_id}-new-0"), _raw(f"{run_id}-new-1")]
    scope_payload = _payload_raws(run_id, historical_raws + new_raws)
    prepared = prepare_assessment(scope_payload)
    assert prepared["ok"], prepared.get("error")
    scope_ids = prepared["scope"]["opportunity_ids"]
    historical_set = set(historical_ids)
    protected_ids = [
        opportunity_id
        for opportunity_id in scope_ids
        if opportunity_id in historical_set
    ]
    new_ids = [
        opportunity_id
        for opportunity_id in scope_ids
        if opportunity_id not in historical_set
    ]
    assert len(protected_ids) == 2
    assert len(new_ids) == 2
    assert prepared["counts"]["terminal_assessments"] == 2
    assert prepared["counts"]["remaining_work_items"] == 2

    historical_rows = _query(
        """
        SELECT opportunity_id, assessment_id
        FROM assessment_results
        WHERE opportunity_id = ANY(%s)
          AND candidate_id = 'candidate'
          AND policy_id = 'policy'
          AND is_current
        """,
        (protected_ids,),
    )
    assert len(historical_rows) == 2
    historical_assessment_ids = dict(historical_rows)

    protection = protect_historical_assessments(
        {
            "run_id": run_id,
            "assessments": [
                {
                    "opportunity_id": opportunity_id,
                    "assessment_id": historical_assessment_ids[opportunity_id],
                    "reason": "pre-existing historical PostgreSQL assessment",
                }
                for opportunity_id in protected_ids
            ],
        }
    )
    assert protection["ok"], protection.get("error")
    assert protection["protected_assessments"] == 2
    assert protection["newly_assessed_opportunities"] == 0

    new_submissions = [
        {
            "opportunity_id": opportunity_id,
            "l2": _l2_exclude(opportunity_id, "PG_NEW_RULE"),
            "preliminary": None,
            "final": None,
            "correction_attempt": 0,
        }
        for opportunity_id in new_ids
    ]
    submitted = _submit(scope_payload, new_submissions)
    assert submitted["ok"], submitted.get("error")
    assert submitted["status"] == "ReadyToFinalize"
    assert submitted["counts"]["terminal_assessments"] == 4
    assert submitted["counts"]["preserved_assessments"] == 2
    assert submitted["counts"]["newly_assessed"] == 2
    assert submitted["counts"]["remaining_work_items"] == 0

    finalized = finalize_assessment({"run_id": run_id})
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["declared_unique_count"] == 4
    assert finalized["counts"]["protected_assessments"] == 2
    assert finalized["counts"]["newly_assessed_opportunities"] == 2
    assert finalized["counts"]["terminal_assessments"] == 4
    assert finalized["ledger"]["preserved_count"] == 2
    assert finalized["ledger"]["newly_assessed_count"] == 2
    assert finalized["ledger"]["terminal_assessed_count"] == 4

    ledger_rows = _query(
        """
        SELECT status, declared_unique_count, preserved_count,
               newly_assessed_count, terminal_assessed_count
        FROM run_completion_ledgers
        WHERE run_id = %s
        """,
        (run_id,),
    )
    assert ledger_rows == [("COMPLETE", 4, 2, 2, 4)]
    assert _query(
        "SELECT status FROM runs WHERE run_id = %s", (run_id,)
    ) == [("Completed",)]

    after_rows = _query(
        """
        SELECT opportunity_id, assessment_id
        FROM assessment_results
        WHERE opportunity_id = ANY(%s)
          AND candidate_id = 'candidate'
          AND policy_id = 'policy'
          AND is_current
        """,
        (protected_ids,),
    )
    assert dict(after_rows) == historical_assessment_ids

    protected_keys = [f"l2:{opportunity_id}:policy" for opportunity_id in protected_ids]
    new_keys = [f"l2:{opportunity_id}:policy" for opportunity_id in new_ids]
    assert _query(
        "SELECT count(*) FROM llm_calls WHERE scope = %s AND logical_call_id = ANY(%s)",
        (run_id, protected_keys),
    ) == [(0,)]
    assert _query(
        "SELECT count(*) FROM llm_calls WHERE scope = %s AND logical_call_id = ANY(%s)",
        (run_id, new_keys),
    ) == [(2,)]

    replay = finalize_assessment({"run_id": run_id})
    assert replay["ok"], replay.get("error")
    assert replay["status"] == "Completed"
    assert replay["ledger"]["run_id"] == finalized["ledger"]["run_id"]
    assert _query(
        """
        SELECT status, preserved_count, newly_assessed_count, terminal_assessed_count
        FROM run_completion_ledgers
        WHERE run_id = %s
        """,
        (run_id,),
    ) == [("COMPLETE", 2, 2, 4)]
