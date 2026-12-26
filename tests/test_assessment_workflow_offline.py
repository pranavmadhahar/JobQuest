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
    RunCompletionLedger,
)
from scripts.evaluation import (
    EvaluationError,
    build_evaluation_record,
    extract_final_missing_information,
    validate_evaluation_payload,
)
from scripts.screening import ScreeningDecision
from scripts.assessment_workflow import (
    _canonical_reconciliation_ids,
    finalize_assessment,
    prepare_assessment,
    submit_assessment,
)
from scripts.assessment_repository import (
    AssessmentRepositoryError,
    InMemoryAssessmentRepository,
    JsonAssessmentRepository,
)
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


def _insufficient_final(opportunity_id: str) -> dict[str, Any]:
    final = _evaluation(
        opportunity_id,
        stage="FINAL",
        overall="Insufficient Evidence",
        recommendation="Further Review",
    )
    final["technical_alignment"] = "Insufficient Evidence"
    final["experience_eligibility"] = "Insufficient Evidence"
    final["evidence"] = {
        "limitations": ["The supplied job description is truncated."],
    }
    return final


def _persist_final_missing_legacy_evidence(
    payload: dict[str, Any],
    opportunity_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[JsonAssessmentRepository, dict[str, Any]]:
    common = _common(payload, [opportunity_id])
    preliminary = _submit(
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
        common,
    )
    assert preliminary["ok"], preliminary.get("error")
    with monkeypatch.context() as patcher:
        patcher.setattr(
            assessment_workflow,
            "_canonical_final_result",
            lambda **kwargs: None,
        )
        final_response = _submit(
            payload,
            [
                {
                    "opportunity_id": opportunity_id,
                    "l2": None,
                    "preliminary": None,
                    "final": _insufficient_final(opportunity_id),
                    "correction_attempt": 0,
                }
            ],
            common,
        )
    assert final_response["ok"], final_response.get("error")
    repository = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    final_record = repository.current_evaluation(
        "FINAL", opportunity_id, "candidate", "policy"
    )
    assert final_record is not None
    assert final_record.finalization_status == "FINALIZED"
    final_record.evidence.pop("missing_information", None)
    final_work_item = repository.get_work_item(
        payload["run_id"], opportunity_id, "FINAL"
    )
    assert final_work_item is not None
    final_work_item.status = "PENDING"
    final_work_item.completed_at = None
    repository.record_work_item(final_work_item)
    repository.save()
    checkpoint_repository = JsonRunCheckpointRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "checkpoint.json"
    )
    checkpoint = checkpoint_repository.get(payload["run_id"])
    assert checkpoint is not None
    stages = checkpoint["result"]["stages"]
    assert stages["final"] == "pending"
    assert stages["assessment_finalization"] == "pending"
    assert stages["reporting"] == "pending"
    return repository, final_record.to_dict()


def _complete_scope(
    repo: JsonAssessmentRepository,
    run_id: str,
    *,
    preserved_count: int,
    newly_assessed_count: int,
    terminal_assessed_count: int,
    detailed_final_count: int = 0,
) -> None:
    for item in repo.list_work_items(run_id):
        item.status = "ASSESSED" if item.stage == "L2" else "RESOLVED"
        item.completed_at = "2026-01-01T00:00:00+00:00"
        repo.record_work_item(item)
    reconciliation = repo.get_reconciliation(run_id)
    assert reconciliation is not None
    reconciliation.preserved_count = preserved_count
    reconciliation.newly_assessed_count = newly_assessed_count
    reconciliation.terminal_assessed_count = terminal_assessed_count
    reconciliation.pending_count = 0
    reconciliation.failed_count = 0
    reconciliation.blocked_count = 0
    reconciliation.unresolved_identity_count = 0
    reconciliation.duplicate_nonjob_invalid_count = 0
    reconciliation.detailed_final_count = detailed_final_count
    repo.record_reconciliation(reconciliation)


def _prepare_protected_fixture(
    run_id: str,
    outcome: str,
) -> tuple[dict[str, Any], str, JsonAssessmentRepository, AssessmentResult]:
    payload = _payload(run_id, [_raw("protected")])
    prepared = prepare_assessment(payload)
    assert prepared["ok"], prepared.get("error")
    opportunity_id = prepared["scope"]["opportunity_ids"][0]
    repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    result = AssessmentResult(
        opportunity_id=opportunity_id,
        candidate_id="candidate",
        policy_id="policy",
        assessment_status="ASSESSED",
        assessment_outcome=outcome,
        evidence={"basis": "synthetic protected historical"},
        assessed_at="2026-01-01T00:00:00+00:00",
    )
    repo.record_assessment_result(result)
    repo.protect_assessment(
        RunProtection(
            run_id=run_id,
            opportunity_id=opportunity_id,
            assessment_id=result.assessment_id,
            reason="synthetic protected historical assessment",
        )
    )
    _complete_scope(
        repo,
        run_id,
        preserved_count=1,
        newly_assessed_count=0,
        terminal_assessed_count=1,
    )
    return payload, opportunity_id, repo, result


