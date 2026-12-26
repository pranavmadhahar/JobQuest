"""Commit 7 — D1/D2 regression coverage.

D1: unresolved provisional identities must remain visible in status counts and
opportunity-ID lists, and must keep completion blocked.

D2: a missing company name is an assessable data gap, not an INVALID_SCOPE
gate. Missing job titles and malformed records remain invalid.

These tests use synthetic JSON or InMemory persistence only. They never call a
model, provider, external service, live Sheets/Gmail integration, or production
PostgreSQL.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

import scripts.assessment_workflow as workflow
from scripts.assessment_repository import InMemoryAssessmentRepository
from scripts.pipeline import (
    PipelineDependencies,
    JsonLLMCallLedger,
    JsonRunCheckpointRepository,
)
from scripts.opportunity_repository import (
    InMemoryOpportunityRepository,
    JsonOpportunityRepository,
)
from tests.commit5_support import (
    common,
    evaluation,
    finalize,
    l2_defer,
    l2_retain,
    payload,
    prepare,
    repository,
    raw,
    raw_without_identity,
    status,
    submit,
)


def _persisted_raw_records() -> dict[str, dict[str, Any]]:
    path = Path(os.environ["JOBQUEST_DATA_DIR"]) / "opportunities.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["raw_listings"]


def _opportunity_repository() -> JsonOpportunityRepository:
    return JsonOpportunityRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "opportunities.json"
    )


def _seed_candidates(prefix: str, pairs: list[tuple[str, str]]) -> None:
    repository = _opportunity_repository()
    counter = 0
    for title, company in pairs:
        for index in range(2):
            opportunity_id = f"{prefix}-{counter}-{index}"
            counter += 1
            repository.upsert_opportunity(
                {
                    "opportunity_id": opportunity_id,
                    "job_title": title,
                    "company": company,
                    "location": "Remote",
                    "description": "Python FastAPI PostgreSQL",
                    "canonical_url": (
                        f"https://example.com/existing/{prefix}/{counter}-{index}"
                    ),
                }
            )
            repository.add_alias(
                opportunity_id,
                "canonical_url",
                f"https://example.com/existing/{prefix}/{counter}-{index}",
            )


def _submission(
    opportunity_id: str,
    *,
    preliminary: dict[str, Any] | None = None,
    final: dict[str, Any] | None = None,
    l2: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "l2": l2 or l2_retain(opportunity_id),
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


def _assert_missing_company_preserved(
    data: dict[str, Any], opportunity_id: str
) -> None:
    """Assert an absent company was preserved without being invented."""
    raw_listing = data["raw_listings"][0]
    assert raw_listing["company"] == ""
    opportunity = _opportunity_repository().get_opportunity(opportunity_id)
    assert opportunity is not None
    assert opportunity["company"] == ""
    assert opportunity["job_title"] == raw_listing["job_title"]
    assert opportunity["canonical_url"] == raw_listing["canonical_url"]


def _identity_items(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item
        for item in result["work_items"]
        if item["stage"] == "IDENTITY_RECONCILIATION"
    ]


def _inmemory_dependencies(
    tmp_path: Path,
) -> PipelineDependencies:
    return PipelineDependencies(
        opportunity_repository=InMemoryOpportunityRepository(),
        assessment_repository=InMemoryAssessmentRepository(),
        run_checkpoint_repository=JsonRunCheckpointRepository(
            tmp_path / "checkpoint.json"
        ),
        ledger=JsonLLMCallLedger(tmp_path / "ledger.json"),
    )


def _use_inmemory(
    monkeypatch: pytest.MonkeyPatch,
    dependencies: PipelineDependencies,
) -> None:
    monkeypatch.setattr(
        workflow,
        "_build_dependencies",
        lambda *args, **kwargs: (None, dependencies),
    )


def _seed_inmemory_candidates(
    repository: InMemoryOpportunityRepository,
    prefix: str,
    pairs: list[tuple[str, str]],
) -> None:
    counter = 0
    for title, company in pairs:
        for index in range(2):
            opportunity_id = f"{prefix}-{counter}-{index}"
            counter += 1
            repository.upsert_opportunity(
                {
                    "opportunity_id": opportunity_id,
                    "job_title": title,
                    "company": company,
                    "location": "Remote",
                    "description": "Python FastAPI PostgreSQL",
                    "canonical_url": (
                        f"https://example.com/existing/{prefix}/{counter}-{index}"
                    ),
                }
            )
            repository.add_alias(
                opportunity_id,
                "canonical_url",
                f"https://example.com/existing/{prefix}/{counter}-{index}",
            )


def test_d1_multiple_unresolved_identities_remain_visible_and_block_completion() -> None:
    _seed_candidates(
        "multi",
        [
            ("Engineer", "Acme"),
            ("Data Engineer", "Initech"),
        ],
    )
    data = payload(
        "commit7-multi-unresolved",
        [
            raw("resolved-1", title="Resolved Engineer", company="Globex"),
            raw_without_identity(
                "Engineer", "Acme", description="Python FastAPI PostgreSQL"
            ),
            raw_without_identity(
                "Data Engineer", "Initech", description="Python FastAPI PostgreSQL"
            ),
        ],
    )

    prepared = prepare(data)
    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["unique_opportunity_count"] == 1
    assert prepared["scope"]["unresolved_identity_count"] == 2
    assert prepared["counts"]["declared_unique_count"] == 3

    identity_items = _identity_items(prepared)
    assert len(identity_items) == 2
    assert all(
        item["status"] == "UNRESOLVED_IDENTITY" for item in identity_items
    )
    provisional_ids = {item["opportunity_id"] for item in identity_items}
    scope_ids = prepared["scope"]["opportunity_ids"]
    assert len(scope_ids) == 1
    assert provisional_ids.isdisjoint(scope_ids)

    submission = _submission(
        scope_ids[0],
        preliminary=evaluation(scope_ids[0], stage="PRELIMINARY"),
        final=_final_evaluation(scope_ids[0]),
    )
    submitted = submit(data, [submission], common(data, scope_ids))
    assert submitted["ok"], submitted.get("error")
    assert submitted["counts"]["terminal_assessments"] == 1
    assert submitted["counts"]["remaining_assessments"] == 2

    current = status("commit7-multi-unresolved")
    assert current["ok"], current.get("error")
    assert current["counts"]["terminal_assessments"] == 1
    assert current["counts"]["remaining_assessments"] == 2
    remaining_ids = current["counts"]["remaining_assessment_opportunity_ids"]
    assert remaining_ids == sorted(provisional_ids)
    assert current["counts"]["remaining_assessments"] == len(remaining_ids)
    assert current["required_submission_ids"] == [
        f"identity_reconciliation:{opportunity_id}"
        for opportunity_id in sorted(provisional_ids)
    ]

    identity_items_after = _identity_items(current)
    assert len(identity_items_after) == 2
    assert {item["opportunity_id"] for item in identity_items_after} == (
        provisional_ids
    )
    assert all(
        item["status"] == "UNRESOLVED_IDENTITY"
        for item in identity_items_after
    )

    rejected = finalize("commit7-multi-unresolved")
    assert rejected["ok"] is False
    assert rejected["status"] == "Partial"
    assert "identity reconciliation is unresolved" in rejected["error"][
        "message"
    ]


def test_d1_inmemory_store_parity_single_unresolved_identity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    dependencies = _inmemory_dependencies(tmp_path)
    _use_inmemory(monkeypatch, dependencies)
    assert isinstance(
        dependencies.opportunity_repository, InMemoryOpportunityRepository
    )
    _seed_inmemory_candidates(
        dependencies.opportunity_repository,
        "inmem",
        [("Engineer", "Acme")],
    )
    data = payload(
        "commit7-inmem-d1",
        [
            raw_without_identity(
                "Engineer", "Acme", description="Python FastAPI PostgreSQL"
            )
        ],
    )

    prepared = prepare(data)
    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["unique_opportunity_count"] == 0
    assert prepared["scope"]["unresolved_identity_count"] == 1
    assert prepared["counts"]["remaining_assessments"] == 1

    identity_items = _identity_items(prepared)
    assert len(identity_items) == 1
    provisional_id = identity_items[0]["opportunity_id"]

    current = status("commit7-inmem-d1")
    assert current["ok"], current.get("error")
    assert current["counts"]["terminal_assessments"] == 0
    assert current["counts"]["remaining_assessments"] == 1
    assert current["counts"]["remaining_assessment_opportunity_ids"] == [
        provisional_id
    ]
    assert current["counts"]["remaining_assessments"] == len(
        current["counts"]["remaining_assessment_opportunity_ids"]
    )

    rejected = finalize("commit7-inmem-d1")
    assert rejected["ok"] is False
    assert rejected["status"] == "Partial"
    assert "identity reconciliation is unresolved" in rejected["error"][
        "message"
    ]


def test_d2_missing_company_with_url_title_and_sufficient_evidence_is_suitable() -> None:
    data = payload(
        "commit7-missing-company-suitable",
        [
            raw(
                "missing-company-suitable",
                title="Missing Company Engineer",
                company="",
                description="Python FastAPI PostgreSQL",
            )
        ],
    )
    prepared = prepare(data)
    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["unique_opportunity_count"] == 1
    assert prepared["scope"]["unresolved_identity_count"] == 0
    assert prepared["counts"]["total_work_items"] == 1
    opportunity_id = prepared["scope"]["opportunity_ids"][0]

    submitted = submit(
        data,
        [
            _submission(
                opportunity_id,
                preliminary=evaluation(
                    opportunity_id, stage="PRELIMINARY"
                ),
                final=_final_evaluation(opportunity_id),
            )
        ],
        common(data, prepared["scope"]["opportunity_ids"]),
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["status"] == "ReadyToFinalize"
    assert submitted["counts"]["terminal_assessments"] == 1

    finalized = finalize("commit7-missing-company-suitable")
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["terminal_outcomes"] == {
        "SUITABLE": 1,
        "NOT_SUITABLE": 0,
        "INSUFFICIENT_INFORMATION": 0,
    }
    result = repository().current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert result is not None
    assert result.assessment_outcome == "SUITABLE"
    assert result.missing_information == []
    # The missing company must remain an absent data field, not a fabricated
    # value introduced by identity resolution or assessment persistence.
    _assert_missing_company_preserved(data, opportunity_id)


def test_d2_missing_company_with_final_not_suitable_is_terminal_not_insufficient() -> None:
    data = payload(
        "commit7-missing-company-not-suitable",
        [
            raw(
                "missing-company-not-suitable",
                title="Missing Company Engineer",
                company="",
                description="Python FastAPI PostgreSQL",
            )
        ],
    )
    prepared = prepare(data)
    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["unique_opportunity_count"] == 1
    assert prepared["scope"]["unresolved_identity_count"] == 0
    opportunity_id = prepared["scope"]["opportunity_ids"][0]

    submitted = submit(
        data,
        [
            _submission(
                opportunity_id,
                preliminary=evaluation(
                    opportunity_id, stage="PRELIMINARY"
                ),
                final=_final_evaluation(
                    opportunity_id, not_suitable=True
                ),
            )
        ],
        common(data, prepared["scope"]["opportunity_ids"]),
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["status"] == "ReadyToFinalize"
    assert submitted["counts"]["terminal_assessments"] == 1

    finalized = finalize("commit7-missing-company-not-suitable")
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["terminal_outcomes"] == {
        "SUITABLE": 0,
        "NOT_SUITABLE": 1,
        "INSUFFICIENT_INFORMATION": 0,
    }
    result = repository().current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert result is not None
    assert result.assessment_outcome == "NOT_SUITABLE"
    assert result.missing_information == []
    _assert_missing_company_preserved(data, opportunity_id)


def test_d2_missing_company_with_incomplete_identity_is_unresolved_not_invalid_scope() -> None:
    data = payload(
        "commit7-missing-company-incomplete",
        [
            raw_without_identity(
                "Incomplete Identity Engineer",
                "",
                description="Python FastAPI PostgreSQL",
            )
        ],
    )
    prepared = prepare(data)
    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["unique_opportunity_count"] == 0
    assert prepared["scope"]["unresolved_identity_count"] == 1
    assert prepared["counts"]["remaining_assessments"] == 1

    identity_items = _identity_items(prepared)
    assert len(identity_items) == 1
    assert identity_items[0]["status"] == "UNRESOLVED_IDENTITY"

    current = status("commit7-missing-company-incomplete")
    assert current["ok"], current.get("error")
    assert current["counts"]["remaining_assessments"] == 1
    assert current["counts"]["remaining_assessment_opportunity_ids"] == [
        identity_items[0]["opportunity_id"]
    ]
    assert current["counts"]["remaining_assessments"] == len(
        current["counts"]["remaining_assessment_opportunity_ids"]
    )

    rejected = finalize("commit7-missing-company-incomplete")
    assert rejected["ok"] is False
    assert rejected["status"] == "Partial"
    assert "identity reconciliation is unresolved" in rejected["error"][
        "message"
    ]


def test_d2_missing_company_shared_url_duplicate_pair_preserves_provenance_and_accounting() -> None:
    run_id = "commit7-missing-company-duplicate"
    shared_url = "https://example.com/jobs/missing-company-duplicate"
    duplicate_first = raw(
        "dup-one",
        title="Missing Company Engineer",
        company="",
        description="Python FastAPI PostgreSQL",
        job_url=shared_url,
        canonical_url=shared_url,
    )
    duplicate_second = dict(duplicate_first)
    duplicate_second["source_id"] = "another-source"

    data = payload(run_id, [duplicate_first, duplicate_second])
    prepared = prepare(data)
    assert prepared["ok"], prepared.get("error")
    scope = prepared["scope"]
    assert scope["raw_record_count"] == 2
    assert scope["duplicate_raw_listing_count"] == 1
    assert scope["unique_opportunity_count"] == 1
    assert len(scope["opportunity_ids"]) == 1
    assert len(scope["raw_listing_ids"]) == 2
    assert prepared["counts"]["total_work_items"] == 1
    assert prepared["counts"]["remaining_work_items"] == 1
    assert prepared["counts"]["remaining_assessments"] == 1

    opportunity_id = scope["opportunity_ids"][0]
    _assert_missing_company_preserved(data, opportunity_id)

    l2_items = [
        item for item in prepared["work_items"] if item["stage"] == "L2"
    ]
    assert len(l2_items) == 1
    assert len(l2_items[0]["raw_listing_ids"]) == 2
    assert set(l2_items[0]["raw_listing_ids"]) == set(scope["raw_listing_ids"])

    submitted = submit(
        data,
        [
            _submission(
                opportunity_id,
                preliminary=evaluation(
                    opportunity_id, stage="PRELIMINARY"
                ),
                final=_final_evaluation(opportunity_id),
            )
        ],
        common(data, scope["opportunity_ids"]),
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["status"] == "ReadyToFinalize"
    assert submitted["counts"]["terminal_assessments"] == 1
    assert submitted["counts"]["remaining_assessments"] == 0

    finalized = finalize(run_id)
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["terminal_outcomes"] == {
        "SUITABLE": 1,
        "NOT_SUITABLE": 0,
        "INSUFFICIENT_INFORMATION": 0,
    }

    result = repository().current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert result is not None
    assert result.assessment_outcome == "SUITABLE"
    assert result.missing_information == []

    items = repository().list_work_items(run_id)
    duplicate_items = [
        item
        for item in items
        if item.stage == "L2" and len(item.raw_listing_ids) == 2
    ]
    assert len(duplicate_items) == 1
    assert set(duplicate_items[0].raw_listing_ids) == set(
        scope["raw_listing_ids"]
    )

    raw_records = _persisted_raw_records()
    assert len(raw_records) == 2
    assert {record["source_id"] for record in raw_records.values()} == {
        "jooble",
        "another-source",
    }
    assert {record["job_title"] for record in raw_records.values()} == {
        "Missing Company Engineer"
    }
    assert all(record["company"] == "" for record in raw_records.values())
    assert {record["canonical_url"] for record in raw_records.values()} == {
        shared_url
    }

    current = status(run_id)
    assert current["ok"], current.get("error")
    assert current["counts"]["terminal_assessments"] == 1
    assert current["counts"]["remaining_assessments"] == 0
    assert current["counts"]["remaining_assessment_opportunity_ids"] == []


def test_d2_missing_title_stays_invalid_scope() -> None:
    data = payload(
        "commit7-missing-title",
        [
            raw(
                "missing-title",
                title="",
                company="Acme",
                description="Python FastAPI PostgreSQL",
            )
        ],
    )
    prepared = prepare(data)
    assert prepared["ok"] is False
    assert prepared["error"]["code"] == "INVALID_SCOPE"
    assert "missing job title" in prepared["error"]["message"]


def test_d2_malformed_raw_listing_stays_invalid_scope() -> None:
    data = payload(  # type: ignore[arg-type]
        "commit7-malformed",
        ["not-a-mapping"],  # type: ignore[list-item]
    )
    prepared = prepare(data)
    assert prepared["ok"] is False
    assert prepared["error"]["code"] == "INVALID_SCOPE"
    assert "must be an object" in prepared["error"]["message"]


def test_d2_missing_company_inmemory_status_and_reconciliation_parity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    dependencies = _inmemory_dependencies(tmp_path)
    _use_inmemory(monkeypatch, dependencies)
    assert isinstance(
        dependencies.opportunity_repository, InMemoryOpportunityRepository
    )
    assert dependencies.assessment_repository is not None
    data = payload(
        "commit7-inmem-d2",
        [
            raw(
                "missing-company-inmem",
                title="Missing Company Engineer",
                company="",
                description="Python FastAPI PostgreSQL",
            )
        ],
    )
    prepared = prepare(data)
    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["unique_opportunity_count"] == 1
    opportunity_id = prepared["scope"]["opportunity_ids"][0]

    submitted = submit(
        data,
        [
            _submission(
                opportunity_id,
                l2=l2_defer(
                    opportunity_id,
                    missing=("company name",),
                    evidence={"basis": "synthetic_missing_company"},
                ),
            )
        ],
        common(data, prepared["scope"]["opportunity_ids"]),
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["counts"]["terminal_assessments"] == 1
    assert submitted["status"] in {"ReadyToFinalize", "Completed"}

    current = status("commit7-inmem-d2")
    assert current["ok"], current.get("error")
    assert current["counts"]["terminal_assessments"] == 1
    assert current["counts"]["remaining_assessments"] == 0
    result = dependencies.assessment_repository.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert result is not None
    assert result.assessment_outcome == "INSUFFICIENT_INFORMATION"
    assert "company name" in result.missing_information


def test_d2_final_insufficient_preserves_missing_information(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    dependencies = _inmemory_dependencies(tmp_path)

    def build_dependencies(*args: Any, **kwargs: Any):
        if kwargs.get("research") is not None:
            dependencies.research = dict(kwargs["research"])
        if kwargs.get("verification_attempts") is not None:
            dependencies.verification_attempts = {
                str(key): list(value)
                for key, value in kwargs["verification_attempts"].items()
            }
        return None, dependencies

    monkeypatch.setattr(workflow, "_build_dependencies", build_dependencies)
    data = payload(
        "commit7-final-insufficient",
        [
            raw(
                "final-insufficient",
                title="Insufficient Engineer",
                company="",
                description="Python FastAPI PostgreSQL",
            )
        ],
    )
    prepared = prepare(data)
    assert prepared["ok"], prepared.get("error")
    opportunity_id = prepared["scope"]["opportunity_ids"][0]

    insufficient = {
        "technical_alignment": "Insufficient Evidence",
        "experience_eligibility": "Insufficient Evidence",
        "overall_suitability": "Insufficient Evidence",
        "recommendation": "Further Review",
        "confidence": "Low",
        "experience_flexibility": "Not Established",
        "employer_attribution": "Job-board publisher",
        "mandatory_barrier": False,
        "barrier_evidence": {},
        "barrier_confidence": "",
        "reason_codes": ["incomplete_listing"],
        "missing_information": ["company name", "mandatory requirements"],
        "evidence": {
            "basis": "synthetic_insufficient_final",
            "limitations": ["company name", "mandatory requirements"],
        },
    }
    prelim = dict(insufficient, stage="PRELIMINARY")
    final = dict(insufficient, stage="FINAL")

    submitted = submit(
        data,
        [
            _submission(
                opportunity_id,
                l2=l2_retain(opportunity_id),
                preliminary=prelim,
                final=final,
            )
        ],
        common(data, prepared["scope"]["opportunity_ids"]),
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["status"] in {"ReadyToFinalize", "Completed"}, submitted.get("status")

    assessment_repository = dependencies.assessment_repository
    assert assessment_repository is not None
    result = assessment_repository.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert result is not None
    assert result.assessment_outcome == "INSUFFICIENT_INFORMATION"
    assert "company name" in result.missing_information