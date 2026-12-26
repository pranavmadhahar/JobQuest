from __future__ import annotations

from copy import deepcopy
import json
from types import SimpleNamespace
from typing import Any

import pytest

from scripts import jobquest_reporting
from scripts.jobquest_sheets import RUN_HEADERS
from scripts.reporting import RUN_V2_HEADERS


class _Connection:
    def __init__(self) -> None:
        self.commits = 0
        self.closed = 0

    def commit(self) -> None:
        self.commits += 1

    def close(self) -> None:
        self.closed += 1


class _CheckpointRepository:
    def __init__(self, checkpoint: dict[str, Any]) -> None:
        self.checkpoint = deepcopy(checkpoint)

    def get(self, run_id: str) -> dict[str, Any] | None:
        if run_id != self.checkpoint.get("run_id"):
            return None
        return deepcopy(self.checkpoint)

    def put(
        self,
        run_id: str,
        checkpoint: dict[str, Any],
        *,
        candidate_id: str,
        policy_id: str,
    ) -> None:
        assert run_id == self.checkpoint["run_id"]
        assert candidate_id == "candidate"
        assert policy_id == "policy"
        self.checkpoint = deepcopy(checkpoint)


class _AssessmentRepository:
    def __init__(
        self,
        status: str = "COMPLETE",
        metrics: dict[str, Any] | None = None,
    ) -> None:
        self.status = status
        self.metrics = metrics or {
            "candidate_id": "candidate",
            "policy_id": "policy",
            "declared_unique_count": 20,
            "preserved_count": 0,
            "newly_assessed_count": 20,
            "terminal_assessed_count": 20,
            "detailed_final_count": 19,
            "terminal_outcomes": {
                "SUITABLE": 0,
                "NOT_SUITABLE": 0,
                "INSUFFICIENT_INFORMATION": 20,
            },
            "recommendation_counts": {
                "total": 19,
                "recommended": 0,
                "further_review": 19,
                "not_established": 0,
                "not_recommended": 0,
            },
            "screening_counts": {
                "defer": 1,
                "total": 20,
                "retain": 19,
                "exclude": 0,
                "not_evaluated": 0,
            },
        }

    def get_completion_ledger(self, run_id: str) -> Any:
        return SimpleNamespace(
            run_id=run_id,
            status=self.status,
            declared_unique_count=20,
            preserved_count=0,
            newly_assessed_count=20,
            terminal_assessed_count=20,
            detailed_final_count=19,
            metrics=self.metrics,
        )

    def get_reconciliation(self, run_id: str) -> Any:
        return SimpleNamespace(
            run_id=run_id,
            status="COMPLETE",
            metrics=self.metrics,
        )


class _TrackerWriter:
    def __init__(self, *, status: str = "written") -> None:
        self.status = status
        self.last_summary = {
            "appended": 7,
            "updated": 13,
            "ambiguous": [],
            "errors": [],
            "validation_errors": [],
        }
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def write(self, run_id: str, result: dict[str, Any]) -> str:
        self.calls.append((run_id, result))
        return self.status


class _HistoryWriter:
    def __init__(self, *, append_status: str = "appended", variant: str = "v2") -> None:
        self.append_status = append_status
        self.variant = variant
        self.row: list[Any] | None = None
        self.append_calls = 0
        self.update_calls = 0

    def _run_history_data(self) -> tuple[list[dict[str, Any]], str]:
        rows = (
            [{"row_number": 2, "values": list(self.row)}]
            if self.row is not None
            else []
        )
        return rows, self.variant

    def get(self, run_id: str) -> dict[str, Any] | None:
        if self.row is None or self.row[0] != run_id:
            return None
        return {"values": list(self.row)}

    def append(self, run_id: str, row: list[Any]) -> str:
        self.append_calls += 1
        if self.append_status in {"appended", "uncertain"}:
            self.row = list(row)
        return self.append_status

    def update(self, run_id: str, row: list[Any]) -> str:
        self.update_calls += 1
        if self.row is None or self.row[0] != run_id:
            return "conflict"
        self.row = list(row)
        return "updated"


