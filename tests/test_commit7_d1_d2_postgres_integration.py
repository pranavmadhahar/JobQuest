"""Commit 7 — D1/D2 PostgreSQL integration regressions.

Set JOBQUEST_IT_DATABASE_URL to a disposable database with migrations
0001-0008 applied. The test never targets the production jobquest database and
uses unique run/raw identifiers per invocation.
"""

from __future__ import annotations

import os
import uuid
from typing import Any

import psycopg
import pytest

from scripts.assessment_repository import PostgresAssessmentRepository
from scripts.assessment_workflow import (
    assessment_status,
    finalize_assessment,
    prepare_assessment,
    submit_assessment,
)
from scripts.opportunity_repository import PostgresOpportunityRepository
from tests.commit5_support import (
    common,
    evaluation,
    l2_retain,
    payload,
    raw,
    raw_without_identity,
)


DSN = os.environ.get("JOBQUEST_IT_DATABASE_URL") or ""
pytestmark = pytest.mark.skipif(
    not DSN,
    reason="set JOBQUEST_IT_DATABASE_URL to a disposable migrated database",
)

MANIFEST = os.path.join(
    os.path.dirname(__file__), "..", "references", "manifest.yaml"
)


@pytest.fixture(autouse=True)
def _postgres_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # The shared offline conftest selects JSON; PostgreSQL integration tests
    # must explicitly opt into the configured disposable database.
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    monkeypatch.setenv("JOBQUEST_DATABASE_URL", DSN)


def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _submission(
    opportunity_id: str,
    *,
    preliminary: dict[str, Any] | None = None,
    final: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "l2": l2_retain(opportunity_id),
        "preliminary": preliminary,
        "final": final,
        "correction_attempt": 0,
    }


def _final_evaluation(
    opportunity_id: str, *, not_suitable: bool = False
) -> dict[str, Any]:
    if not_suitable:
        return evaluation(
            opportunity_id,
            stage="FINAL",
            overall="Not Suitable",
            recommendation="Not Recommended",
            mandatory_barrier=True,
            barrier_evidence={"basis": "synthetic_barrier"},
            barrier_confidence="High",
        )
    return evaluation(
        opportunity_id,
        stage="FINAL",
        overall="Strong Match",
        recommendation="Recommended",
    )


def _seed_candidates(
    connection: psycopg.Connection,
    prefix: str,
    title: str,
    company: str,
) -> None:
    repository = PostgresOpportunityRepository(connection)
    for index in range(2):
        opportunity_id = f"{prefix}-{uuid.uuid4().hex[:10]}-{index}"
        url = f"https://example.com/existing/{prefix}/{uuid.uuid4().hex[:10]}/{index}"
        repository.upsert_opportunity(
            {
                "opportunity_id": opportunity_id,
                "job_title": title,
                "company": company,
                "location": "Remote",
                "description": "Python FastAPI PostgreSQL",
                "canonical_url": url,
            }
        )
        repository.add_alias(
            opportunity_id, "canonical_url", url, is_current=True
        )
    connection.commit()


def _identity_items(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item
        for item in result["work_items"]
        if item["stage"] == "IDENTITY_RECONCILIATION"
    ]


def test_d1_postgres_multiple_unresolved_identities_remain_visible() -> None:
    run_id = _unique("commit7-d1-pg")
    data = payload(
        run_id,
        [
            raw(
                _unique("pg-resolved"),
                title="Resolved Engineer",
                company="Globex",
            ),
            raw_without_identity(
                "Engineer",
                "Acme",
                description="Python FastAPI PostgreSQL",
            ),
            raw_without_identity(
                "Data Engineer",
                "Initech",
                description="Python FastAPI PostgreSQL",
            ),
        ],
    )

    with psycopg.connect(DSN) as connection:
        _seed_candidates(
            connection,
            "pgd1",
            "Engineer",
            "Acme",
        )
        _seed_candidates(
            connection,
            "pgd1b",
            "Data Engineer",
            "Initech",
        )

    prepared = prepare_assessment(data)
    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["unique_opportunity_count"] == 1
    assert prepared["scope"]["unresolved_identity_count"] == 2
    assert prepared["counts"]["declared_unique_count"] == 3

    identity_items = _identity_items(prepared)
    assert len(identity_items) == 2
    provisional_ids = {item["opportunity_id"] for item in identity_items}
    scope_ids = prepared["scope"]["opportunity_ids"]
    assert len(scope_ids) == 1
    assert provisional_ids.isdisjoint(scope_ids)

    submission = _submission(
        scope_ids[0],
        preliminary=evaluation(scope_ids[0], stage="PRELIMINARY"),
        final=_final_evaluation(scope_ids[0]),
    )
    submitted = submit_assessment(
        {**data, "submissions": [submission], **common(data, scope_ids)}
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["counts"]["terminal_assessments"] == 1
    assert submitted["counts"]["remaining_assessments"] == 2

    current = assessment_status({"run_id": run_id})
    assert current["ok"], current.get("error")
    assert current["counts"]["terminal_assessments"] == 1
    assert current["counts"]["remaining_assessments"] == 2
    assert current["counts"]["remaining_assessment_opportunity_ids"] == (
        sorted(provisional_ids)
    )
    assert current["counts"]["remaining_assessments"] == len(
        current["counts"]["remaining_assessment_opportunity_ids"]
    )
    assert len(_identity_items(current)) == 2

    rejected = finalize_assessment({"run_id": run_id})
    assert rejected["ok"] is False
    assert rejected["status"] == "Partial"
    assert "identity reconciliation is unresolved" in rejected["error"][
        "message"
    ]


def test_d2_postgres_missing_company_with_sufficient_evidence_is_suitable() -> None:
    run_id = _unique("commit7-d2-pg")
    data = payload(
        run_id,
        [
            raw(
                _unique("pg-missing-company"),
                title="Missing Company Engineer",
                company="",
                description="Python FastAPI PostgreSQL",
            )
        ],
    )
    prepared = prepare_assessment(data)
    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["unique_opportunity_count"] == 1
    assert prepared["scope"]["unresolved_identity_count"] == 0
    opportunity_id = prepared["scope"]["opportunity_ids"][0]

    submitted = submit_assessment(
        {
            **data,
            "submissions": [
                _submission(
                    opportunity_id,
                    preliminary=evaluation(
                        opportunity_id, stage="PRELIMINARY"
                    ),
                    final=_final_evaluation(opportunity_id),
                )
            ],
            **common(data, prepared["scope"]["opportunity_ids"]),
        }
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["status"] == "ReadyToFinalize"

    finalized = finalize_assessment({"run_id": run_id})
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["terminal_outcomes"] == {
        "SUITABLE": 1,
        "NOT_SUITABLE": 0,
        "INSUFFICIENT_INFORMATION": 0,
    }

    with psycopg.connect(DSN) as connection:
        opportunity_repository = PostgresOpportunityRepository(connection)
        opportunity = opportunity_repository.get_opportunity(opportunity_id)
        repository = PostgresAssessmentRepository(connection)
        result = repository.current_assessment_result(
            opportunity_id, "candidate", "policy"
        )
    assert result is not None
    assert result.assessment_outcome == "SUITABLE"
    assert result.missing_information == []

    raw_listing = data["raw_listings"][0]
    assert raw_listing["company"] == ""
    assert opportunity is not None
    assert opportunity["company"] == ""
    assert opportunity["job_title"] == raw_listing["job_title"]
    assert opportunity["canonical_url"] == raw_listing["canonical_url"]