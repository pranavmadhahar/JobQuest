"""Offline validation for durable work items and canonical assessment results.

These tests intentionally keep work-item status and assessment-result status
separate.  A completed L2 work item must never stand in for a completed job
assessment, and preserved historical assessments must remain distinct from
newly assessed records.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from scripts.assessment_repository import (
    InMemoryAssessmentRepository,
    JsonAssessmentRepository,
)
from scripts.assessment_work_items import (
    AssessmentResult,
    AssessmentValidationError,
    AssessmentWorkItem,
    RunCompletionLedger,
    RunProtection,
    RunReconciliation,
    is_terminal_assessment_result,
    validate_work_item_assessment,
)

RUN_ID = "run-complete-assessment-test"
CANDIDATE_ID = "candidate-1"
POLICY_ID = "policy-1"


def _result(
    *,
    opportunity_id: str = "opportunity-1",
    status: str = "ASSESSED",
    outcome: str | None = "SUITABLE",
    evidence: dict[str, object] | None = None,
    missing_information: list[str] | None = None,
    assessed_at: str = "2026-12-19T00:00:00Z",
    supersedes_id: int | None = None,
    is_current: bool = True,
) -> AssessmentResult:
    return AssessmentResult(
        opportunity_id=opportunity_id,
        candidate_id=CANDIDATE_ID,
        policy_id=POLICY_ID,
        assessment_status=status,
        assessment_outcome=outcome,
        missing_information=(
            list(missing_information or [])
            if status == "ASSESSED"
            else []
        ),
        evidence=(
            dict(evidence)
            if evidence is not None
            else {"basis": "offline_test"}
        )
        if status == "ASSESSED"
        else {},
        assessed_at=(
            assessed_at if status == "ASSESSED" else ""
        ),
        supersedes_id=supersedes_id,
        is_current=is_current,
    )


def _work_item(
    *,
    status: str = "ASSESSED",
    completed_at: str | None = "2026-12-19T00:00:00Z",
) -> AssessmentWorkItem:
    return AssessmentWorkItem(
        run_id=RUN_ID,
        opportunity_id="opportunity-1",
        stage="L2",
        status=status,
        completed_at=completed_at,
    )


def test_completed_l2_work_item_alone_is_not_terminal() -> None:
    item = _work_item(status="ASSESSED")
    with pytest.raises(AssessmentValidationError, match="no terminal assessment"):
        validate_work_item_assessment(item, None)

    non_terminal = _result(status="PENDING", outcome=None, assessed_at="")
    with pytest.raises(AssessmentValidationError, match="no terminal assessment"):
        validate_work_item_assessment(item, non_terminal)

    terminal = _result(outcome="NOT_SUITABLE")
    assert is_terminal_assessment_result(terminal)
    validate_work_item_assessment(item, terminal)


def test_terminal_assessment_requires_valid_outcome_evidence_and_missing_information() -> None:
    valid = [
        _result(outcome="SUITABLE"),
        _result(outcome="NOT_SUITABLE"),
        _result(
            outcome="INSUFFICIENT_INFORMATION",
            missing_information=["company name", "responsibilities"],
        ),
    ]
    for result in valid:
        assert is_terminal_assessment_result(result)
        validate_work_item_assessment(_work_item(), result)

    with pytest.raises(AssessmentValidationError, match="requires SUITABLE"):
        _result(status="ASSESSED", outcome=None)

    with pytest.raises(AssessmentValidationError, match="requires evidence"):
        _result(evidence={})

    with pytest.raises(AssessmentValidationError, match="requires assessed_at"):
        _result(assessed_at="")

    with pytest.raises(
        AssessmentValidationError,
        match="INSUFFICIENT_INFORMATION result requires",
    ):
        _result(
            outcome="INSUFFICIENT_INFORMATION",
            missing_information=[],
        )

    with pytest.raises(
        AssessmentValidationError,
        match="only an ASSESSED result may carry",
    ):
        _result(status="PENDING", outcome="SUITABLE", assessed_at="")


def test_work_item_and_assessment_result_persist_independently() -> None:
    repo = InMemoryAssessmentRepository()
    item = _work_item(status="ASSESSED")
    repo.record_work_item(item)
    stored_item = repo.get_work_item(RUN_ID, "opportunity-1", "L2")
    assert stored_item is not None
    assert stored_item.status == "ASSESSED"
    assert repo.current_assessment_result(
        "opportunity-1", CANDIDATE_ID, POLICY_ID
    ) is None
    with pytest.raises(AssessmentValidationError, match="no terminal assessment"):
        validate_work_item_assessment(
            item,
            repo.current_assessment_result(
                "opportunity-1", CANDIDATE_ID, POLICY_ID
            ),
        )

    result = _result(outcome="NOT_SUITABLE")
    repo.record_assessment_result(result)
    current = repo.current_assessment_result(
        "opportunity-1", CANDIDATE_ID, POLICY_ID
    )
    assert current is not None
    assert current.assessment_status == "ASSESSED"
    assert current.assessment_outcome == "NOT_SUITABLE"
    validate_work_item_assessment(item, current)


def test_assessment_result_supersedes_previous_current_result() -> None:
    repo = InMemoryAssessmentRepository()
    old = repo.record_assessment_result(
        _result(outcome="NOT_SUITABLE", assessed_at="2026-12-19T00:00:00Z")
    )
    new = repo.record_assessment_result(
        _result(
            outcome="SUITABLE",
            assessed_at="2026-12-19T01:00:00Z",
            supersedes_id=old.assessment_id,
        )
    )

    current = repo.current_assessment_result(
        "opportunity-1", CANDIDATE_ID, POLICY_ID
    )
    assert current is new
    assert old.is_current is False
    assert new.supersedes_id == old.assessment_id
    assert len(repo.list_assessment_results("opportunity-1")) == 2


def test_completion_ledger_accounts_for_30_protected_plus_1108_new() -> None:
    ledger = RunCompletionLedger(
        run_id="synthetic-1138-count-fixture",
        declared_unique_count=1138,
        preserved_count=30,
        newly_assessed_count=1108,
        terminal_assessed_count=1138,
        metrics={
            "raw_record_count": 1138,
            "unique_opportunity_count": 1138,
            "protected_opportunity_ids": [f"protected-{i}" for i in range(30)],
            "newly_assessed_opportunity_ids": [f"new-{i}" for i in range(1108)],
        },
    )
    assert ledger.declared_unique_count == 1138
    assert ledger.preserved_count == 30
    assert ledger.newly_assessed_count == 1108
    assert ledger.terminal_assessed_count == 1138


def test_protected_historical_assessments_are_preserved_not_newly_assessed() -> None:
    repo = InMemoryAssessmentRepository()
    for index in range(30):
        opportunity_id = f"historical-{index:03d}"
        result = repo.record_assessment_result(
            _result(
                opportunity_id=opportunity_id,
                outcome="NOT_SUITABLE" if index % 2 else "SUITABLE",
            )
        )
        repo.protect_assessment(
            RunProtection(
                run_id="run-historical",
                opportunity_id=opportunity_id,
                assessment_id=result.assessment_id,
                reason="historical protected assessment",
            )
        )

    reconciliation = repo.record_reconciliation(
        RunReconciliation(
            run_id="run-historical",
            declared_unique_count=1138,
            preserved_count=30,
            newly_assessed_count=1108,
            terminal_assessed_count=1138,
            status="COMPLETE",
            metrics={
                "protected_count": 30,
                "newly_assessed_count": 1108,
            },
        )
    )

    loaded = repo.get_reconciliation("run-historical")
    assert loaded is not None
    assert loaded.declared_unique_count == 1138
    assert loaded.preserved_count == 30
    assert loaded.newly_assessed_count == 1108
    assert loaded.terminal_assessed_count == 1138
    assert loaded.preserved_count != loaded.newly_assessed_count
    assert len(repo.list_protections("run-historical")) == 30


def test_non_assessed_work_item_clears_completion_marker() -> None:
    repo = InMemoryAssessmentRepository()
    assessed = _work_item(status="ASSESSED")
    repo.record_work_item(assessed)
    stored_assessed = repo.get_work_item(RUN_ID, "opportunity-1", "L2")
    assert stored_assessed is not None
    assert stored_assessed.completed_at

    reopened = AssessmentWorkItem(
        run_id=RUN_ID,
        opportunity_id="opportunity-1",
        stage="L2",
        status="PENDING",
    )
    repo.record_work_item(reopened)
    stored = repo.get_work_item(RUN_ID, "opportunity-1", "L2")
    assert stored is not None
    assert stored.status == "PENDING"
    assert stored.completed_at is None


def test_json_repository_round_trips_work_items_results_protections_and_reconciliation() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "assessments.json"
        repo = JsonAssessmentRepository(path)
        item = _work_item()
        item.raw_listing_ids = ["raw-a", "raw-b"]
        identity_item = AssessmentWorkItem(
            run_id=RUN_ID,
            opportunity_id="opportunity-identity",
            stage="IDENTITY_RECONCILIATION",
            status="UNRESOLVED_IDENTITY",
            raw_listing_ids=["raw-unresolved"],
        )
        result = _result(outcome="NOT_SUITABLE")
        protection = RunProtection(
            run_id=RUN_ID,
            opportunity_id="opportunity-1",
            assessment_id=result.assessment_id,
            reason="protected",
        )
        reconciliation = RunReconciliation(
            run_id=RUN_ID,
            declared_unique_count=1138,
            preserved_count=1,
            newly_assessed_count=1137,
            terminal_assessed_count=1138,
            status="IN_PROGRESS",
        )

        repo.record_work_item(item)
        repo.record_work_item(identity_item)
        repo.record_assessment_result(result)
        protection.assessment_id = result.assessment_id
        repo.protect_assessment(protection)
        repo.record_reconciliation(reconciliation)

        reloaded = JsonAssessmentRepository(path)
        stored_work_item = reloaded.get_work_item(
            RUN_ID, "opportunity-1", "L2"
        )
        assert stored_work_item == item
        assert reloaded.get_work_item(
            RUN_ID, "opportunity-identity", "IDENTITY_RECONCILIATION"
        ) == identity_item
        assert stored_work_item is not None
        assert stored_work_item.raw_listing_ids == ["raw-a", "raw-b"]
        assert reloaded.current_assessment_result(
            "opportunity-1", CANDIDATE_ID, POLICY_ID
        ) == result
        assert reloaded.list_protections(RUN_ID) == [protection]
        loaded_reconciliation = reloaded.get_reconciliation(RUN_ID)
        assert loaded_reconciliation is not None
        assert loaded_reconciliation.declared_unique_count == 1138
        assert loaded_reconciliation.preserved_count == 1
        assert loaded_reconciliation.newly_assessed_count == 1137