def _checkpoint() -> dict[str, Any]:
    run_id = "reporting-sync-test"
    run_row: list[Any] = [""] * len(RUN_V2_HEADERS)
    run_row[0] = run_id
    run_row[1] = "2026-12-25 10:00:00"
    run_row[2] = "Partial"
    run_row[3] = "candidate-v1"
    run_row[7] = 20
    run_row[8] = 18
    run_row[19] = (
        "20 confirmed opportunities; 18 finalized evaluations; status Partial"
    )
    return {
        "run_id": run_id,
        "status": "Completed",
        "assessment_scope": True,
        "completion_ledger": run_id,
        "candidate_id": "candidate",
        "policy_id": "policy",
        "stages": {"assessment_finalization": "completed", "reporting": "pending"},
        "result": {
            "status": "Completed",
            "stages": {"assessment_finalization": "completed", "reporting": "pending"},
            "tracker_rows": [["opp-1"] for _ in range(20)],
            "run_row": run_row,
            "counts": {"screening": {"total": 1}},
        },
    }


def _install_fake_dependencies(monkeypatch, checkpoint, ledger_status="COMPLETE"):
    connection = _Connection()
    checkpoints = _CheckpointRepository(checkpoint)
    assessments = _AssessmentRepository(ledger_status)
    dependencies = SimpleNamespace(
        run_checkpoint_repository=checkpoints,
        assessment_repository=assessments,
    )
    monkeypatch.setattr(
        jobquest_reporting.jobquest_run,
        "build_dependencies",
        lambda: (connection, dependencies),
    )
    return connection, checkpoints


def test_sync_requires_committed_postgres_assessment_completion(monkeypatch):
    checkpoint = _checkpoint()
    _install_fake_dependencies(
        monkeypatch,
        checkpoint,
        ledger_status="IN_PROGRESS",
    )
    adapter_calls = []
    monkeypatch.setattr(
        jobquest_reporting.jobquest_run,
        "_build_sheets_adapters",
        lambda config: adapter_calls.append(config),
    )

    result = jobquest_reporting.sync_finalized_assessment(
        {"run_id": checkpoint["run_id"]}
    )

    assert result["ok"] is False
    assert result["error"]["code"] == "ASSESSMENT_NOT_FINALIZED"
    assert adapter_calls == []


def test_sync_uses_local_config_existing_writers_and_persists_success(monkeypatch):
    checkpoint = _checkpoint()
    connection, checkpoints = _install_fake_dependencies(monkeypatch, checkpoint)
    tracker = _TrackerWriter()
    history = _HistoryWriter()
    config_paths = []
    monkeypatch.setattr(
        jobquest_reporting.jobquest_run,
        "_build_sheets_adapters",
        lambda config: config_paths.append(config) or (tracker, history),
    )

    result = jobquest_reporting.sync_finalized_assessment(
        {"run_id": checkpoint["run_id"]}
    )

    assert result["ok"] is True
    assert result["status"] == "SYNCED"
    assert result["tracker"]["appended"] == 7
    assert result["tracker"]["updated"] == 13
    assert result["run_history"] == "appended"
    assert config_paths == [jobquest_reporting.jobquest_run.jobquest_sheets.DEFAULT_SHEETS_CONFIG]
    assert history.append_calls == 1
    assert history.row is not None
    assert history.row[2] == "Completed"
    assert str(history.row[RUN_V2_HEADERS.index("Jobs Discovered")]) == "20"
    assert str(history.row[RUN_V2_HEADERS.index("Jobs Evaluated")]) == "20"
    screening = json.loads(
        history.row[RUN_V2_HEADERS.index("Screening Counts")]
    )
    recommendations = json.loads(
        history.row[RUN_V2_HEADERS.index("Recommendation Counts")]
    )
    assert screening["total"] == 20
    assert screening["retain"] == 19
    assert screening["defer"] == 1
    assert recommendations["recommended"] == 0
    assert recommendations["further_review"] == 19
    summary = history.row[RUN_V2_HEADERS.index("Run Summary")]
    assert "20 terminal assessments" in summary
    assert "19 detailed FINAL" in summary
    assert "1 non-FINAL terminal" in summary
    assert "status Completed" in summary
    assert history.row[RUN_V2_HEADERS.index("Google Sheets Status")] == "OK"
    assert history.row[RUN_V2_HEADERS.index("Google Sheets Status")] == "OK"
    assert history.row[RUN_V2_HEADERS.index("Gmail Status")] == "Disabled"
    assert checkpoints.checkpoint["status"] == "Completed"
    assert checkpoints.checkpoint["stages"]["reporting"] == "completed"
    assert checkpoints.checkpoint["result"]["stages"]["reporting"] == "completed"
    assert connection.commits == 1
    assert result["reporting_state_persisted"] is True

    replay = jobquest_reporting.sync_finalized_assessment(
        {"run_id": checkpoint["run_id"]}
    )
    assert replay["status"] == "ALREADY_SYNCED"
    assert len(tracker.calls) == 1
    assert history.append_calls == 1