def _record_retain_path(
    repo: JsonAssessmentRepository,
    run_id: str,
    opportunity_id: str,
    overall: str,
    recommendation: str,
) -> None:
    if overall == "Not Suitable":
        technical, experience, barrier = "Strong", "Strong", True
    elif overall == "Strong Match":
        technical, experience, barrier = "Strong", "Strong", False
    elif overall == "Insufficient Evidence":
        technical, experience, barrier = "Strong", "Insufficient Evidence", False
    else:
        technical, experience, barrier = "Strong", "Moderate", False
    final = build_evaluation_record(
        {
            "technical_alignment": technical,
            "experience_eligibility": experience,
            "overall_suitability": overall,
            "recommendation": recommendation,
            "confidence": "High",
            "experience_flexibility": "Confirmed Flexible",
            "employer_attribution": "Direct employer",
            "mandatory_barrier": barrier,
            "barrier_evidence": {"basis": "synthetic_test"}
            if barrier
            else {},
            "barrier_confidence": "High" if barrier else "",
            "reason_codes": [],
            "evidence": {
                "basis": "synthetic_test",
                **(
                    {
                        "limitations": [
                            "Synthetic test evidence is insufficient to establish suitability."
                        ]
                    }
                    if overall == "Insufficient Evidence"
                    else {}
                ),
            },
            "professional_summary": "summary",
            "project_summary": "projects",
            "explanation": "explanation",
            "key_gaps": "none",
        },
        opportunity_id=opportunity_id,
        candidate_id="candidate",
        policy_id="policy",
        version=2,
        stage="FINAL",
        finalization_status="FINALIZED",
    )
    repo.record_evaluation(final)
    repo.record_decision(
        ScreeningDecision(
            opportunity_id=opportunity_id,
            candidate_id="candidate",
            policy_id="policy",
            final_outcome="RETAIN",
            l1_id="synthetic-l1",
            l2_id="synthetic-l2",
            derivation_rule="L2_RETAIN",
        )
    )
    reconciliation = repo.get_reconciliation(run_id)
    assert reconciliation is not None
    reconciliation.detailed_final_count = max(
        reconciliation.detailed_final_count, 1
    )
    repo.record_reconciliation(reconciliation)


def _record_screening_decision(
    repo: JsonAssessmentRepository,
    opportunity_id: str,
    final_outcome: str,
) -> None:
    repo.record_decision(
        ScreeningDecision(
            opportunity_id=opportunity_id,
            candidate_id="candidate",
            policy_id="policy",
            final_outcome=final_outcome,
            l1_id="synthetic-l1",
            l2_id="synthetic-l2",
            derivation_rule=f"L2_{final_outcome}",
        )
    )


def test_final_missing_information_is_derived_only_from_supported_evidence() -> None:
    evidence = {
        "limitations": ["The supplied job description is truncated."],
        "candidate_resume_status": "UNAVAILABLE: AUTH_FAILED",
        "technical_gaps": ["No Java experience is documented."],
    }

    missing = extract_final_missing_information(evidence)

    assert "The supplied job description is truncated." in missing
    assert any("resume" in item.lower() and "unavailable" in item.lower() for item in missing)
    assert not any("No Java experience" in item for item in missing)


def test_final_validation_requires_grounded_missing_information_for_insufficient() -> None:
    final = _evaluation(
        "opportunity-1",
        stage="FINAL",
        overall="Insufficient Evidence",
        recommendation="Further Review",
    )
    final["technical_alignment"] = "Insufficient Evidence"
    final["experience_eligibility"] = "Insufficient Evidence"
    final["evidence"] = {
        "limitations": ["The actual resume document is unavailable."],
    }

    normalized = validate_evaluation_payload(final, stage="FINAL")

    assert normalized["missing_information"] == [
        "The actual resume document is unavailable."
    ]
    ungrounded = dict(final, evidence={"basis": "no missing evidence"})
    with pytest.raises(EvaluationError, match="missing_information"):
        validate_evaluation_payload(ungrounded, stage="FINAL")
    unsupported = dict(final, missing_information=["an unrelated unsupported claim"])
    with pytest.raises(EvaluationError, match="unsupported"):
        validate_evaluation_payload(unsupported, stage="FINAL")


def test_final_contract_includes_missing_information() -> None:
    assert "missing_information" in assessment_workflow.ASSESSMENT_OUTPUT_CONTRACT[
        "FINAL"
    ]["required_keys"]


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


def test_stale_complete_ledger_repair_refreshes_counts_and_preserves_timestamp() -> None:
    dimensions = {
        "assessment": "COMPLETE",
        "research": "NOT_RECORDED",
        "reporting": "NOT_RECORDED",
        "enrichment": "NOT_RECORDED",
        "synchronization": "NOT_RECORDED",
        "url_verification": "NOT_RECORDED",
    }
    stale_metrics = {
        "status": "COMPLETE",
        "pipeline_status": "Completed",
        "preserved_assessment_count": 0,
        "newly_assessed_count": 2,
        "terminal_assessment_count": 2,
        "remaining_assessment_count": 0,
        "preserved_assessment_ids": [],
        "newly_reconciled_assessment_ids": ["opp_one", "opp_two"],
        "work_item_counts": {
            "total_work_items": 5,
            "assessed_work_items": 3,
            "pending_work_items": 2,
            "retryable_work_items": 0,
            "failed_work_items": 0,
            "blocked_work_items": 0,
            "remaining_work_items": 2,
            "resolved_work_items": 0,
            "unresolved_identity_work_items": 0,
        },
    }
    fresh_metrics = {
        "status": "COMPLETE",
        "pipeline_status": "Completed",
        "preserved_assessment_count": 2,
        "newly_assessed_count": 0,
        "terminal_assessment_count": 2,
        "remaining_assessment_count": 0,
        "preserved_assessment_ids": ["opp_one", "opp_two"],
        "newly_reconciled_assessment_ids": [],
        "work_item_counts": {
            "total_work_items": 5,
            "assessed_work_items": 5,
            "pending_work_items": 0,
            "retryable_work_items": 0,
            "failed_work_items": 0,
            "blocked_work_items": 0,
            "remaining_work_items": 0,
            "resolved_work_items": 0,
            "unresolved_identity_work_items": 0,
        },
    }
    stale = RunCompletionLedger(
        run_id="repair-run",
        declared_unique_count=2,
        preserved_count=0,
        newly_assessed_count=2,
        terminal_assessed_count=2,
        detailed_final_count=1,
        dimensions=dimensions,
        metrics=stale_metrics,
    )
    fresh = RunCompletionLedger(
        run_id="repair-run",
        declared_unique_count=2,
        preserved_count=2,
        newly_assessed_count=0,
        terminal_assessed_count=2,
        detailed_final_count=1,
        dimensions=dimensions,
        metrics=fresh_metrics,
    )
    stale.finalized_at = "2026-01-01T00:00:00+00:00"
    fresh.finalized_at = "2026-02-01T00:00:00+00:00"
    repository = InMemoryAssessmentRepository()
    repository.record_completion_ledger(stale)
    original_finalized_at = stale.finalized_at

    updated = repository.record_completion_ledger(fresh, repair=True)
    assert updated.preserved_count == 2
    assert updated.newly_assessed_count == 0
    assert updated.finalized_at == original_finalized_at
    persisted = repository.get_completion_ledger("repair-run")
    assert persisted is not None
    assert persisted.preserved_count == 2
    assert persisted.newly_assessed_count == 0
    assert persisted.metrics["work_item_counts"]["assessed_work_items"] == 5

    again = repository.record_completion_ledger(fresh, repair=True)
    assert again.preserved_count == 2
    assert again.newly_assessed_count == 0
    assert again.finalized_at == original_finalized_at

    with pytest.raises(AssessmentRepositoryError):
        repository.record_completion_ledger(stale, repair=False)


