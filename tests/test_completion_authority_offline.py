"""Offline tests for exclusive assessment completion authority.

These tests never call a model, provider, external service, or production
database. They exercise the pipeline resume gate and the reporting/synchronization
record builder directly.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from scripts.opportunity_repository import InMemoryOpportunityRepository
from scripts.assessment_repository import InMemoryAssessmentRepository
from scripts.jobquest_sheets import RUN_HEADERS, build_run_row, finalize_run_record
from scripts.llm_calls import LLMCallLedger
from scripts.pipeline import PipelineDependencies, PipelineResult, run_pipeline
from scripts.assessment_work_items import RunCompletionLedger
from scripts.reporting import build_run_row_v2
from scripts.run_checkpoint import InMemoryRunCheckpointRepository
from scripts.run_checkpoint import JsonRunCheckpointRepository, RunCheckpointError


MANIFEST = Path(__file__).resolve().parents[1] / "references" / "manifest.yaml"


class _CompletedRunRepository:
    def __init__(self) -> None:
        self.returned = PipelineResult(
            run_id="authority-run",
            status="Completed",
            stages={},
            coverage={},
            screening_counts={},
            recommendation_counts={},
            counts={},
            evaluations=[],
            decisions=[],
            ranking=[],
            tracker_rows=[],
            run_row=[],
            checklist=[],
            checklist_failures=[],
        )

    def get(self, run_id: str) -> PipelineResult:
        return self.returned

    def put(self, result: PipelineResult) -> None:
        self.returned = result


def _dependencies_with_completed_checkpoint() -> PipelineDependencies:
    checkpoint = InMemoryRunCheckpointRepository()
    result = PipelineResult(
        run_id="authority-run",
        status="Completed",
        stages={"final": "completed"},
        coverage={"raw_listings": 1},
        screening_counts={},
        recommendation_counts={},
        counts={},
        evaluations=[],
        decisions=[],
        ranking=[],
        tracker_rows=[],
        run_row=[],
        checklist=[],
        checklist_failures=[],
    )
    checkpoint.put(
        "authority-run",
        {
            "run_id": "authority-run",
            "status": "Completed",
            "completion_ledger": None,
            "result": result.to_dict(),
        },
    )
    return PipelineDependencies(
        opportunity_repository=InMemoryOpportunityRepository(),
        assessment_repository=InMemoryAssessmentRepository(),
        run_checkpoint_repository=checkpoint,
        run_repository=_CompletedRunRepository(),
        ledger=LLMCallLedger(),
    )


def test_scoped_pipeline_ignores_pre_authority_completed_checkpoint() -> None:
    dependencies = _dependencies_with_completed_checkpoint()
    output = run_pipeline(
        run_id="authority-run",
        raw_listings=[
            {
                "source_id": "jooble",
                "source_job_id": "1",
                "job_url": "https://example.com/jobs/1",
                "canonical_url": "https://example.com/jobs/1",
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
        ],
        candidate={"schema_version": 1},
        preferences={},
        manifest=str(MANIFEST),
        dependencies=dependencies,
        allow_missing_assessments=True,
        scope_to_input_raw_listings=True,
    )

    assert output.status != "Completed"
    checkpoint_repository = dependencies.run_checkpoint_repository
    assert checkpoint_repository is not None
    stored = checkpoint_repository.get("authority-run")
    assert stored is not None
    assert stored.get("status") != "Completed"

    resumed_without_scope_flag = run_pipeline(
        run_id="authority-run",
        raw_listings=[
            {
                "source_id": "jooble",
                "source_job_id": "1",
                "job_url": "https://example.com/jobs/1",
                "canonical_url": "https://example.com/jobs/1",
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
        ],
        candidate={"schema_version": 1},
        preferences={},
        manifest=str(MANIFEST),
        dependencies=dependencies,
        allow_missing_assessments=True,
        scope_to_input_raw_listings=False,
    )
    assert resumed_without_scope_flag.status != "Completed"


def test_pipeline_resume_accepts_only_ledger_backed_finalize_marker() -> None:
    dependencies = _dependencies_with_completed_checkpoint()
    assessment_repository = dependencies.assessment_repository
    checkpoint_repository = dependencies.run_checkpoint_repository
    assert assessment_repository is not None
    assert checkpoint_repository is not None
    assessment_repository.record_completion_ledger(
        RunCompletionLedger(
            run_id="authority-run",
            declared_unique_count=0,
            preserved_count=0,
            newly_assessed_count=0,
            terminal_assessed_count=0,
        )
    )
    completed_result = PipelineResult.from_dict(
        checkpoint_repository.get("authority-run")["result"]
    ).to_dict()
    completed_result["status"] = "Completed"
    completed_result["completion_ledger"] = "authority-run"
    checkpoint_repository.put(
        "authority-run",
        {
            "run_id": "authority-run",
            "status": "Completed",
            "assessment_scope": True,
            "completion_ledger": "authority-run",
            "result": completed_result,
        },
    )

    output = run_pipeline(
        run_id="authority-run",
        raw_listings=[],
        candidate={"schema_version": 1},
        preferences={},
        manifest=str(MANIFEST),
        dependencies=dependencies,
        allow_missing_assessments=True,
        scope_to_input_raw_listings=False,
    )

    assert output.status == "Completed"


def _sync_summary() -> dict[str, Any]:
    return {
        "appended": 1,
        "updated": 0,
        "ambiguous": [],
        "errors": [],
        "validation_errors": [],
        "url_changes": [],
        "duplicates_in_run": 0,
    }


def test_json_checkpoint_rejects_assessment_completed_without_ledger(
    tmp_path: Path,
) -> None:
    checkpoint = JsonRunCheckpointRepository(tmp_path / "checkpoint.json")
    checkpoint.put(
        "scoped-run",
        {"run_id": "scoped-run", "status": "Partial", "assessment_scope": True},
    )
    with pytest.raises(RunCheckpointError):
        checkpoint.put(
            "scoped-run",
            {
                "run_id": "scoped-run",
                "status": "Completed",
                "assessment_scope": True,
                "completion_ledger": "scoped-run",
                "result": {
                    "status": "Completed",
                    "completion_ledger": "scoped-run",
                },
            },
        )


def test_json_checkpoint_requires_zero_unresolved_counts_in_ledger(
    tmp_path: Path,
) -> None:
    (tmp_path / "assessments.json").write_text(
        json.dumps(
            {
                "completion_ledgers": [
                    {
                        "run_id": "scoped-run",
                        "status": "COMPLETE",
                        "pending_count": 0,
                        "failed_count": 0,
                        "blocked_count": 0,
                        "unresolved_identity_count": 1,
                        "duplicate_nonjob_invalid_count": 0,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    checkpoint = JsonRunCheckpointRepository(tmp_path / "checkpoint.json")
    checkpoint.put(
        "scoped-run",
        {"run_id": "scoped-run", "status": "Partial", "assessment_scope": True},
    )
    with pytest.raises(RunCheckpointError):
        checkpoint.put(
            "scoped-run",
            {
                "run_id": "scoped-run",
                "status": "Completed",
                "assessment_scope": True,
                "completion_ledger": "scoped-run",
                "result": {
                    "status": "Completed",
                    "completion_ledger": "scoped-run",
                },
            },
        )


def test_reporting_sync_cannot_mark_assessment_scope_completed() -> None:
    record = {
        "run_id": "assessment-run",
        "run_status": "ReadyToFinalize",
        "assessment_scope": True,
        "run_summary": "assessment pending",
    }
    finalized = finalize_run_record(
        record, _sync_summary(), 1, "2026-12-19T00:00:00Z",
        assessment_complete=False,
    )
    assert finalized["run_status"] == "Partial"
    assert finalized["google_sheets_status"] == "PARTIAL"


def test_reporting_sync_cannot_mark_assessment_scope_completed_even_with_claimed_ledger() -> None:
    record = {
        "run_id": "assessment-run",
        "run_status": "Completed",
        "assessment_scope": True,
        "assessment_completion_ledger": "assessment-run",
        "run_summary": "finalized",
    }
    finalized = finalize_run_record(
        record, _sync_summary(), 1, "2026-12-19T00:00:00Z",
        assessment_complete=False,
    )
    assert finalized["run_status"] == "Partial"
    assert finalized["google_sheets_status"] == "PARTIAL"


def test_reporting_sync_can_complete_complete_assessment_scope() -> None:
    record = {
        "run_id": "assessment-run",
        "run_status": "Completed",
        "assessment_scope": True,
        "assessment_complete": True,
        "run_summary": "20 terminal assessments; status Completed",
    }
    finalized = finalize_run_record(
        record, _sync_summary(), 20, "2026-12-19T00:00:00Z",
        assessment_complete=True,
    )
    assert finalized["run_status"] == "Completed"
    assert finalized["google_sheets_status"] == "OK"
    assert finalized["assessment_scope"] is True
    assert finalized["assessment_complete"] is True


def test_reporting_row_builder_can_complete_complete_assessment_scope() -> None:
    row = build_run_row_v2(
        {
            "run_id": "assessment-run",
            "assessment_scope": True,
            "assessment_complete": True,
            "run_status": "Completed",
        }
    )
    assert len(row) == 24
    assert row[2] == "Completed"


def test_reporting_base_row_builder_can_complete_complete_assessment_scope() -> None:
    row = build_run_row(
        {
            "run_id": "assessment-run",
            "assessment_scope": True,
            "assessment_complete": True,
            "run_status": "Completed",
        }
    )
    assert len(row) == len(RUN_HEADERS)
    assert row[2] == "Completed"


def test_reporting_row_builder_cannot_promote_assessment_scope() -> None:
    row = build_run_row_v2(
        {
            "run_id": "assessment-run",
            "assessment_scope": True,
            "run_status": "Completed",
        }
    )
    assert len(row) == 24
    assert row[2] == "Partial"


def test_unscoped_reporting_sync_still_completes_clean_run() -> None:
    record = {
        "run_id": "discovery-run",
        "run_status": "Partial",
        "run_summary": "discovery sync",
    }
    finalized = finalize_run_record(
        record, _sync_summary(), 1, "2026-12-19T00:00:00Z"
    )
    assert finalized["run_status"] == "Completed"