def test_tracker_failure_is_reported_and_run_history_is_not_falsely_appended(monkeypatch):
    checkpoint = _checkpoint()
    _, checkpoints = _install_fake_dependencies(monkeypatch, checkpoint)
    tracker = _TrackerWriter(status="uncertain")
    history = _HistoryWriter()
    monkeypatch.setattr(
        jobquest_reporting.jobquest_run,
        "_build_sheets_adapters",
        lambda config: (tracker, history),
    )

    result = jobquest_reporting.sync_finalized_assessment(
        {"run_id": checkpoint["run_id"]}
    )

    assert result["ok"] is False
    assert result["status"] == "FAILED"
    assert result["error"]["code"] == "TRACKER_UPSERT_FAILED"
    assert history.append_calls == 0
    assert checkpoints.checkpoint["status"] == "Completed"
    assert checkpoints.checkpoint["stages"]["reporting"] == "pending"
    assert checkpoints.checkpoint["reporting"]["status"] == "FAILED"


def test_base_run_history_row_remains_twenty_columns(monkeypatch):
    checkpoint = _checkpoint()
    _install_fake_dependencies(monkeypatch, checkpoint)
    tracker = _TrackerWriter()
    history = _HistoryWriter(variant="base")
    monkeypatch.setattr(
        jobquest_reporting.jobquest_run,
        "_build_sheets_adapters",
        lambda config: (tracker, history),
    )

    result = jobquest_reporting.sync_finalized_assessment(
        {"run_id": checkpoint["run_id"]}
    )

    assert result["ok"] is True
    assert history.row is not None
    assert len(history.row) == len(RUN_HEADERS)
    assert history.row[2] == "Completed"
    assert history.row[RUN_HEADERS.index("Google Sheets Status")] == "OK"
    assert history.row[RUN_HEADERS.index("Gmail Status")] == "Disabled"


def test_run_history_readback_resolves_uncertain_append(monkeypatch):
    checkpoint = _checkpoint()
    _install_fake_dependencies(monkeypatch, checkpoint)
    tracker = _TrackerWriter()
    history = _HistoryWriter(append_status="uncertain")
    monkeypatch.setattr(
        jobquest_reporting.jobquest_run,
        "_build_sheets_adapters",
        lambda config: (tracker, history),
    )

    result = jobquest_reporting.sync_finalized_assessment(
        {"run_id": checkpoint["run_id"]}
    )

    assert result["ok"] is True
    assert result["status"] == "SYNCED"
    assert result["run_history"] == "already_present"
    assert history.append_calls == 1


def test_non_success_existing_history_is_not_rewritten_or_reported_synced(monkeypatch):
    checkpoint = _checkpoint()
    _install_fake_dependencies(monkeypatch, checkpoint)
    tracker = _TrackerWriter()
    history = _HistoryWriter()
    existing = [""] * len(RUN_HEADERS)
    existing[0] = checkpoint["run_id"]
    existing[2] = "Partial"
    existing[RUN_HEADERS.index("Google Sheets Status")] = "PARTIAL"
    history.row = existing
    monkeypatch.setattr(
        jobquest_reporting.jobquest_run,
        "_build_sheets_adapters",
        lambda config: (tracker, history),
    )

    result = jobquest_reporting.sync_finalized_assessment(
        {"run_id": checkpoint["run_id"]}
    )

    assert result["ok"] is False
    assert result["error"]["code"] == "RUN_HISTORY_CONFLICT"
    assert tracker.calls == []
    assert history.append_calls == 0