def test_persisted_final_recovery_is_idempotent_and_failed_finalize_stays_partial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload, opportunity_id, _ = _prepare_one()
    repository, original_final = _persist_final_missing_legacy_evidence(
        payload, opportunity_id, monkeypatch
    )
    l2_item = repository.get_work_item(payload["run_id"], opportunity_id, "L2")
    assert l2_item is not None
    l2_item.status = "PENDING"
    l2_item.completed_at = None
    repository.record_work_item(l2_item)

    checkpoint_repository = JsonRunCheckpointRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "checkpoint.json"
    )
    checkpoint = checkpoint_repository.get(payload["run_id"])
    assert checkpoint is not None
    checkpoint_result = dict(checkpoint.get("result") or {})
    checkpoint_stages = dict(checkpoint_result.get("stages") or {})
    checkpoint_stages.update({"final": "completed", "reporting": "completed"})
    checkpoint_result["stages"] = checkpoint_stages
    checkpoint["result"] = checkpoint_result
    checkpoint_repository.put(payload["run_id"], checkpoint)

    def forbid_model_replay(*args: Any, **kwargs: Any) -> None:
        pytest.fail("persisted FINAL recovery must not invoke the pipeline")

    monkeypatch.setattr(assessment_workflow, "run_pipeline", forbid_model_replay)
    rejected = finalize_assessment({"run_id": payload["run_id"]})
    repository = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    checkpoint_repository = JsonRunCheckpointRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "checkpoint.json"
    )
    assert rejected["ok"] is False
    assert rejected["status"] == "Partial"
    assert "pending or retryable work items remain" in rejected["error"]["message"]
    current = repository.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert current is not None
    assert current.assessment_outcome == "INSUFFICIENT_INFORMATION"
    assert current.missing_information == ["The supplied job description is truncated."]
    assert len(repository.assessment_results) == 1
    current_final = repository.current_evaluation(
        "FINAL", opportunity_id, "candidate", "policy"
    )
    assert current_final is not None
    assert current_final.to_dict() == original_final
    stored_checkpoint = checkpoint_repository.get(payload["run_id"])
    assert stored_checkpoint is not None
    assert stored_checkpoint["status"] == "Partial"
    assert stored_checkpoint["result"]["status"] == "Partial"
    assert stored_checkpoint["stages"]["final"] == "completed"
    assert stored_checkpoint["stages"]["assessment_finalization"] == "pending"
    assert stored_checkpoint["stages"]["reporting"] == "pending"
    assert stored_checkpoint["result"]["stages"]["reporting"] == "pending"
    assert repository.get_completion_ledger(payload["run_id"]) is None
    reconciliation = repository.get_reconciliation(payload["run_id"])
    assert reconciliation is not None
    assert reconciliation.status == "IN_PROGRESS"
    assert reconciliation.terminal_assessed_count == 1
    assert reconciliation.detailed_final_count == 1
    assert reconciliation.preserved_count == 0
    assert reconciliation.newly_assessed_count == 1
    assert reconciliation.metrics["preserved_assessment_count"] == 0
    assert reconciliation.metrics["newly_assessed_count"] == 1
    assert reconciliation.metrics["preserved_assessment_ids"] == []
    assert reconciliation.metrics["newly_reconciled_assessment_ids"] == [opportunity_id]
    assert reconciliation.metrics["work_item_counts"]["total_work_items"] == 3
    assert reconciliation.metrics["work_item_counts"]["pending_work_items"] >= 1
    assert reconciliation.metrics["work_item_counts"]["retryable_work_items"] == 0
    assert repository.get_completion_ledger(payload["run_id"]) is None

    repeated = finalize_assessment({"run_id": payload["run_id"]})
    assert repeated["ok"] is False
    repository = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    assert len(repository.assessment_results) == 1
    repeated_current = repository.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert repeated_current is not None
    assert repeated_current.assessment_id == current.assessment_id


