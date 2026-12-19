"""Offline tests for the Hermes-supplied assessment workflow.

No model, provider, proxy, network or PostgreSQL dependency is used. The
workflow is driven through the public prepare/submit helpers with explicit
JSON persistence.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from collections.abc import Iterator
from typing import Any

import pytest

from scripts import assessment_workflow
from scripts.assessment_work_items import (
    AssessmentResult,
    AssessmentWorkItem,
    RunProtection,
    RunReconciliation,
)
from scripts.assessment_workflow import (
    finalize_assessment,
    prepare_assessment,
    submit_assessment,
)
from scripts.assessment_repository import JsonAssessmentRepository
from scripts.opportunity_repository import JsonOpportunityRepository
from scripts.run_checkpoint import JsonRunCheckpointRepository, RunCheckpointError


MANIFEST = Path(__file__).resolve().parents[1] / "references" / "manifest.yaml"


def _raw(job_id: str, title: str = "Engineer") -> dict[str, Any]:
    return {
        "source_id": "jooble",
        "source_job_id": job_id,
        "job_url": f"https://example.com/jobs/{job_id}",
        "canonical_url": f"https://example.com/jobs/{job_id}",
        "job_title": title,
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


def _payload(run_id: str, raw_listings: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "raw_listings": raw_listings,
        "candidate": {"schema_version": 1},
        "preferences": {},
        "manifest": str(MANIFEST),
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


def _evaluation(
    opportunity_id: str,
    *,
    stage: str = "PRELIMINARY",
    overall: str = "Strong Match",
    recommendation: str = "Recommended",
) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "technical_alignment": "Strong",
        "experience_eligibility": "Strong",
        "overall_suitability": overall,
        "recommendation": recommendation,
        "confidence": "High",
        "experience_flexibility": "Confirmed Flexible",
        "employer_attribution": "Direct employer",
        "mandatory_barrier": False,
        "reason_codes": [],
        "evidence": {"basis": "synthetic_test"},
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
        "evidence": {"basis": "synthetic_test"},
    }


def _common(payload: dict[str, Any], opportunity_ids: list[str]) -> dict[str, Any]:
    return {
        "verification_attempts": {
            opportunity_id: _attempts() for opportunity_id in opportunity_ids
        },
        "research": {
            opportunity_id: {"basis": "synthetic_test"}
            for opportunity_id in opportunity_ids
        },
    }


def _submit(
    payload: dict[str, Any],
    submissions: list[dict[str, Any]],
    common: dict[str, Any] | None = None,
) -> dict[str, Any]:
    request = dict(payload)
    if common:
        request.update(common)
    request["submissions"] = submissions
    return submit_assessment(request)


@pytest.fixture(autouse=True)
def _json_persistence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")
    monkeypatch.setenv("JOBQUEST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", "/tmp/jobquest-no-active-hermes")
    yield


def _prepare_one() -> tuple[dict[str, Any], str, dict[str, Any]]:
    raw = _raw("1")
    payload = _payload("run-one", [raw])
    prepared = prepare_assessment(payload)
    assert prepared["ok"], prepared.get("error")
    opportunity_id = prepared["coverage"]["missing_l2_for_passed"][0]
    return payload, opportunity_id, prepared


def test_prepare_persists_work_for_all_1108_unique_opportunities() -> None:
    raw_listings = [_raw(f"scope-{index:04d}") for index in range(1108)]
    prepared = prepare_assessment(_payload("run-1108", raw_listings))

    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["raw_record_count"] == 1108
    assert prepared["scope"]["unique_opportunity_count"] == 1108
    assert prepared["counts"]["total_work_items"] == 1108
    assert prepared["counts"]["remaining_work_items"] == 1108
    assert len(prepared["work_items"]) == 1108
    assert {
        item["opportunity_id"] for item in prepared["work_items"]
    } == set(prepared["scope"]["opportunity_ids"])
    assert len(prepared["required_submission_ids"]) == 1108

    repository = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    stored = repository.list_work_items("run-1108")
    assert len(stored) == 1108
    assert all(item.stage == "L2" and item.status == "PENDING" for item in stored)


@pytest.mark.parametrize(
    ("outcome", "expected_assessment_outcome", "extra"),
    [
        (
            "EXCLUDE",
            "NOT_SUITABLE",
            {
                "exclusion_rule_id": "L2_RULE_TEST",
                "exclusion_reason_codes": ["documented_requirement"],
            },
        ),
        (
            "DEFER",
            "INSUFFICIENT_INFORMATION",
            {
                "processing_reason": "material job information is missing",
                "missing_information": ["required qualification details"],
            },
        ),
    ],
)
def test_nonretain_l2_outcomes_have_durable_terminal_work(
    outcome: str,
    expected_assessment_outcome: str,
    extra: dict[str, Any],
) -> None:
    payload, opportunity_id, _ = _prepare_one()
    l2 = {
        "opportunity_id": opportunity_id,
        "outcome": outcome,
        "evidence": {"basis": "synthetic_test", "source": "job_description"},
        **extra,
    }

    submitted = _submit(
        payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": l2,
                "preliminary": None,
                "final": None,
                "correction_attempt": 0,
            }
        ],
    )

    assert submitted["ok"], submitted.get("error")
    assert submitted["status"] == "ReadyToFinalize"
    assert submitted["counts"]["terminal_assessments"] == 1
    assert submitted["counts"]["remaining_assessments"] == 0
    l2_item = next(
        item
        for item in submitted["all_work_items"]
        if item["opportunity_id"] == opportunity_id and item["stage"] == "L2"
    )
    assert l2_item["status"] == "ASSESSED"
    results = json.loads(
        (Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json").read_text()
    )["assessment_results"]
    current = next(item for item in results if item["is_current"])
    assert current["assessment_outcome"] == expected_assessment_outcome
    assert current["evidence"]["source"] == "L2"



def test_prepare_deduplicates_work_but_preserves_duplicate_raw_provenance() -> None:
    first = _raw("same-job", title="Engineer")
    second = dict(first)
    second["source_id"] = "another-source"
    prepared = prepare_assessment(
        _payload("run-duplicate-provenance", [first, second])
    )

    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["raw_record_count"] == 2
    assert prepared["scope"]["unique_opportunity_count"] == 1
    assert prepared["counts"]["total_work_items"] == 1
    assert len(prepared["work_items"]) == 1
    assert len(prepared["work_items"][0]["raw_listing_ids"]) == 2
    assert len(set(prepared["work_items"][0]["raw_listing_ids"])) == 2
    assert len(prepared["scope"]["raw_listing_ids"]) == 2


def test_ambiguous_identity_creates_reconciliation_work_item(tmp_path: Path) -> None:
    opportunity_path = tmp_path / "opportunities.json"
    opportunities = JsonOpportunityRepository(opportunity_path)
    for index in range(2):
        opportunity_id = f"candidate-{index}"
        opportunities.upsert_opportunity(
            {
                "opportunity_id": opportunity_id,
                "job_title": "Engineer",
                "company": "Acme",
                "location": "Remote",
                "description": "Python FastAPI PostgreSQL",
                "canonical_url": f"https://example.com/existing/{index}",
            }
        )
        opportunities.add_alias(
            opportunity_id,
            "canonical_url",
            f"https://example.com/existing/{index}",
        )

    raw = _raw("ambiguous", title="Engineer")
    for key in (
        "job_url",
        "canonical_url",
        "source_job_id",
        "source_posting_id",
    ):
        raw.pop(key, None)
    payload = _payload("run-ambiguous-work", [raw])
    prepared = prepare_assessment(payload)

    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["unresolved_identity_count"] == 1
    reconciliation = [
        item for item in prepared["work_items"]
        if item["stage"] == "IDENTITY_RECONCILIATION"
    ]
    assert len(reconciliation) == 1
    assert reconciliation[0]["status"] == "UNRESOLVED_IDENTITY"
    assert len(reconciliation[0]["raw_listing_ids"]) == 1
    assert reconciliation[0]["candidate_opportunity_ids"]
    assert not [
        item for item in prepared["work_items"]
        if item["stage"] == "L2"
    ]


def test_submit_rejects_raw_batch_outside_prepared_scope() -> None:
    payload, opportunity_id, _ = _prepare_one()
    changed = dict(payload["raw_listings"][0])
    changed["description"] = "different job description"
    result = _submit(
        {**payload, "raw_listings": [changed]},
        [{"opportunity_id": opportunity_id, "l2": _l2(opportunity_id)}],
    )

    assert result["ok"] is False
    assert result["error"]["code"] == "SCOPE_MISMATCH"
    status = assessment_workflow.assessment_status({"run_id": payload["run_id"]})
    assert status["ok"] is True
    assert status["counts"]["remaining_work_items"] == 1



def test_prepare_returns_deterministic_final_work_item() -> None:
    _, opportunity_id, prepared = _prepare_one()
    stages = [item["stage"] for item in prepared["work_items"]]
    assert stages == ["L2"]
    assert prepared["work_items"][0]["opportunity_id"] == opportunity_id
    assert prepared["work_items"][0]["logical_call_id"] == (
        f"l2:{opportunity_id}:policy"
    )
    assert prepared["work_items"][0]["correction_bound"] == 1
    assert prepared["counts"]["total_work_items"] == 1
    assert prepared["counts"]["remaining_work_items"] == 1
    assert prepared["required_submission_ids"] == [
        prepared["work_items"][0]["logical_call_id"]
    ]
    assert prepared["next_action"] == "submit"


def test_full_prepare_l2_preliminary_final_workflow_and_supersession() -> None:
    payload, opportunity_id, _ = _prepare_one()
    common = _common(payload, [opportunity_id])
    payload.update(common)

    prelim = _submit(
        payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": _l2(opportunity_id),
                "preliminary": _evaluation(opportunity_id),
                "final": None,
                "correction_attempt": 0,
            }
        ],
    )
    assert prelim["ok"], prelim.get("error")
    assert prelim["status"] == "Partial"
    assert [item["stage"] for item in prelim["work_items"]] == ["FINAL"]
    assert prelim["counts"]["total_work_items"] == 3
    assert prelim["counts"]["remaining_work_items"] == 1
    assert len(prelim["required_submission_ids"]) == 1
    persisted_repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    assert persisted_repo.current_evaluation(
        "PRELIMINARY", opportunity_id, "candidate", "policy"
    ) is not None

    final = _submit(
        payload,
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
    assert final["status"] == "ReadyToFinalize", json.dumps(final, indent=2)
    assert final["pipeline_status"] == "ReadyToFinalize"
    assert final["work_items"] == []
    assert final["counts"]["remaining_work_items"] == 0
    assert final["counts"]["remaining_assessments"] == 0
    assert final["counts"]["terminal_assessments"] == 1
    assert final["coverage"]["missing_l2_for_passed"] == []
    assert final["coverage"]["retain_missing_final_evaluation"] == []
    assert final["coverage"]["preliminary_missing_evaluation"] == []

    status = assessment_workflow.assessment_status({"run_id": payload["run_id"]})
    assert status["ok"] is True
    assert status["status"] == "ReadyToFinalize"
    assert status["counts"]["remaining_work_items"] == 0
    assert status["counts"]["remaining_assessments"] == 0

    assessments = json.loads(
        (Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json").read_text()
    )
    evaluations = assessments["evaluations"]
    preliminary = next(
        item for item in evaluations if item["stage"] == "PRELIMINARY"
    )
    final_record = next(item for item in evaluations if item["stage"] == "FINAL")
    assert final_record["is_current"] is True
    assert preliminary["is_current"] is False
    assert preliminary["superseded_by"] == final_record["id"]
    assert final_record["supersedes_id"] == preliminary["id"]
    assert final_record["is_final"] is True
    assert final_record["finalization_status"] == "FINALIZED"
    assert final_record["version"] == 2


def test_invalid_initial_final_returns_correction_request_then_correction_succeeds() -> None:
    payload, opportunity_id, _ = _prepare_one()
    common = _common(payload, [opportunity_id])
    payload.update(common)

    prelim = _submit(
        payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": _l2(opportunity_id),
                "preliminary": _evaluation(opportunity_id),
                "final": None,
                "correction_attempt": 0,
            }
        ],
    )
    assert prelim["ok"], prelim.get("error")

    invalid = _submit(
        payload,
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
    assert invalid["status"] == "NeedsCorrection"
    assert invalid["error"]["code"] == "INVALID_OUTPUT"
    assert invalid["error"]["correction_required"] is True
    assert invalid["error"]["correction_bound"] == 1

    corrected = _submit(
        payload,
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
    assert corrected["counts"]["remaining_work_items"] == 0
    assert corrected["counts"]["remaining_assessments"] == 0

    ledger = json.loads(
        (Path(os.environ["JOBQUEST_DATA_DIR"]) / "ledger.json").read_text()
    )
    final_attempts = [
        item
        for item in ledger
        if item["logical_call_id"] == f"eval:{opportunity_id}:FINAL:policy"
    ]
    assert [item["attempt"] for item in final_attempts] == [1, 2]
    assert final_attempts[0]["status"] == "INVALID_OUTPUT"
    assert final_attempts[1]["status"] == "SUCCEEDED"


def test_one_correction_bound_rejects_second_correction() -> None:
    raw_listings = [_raw("1", "Engineer"), _raw("2", "Designer")]
    payload = _payload("run-bound", raw_listings)
    prepared = prepare_assessment(payload)
    assert prepared["ok"], prepared.get("error")
    opportunity_ids = prepared["coverage"]["missing_l2_for_passed"]
    assert len(opportunity_ids) == 2
    common = _common(payload, opportunity_ids)
    payload.update(common)

    assert _submit(
        payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": _l2(opportunity_id),
                "preliminary": _evaluation(opportunity_id),
                "final": None,
                "correction_attempt": 0,
            }
            for opportunity_id in opportunity_ids
        ],
    )["ok"]

    first, second = opportunity_ids
    invalid = _submit(
        payload,
        [
            {
                "opportunity_id": first,
                "l2": None,
                "preliminary": None,
                "final": {"technical_alignment": "Strong"},
                "correction_attempt": 0,
            }
        ],
    )
    assert invalid["ok"] is False
    assert invalid["error"]["code"] == "INVALID_OUTPUT"

    corrected = _submit(
        payload,
        [
            {
                "opportunity_id": first,
                "l2": None,
                "preliminary": None,
                "final": _evaluation(first, stage="FINAL"),
                "correction_attempt": 1,
            }
        ],
    )
    assert corrected["ok"], corrected.get("error")
    assert corrected["status"] == "Partial"
    assert second in {
        item["opportunity_id"] for item in corrected["work_items"]
    }

    second_correction = _submit(
        payload,
        [
            {
                "opportunity_id": first,
                "l2": None,
                "preliminary": None,
                "final": _evaluation(first, stage="FINAL"),
                "correction_attempt": 2,
            }
        ],
    )
    assert second_correction["ok"] is False
    assert second_correction["error"]["code"] in {
        "CORRECTION_ALREADY_USED",
        "CORRECTION_EXHAUSTED",
    }


def test_submit_requires_context_for_pipeline_reentry() -> None:
    result = submit_assessment({
        "run_id": "incomplete-submit",
        "raw_listings": [],
        "submissions": [{}],
    })

    assert result["ok"] is False
    assert result["error"]["code"] == "INVALID_REQUEST"
    assert "candidate" in result["error"]["message"]
    assert "preferences" in result["error"]["message"]
    assert "manifest" in result["error"]["message"]


def test_duplicate_replay_is_idempotent_and_does_not_add_attempt() -> None:
    payload, opportunity_id, _ = _prepare_one()
    common = _common(payload, [opportunity_id])
    payload.update(common)
    final = _evaluation(opportunity_id, stage="FINAL")

    assert _submit(
        payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": _l2(opportunity_id),
                "preliminary": _evaluation(opportunity_id),
                "final": None,
                "correction_attempt": 0,
            }
        ],
    )["ok"]
    first = _submit(
        payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": None,
                "preliminary": None,
                "final": final,
                "correction_attempt": 0,
            }
        ],
    )
    assert (
        first["ok"]
        and first["status"] == "ReadyToFinalize"
        and first["counts"]["remaining_work_items"] == 0
        and first["counts"]["remaining_assessments"] == 0
    )

    replay = _submit(
        payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": None,
                "preliminary": None,
                "final": final,
                "correction_attempt": 0,
            }
        ],
    )
    assert replay["ok"] and replay["status"] == "ReadyToFinalize", json.dumps(replay, indent=2)

    ledger = json.loads(
        (Path(os.environ["JOBQUEST_DATA_DIR"]) / "ledger.json").read_text()
    )
    final_attempts = [
        item
        for item in ledger
        if item["logical_call_id"] == f"eval:{opportunity_id}:FINAL:policy"
    ]
    assert len(final_attempts) == 1
    assert final_attempts[0]["attempt"] == 1
    assert final_attempts[0]["status"] == "SUCCEEDED"


def test_protect_historical_assessment_requires_pre_scope_terminal_result() -> None:
    payload, opportunity_id, _ = _prepare_one()
    repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    result = AssessmentResult(
        opportunity_id=opportunity_id,
        candidate_id="candidate",
        policy_id="policy",
        assessment_status="ASSESSED",
        assessment_outcome="NOT_SUITABLE",
        evidence={"basis": "historical"},
        assessed_at="2020-01-01T00:00:00+00:00",
    )
    repo.record_assessment_result(result)

    protected = assessment_workflow.protect_historical_assessments(
        {
            "run_id": payload["run_id"],
            "assessments": [
                {
                    "opportunity_id": opportunity_id,
                    "assessment_id": result.assessment_id,
                    "reason": "verified legacy assessment",
                }
            ],
        }
    )

    assert protected["ok"]
    assert protected["protected_assessments"] == 1
    assert protected["newly_assessed_opportunities"] == 0


def test_protect_historical_assessment_rejects_result_created_after_scope() -> None:
    payload, opportunity_id, _ = _prepare_one()
    repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    result = AssessmentResult(
        opportunity_id=opportunity_id,
        candidate_id="candidate",
        policy_id="policy",
        assessment_status="ASSESSED",
        assessment_outcome="SUITABLE",
        evidence={"basis": "new"},
        assessed_at="2999-01-01T00:00:00+00:00",
    )
    repo.record_assessment_result(result)

    protected = assessment_workflow.protect_historical_assessments(
        {
            "run_id": payload["run_id"],
            "assessments": [
                {
                    "opportunity_id": opportunity_id,
                    "assessment_id": result.assessment_id,
                    "reason": "incorrectly claimed as historical",
                }
            ],
        }
    )

    assert protected["ok"] is False
    assert protected["error"]["code"] == "INVALID_PROTECTION"


def test_finalize_requires_full_scope_and_preserves_protected_history() -> None:
    payload = _payload("run-finalize-protected", [_raw("old"), _raw("new")])
    prepared = prepare_assessment(payload)
    assert prepared["ok"], prepared.get("error")
    opportunity_ids = prepared["scope"]["opportunity_ids"]
    repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    for index, opportunity_id in enumerate(opportunity_ids):
        result = AssessmentResult(
            opportunity_id=opportunity_id,
            candidate_id="candidate",
            policy_id="policy",
            assessment_status="ASSESSED",
            assessment_outcome="SUITABLE" if index else "NOT_SUITABLE",
            evidence={"basis": "explicit historical protection" if index == 0 else "synthetic assessment"},
            assessed_at=(
                "2026-01-01T00:00:00+00:00"
                if index == 0
                else "2999-01-01T00:00:00+00:00"
            ),
        )
        repo.record_assessment_result(result)
        if index == 0:
            repo.protect_assessment(
                RunProtection(
                    run_id="run-finalize-protected",
                    opportunity_id=opportunity_id,
                    assessment_id=result.assessment_id,
                    reason="explicitly protected historical assessment",
                )
            )
    for item in repo.list_work_items("run-finalize-protected"):
        item.status = "ASSESSED" if item.stage == "L2" else "RESOLVED"
        item.completed_at = "2026-01-01T00:00:00+00:00"
        repo.record_work_item(item)
    reconciliation = repo.get_reconciliation("run-finalize-protected")
    assert reconciliation is not None
    reconciliation.preserved_count = 1
    reconciliation.newly_assessed_count = 1
    reconciliation.terminal_assessed_count = 2
    reconciliation.pending_count = 0
    reconciliation.failed_count = 0
    reconciliation.blocked_count = 0
    reconciliation.unresolved_identity_count = 0
    reconciliation.duplicate_nonjob_invalid_count = 0
    repo.record_reconciliation(reconciliation)

    finalized = finalize_assessment({"run_id": "run-finalize-protected"})

    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["declared_unique_count"] == 2
    assert finalized["counts"]["protected_assessments"] == 1
    assert finalized["counts"]["newly_assessed_opportunities"] == 1
    assert finalized["counts"]["terminal_assessments"] == 2
    assert finalized["counts"]["terminal_outcomes"] == {
        "SUITABLE": 1,
        "NOT_SUITABLE": 1,
        "INSUFFICIENT_INFORMATION": 0,
    }
    assert finalized["dimensions"]["assessment"] == "COMPLETE"
    assert finalized["dimensions"]["research"] == "NOT_RECORDED"
    assert len(finalized["ledger"]["metrics"]["raw_listing_ids"]) == 2
    repeated = finalize_assessment({"run_id": "run-finalize-protected"})
    assert repeated["ok"]
    assert repeated["status"] == "Completed"
    assert repeated["ledger"]["run_id"] == finalized["ledger"]["run_id"]


@pytest.mark.parametrize(
    ("failure", "expected_fragment"),
    [
        ("pending", "pending or retryable"),
        ("failed", "failed work items"),
        ("blocked", "blocked work items"),
        ("unresolved", "identity reconciliation"),
        ("missing", "missing or invalid terminal"),
        ("invalid", "missing or invalid terminal"),
    ],
)
def test_finalize_rejects_incomplete_scope_states(
    failure: str, expected_fragment: str
) -> None:
    payload, opportunity_id, prepared = _prepare_one()
    repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    reconciliation = repo.get_reconciliation(payload["run_id"])
    assert reconciliation is not None
    if failure in {"missing", "invalid"}:
        if failure == "invalid":
            repo.record_assessment_result(
                AssessmentResult(
                    opportunity_id=opportunity_id,
                    candidate_id="candidate",
                    policy_id="policy",
                    assessment_status="FAILED",
                )
            )
        reconciliation.terminal_assessed_count = 0
        reconciliation.newly_assessed_count = 0
    else:
        item = next(
            item for item in repo.list_work_items(payload["run_id"])
            if item.opportunity_id == opportunity_id
        )
        item.status = {
            "pending": "PENDING",
            "failed": "FAILED",
            "blocked": "BLOCKED",
            "unresolved": "UNRESOLVED_IDENTITY",
        }[failure]
        if failure == "unresolved":
            item.stage = "IDENTITY_RECONCILIATION"
            item.raw_listing_ids = list(prepared["scope"]["raw_listing_ids"])
            reconciliation.unresolved_identity_count = 1
        else:
            item.stage = "L2"
        repo.record_work_item(item)
    repo.record_reconciliation(reconciliation)

    finalized = finalize_assessment({"run_id": payload["run_id"]})

    assert finalized["ok"] is False
    assert finalized["status"] == "Partial"
    assert expected_fragment in finalized["error"]["message"]


def test_finalize_interruption_before_checkpoint_completion_recovers_on_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload, opportunity_id, _ = _prepare_one()
    repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    repo.record_assessment_result(
        AssessmentResult(
            opportunity_id=opportunity_id,
            candidate_id="candidate",
            policy_id="policy",
            assessment_status="ASSESSED",
            assessment_outcome="SUITABLE",
            evidence={"basis": "synthetic"},
            assessed_at="2999-01-01T00:00:00+00:00",
        )
    )
    for item in repo.list_work_items(payload["run_id"]):
        item.status = "ASSESSED" if item.stage == "L2" else "RESOLVED"
        item.completed_at = "2026-01-01T00:00:00+00:00"
        repo.record_work_item(item)
    reconciliation = repo.get_reconciliation(payload["run_id"])
    assert reconciliation is not None
    reconciliation.newly_assessed_count = 1
    reconciliation.terminal_assessed_count = 1
    reconciliation.pending_count = 0
    repo.record_reconciliation(reconciliation)

    original_put = JsonRunCheckpointRepository.put

    def interrupt_before_completion(self, run_id, checkpoint, **kwargs):
        if checkpoint.get("status") == "Completed":
            raise RunCheckpointError("simulated interruption before final checkpoint")
        original_put(self, run_id, checkpoint, **kwargs)

    monkeypatch.setattr(JsonRunCheckpointRepository, "put", interrupt_before_completion)
    with pytest.raises(RunCheckpointError, match="simulated interruption"):
        finalize_assessment({"run_id": payload["run_id"]})
    status = assessment_workflow.assessment_status({"run_id": payload["run_id"]})
    assert status["status"] != "Completed"

    monkeypatch.setattr(JsonRunCheckpointRepository, "put", original_put)
    retried = finalize_assessment({"run_id": payload["run_id"]})
    assert retried["ok"]
    assert retried["status"] == "Completed"


def test_finalize_rejects_completion_not_visible_on_readback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload, opportunity_id, _ = _prepare_one()
    repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    result = AssessmentResult(
        opportunity_id=opportunity_id,
        candidate_id="candidate",
        policy_id="policy",
        assessment_status="ASSESSED",
        assessment_outcome="SUITABLE",
        evidence={"basis": "synthetic"},
        assessed_at="2999-01-01T00:00:00+00:00",
    )
    repo.record_assessment_result(result)
    for item in repo.list_work_items(payload["run_id"]):
        item.status = "ASSESSED" if item.stage == "L2" else "RESOLVED"
        item.completed_at = "2026-01-01T00:00:00+00:00"
        repo.record_work_item(item)
    reconciliation = repo.get_reconciliation(payload["run_id"])
    assert reconciliation is not None
    reconciliation.newly_assessed_count = 1
    reconciliation.terminal_assessed_count = 1
    reconciliation.pending_count = 0
    repo.record_reconciliation(reconciliation)
    monkeypatch.setattr(JsonAssessmentRepository, "save", lambda self: None)

    finalized = finalize_assessment({"run_id": payload["run_id"]})

    assert finalized["ok"] is False
    assert finalized["error"]["code"] == "COMMITTED_READBACK_FAILED"