def test_repair_base_run_history_updates_single_row_in_place(monkeypatch):
    """Regression for 18 in-batch FINAL + 1 retained FINAL + 1 L2-only terminal.

    The ledger/reconciliation persist the aggregate 19 detailed FINAL and 20
    terminal assessments; the 18/1/1 provenance is not a separate persisted
    counter, so the repair asserts the aggregate it can verify.
    """
    checkpoint = _checkpoint()
    _, checkpoints = _install_fake_dependencies(monkeypatch, checkpoint)
    tracker = _TrackerWriter()
    history = _HistoryWriter(variant="base")
    existing = [""] * len(RUN_HEADERS)
    existing[0] = checkpoint["run_id"]
    existing[1] = "2026-12-25 10:00:00"
    existing[2] = "Completed"
    existing[7] = "20"
    existing[8] = "18"
    existing[11] = "20"
    existing[14] = "7"
    existing[15] = "13"
    existing[RUN_HEADERS.index("Google Sheets Status")] = "OK"
    existing[RUN_HEADERS.index("Gmail Status")] = "Disabled"
    existing[RUN_HEADERS.index("Errors and Limitations")] = (
        "39 duplicate record(s) within the same run skipped"
    )
    existing[RUN_HEADERS.index("Run Summary")] = (
        "20 confirmed opportunities; 18 finalized evaluations; status Partial"
    )
    history.row = existing
    monkeypatch.setattr(
        jobquest_reporting.jobquest_run,
        "_build_sheets_adapters",
        lambda config: (tracker, history),
    )

    result = jobquest_reporting.repair_completed_run_history(
        checkpoint["run_id"]
    )

    assert result["ok"] is True
    assert result["run_history"] == "updated"
    assert history.append_calls == 0
    assert history.update_calls == 1
    assert len(history.row) == len(RUN_HEADERS)
    assert history.row[8] == "20"
    assert history.row[9] == "0"
    assert history.row[10] == "0"
    assert history.row[11] == "20"
    assert history.row[12] == "0"
    assert history.row[13] == "0"
    assert history.row[14] == "7"
    assert history.row[15] == "13"
    assert history.row[18] == "39 duplicate record(s) within the same run skipped"
    summary = history.row[RUN_HEADERS.index("Run Summary")]
    assert "20 terminal assessments" in summary
    assert "19 detailed FINAL" in summary
    assert "1 non-FINAL terminal" in summary
    assert "status Completed" in summary
    assert history.row[RUN_HEADERS.index("Google Sheets Status")] == "OK"
    assert "reporting" not in checkpoints.checkpoint


def test_repair_v2_run_history_updates_single_row_in_place(monkeypatch):
    checkpoint = _checkpoint()
    _, checkpoints = _install_fake_dependencies(monkeypatch, checkpoint)
    tracker = _TrackerWriter()
    history = _HistoryWriter(variant="v2")
    existing = [""] * len(RUN_V2_HEADERS)
    existing[0] = checkpoint["run_id"]
    existing[1] = "2026-12-25 10:00:00"
    existing[2] = "Completed"
    existing[7] = "20"
    existing[8] = "18"
    existing[11] = "20"
    existing[14] = "7"
    existing[15] = "13"
    existing[RUN_V2_HEADERS.index("Google Sheets Status")] = "OK"
    existing[RUN_V2_HEADERS.index("Gmail Status")] = "Disabled"
    existing[RUN_V2_HEADERS.index("Errors and Limitations")] = (
        "39 duplicate record(s) within the same run skipped"
    )
    existing[RUN_V2_HEADERS.index("Run Summary")] = (
        "20 confirmed opportunities; 18 finalized evaluations; status Partial"
    )
    history.row = existing
    monkeypatch.setattr(
        jobquest_reporting.jobquest_run,
        "_build_sheets_adapters",
        lambda config: (tracker, history),
    )

    result = jobquest_reporting.repair_completed_run_history(
        checkpoint["run_id"]
    )

    assert result["ok"] is True
    assert history.append_calls == 0
    assert history.update_calls == 1
    assert len(history.row) == len(RUN_V2_HEADERS)
    assert history.row[RUN_V2_HEADERS.index("Jobs Evaluated")] == "20"
    screening = json.loads(
        history.row[RUN_V2_HEADERS.index("Screening Counts")]
    )
    recommendations = json.loads(
        history.row[RUN_V2_HEADERS.index("Recommendation Counts")]
    )
    assert screening["total"] == 20
    assert screening["retain"] == 19
    assert screening["defer"] == 1
    assert recommendations["further_review"] == 19
    assert history.row[RUN_V2_HEADERS.index("Errors and Limitations")] == (
        "39 duplicate record(s) within the same run skipped"
    )
    assert "20 terminal assessments" in history.row[
        RUN_V2_HEADERS.index("Run Summary")
    ]
    assert "reporting" not in checkpoints.checkpoint