def test_persisted_final_recovery_success_updates_authoritative_checkpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload, opportunity_id, _ = _prepare_one()
    repository, original_final = _persist_final_missing_legacy_evidence(
        payload, opportunity_id, monkeypatch
    )

    def forbid_model_replay(*args: Any, **kwargs: Any) -> None:
        pytest.fail("persisted FINAL recovery must not invoke the pipeline")

    monkeypatch.setattr(assessment_workflow, "run_pipeline", forbid_model_replay)
    finalized = finalize_assessment({"run_id": payload["run_id"]})
    repository = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )

    assert finalized["ok"]
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["terminal_assessments"] == 1
    assert finalized["counts"]["terminal_outcomes"]["INSUFFICIENT_INFORMATION"] == 1
    assert len(repository.assessment_results) == 1
    current = repository.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert current is not None
    first_assessment_id = current.assessment_id
    current_final = repository.current_evaluation(
        "FINAL", opportunity_id, "candidate", "policy"
    )
    assert current_final is not None
    assert current_final.to_dict() == original_final
    checkpoint_repository = JsonRunCheckpointRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "checkpoint.json"
    )
    checkpoint = checkpoint_repository.get(payload["run_id"])
    assert checkpoint is not None
    assert checkpoint["status"] == "Completed"
    assert checkpoint["result"]["status"] == "Completed"
    assert checkpoint["completion_ledger"] == payload["run_id"]
    assert checkpoint["stages"]["final"] == "completed"
    assert checkpoint["stages"]["assessment_finalization"] == "completed"
    assert checkpoint["stages"]["reporting"] == "pending"
    assert checkpoint["result"]["counts"]["screening"] == {
        "retain": 1,
        "defer": 0,
        "exclude": 0,
        "not_evaluated": 0,
        "total": 1,
    }
    assert checkpoint["result"]["counts"]["recommendations"] == {
        "recommended": 0,
        "further_review": 1,
        "not_established": 0,
        "not_recommended": 0,
        "total": 1,
    }
    assert checkpoint["result"]["counts"]["total_screening"] == 1
    assert checkpoint["result"]["counts"]["total_recommendations"] == 1
    reconciliation = repository.get_reconciliation(payload["run_id"])
    assert reconciliation is not None
    assert reconciliation.metrics["screening_counts"] == {
        "retain": 1,
        "defer": 0,
        "exclude": 0,
        "not_evaluated": 0,
        "total": 1,
    }
    assert reconciliation.metrics["recommendation_counts"] == {
        "recommended": 0,
        "further_review": 1,
        "not_established": 0,
        "not_recommended": 0,
        "total": 1,
    }
    status = assessment_workflow.assessment_status({"run_id": payload["run_id"]})
    assert status["ok"]
    assert status["status"] == "Completed"

    repeated = finalize_assessment({"run_id": payload["run_id"]})
    assert repeated["ok"]
    repository = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    assert len(repository.assessment_results) == 1
    repeated_current = repository.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert repeated_current is not None
    assert repeated_current.assessment_id == first_assessment_id


def _forbid_model_replay(*args: Any, **kwargs: Any) -> None:
    pytest.fail("persisted recovery must not invoke the pipeline")


def test_finalize_reconciles_retryable_defer_without_model_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload, opportunity_id, _ = _prepare_one()
    common = _common(payload, [opportunity_id])
    submitted = _submit(
        payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": {
                    "opportunity_id": opportunity_id,
                    "outcome": "DEFER",
                    "exclusion_rule_id": "",
                    "exclusion_reason_codes": [],
                    "evidence": {"basis": "synthetic_test"},
                    "processing_reason": "Deferred because required job details are unavailable.",
                    "missing_information": ["Complete job description"],
                    "retryable": True,
                },
                "preliminary": None,
                "final": None,
                "correction_attempt": 0,
            }
        ],
        common,
    )
    assert submitted["ok"], submitted.get("error")

    repository = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    item = repository.get_work_item(payload["run_id"], opportunity_id, "L2")
    assert item is not None
    assert item.status == "RETRYABLE"
    assert repository.current_assessment_result(
        opportunity_id, "candidate", "policy"
    ) is None
    assert repository.current_decision(
        opportunity_id, "candidate", "policy"
    ) is not None
    assert repository.current_decision(
        opportunity_id, "candidate", "policy"
    ).final_outcome == "NOT_EVALUATED"

    monkeypatch.setattr(assessment_workflow, "run_pipeline", _forbid_model_replay)
    finalized = finalize_assessment({"run_id": payload["run_id"]})
    assert finalized["ok"], finalized
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["terminal_assessments"] == 1
    assert finalized["counts"]["terminal_outcomes"]["INSUFFICIENT_INFORMATION"] == 1

    repository = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    current = repository.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert current is not None
    assert current.assessment_outcome == "INSUFFICIENT_INFORMATION"
    assert current.missing_information == ["Complete job description"]
    item = repository.get_work_item(payload["run_id"], opportunity_id, "L2")
    assert item is not None
    assert item.status == "ASSESSED"
    # The L2 row itself is not rewritten by reconciliation.
    l2 = repository.current_l2(opportunity_id, "candidate", "policy")
    assert l2 is not None
    assert l2.outcome == "DEFER"
    assert l2.retryable is True
    # Decision is reconciled to a DEFER; the prior NOT_EVALUATED row is history.
    decision = repository.current_decision(
        opportunity_id, "candidate", "policy"
    )
    assert decision is not None
    assert decision.final_outcome == "DEFER"
    assert decision.derivation_rule == "L2_DEFER"
    assert any(
        prior.final_outcome == "NOT_EVALUATED" and not prior.is_current
        for prior in repository.decisions
    )

    checkpoint_repository = JsonRunCheckpointRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "checkpoint.json"
    )
    checkpoint = checkpoint_repository.get(payload["run_id"])
    assert checkpoint is not None
    assert checkpoint["status"] == "Completed"
    assert checkpoint["stages"]["l2"] == "completed"
    assert checkpoint["stages"]["final"] == "completed"
    assert checkpoint["stages"]["assessment_finalization"] == "completed"
    assert checkpoint["stages"]["reporting"] == "pending"

    reconciliation = repository.get_reconciliation(payload["run_id"])
    ledger = repository.get_completion_ledger(payload["run_id"])
    assert reconciliation is not None
    assert ledger is not None
    assert ledger.metrics["work_item_counts"] == reconciliation.metrics["work_item_counts"]
    assert ledger.metrics["preserved_assessment_count"] == 0
    assert ledger.metrics["newly_assessed_count"] == 1
    assert ledger.metrics["preserved_assessment_ids"] == []
    assert ledger.metrics["newly_reconciled_assessment_ids"] == [opportunity_id]
    work_items = repository.list_work_items(payload["run_id"])
    assert ledger.metrics["work_item_counts"]["total_work_items"] == len(work_items)
    assert ledger.metrics["work_item_counts"]["assessed_work_items"] == len(work_items)
    assert ledger.metrics["work_item_counts"]["pending_work_items"] == 0
    assert ledger.metrics["work_item_counts"]["retryable_work_items"] == 0
    assert reconciliation.preserved_count == 0
    assert reconciliation.newly_assessed_count == 1
    assert ledger.preserved_count == 0
    assert ledger.newly_assessed_count == 1

    repeated = finalize_assessment({"run_id": payload["run_id"]})
    assert repeated["ok"], repeated
    assert len(repository.assessment_results) == 1
    repeated_current = repository.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert repeated_current is not None
    assert repeated_current.assessment_id == current.assessment_id
    repeated_reconciliation = repository.get_reconciliation(payload["run_id"])
    repeated_ledger = repository.get_completion_ledger(payload["run_id"])
    assert repeated_reconciliation is not None
    assert repeated_ledger is not None
    assert repeated_ledger.run_id == ledger.run_id
    assert repeated_ledger.metrics["preserved_assessment_count"] == 0
    assert repeated_ledger.metrics["newly_assessed_count"] == 1
    assert repeated_ledger.metrics["preserved_assessment_ids"] == []
    assert repeated_ledger.metrics["newly_reconciled_assessment_ids"] == [
        opportunity_id
    ]
    assert (
        repeated_ledger.metrics["work_item_counts"]
        == repeated_reconciliation.metrics["work_item_counts"]
    )


def test_finalize_reconciles_retryable_retain_with_existing_final(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload, opportunity_id, _ = _prepare_one()
    common = _common(payload, [opportunity_id])
    submitted = _submit(
        payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": {
                    "opportunity_id": opportunity_id,
                    "outcome": "RETAIN",
                    "exclusion_rule_id": "",
                    "exclusion_reason_codes": [],
                    "evidence": {"basis": "synthetic_test"},
                    "retryable": True,
                },
                "preliminary": _evaluation(opportunity_id),
                "final": None,
                "correction_attempt": 0,
            }
        ],
        common,
    )
    assert submitted["ok"], submitted.get("error")

    final_response = _submit(
        payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": None,
                "preliminary": None,
                "final": _insufficient_final(opportunity_id),
                "correction_attempt": 0,
            }
        ],
        common,
    )
    assert final_response["ok"], final_response.get("error")

    repository = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    item = repository.get_work_item(payload["run_id"], opportunity_id, "L2")
    assert item is not None
    assert item.status == "RETRYABLE"
    current_before = repository.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert current_before is not None
    assert current_before.assessment_outcome == "INSUFFICIENT_INFORMATION"

    monkeypatch.setattr(assessment_workflow, "run_pipeline", _forbid_model_replay)
    finalized = finalize_assessment({"run_id": payload["run_id"]})
    assert finalized["ok"], finalized
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["terminal_assessments"] == 1
    assert finalized["counts"]["terminal_outcomes"]["INSUFFICIENT_INFORMATION"] == 1

    repository = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    current = repository.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert current is not None
    assert current.assessment_outcome == "INSUFFICIENT_INFORMATION"
    assert current.missing_information == ["The supplied job description is truncated."]
    item = repository.get_work_item(payload["run_id"], opportunity_id, "L2")
    assert item is not None
    assert item.status == "ASSESSED"
    l2 = repository.current_l2(opportunity_id, "candidate", "policy")
    assert l2 is not None
    assert l2.outcome == "RETAIN"
    assert l2.retryable is True
    assert len(repository.assessment_results) == 1

    checkpoint_repository = JsonRunCheckpointRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "checkpoint.json"
    )
    checkpoint = checkpoint_repository.get(payload["run_id"])
    assert checkpoint is not None
    assert checkpoint["status"] == "Completed"
    assert checkpoint["stages"]["l2"] == "completed"
    assert checkpoint["stages"]["final"] == "completed"
    assert checkpoint["stages"]["assessment_finalization"] == "completed"
    assert checkpoint["stages"]["reporting"] == "pending"

    reconciliation = repository.get_reconciliation(payload["run_id"])
    ledger = repository.get_completion_ledger(payload["run_id"])
    assert reconciliation is not None
    assert ledger is not None
    assert ledger.metrics["work_item_counts"] == reconciliation.metrics["work_item_counts"]
    assert ledger.metrics["preserved_assessment_count"] == 1
    assert ledger.metrics["newly_assessed_count"] == 0
    assert ledger.metrics["preserved_assessment_ids"] == [opportunity_id]
    assert ledger.metrics["newly_reconciled_assessment_ids"] == []
    work_items = repository.list_work_items(payload["run_id"])
    assert ledger.metrics["work_item_counts"]["total_work_items"] == len(work_items)
    assert ledger.metrics["work_item_counts"]["assessed_work_items"] == len(work_items)
    assert ledger.metrics["work_item_counts"]["pending_work_items"] == 0
    assert ledger.metrics["work_item_counts"]["retryable_work_items"] == 0
    assert reconciliation.preserved_count == 1
    assert reconciliation.newly_assessed_count == 0
    assert ledger.preserved_count == 1
    assert ledger.newly_assessed_count == 0

    repeated = finalize_assessment({"run_id": payload["run_id"]})
    assert repeated["ok"], repeated
    assert len(repository.assessment_results) == 1
    repeated_current = repository.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert repeated_current is not None
    assert repeated_current.assessment_id == current.assessment_id
    repeated_reconciliation = repository.get_reconciliation(payload["run_id"])
    repeated_ledger = repository.get_completion_ledger(payload["run_id"])
    assert repeated_reconciliation is not None
    assert repeated_ledger is not None
    assert repeated_ledger.run_id == ledger.run_id
    assert repeated_ledger.metrics["preserved_assessment_count"] == 1
    assert repeated_ledger.metrics["newly_assessed_count"] == 0
    assert repeated_ledger.metrics["preserved_assessment_ids"] == [opportunity_id]
    assert repeated_ledger.metrics["newly_reconciled_assessment_ids"] == []
    assert (
        repeated_ledger.metrics["work_item_counts"]
        == repeated_reconciliation.metrics["work_item_counts"]
    )