def test_authoritative_counts_accept_exact_19_detailed_plus_1_terminal_scenario():
    metrics = {
        "candidate_id": "candidate",
        "policy_id": "policy",
        "terminal_assessed_count": 20,
        "detailed_final_count": 19,
        "preserved_count": 0,
        "newly_assessed_count": 20,
        "terminal_outcomes": {"INSUFFICIENT_INFORMATION": 20},
        "recommendation_counts": {
            "total": 19,
            "recommended": 0,
            "further_review": 19,
            "not_established": 0,
            "not_recommended": 0,
        },
        "screening_counts": {
            "defer": 1,
            "total": 20,
            "retain": 19,
            "exclude": 0,
            "not_evaluated": 0,
        },
    }
    ledger = SimpleNamespace(
        status="COMPLETE",
        declared_unique_count=20,
        preserved_count=0,
        newly_assessed_count=20,
        terminal_assessed_count=20,
        detailed_final_count=19,
        metrics={},
    )
    reconciliation = SimpleNamespace(metrics=metrics)
    counts = jobquest_reporting._authoritative_counts(ledger, reconciliation)
    assert counts["jobs_discovered"] == 20
    assert counts["jobs_evaluated"] == 20
    assert counts["detailed_final_count"] == 19
    assert counts["terminal_assessed_count"] == 20
    assert counts["preserved_count"] == 0
    assert counts["newly_assessed_count"] == 20
    assert counts["good_potential"] == 0
    assert counts["not_suitable"] == 0
    assert counts["insufficient_information"] == 20
    assert counts["excluded_by_role_profile"] == 0
    assert counts["jobs_recommended"] == 0


def test_authoritative_counts_reject_ledger_reconciliation_mismatch():
    ledger = SimpleNamespace(
        status="COMPLETE",
        declared_unique_count=20,
        preserved_count=0,
        newly_assessed_count=20,
        terminal_assessed_count=20,
        detailed_final_count=19,
        metrics={},
    )
    reconciliation = SimpleNamespace(
        metrics={
            "terminal_assessed_count": 19,
            "detailed_final_count": 19,
            "preserved_count": 0,
            "newly_assessed_count": 20,
            "terminal_outcomes": {"INSUFFICIENT_INFORMATION": 20},
            "recommendation_counts": {"recommended": 0},
            "screening_counts": {"exclude": 0},
        }
    )
    with pytest.raises(ValueError, match="reconciliation terminal_assessed_count mismatch"):
        jobquest_reporting._authoritative_counts(ledger, reconciliation)


def test_existing_successful_run_history_makes_sync_idempotent(monkeypatch):
    checkpoint = _checkpoint()
    _install_fake_dependencies(monkeypatch, checkpoint)
    tracker = _TrackerWriter()
    history = _HistoryWriter()
    existing = [""] * len(RUN_V2_HEADERS)
    existing[0] = checkpoint["run_id"]
    existing[2] = "Completed"
    existing[RUN_V2_HEADERS.index("Google Sheets Status")] = "OK"
    history.row = existing
    monkeypatch.setattr(
        jobquest_reporting.jobquest_run,
        "_build_sheets_adapters",
        lambda config: (tracker, history),
    )

    result = jobquest_reporting.sync_finalized_assessment(
        {"run_id": checkpoint["run_id"]}
    )

    assert result["ok"] is True
    assert result["status"] == "SYNCED"
    assert result["run_history"] == "already_present"
    assert tracker.calls == []
    assert history.append_calls == 0