def test_canonical_reconciliation_counts_bootstrap_and_baseline() -> None:
    from types import SimpleNamespace

    final_ids = [f"opp_final_{index}" for index in range(16)]
    l2_ids = [f"opp_l2_{index}" for index in range(4)]
    current_results = {
        opportunity_id: AssessmentResult(
            opportunity_id=opportunity_id,
            candidate_id="candidate",
            policy_id="policy",
            assessment_status="ASSESSED",
            assessment_outcome="SUITABLE",
            evidence={"source": "FINAL"},
            assessed_at="2026-12-01T00:00:00+00:00",
        )
        for opportunity_id in final_ids
    }
    current_results.update(
        {
            opportunity_id: AssessmentResult(
                opportunity_id=opportunity_id,
                candidate_id="candidate",
                policy_id="policy",
                assessment_status="ASSESSED",
                assessment_outcome="SUITABLE",
                evidence={"source": "L2"},
                assessed_at="2026-12-01T00:00:00+00:00",
            )
            for opportunity_id in l2_ids
        }
    )
    reconciliation = SimpleNamespace(metrics={})
    preserved, newly = _canonical_reconciliation_ids(
        reconciliation=reconciliation,
        current_results=current_results,
        pre_reconciliation_ids=None,
        ledger_was_complete=True,
    )
    assert preserved == set(final_ids)
    assert newly == set(l2_ids)
    assert len(preserved) == 16
    assert len(newly) == 4

    # A persisted baseline takes precedence and remains stable on re-finalization.
    reconciliation.metrics = {
        "preserved_assessment_ids": final_ids,
        "newly_reconciled_assessment_ids": l2_ids,
    }
    preserved_stored, newly_stored = _canonical_reconciliation_ids(
        reconciliation=reconciliation,
        current_results=current_results,
        pre_reconciliation_ids=None,
        ledger_was_complete=True,
    )
    assert preserved_stored == preserved
    assert newly_stored == newly

    # A fresh finalization uses the pre-reconciliation baseline, not the
    # post-reconciliation current set.
    preserved_pre, newly_pre = _canonical_reconciliation_ids(
        reconciliation=reconciliation,
        current_results=current_results,
        pre_reconciliation_ids=set(final_ids),
        ledger_was_complete=False,
    )
    assert preserved_pre == set(final_ids)
    assert newly_pre == set(l2_ids)


def test_finalize_requires_full_scope_and_preserves_protected_history() -> None:
    payload = _payload("run-finalize-protected", [_raw("old"), _raw("new")])
    prepared = prepare_assessment(payload)
    assert prepared["ok"], prepared.get("error")
    opportunity_ids = prepared["scope"]["opportunity_ids"]
    old_oid, new_oid = opportunity_ids
    repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    # One pre-existing protected historical FINAL canonical and one L2-reconciled
    # canonical created by finalization: preserved 1, newly reconciled 1.
    old_result = AssessmentResult(
        opportunity_id=old_oid,
        candidate_id="candidate",
        policy_id="policy",
        assessment_status="ASSESSED",
        assessment_outcome="NOT_SUITABLE",
        evidence={"basis": "explicit historical protection"},
        assessed_at="2026-01-01T00:00:00+00:00",
    )
    repo.record_assessment_result(old_result)
    repo.protect_assessment(
        RunProtection(
            run_id="run-finalize-protected",
            opportunity_id=old_oid,
            assessment_id=old_result.assessment_id,
            reason="explicitly protected historical assessment",
        )
    )
    submitted = _submit(
        payload,
        [
            {
                "opportunity_id": new_oid,
                "l2": {
                    "opportunity_id": new_oid,
                    "outcome": "DEFER",
                    "exclusion_rule_id": "",
                    "exclusion_reason_codes": [],
                    "evidence": {"basis": "synthetic_test"},
                    "processing_reason": "Deferred because required job details are unavailable.",
                    "missing_information": ["Complete job description"],
                    "retryable": True,
                },
                "preliminary": None,
                "final": None,
                "correction_attempt": 0,
            }
        ],
        _common(payload, [new_oid]),
    )
    assert submitted["ok"], submitted.get("error")
    repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    for item in repo.list_work_items("run-finalize-protected"):
        if item.opportunity_id == old_oid:
            item.status = "ASSESSED" if item.stage == "L2" else "RESOLVED"
            item.completed_at = "2026-01-01T00:00:00+00:00"
        elif item.stage == "L2":
            item.status = "RETRYABLE"
            item.completed_at = None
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
    assert finalized["ledger"]["metrics"]["preserved_assessment_count"] == 1
    assert finalized["counts"]["newly_assessed_opportunities"] == 1
    assert finalized["counts"]["terminal_assessments"] == 2
    assert finalized["counts"]["terminal_outcomes"] == {
        "SUITABLE": 0,
        "NOT_SUITABLE": 1,
        "INSUFFICIENT_INFORMATION": 1,
    }
    assert finalized["dimensions"]["assessment"] == "COMPLETE"
    assert finalized["dimensions"]["research"] == "NOT_RECORDED"
    assert finalized["ledger"]["metrics"]["pipeline_status"] == "Completed"
    assert finalized["ledger"]["metrics"]["status"] == "COMPLETE"
    assert finalized["ledger"]["metrics"]["terminal_assessment_count"] == 2
    assert finalized["ledger"]["metrics"]["newly_assessed_count"] == 1
    assert finalized["ledger"]["metrics"]["preserved_assessment_count"] == 1
    assert finalized["ledger"]["metrics"]["work_item_counts"] == {
        "total_work_items": 2,
        "assessed_work_items": 2,
        "resolved_work_items": 0,
        "pending_work_items": 0,
        "retryable_work_items": 0,
        "failed_work_items": 0,
        "blocked_work_items": 0,
        "remaining_work_items": 0,
        "unresolved_identity_work_items": 0,
    }
    assert finalized["ledger"]["metrics"]["preserved_assessment_ids"] == [old_oid]
    assert finalized["ledger"]["metrics"]["newly_reconciled_assessment_ids"] == [new_oid]
    assert len(finalized["ledger"]["metrics"]["raw_listing_ids"]) == 2
    repeated = finalize_assessment({"run_id": "run-finalize-protected"})
    assert repeated["ok"]
    assert repeated["status"] == "Completed"
    assert repeated["ledger"]["run_id"] == finalized["ledger"]["run_id"]
    assert repeated["ledger"]["metrics"]["pipeline_status"] == "Completed"
    assert repeated["ledger"]["metrics"]["status"] == "COMPLETE"
    assert repeated["ledger"]["metrics"]["preserved_assessment_count"] == 1
    assert repeated["ledger"]["metrics"]["newly_assessed_count"] == 1

    # Simulate the pre-fix persisted metrics snapshot, then verify re-finalize
    # refreshes only the bookkeeping metrics without changing completion evidence.
    ledger_repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    ledger = ledger_repo.get_completion_ledger("run-finalize-protected")
    assert ledger is not None
    ledger.metrics["pipeline_status"] = "ReadyToFinalize"
    ledger.metrics["status"] = "IN_PROGRESS"
    ledger_repo.save()
    repaired = finalize_assessment({"run_id": "run-finalize-protected"})
    assert repaired["ok"], repaired.get("error")
    assert repaired["status"] == "Completed"
    assert repaired["ledger"]["metrics"]["pipeline_status"] == "Completed"
    assert repaired["ledger"]["metrics"]["status"] == "COMPLETE"
    verify_repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    persisted_ledger = verify_repo.get_completion_ledger("run-finalize-protected")
    assert persisted_ledger is not None
    assert persisted_ledger.metrics["pipeline_status"] == "Completed"
    assert persisted_ledger.metrics["status"] == "COMPLETE"
    assert persisted_ledger.terminal_assessed_count == 2
    assert persisted_ledger.newly_assessed_count == 1
    assert persisted_ledger.preserved_count == 1
    assert persisted_ledger.metrics["preserved_assessment_ids"] == [old_oid]
    assert persisted_ledger.metrics["newly_reconciled_assessment_ids"] == [new_oid]
    persisted_reconciliation = verify_repo.get_reconciliation(
        "run-finalize-protected"
    )
    assert persisted_reconciliation is not None
    assert persisted_reconciliation.preserved_count == 1
    assert persisted_reconciliation.newly_assessed_count == 1
    assert persisted_reconciliation.metrics["work_item_counts"] == (
        persisted_ledger.metrics["work_item_counts"]
    )

    status = assessment_workflow.assessment_status(
        {"run_id": "run-finalize-protected"}
    )
    assert status["ok"]
    assert status["status"] == "Completed"
    assert status["counts"]["preserved_assessments"] == 1
    assert status["counts"]["newly_assessed"] == 1
    assert status["counts"]["protected_assessments"] == 1
    assert status["counts"]["preserved_opportunity_ids"] == [old_oid]
    assert status["counts"]["newly_assessed_opportunity_ids"] == [new_oid]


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


def test_finalize_rejects_protected_canonical_contradicted_by_current_final() -> None:
    payload, opportunity_id, repo, canonical = _prepare_protected_fixture(
        "run-protected-conflict-final",
        "NOT_SUITABLE",
    )
    _record_retain_path(
        repo,
        payload["run_id"],
        opportunity_id,
        "Insufficient Evidence",
        "Further Review",
    )

    finalized = finalize_assessment({"run_id": payload["run_id"]})

    assert finalized["ok"] is False
    assert finalized["status"] == "Partial"
    assert finalized["error"]["code"] == "COMPLETION_REJECTED"
    assert "conflicts with detailed FINAL" in finalized["error"]["message"]
    current = repo.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert current is not None
    assert current.assessment_id == canonical.assessment_id
    assert current.assessment_outcome == "NOT_SUITABLE"
    assert repo.get_completion_ledger(payload["run_id"]) is None


def test_finalize_rejects_inconsistent_screening_decision() -> None:
    payload, opportunity_id, repo, canonical = _prepare_protected_fixture(
        "run-protected-conflict-decision",
        "SUITABLE",
    )
    _record_screening_decision(repo, opportunity_id, "EXCLUDE")

    finalized = finalize_assessment({"run_id": payload["run_id"]})

    assert finalized["ok"] is False
    assert finalized["status"] == "Partial"
    assert finalized["error"]["code"] == "COMPLETION_REJECTED"
    assert (
        "EXCLUDE screening decision conflicts with canonical assessment SUITABLE"
        in finalized["error"]["message"]
    )
    current = repo.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert current is not None
    assert current.assessment_id == canonical.assessment_id
    assert current.assessment_outcome == "SUITABLE"
    assert repo.get_completion_ledger(payload["run_id"]) is None


def test_protected_assessment_unchanged_when_new_run_encounters_conflict() -> None:
    _, opportunity_id, _, canonical = _prepare_protected_fixture(
        "run-protected-original",
        "NOT_SUITABLE",
    )
    new_payload = _payload("run-protected-new", [_raw("protected")])
    new_prepared = prepare_assessment(new_payload)
    assert new_prepared["ok"], new_prepared.get("error")
    assert new_prepared["scope"]["opportunity_ids"] == [opportunity_id]
    repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    repo.protect_assessment(
        RunProtection(
            run_id="run-protected-new",
            opportunity_id=opportunity_id,
            assessment_id=canonical.assessment_id,
            reason="synthetic protected historical assessment in new run",
        )
    )
    _complete_scope(
        repo,
        "run-protected-new",
        preserved_count=1,
        newly_assessed_count=0,
        terminal_assessed_count=1,
    )
    _record_retain_path(
        repo,
        "run-protected-new",
        opportunity_id,
        "Insufficient Evidence",
        "Further Review",
    )

    finalized = finalize_assessment({"run_id": "run-protected-new"})

    assert finalized["ok"] is False
    assert finalized["error"]["code"] == "COMPLETION_REJECTED"
    assert "conflicts with detailed FINAL" in finalized["error"]["message"]
    current = repo.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert current is not None
    assert current.assessment_id == canonical.assessment_id
    assert current.assessment_outcome == "NOT_SUITABLE"
    assert repo.get_completion_ledger("run-protected-new") is None


def test_finalize_accepts_protected_consistent_retain_path_and_repeats() -> None:
    payload, opportunity_id, repo, canonical = _prepare_protected_fixture(
        "run-protected-consistent",
        "SUITABLE",
    )
    _record_retain_path(
        repo,
        payload["run_id"],
        opportunity_id,
        "Strong Match",
        "Recommended",
    )
    decision_ids_before = {decision.id for decision in repo.decisions}

    finalized = finalize_assessment({"run_id": payload["run_id"]})

    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["protected_assessments"] == 1
    assert finalized["counts"]["newly_assessed_opportunities"] == 0
    assert finalized["counts"]["terminal_outcomes"] == {
        "SUITABLE": 1,
        "NOT_SUITABLE": 0,
        "INSUFFICIENT_INFORMATION": 0,
    }
    assert {decision.id for decision in repo.decisions} == decision_ids_before
    repeated = finalize_assessment({"run_id": payload["run_id"]})
    assert repeated["ok"], repeated.get("error")
    assert repeated["ledger"]["run_id"] == finalized["ledger"]["run_id"]
    assert {decision.id for decision in repo.decisions} == decision_ids_before
    current = repo.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert current is not None
    assert current.assessment_id == canonical.assessment_id
    assert current.assessment_outcome == "SUITABLE"
    assert len(repo.assessment_results) == 1
    assert len(repo.evaluations) == 1
    current_decision = repo.current_decision(
        opportunity_id, "candidate", "policy"
    )
    assert current_decision is not None
    assert current_decision.final_outcome == "RETAIN"
    verification_repo = JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )
    ledger = verification_repo.get_completion_ledger(payload["run_id"])
    assert ledger is not None
    assert ledger.status == "COMPLETE"
    assert ledger.preserved_count == 1
    assert ledger.newly_assessed_count == 0
    assert ledger.terminal_assessed_count == 1
    reconciliation = verification_repo.get_reconciliation(payload["run_id"])
    assert reconciliation is not None
    assert reconciliation.status == "COMPLETE"
    assert reconciliation.preserved_count == 1
    assert reconciliation.newly_assessed_count == 0
    assert reconciliation.terminal_assessed_count == 1


def test_repeated_finalize_does_not_resolve_protected_conflict() -> None:
    payload, opportunity_id, repo, canonical = _prepare_protected_fixture(
        "run-protected-repeat-conflict",
        "NOT_SUITABLE",
    )
    _record_retain_path(
        repo,
        payload["run_id"],
        opportunity_id,
        "Insufficient Evidence",
        "Further Review",
    )

    first = finalize_assessment({"run_id": payload["run_id"]})
    second = finalize_assessment({"run_id": payload["run_id"]})

    assert first["ok"] is False
    assert second["ok"] is False
    assert first["error"]["code"] == "COMPLETION_REJECTED"
    assert second["error"]["code"] == "COMPLETION_REJECTED"
    current = repo.current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert current is not None
    assert current.assessment_id == canonical.assessment_id
    assert current.assessment_outcome == "NOT_SUITABLE"
    assert repo.get_completion_ledger(payload["run_id"]) is None
