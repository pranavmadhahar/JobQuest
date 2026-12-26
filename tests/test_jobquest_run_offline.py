"""Offline tests for the standalone JobQuest pipeline runner.

These tests use fake PostgreSQL connections/repositories, fake reporting
adapters, and offline handlers. They do not create or connect to PostgreSQL and
do not make live Sheets/Gmail/LLM/URL/research calls.
"""

from __future__ import annotations

import json
import hashlib
from pathlib import Path
from typing import Any, Mapping

import pytest
from openpyxl import Workbook

import scripts.gmail_artifact as artifact_module
import scripts.jobquest_run as runner_module
from scripts.jobquest_db import DatabaseError, close, commit
from scripts.gmail import (
    GmailPilotState,
    load_gmail_state,
    report_digest,
    save_gmail_state,
)
from scripts.gmail_artifact import load_artifact_report
from scripts.gmail_ledger import GmailLedger, gmail_ledger_path
from scripts.jobquest_run import (
    build_dependencies,
    run_request,
)
from scripts.reporting import TRACKER_V2_HEADERS
from scripts.llm_calls import (
    JsonLLMCallLedger,
    LLMCallLedger,
    LLMCallRateLimited,
)
from scripts.opportunity_repository import (
    InMemoryOpportunityRepository,
    JsonOpportunityRepository,
    PostgresOpportunityRepository,
)
from scripts.pipeline import (
    HandlerConfigurationError,
    PipelineDependencies,
    PipelineResult,
    _default_evaluation_handler,
    _default_l2_handler,
    run_pipeline,
)
from scripts.postgres_ledger import PostgresLLMCallLedger
from scripts.run_checkpoint import (
    InMemoryRunCheckpointRepository,
    JsonRunCheckpointRepository,
    PostgresRunCheckpointRepository,
)
from scripts.verification import URLAttempt
from tests.test_jobquest_pg_repository_offline import FakeConnection


TEST_RECIPIENT = "approved-recipient@example.com"
TEST_SENDER = "sender@example.com"


@pytest.fixture(autouse=True)
def _configured_gmail_recipient(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", TEST_RECIPIENT)
    return TEST_RECIPIENT


def _raw(job_id: str = "1") -> dict[str, Any]:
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
    }


def _verification_attempts() -> tuple[URLAttempt, ...]:
    return (
        URLAttempt("accessibility", True, "reachable"),
        URLAttempt("listing_activity", True, "active"),
        URLAttempt("application_destination", True, "verified_accepting"),
    )


def _approved_l2_handler(
    opportunity: Mapping[str, Any],
    l1: Any,
) -> dict[str, Any]:
    return {"outcome": "RETAIN", "evidence": {"basis": "test_adapter"}}


def _approved_evaluation_handler(
    opportunity: Mapping[str, Any],
    *,
    stage: str,
    prior: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "technical_alignment": "Strong",
        "experience_eligibility": "Strong",
        "overall_suitability": "Strong Match",
        "recommendation": "Recommended",
        "confidence": "High",
        "experience_flexibility": "Confirmed Flexible",
        "employer_attribution": "Direct employer",
        "mandatory_barrier": False,
        "reason_codes": [],
        "evidence": {"basis": "test_adapter", "stage": stage},
    }


def _write_config(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def _resolve_existing_manifest(tmp_path: Path) -> Path:
    return Path("references/manifest.yaml").resolve()


def _request(
    tmp_path: Path,
    *,
    raw: list[dict[str, Any]] | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    candidate = _write_config(
        tmp_path,
        "candidate.yaml",
        "schema_version: 1\ncandidate:\n  name: Test\n",
    )
    preferences = _write_config(
        tmp_path,
        "preferences.yaml",
        "schema_version: 1\njob_search:\n  target_roles: [Engineer]\n",
    )
    request = {
        "schema_version": 1,
        "run_id": "run-runner-1",
        "candidate_path": str(candidate),
        "preferences_path": str(preferences),
        "manifest": "references/manifest.yaml",
        "raw_listings": raw if raw is not None else [_raw()],
    }
    request.update(overrides)
    return request


def _result(status: str = "Completed") -> PipelineResult:
    return PipelineResult(
        run_id="run-runner-1",
        status=status,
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
        gmail_status="Disabled",
    )


def _dry_result() -> PipelineResult:
    result = _result("DryRun")
    result.gmail_status = "DryRun"
    return result


def test_pipeline_result_generated_at_roundtrip() -> None:
    result = _result()
    result.generated_at = "2026-12-13T20:30:00+00:00"
    restored = PipelineResult.from_dict(result.to_dict())
    assert restored.generated_at == "2026-12-13T20:30:00+00:00"


class _CountingConnection(FakeConnection):
    def __init__(self) -> None:
        super().__init__()
        self.close_calls = 0
        self.events: list[str] = []

    def commit(self) -> None:
        self.events.append("commit")

    def rollback(self) -> None:
        self.events.append("rollback")

    def close(self) -> None:
        self.events.append("close")
        self.close_calls += 1


class _FakeSheets:
    def __init__(self) -> None:
        self.calls = 0

    def write(self, run_id: str, result: Mapping[str, Any]) -> str:
        self.calls += 1
        return "written"

    def read(self, run_id: str) -> Mapping[str, Any] | None:
        return None


class _FakeRunHistory:
    def __init__(self) -> None:
        self.appends = 0

    def get(self, run_id: str) -> Any | None:
        return None

    def append(self, run_id: str, run_row: list[Any]) -> str:
        self.appends += 1
        return "appended"


def _fake_dependencies(connection: FakeConnection | None = None) -> PipelineDependencies:
    return PipelineDependencies(
        opportunity_repository=PostgresOpportunityRepository(connection),
        run_checkpoint_repository=PostgresRunCheckpointRepository(connection),
        ledger=PostgresLLMCallLedger(connection) if connection is not None else None,
        connection=connection,
        owns_connection=False,
        default_verification_attempts=_verification_attempts(),
        default_research={"basis": "offline_fixture"},
    )


def test_valid_request_runs_pipeline_and_serializes_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    connection = _CountingConnection()
    dependencies = _fake_dependencies(connection)
    sheets = _FakeSheets()
    run_history = _FakeRunHistory()
    captured: dict[str, Any] = {}

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        captured.update(kwargs)
        assert isinstance(
            kwargs["dependencies"].opportunity_repository,
            PostgresOpportunityRepository,
        )
        assert isinstance(
            kwargs["dependencies"].run_checkpoint_repository,
            PostgresRunCheckpointRepository,
        )
        assert isinstance(kwargs["dependencies"].ledger, PostgresLLMCallLedger)
        assert kwargs["dependencies"].connection is connection
        return _result()

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=dependencies,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
        sheets_writer=sheets,
        run_history_writer=run_history,
        pipeline_runner=fake_pipeline,
    )
    assert exit_code == 0
    assert output["ok"] is True
    assert output["status"] == "Completed"
    assert output["exit_code"] == 0
    assert output["result"] == json.loads(json.dumps(output["result"]))
    assert sheets.calls == 0
    assert run_history.appends == 0
    assert connection.close_calls == 0
    assert captured["l2_handler"] is _approved_l2_handler
    assert captured["evaluation_handler"] is _approved_evaluation_handler


def test_gmail_disabled_when_not_explicitly_enabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    connection = _CountingConnection()
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(enabled=True, recipient=TEST_RECIPIENT, pilot_run_count=1),
    )
    captured: dict[str, Any] = {}

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        captured["dependencies"] = kwargs["dependencies"]
        return _result()

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_enabled": False,
                "gmail_state_path": str(state_path),
                "gmail_run_number": 1,
            },
        ),
        dependencies=_fake_dependencies(connection),
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
        pipeline_runner=fake_pipeline,
    )

    assert exit_code == 0
    assert captured["dependencies"].gmail_state_path is None
    assert captured["dependencies"].gmail_sender is None
    assert captured["dependencies"].gmail_run_number == 0


def test_gmail_explicit_enable_passes_authorized_state_and_sender(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    connection = _CountingConnection()
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(
            enabled=True,
            recipient=TEST_RECIPIENT,
            authorization_count=1,
            pilot_run_count=0,
        ),
    )

    class _Sender:
        def __init__(self) -> None:
            self.calls = 0

        def send(self, message: dict[str, Any]) -> dict[str, Any]:
            self.calls += 1
            raise AssertionError("sender must not be invoked by the runner")

    sender = _Sender()
    captured: dict[str, Any] = {}

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        captured["dependencies"] = kwargs["dependencies"]
        return _result()

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_enabled": True,
                "gmail_state_path": str(state_path),
                "gmail_run_number": 1,
            },
        ),
        dependencies=_fake_dependencies(connection),
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
        gmail_sender=sender,
        gmail_read_back=lambda run_id: None,
        pipeline_runner=fake_pipeline,
    )

    assert exit_code == 0
    assert Path(captured["dependencies"].gmail_state_path) == state_path
    assert captured["dependencies"].gmail_sender is sender
    assert captured["dependencies"].gmail_run_number == 1
    assert sender.calls == 0


def test_runner_invokes_real_pipeline_with_injected_dependencies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")
    dependencies = PipelineDependencies(
        opportunity_repository=InMemoryOpportunityRepository(),
        run_checkpoint_repository=InMemoryRunCheckpointRepository(),
        ledger=JsonLLMCallLedger(tmp_path / "ledger.json"),
        default_verification_attempts=_verification_attempts(),
        default_research={"basis": "offline_fixture"},
    )

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=dependencies,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 0
    assert output["ok"] is True
    assert output["status"] == "Completed"
    assert output["result"]["status"] == "Completed"
    assert output["result"]["tracker_rows"]
    assert output["persistence"]["mode"] == "memory"


def test_valid_request_accepts_jobs_alias_and_preserves_discovery_metadata(
    tmp_path: Path,
) -> None:
    captured: dict[str, Any] = {}

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        captured.update(kwargs)
        return _result()

    jobs = [_raw("1"), _raw("2")]
    output, exit_code = run_request(
        _request(
            tmp_path,
            raw_listings=None,  # type: ignore[arg-type]
            jobs=jobs,
            discovery={
                "job_count": 2,
                "summary": {"sources": 2},
                "pending_tasks": [{"task_id": "t1"}],
                "failed_tasks": [{"task_id": "t2", "error": "offline"}],
                "blocked_tasks": [{"task_id": "t3", "reason": "auth"}],
                "observations": [{"observation": "coverage gap"}],
            },
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 0
    assert captured["raw_listings"] == jobs
    assert output["discovery"]["job_count"] == 2
    assert output["discovery"]["pending_tasks"] == [{"task_id": "t1"}]
    assert output["discovery"]["failed_tasks"] == [
        {"task_id": "t2", "error": "offline"}
    ]
    assert output["discovery"]["blocked_tasks"] == [
        {"task_id": "t3", "reason": "auth"}
    ]
    assert output["discovery"]["observations"] == [{"observation": "coverage gap"}]


def test_invalid_requests_are_rejected_before_execution(
    tmp_path: Path,
) -> None:
    calls = 0

    def failing_pipeline(**kwargs: Any) -> PipelineResult:
        nonlocal calls
        calls += 1
        return _result()

    base = _request(tmp_path)
    cases = [
        {"schema_version": 1, "run_id": "r1"},
        {**base, "schema_version": 2},
        {**base, "unknown_field": True},
        {**base, "raw_listings": []},
        {**base, "raw_listings": [1]},  # type: ignore[list-item]
        {**base, "reporting": {"gmail_enabled": True}},
        {**base, "handlers": {"l2": "missing:handler"}},
    ]

    for case in cases:
        output, exit_code = run_request(
            case,
            dependencies=PipelineDependencies(),
            pipeline_runner=failing_pipeline,
        )
        assert exit_code == 2, case
        assert output["ok"] is False
        assert output["error"]["code"] == "INVALID_REQUEST"

    assert calls == 0


def test_missing_postgres_configuration_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing_settings() -> None:
        raise DatabaseError("database settings unavailable")

    monkeypatch.setattr(runner_module, "load_database_settings", missing_settings)

    def unexpected_pipeline(**kwargs: Any) -> PipelineResult:
        raise AssertionError("pipeline must not run without PostgreSQL configuration")

    output, exit_code = run_request(
        _request(tmp_path),
        pipeline_runner=unexpected_pipeline,
    )

    assert exit_code == 5
    assert output["ok"] is False
    assert output["error"]["code"] == "CONFIGURATION_ERROR"


def test_postgres_mode_refuses_json_dependencies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    dependencies = PipelineDependencies(
        opportunity_repository=JsonOpportunityRepository(tmp_path / "opp.json"),
        run_checkpoint_repository=JsonRunCheckpointRepository(
            tmp_path / "checkpoint.json"
        ),
        ledger=JsonLLMCallLedger(tmp_path / "ledger.json"),
    )

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=dependencies,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
        pipeline_runner=runner_module.run_pipeline,
    )

    assert exit_code == 5
    assert output["ok"] is False
    assert "refusing to silently" in output["error"]["message"]


def test_build_dependencies_shares_one_connection() -> None:
    connection = _CountingConnection()
    built_connection, dependencies = build_dependencies(
        settings=object(),
        connection_factory=lambda settings: connection,
    )

    assert built_connection is connection
    assert isinstance(
        dependencies.opportunity_repository, PostgresOpportunityRepository
    )
    assert isinstance(
        dependencies.run_checkpoint_repository, PostgresRunCheckpointRepository
    )
    assert isinstance(dependencies.ledger, PostgresLLMCallLedger)
    assert dependencies.opportunity_repository.connection is connection
    assert dependencies.run_checkpoint_repository.connection is connection
    assert dependencies.ledger.connection is connection
    assert dependencies.owns_connection is True


def test_connection_cleanup_on_success_and_failure(
    tmp_path: Path,
) -> None:
    connection = _CountingConnection()
    dependencies = PipelineDependencies(
        connection=connection,
        owns_connection=True,
    )

    def success_pipeline(**kwargs: Any) -> PipelineResult:
        return _result()

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=dependencies,
        pipeline_runner=success_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert exit_code == 0
    assert output["ok"] is True
    assert connection.close_calls == 1
    assert connection.events == ["commit", "close"]

    failing_connection = _CountingConnection()
    failing_dependencies = PipelineDependencies(
        connection=failing_connection,
        owns_connection=True,
    )

    def failing_pipeline(**kwargs: Any) -> PipelineResult:
        raise RuntimeError("boom")

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=failing_dependencies,
        pipeline_runner=failing_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert exit_code == 6
    assert output["ok"] is False
    assert failing_connection.close_calls == 1
    assert failing_connection.events == ["rollback", "close"]


def test_run_request_does_not_commit_or_close_caller_owned_connection(
    tmp_path: Path,
) -> None:
    connection = _CountingConnection()
    dependencies = PipelineDependencies(
        connection=connection,
        owns_connection=False,
    )
    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=dependencies,
        pipeline_runner=lambda **kwargs: _result(),
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert exit_code == 0
    assert output["ok"] is True
    assert connection.events == []


def test_exit_codes_map_to_completed_partial_and_failed(
    tmp_path: Path,
) -> None:
    dependencies = PipelineDependencies()

    def make_runner(status: str):
        def fake_pipeline(**kwargs: Any) -> PipelineResult:
            return _result(status)

        return fake_pipeline

    for status, expected in (
        ("Completed", 0),
        ("Partial", 3),
        ("Failed", 4),
    ):
        output, exit_code = run_request(
            _request(tmp_path),
            dependencies=dependencies,
            pipeline_runner=make_runner(status),
            l2_handler=_approved_l2_handler,
            evaluation_handler=_approved_evaluation_handler,
        )
        assert exit_code == expected
        assert output["status"] == status
        assert output["exit_code"] == expected
        assert output["result"] == _result(status).to_dict()


def test_gmail_remains_disabled_by_default(
    tmp_path: Path,
) -> None:
    captured: dict[str, Any] = {}

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        captured["dependencies"] = kwargs["dependencies"]
        return _result("Completed")

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert exit_code == 0
    dependencies = captured["dependencies"]
    assert dependencies.gmail_state_path is None
    assert dependencies.gmail_sender is None
    assert dependencies.gmail_run_number == 0
    assert output["gmail_status"] == "Disabled"


def test_gmail_enabled_without_authorized_sender_fails_closed(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(
            enabled=True,
            recipient=TEST_RECIPIENT,
            authorization_count=1,
            pilot_run_count=1,
        ),
    )

    def unexpected_pipeline(**kwargs: Any) -> PipelineResult:
        raise AssertionError("pipeline must not run without an authorized sender")

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_enabled": True,
                "gmail_state_path": str(state_path),
                "gmail_run_number": 1,
            },
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=unexpected_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert exit_code == 5
    assert output["ok"] is False
    assert output["error"]["code"] == "CONFIGURATION_ERROR"
    assert "Gmail sender/read-back configuration is unavailable" in output["error"][
        "message"
    ]


def test_gmail_explicit_enable_requires_existing_state(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "missing-gmail-state.json"

    def unexpected_pipeline(**kwargs: Any) -> PipelineResult:
        raise AssertionError("pipeline must not run without Gmail state")

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_enabled": True,
                "gmail_state_path": str(state_path),
                "gmail_run_number": 1,
            },
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=unexpected_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert exit_code == 5
    assert output["ok"] is False
    assert output["error"]["code"] == "CONFIGURATION_ERROR"
    assert "Gmail state is unavailable" in output["error"]["message"]


def test_gmail_explicit_enable_requires_positive_run_number(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(enabled=True, recipient=TEST_RECIPIENT, authorization_count=0, pilot_run_count=0),
    )

    def unexpected_pipeline(**kwargs: Any) -> PipelineResult:
        raise AssertionError("pipeline must not run without a run number")

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_enabled": True,
                "gmail_state_path": str(state_path),
            },
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=unexpected_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert exit_code == 5
    assert output["ok"] is False
    assert output["error"]["code"] == "CONFIGURATION_ERROR"
    assert "positive gmail_run_number" in output["error"]["message"]


def test_library_gmail_path_requires_authorized_sender(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(enabled=True, recipient=TEST_RECIPIENT, authorization_count=0, pilot_run_count=0),
    )

    def unexpected_pipeline(**kwargs: Any) -> PipelineResult:
        raise AssertionError("pipeline must not run without a Gmail sender")

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=PipelineDependencies(),
        gmail_state_path=str(state_path),
        gmail_run_number=1,
        pipeline_runner=unexpected_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert exit_code == 5
    assert output["ok"] is False
    assert output["error"]["code"] == "CONFIGURATION_ERROR"
    assert "authorized sender" in output["error"]["message"]


def test_gmail_enabled_requires_read_back_adapter(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(
            enabled=True,
            recipient=TEST_RECIPIENT,
            authorization_count=0,
            pilot_run_count=0,
        ),
    )

    def unexpected_pipeline(**kwargs: Any) -> PipelineResult:
        raise AssertionError("pipeline must not run without read-back")

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_enabled": True,
                "gmail_state_path": str(state_path),
                "gmail_run_number": 1,
            },
        ),
        dependencies=PipelineDependencies(),
        gmail_sender=object(),
        pipeline_runner=unexpected_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert exit_code == 5
    assert output["ok"] is False
    assert output["error"]["code"] == "CONFIGURATION_ERROR"
    assert "Gmail sender/read-back configuration is unavailable" in output["error"][
        "message"
    ]


def test_cli_gmail_dry_run_requires_no_sender_or_readback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    connection = _CountingConnection()
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(
            enabled=True,
            recipient=TEST_RECIPIENT,
            authorization_count=2,
            pilot_run_count=2,
        ),
    )
    before_bytes = state_path.read_bytes()
    ledger_path = state_path.with_name(f"{state_path.stem}.ledger.jsonl")
    captured: dict[str, Any] = {}

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        captured["dependencies"] = kwargs["dependencies"]
        return _dry_result()

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_enabled": False,
                "gmail_state_path": str(state_path),
                "gmail_run_number": 1,
                "gmail_dry_run": True,
            },
        ),
        dependencies=_fake_dependencies(connection),
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
        pipeline_runner=fake_pipeline,
    )

    assert exit_code == 0
    assert output["ok"] is True
    assert output["status"] == "DryRun"
    assert output["gmail_status"] == "DryRun"
    dependencies = captured["dependencies"]
    assert dependencies.gmail_dry_run is True
    assert Path(dependencies.gmail_state_path) == state_path
    assert dependencies.gmail_run_number == 1
    assert dependencies.gmail_sender is None
    assert dependencies.gmail_read_back is None
    assert state_path.read_bytes() == before_bytes
    assert not ledger_path.exists()


def test_cli_gmail_dry_run_with_real_pipeline_does_not_send_or_mutate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")
    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "true")
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(enabled=True, recipient=TEST_RECIPIENT, authorization_count=0, pilot_run_count=0),
    )
    before_bytes = state_path.read_bytes()
    ledger_path = state_path.with_name(f"{state_path.stem}.ledger.jsonl")
    assert not ledger_path.exists()

    class _RecordingSender:
        def __init__(self) -> None:
            self.calls = 0

        def send(self, message: Mapping[str, Any]) -> dict[str, Any]:
            self.calls += 1
            return {"status": "sent", "message_id": "dry-run-must-not-send"}

        def read_back(
            self,
            context: Mapping[str, Any],
        ) -> dict[str, Any] | None:
            return None

    sender = _RecordingSender()
    dependencies = PipelineDependencies(
        opportunity_repository=JsonOpportunityRepository(
            tmp_path / "opportunities.json"
        ),
        run_checkpoint_repository=JsonRunCheckpointRepository(
            tmp_path / "checkpoint.json"
        ),
        ledger=JsonLLMCallLedger(tmp_path / "llm-ledger.json"),
        default_verification_attempts=_verification_attempts(),
        default_research={"basis": "offline_fixture"},
    )

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_enabled": True,
                "gmail_state_path": str(state_path),
                "gmail_run_number": 1,
                "gmail_dry_run": True,
            },
        ),
        dependencies=dependencies,
        gmail_sender=sender,
        pipeline_runner=runner_module.run_pipeline,
        allow_offline_handlers=True,
    )

    assert exit_code == 0, output
    assert output["ok"] is True
    assert output["status"] == "DryRun"
    assert output["gmail_status"] == "DryRun"
    assert sender.calls == 0
    assert not ledger_path.exists()
    assert state_path.read_bytes() == before_bytes
    state = load_gmail_state(state_path)
    assert state.authorization_count == 0
    assert state.pilot_run_count == 0
    assert state.last_send_status == "Disabled"


def test_cli_gmail_live_without_per_run_authorization_is_disabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(enabled=True, recipient=TEST_RECIPIENT, authorization_count=0, pilot_run_count=0),
    )
    before_bytes = state_path.read_bytes()
    ledger_path = state_path.with_name(f"{state_path.stem}.ledger.jsonl")
    assert not ledger_path.exists()

    class _RecordingSender:
        def __init__(self) -> None:
            self.calls = 0

        def send(self, message: Mapping[str, Any]) -> dict[str, Any]:
            self.calls += 1
            return {"status": "sent", "message_id": "must-not-send"}

        def read_back(
            self,
            context: Mapping[str, Any],
        ) -> dict[str, Any] | None:
            return None

    sender = _RecordingSender()
    dependencies = PipelineDependencies(
        opportunity_repository=JsonOpportunityRepository(
            tmp_path / "opportunities.json"
        ),
        run_checkpoint_repository=JsonRunCheckpointRepository(
            tmp_path / "checkpoint.json"
        ),
        ledger=JsonLLMCallLedger(tmp_path / "llm-ledger.json"),
        default_verification_attempts=_verification_attempts(),
        default_research={"basis": "offline_fixture"},
        gmail_state_path=str(state_path),
        gmail_sender=sender,
        gmail_read_back=sender.read_back,
        gmail_run_number=1,
        gmail_send_authorized=False,
    )

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_enabled": True,
                "gmail_state_path": str(state_path),
                "gmail_run_number": 1,
            },
        ),
        dependencies=dependencies,
        gmail_sender=sender,
        gmail_read_back=sender.read_back,
        pipeline_runner=runner_module.run_pipeline,
        allow_offline_handlers=True,
    )

    assert exit_code == 0, output
    assert output["ok"] is True
    assert output["gmail_status"] == "Disabled"
    assert sender.calls == 0
    assert not ledger_path.exists()
    assert state_path.read_bytes() == before_bytes
    state = load_gmail_state(state_path)
    assert state.authorization_count == 0
    assert state.pilot_run_count == 0
    assert state.last_send_status == "Disabled"


def test_cli_gmail_live_with_per_run_authorization_sends_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")
    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "true")
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(enabled=True, recipient=TEST_RECIPIENT, authorization_count=0, pilot_run_count=0),
    )
    ledger_path = state_path.with_name(f"{state_path.stem}.ledger.jsonl")

    class _RecordingSender:
        def __init__(self) -> None:
            self.calls = 0
            self.sent: dict[str, str] = {}

        def send(self, message: Mapping[str, Any]) -> dict[str, Any]:
            self.calls += 1
            message_id = f"msg-{self.calls}"
            self.sent[str(message["send_id"])] = message_id
            return {"status": "sent", "message_id": message_id}

        def read_back(
            self,
            context: Mapping[str, Any],
        ) -> dict[str, Any] | None:
            message_id = self.sent.get(str(context.get("send_id")))
            if message_id is None:
                return None
            return {
                "status": "sent",
                "message_id": message_id,
                "send_id": context.get("send_id"),
                "run_id": context.get("run_id"),
                "report_hash": context.get("report_hash"),
            }

    sender = _RecordingSender()
    dependencies = PipelineDependencies(
        opportunity_repository=JsonOpportunityRepository(
            tmp_path / "opportunities.json"
        ),
        run_checkpoint_repository=JsonRunCheckpointRepository(
            tmp_path / "checkpoint.json"
        ),
        ledger=JsonLLMCallLedger(tmp_path / "llm-ledger.json"),
        default_verification_attempts=_verification_attempts(),
        default_research={"basis": "offline_fixture"},
        gmail_state_path=str(state_path),
        gmail_sender=sender,
        gmail_read_back=sender.read_back,
        gmail_run_number=1,
        gmail_send_authorized=False,
    )

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_enabled": True,
                "gmail_state_path": str(state_path),
                "gmail_run_number": 1,
                "gmail_send_authorized": True,
            },
        ),
        dependencies=dependencies,
        gmail_sender=sender,
        gmail_read_back=sender.read_back,
        pipeline_runner=runner_module.run_pipeline,
        allow_offline_handlers=True,
    )

    assert exit_code == 0, output
    assert output["ok"] is True
    assert output["gmail_status"] == "Sent"
    assert sender.calls == 1
    entries = GmailLedger(gmail_ledger_path(state_path)).read()
    assert len(entries) == 2
    assert entries[0]["event"] == "intent"
    assert entries[1]["event"] == "sent"
    for entry in (entries[0], entries[1]):
        assert entry["authorization_source"] == "per_run"
        assert entry["authorized"] is True
    state = load_gmail_state(state_path)
    assert state.authorization_count == 1
    assert state.pilot_run_count == 1
    assert state.last_send_status == "Sent"


def test_cli_gmail_artifact_sends_exact_artifact_and_binds_ledger(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")
    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "true")
    monkeypatch.setattr(artifact_module, "DEFAULT_REPORTS_ROOT", tmp_path)
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(enabled=True, recipient=TEST_RECIPIENT, authorization_count=0, pilot_run_count=0),
    )

    artifact_path = tmp_path / "report.xlsx"
    row: list[Any] = [None] * 32
    row[0] = "opp_pipeline_artifact"
    row[1] = "Engineer"
    row[2] = "Acme"
    row[3] = "Remote"
    row[4] = "Full-time"
    row[10] = "https://example.com/jobs/pipeline-artifact"
    row[11] = "verified"
    row[27] = "Strong Match"
    row[29] = "Recommended"
    row[30] = "Direct employer"
    row[31] = "Final"
    workbook = Workbook()
    worksheet = workbook.active
    assert worksheet is not None
    worksheet.title = "Tracker"
    worksheet.append(list(TRACKER_V2_HEADERS))
    worksheet.append(row)
    summary = workbook.create_sheet("Run Summary")
    summary.append(["Field", "Value"])
    summary.append(["Run ID", "run-runner-1"])
    summary.append(["Generated At", "2026-12-21T00:00:00+00:00"])
    workbook.save(artifact_path)
    sha256 = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
    artifact = {
        "path": artifact_path.name,
        "sha256": sha256,
        "run_id": "run-runner-1",
    }

    class _ArtifactRecordingSender:
        def __init__(self) -> None:
            self.calls = 0
            self.messages: list[Mapping[str, Any]] = []

        def assert_sender_ready(self) -> str:
            return TEST_SENDER

        def send(self, message: Mapping[str, Any]) -> dict[str, Any]:
            self.calls += 1
            self.messages.append(message)
            return {"status": "sent", "message_id": "msg-pipeline-artifact"}

        def read_back(
            self,
            context: Mapping[str, Any],
        ) -> dict[str, Any] | None:
            attachment = self.messages[0]["attachment"]
            data = attachment["data"]
            return {
                "status": "sent",
                "message_id": "msg-pipeline-artifact",
                "send_id": context.get("send_id"),
                "run_id": context.get("run_id"),
                "report_hash": context.get("report_hash"),
                "attachment": {
                    "filename": attachment["filename"],
                    "content_type": attachment["content_type"],
                    "byte_length": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                },
            }

    sender = _ArtifactRecordingSender()
    dependencies = PipelineDependencies(
        opportunity_repository=JsonOpportunityRepository(
            tmp_path / "opportunities.json"
        ),
        run_checkpoint_repository=JsonRunCheckpointRepository(
            tmp_path / "checkpoint.json"
        ),
        ledger=JsonLLMCallLedger(tmp_path / "llm-ledger.json"),
        default_verification_attempts=_verification_attempts(),
        default_research={"basis": "offline_fixture"},
        gmail_state_path=str(state_path),
        gmail_sender=sender,
        gmail_read_back=sender.read_back,
        gmail_run_number=1,
        gmail_send_authorized=False,
        gmail_artifact=artifact,
    )

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_enabled": True,
                "gmail_state_path": str(state_path),
                "gmail_run_number": 1,
                "gmail_send_authorized": True,
                "gmail_artifact": artifact,
            },
        ),
        dependencies=dependencies,
        gmail_sender=sender,
        gmail_read_back=sender.read_back,
        pipeline_runner=runner_module.run_pipeline,
        allow_offline_handlers=True,
    )

    assert exit_code == 0, output
    assert output["ok"] is True
    assert output["gmail_status"] == "Sent"
    assert sender.calls == 1
    assert sender.messages[0]["attachment"]["data"] == artifact_path.read_bytes()
    entries = GmailLedger(gmail_ledger_path(state_path)).read()
    assert len(entries) == 2
    assert entries[0]["event"] == "intent"
    assert entries[1]["event"] == "sent"
    binding = load_artifact_report(artifact, run_number=1)
    for entry in (entries[0], entries[1]):
        assert entry["report_hash"] == report_digest(binding.envelope)
        assert entry["artifact"]["sha256"] == sha256
        assert entry["artifact"]["size"] == artifact_path.stat().st_size
        assert entry["attachment"]["sha256"] == sha256
        assert entry["attachment"]["byte_length"] == artifact_path.stat().st_size
        assert entry["attachment"]["filename"] == artifact_path.name
    state = load_gmail_state(state_path)
    assert state.authorization_count == 1
    assert state.pilot_run_count == 1
    assert state.last_send_status == "Sent"


def test_build_reporting_wires_project_gmail_adapters(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(enabled=True, recipient=TEST_RECIPIENT, authorization_count=0, pilot_run_count=0),
    )

    class _Sender:
        def read_back(self, context: Mapping[str, Any]) -> dict[str, Any] | None:
            return None

    sender = _Sender()
    read_back = sender.read_back
    monkeypatch.setattr(
        runner_module,
        "_build_project_gmail_adapters",
        lambda: (sender, read_back),
    )

    sheets, history, effective_state, effective_sender, effective_read_back, run_number = (
        runner_module._build_reporting(
            {
                "reporting": {
                    "gmail_enabled": True,
                    "gmail_state_path": str(state_path),
                    "gmail_run_number": 1,
                }
            },
            sheets_writer=None,
            run_history_writer=None,
            gmail_sender=None,
            gmail_read_back=None,
        )
    )

    assert effective_state == str(state_path)
    assert effective_sender is sender
    assert effective_read_back is read_back
    assert run_number == 1
    assert sheets is None
    assert history is None


def test_cli_gmail_dry_run_fails_closed_without_state_or_run_number(
    tmp_path: Path,
) -> None:
    missing_state = tmp_path / "missing-gmail-state.json"

    def unexpected_pipeline(**kwargs: Any) -> PipelineResult:
        raise AssertionError("pipeline must not run without dry-run state")

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_dry_run": True,
                "gmail_state_path": str(missing_state),
                "gmail_run_number": 1,
            },
        ),
        dependencies=_fake_dependencies(_CountingConnection()),
        pipeline_runner=unexpected_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert exit_code == 5
    assert output["ok"] is False
    assert output["error"]["code"] == "CONFIGURATION_ERROR"
    assert "Gmail state is unavailable" in output["error"]["message"]

    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(state_path, GmailPilotState(enabled=True, recipient=TEST_RECIPIENT))
    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_dry_run": True,
                "gmail_state_path": str(state_path),
            },
        ),
        dependencies=_fake_dependencies(_CountingConnection()),
        pipeline_runner=unexpected_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert exit_code == 5
    assert output["ok"] is False
    assert output["error"]["code"] == "CONFIGURATION_ERROR"
    assert "positive gmail_run_number" in output["error"]["message"]


def test_runner_does_not_call_discovery_or_sheets_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("runner must not perform discovery or Sheets auth")

    monkeypatch.setattr(
        runner_module.jobquest_sheets,
        "get_service",
        forbidden,
    )

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        return _result()

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "sheets_config": "config/local/sheets.json",
                "sheets_enabled": True,
            },
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
        sheets_writer=_FakeSheets(),
        run_history_writer=_FakeRunHistory(),
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 0
    assert output["ok"] is True


def test_default_pipeline_runner_is_used(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        captured.update(kwargs)
        return _result()

    monkeypatch.setattr(runner_module, "run_pipeline", fake_pipeline)

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=PipelineDependencies(),
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 0
    assert output["status"] == "Completed"
    assert captured["run_id"] == "run-runner-1"
    assert captured["raw_listings"] == [_raw()]


def test_cli_valid_request_and_exit_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    request_path = tmp_path / "request.json"
    request_path.write_text(
        json.dumps(_request(tmp_path)),
        encoding="utf-8",
    )

    connection = _CountingConnection()
    dependencies = _fake_dependencies(connection)

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        return _result()

    monkeypatch.setattr(
        runner_module,
        "build_dependencies",
        lambda **kwargs: (connection, dependencies),
    )
    monkeypatch.setattr(runner_module, "run_pipeline", fake_pipeline)
    monkeypatch.setattr(
        runner_module,
        "_resolve_handler",
        lambda spec, label, allow_offline: (
            _approved_l2_handler
            if label == "l2"
            else _approved_evaluation_handler
        ),
    )

    exit_code = runner_module.main(["--request-json", str(request_path)])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert payload["ok"] is True
    assert payload["status"] == "Completed"
    assert payload["exit_code"] == 0


def test_cli_invalid_request_exit_two(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    request_path = tmp_path / "invalid.json"
    request_path.write_text('{"schema_version": 1, "run_id": "r"}', encoding="utf-8")

    exit_code = runner_module.main(["--request-json", str(request_path)])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert payload["ok"] is False
    assert payload["error"]["code"] == "INVALID_REQUEST"


def test_gmail_explicit_enable_requires_authorized_sender(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    connection = _CountingConnection()
    state_path = tmp_path / "gmail-state.json"
    save_gmail_state(
        state_path,
        GmailPilotState(enabled=True, recipient=TEST_RECIPIENT, authorization_count=1),
    )
    called = False

    def forbidden_pipeline(**kwargs: Any) -> PipelineResult:
        nonlocal called
        called = True
        return _result()

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "gmail_enabled": True,
                "gmail_state_path": str(state_path),
                "gmail_run_number": 1,
            },
        ),
        dependencies=_fake_dependencies(connection),
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
        pipeline_runner=forbidden_pipeline,
    )

    assert exit_code == 5
    assert output["ok"] is False
    assert output["error"]["code"] == "CONFIGURATION_ERROR"
    assert called is False
    assert connection.close_calls == 0


def test_cli_missing_request_file_exit_two(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = runner_module.main(["--request-json", str(tmp_path / "missing.json")])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert payload["ok"] is False
    assert payload["error"]["code"] == "INVALID_REQUEST"


def test_build_dependencies_closes_connection_on_ledger_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _CountingConnection()

    def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("ledger unavailable")

    monkeypatch.setattr(runner_module, "PostgresLLMCallLedger", boom)

    with pytest.raises(RuntimeError, match="ledger unavailable"):
        build_dependencies(
            settings=object(),
            connection_factory=lambda settings: connection,
        )

    assert connection.close_calls == 1


def test_runner_does_not_call_discovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import scripts.discovery_orchestrator as discovery_module

    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("runner must not perform discovery")

    monkeypatch.setattr(
        discovery_module,
        "execute_discovery",
        forbidden,
        raising=False,
    )

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=PipelineDependencies(),
        pipeline_runner=lambda **kwargs: _result(),
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 0
    assert output["status"] == "Completed"


def test_invalid_configuration_files_fail_closed(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing-candidate.yaml"
    output, exit_code = run_request(
        _request(
            tmp_path,
            candidate_path=str(missing),
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=lambda **kwargs: _result(),
    )
    assert exit_code == 5
    assert output["ok"] is False
    assert output["error"]["code"] == "CONFIGURATION_ERROR"

    bad = _write_config(tmp_path, "bad.yaml", "schema_version: 2\n")
    output, exit_code = run_request(
        _request(
            tmp_path,
            candidate_path=str(bad),
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=lambda **kwargs: _result(),
    )
    assert exit_code == 5
    assert output["ok"] is False

class _IdentityOnlyPostgresOpportunityRepository(PostgresOpportunityRepository):
    """Simulate the historical Postgres return shape: identity columns only."""

    def upsert_raw_listing(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        saved = super().upsert_raw_listing(raw)
        return {
            key: saved.get(key)
            for key in ("raw_listing_id", "identity_status", "linked_opportunity_id")
        }


def test_distinct_raw_listings_produce_populated_opportunities(tmp_path: Path) -> None:
    manifest = _resolve_existing_manifest(tmp_path)
    connection = _CountingConnection()
    repository = _IdentityOnlyPostgresOpportunityRepository(connection)
    dependencies = PipelineDependencies(
        opportunity_repository=repository,
        run_checkpoint_repository=PostgresRunCheckpointRepository(connection),
        ledger=LLMCallLedger(),
        connection=connection,
        owns_connection=False,
        default_research={"basis": "offline_fixture"},
        default_verification_attempts=_verification_attempts(),
    )
    second = _raw("2")
    second.update(
        {
            "job_title": "Designer",
            "company": "Beta",
            "canonical_url": "https://example.com/jobs/2",
        }
    )

    result = run_pipeline(
        run_id="run-raw-integrity",
        raw_listings=[_raw("1"), second],
        candidate={"schema_version": 1},
        preferences={},
        manifest=str(manifest),
        dependencies=dependencies,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    opportunities = {
        opportunity["canonical_url"]: opportunity
        for opportunity in connection.opportunities.values()
    }
    assert len(opportunities) == 2
    first = opportunities["https://example.com/jobs/1"]
    second_opportunity = opportunities["https://example.com/jobs/2"]
    assert first["job_title"] == "Engineer"
    assert first["company"] == "Acme"
    assert first["description"] == "Python FastAPI PostgreSQL"
    assert second_opportunity["job_title"] == "Designer"
    assert second_opportunity["company"] == "Beta"
    assert second_opportunity["description"] == "Python FastAPI PostgreSQL"
    assert result.status == "Completed"
    assert result.errors == []
    assert result.coverage["confirmed_opportunities"] == 2


def _deferred_l2_handler(
    opportunity: Mapping[str, Any],
    l1: Any,
) -> dict[str, Any]:
    raise LLMCallRateLimited(
        "Hermes exhausted configured routing after HTTP 429",
        http_status=429,
        headers={"Retry-After": "60"},
        body={"error": {"code": "rate_limited"}},
        provider="nous",
        model="upstage/solar-mini-4-5:free",
    )


def test_deferred_llm_returns_partial_with_deferred_work(tmp_path: Path) -> None:
    manifest = _resolve_existing_manifest(tmp_path)
    connection = _CountingConnection()
    dependencies = PipelineDependencies(
        opportunity_repository=PostgresOpportunityRepository(connection),
        run_checkpoint_repository=PostgresRunCheckpointRepository(connection),
        ledger=LLMCallLedger(),
        connection=connection,
        owns_connection=False,
        default_research={"basis": "offline_fixture"},
        default_verification_attempts=_verification_attempts(),
    )

    result = run_pipeline(
        run_id="run-deferred-partial",
        raw_listings=[_raw("1")],
        candidate={"schema_version": 1},
        preferences={},
        manifest=str(manifest),
        dependencies=dependencies,
        l2_handler=_deferred_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert result.status == "Partial"
    deferred = result.coverage["deferred_llm_calls"]
    assert len(deferred) == 1
    entry = deferred[0]
    assert entry["attempt"] == 1
    assert entry["logical_call_id"].startswith("l2:")
    assert entry["opportunity_id"]
    assert entry["next_eligible_at"] > entry["recorded_at"]
    assert entry["error_details"]["http_status"] == 429

    commit(connection)
    assert dependencies is not None
    assert dependencies.run_checkpoint_repository is not None
    stored = dependencies.run_checkpoint_repository.get("run-deferred-partial")
    assert stored is not None
    assert stored["status"] == "Partial"
    assert stored["result"]["status"] == "Partial"
    assert stored["result"]["coverage"]["deferred_llm_calls"] == deferred
    close(connection)


class _LockConnection(FakeConnection):
    def __init__(self, *, acquire_result: bool = True) -> None:
        super().__init__()
        self.acquire_result = acquire_result
        self.lock_events: list[str] = []
        self.committed = False
        self.closed = False

    def cursor(self):
        connection = self

        class _Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
                stripped = " ".join(sql.split())
                if "pg_try_advisory_lock" in stripped:
                    connection.lock_events.append("acquire")
                elif "pg_advisory_unlock" in stripped:
                    connection.lock_events.append("release")
                elif "set_config" in stripped:
                    pass

            def fetchone(self) -> Any:
                return (connection.acquire_result,)

            def fetchall(self) -> list[Any]:
                return []

            def close(self) -> None:
                return None

        return _Cursor()

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


def test_run_request_acquires_and_releases_postgres_run_lock(tmp_path: Path) -> None:
    connection = _LockConnection()
    dependencies = PipelineDependencies(
        opportunity_repository=PostgresOpportunityRepository(connection),
        run_checkpoint_repository=PostgresRunCheckpointRepository(connection),
        ledger=LLMCallLedger(),
        connection=connection,
        owns_connection=True,
        default_research={"basis": "offline_fixture"},
        default_verification_attempts=_verification_attempts(),
    )

    def _completed_runner(**_: Any) -> PipelineResult:
        return _result("Completed")

    output, exit_code = run_request(
        _request(tmp_path, raw=[_raw("1")], run_id="run-lock-1"),
        dependencies=dependencies,
        pipeline_runner=_completed_runner,
        allow_offline_handlers=True,
    )

    assert exit_code == 0
    assert output["status"] == "Completed"
    assert connection.lock_events == ["acquire", "release"]
    assert connection.committed is True
    assert connection.closed is True


def test_run_request_rejects_contended_postgres_run_lock(tmp_path: Path) -> None:
    connection = _LockConnection(acquire_result=False)
    dependencies = PipelineDependencies(
        opportunity_repository=PostgresOpportunityRepository(connection),
        run_checkpoint_repository=PostgresRunCheckpointRepository(connection),
        ledger=LLMCallLedger(),
        connection=connection,
        owns_connection=True,
        default_research={"basis": "offline_fixture"},
        default_verification_attempts=_verification_attempts(),
    )
    runner_calls = 0

    def _runner(**_: Any) -> PipelineResult:
        nonlocal runner_calls
        runner_calls += 1
        return _result("Completed")

    output, exit_code = run_request(
        _request(tmp_path, raw=[_raw("1")], run_id="run-lock-2"),
        dependencies=dependencies,
        pipeline_runner=_runner,
        allow_offline_handlers=True,
    )

    assert exit_code == 5
    assert runner_calls == 0
    assert "another run is active" in output["error"]["message"]
    assert connection.lock_events == ["acquire"]


def test_run_request_returns_partial_exit_for_deferred_llm(tmp_path: Path) -> None:
    connection = _CountingConnection()
    dependencies = PipelineDependencies(
        opportunity_repository=PostgresOpportunityRepository(connection),
        run_checkpoint_repository=PostgresRunCheckpointRepository(connection),
        ledger=LLMCallLedger(),
        connection=connection,
        owns_connection=False,
        default_research={"basis": "offline_fixture"},
        default_verification_attempts=_verification_attempts(),
    )

    output, exit_code = run_request(
        _request(tmp_path, raw=[_raw("1")]),
        dependencies=dependencies,
        l2_handler=_deferred_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 3
    assert output["ok"] is True
    assert output["status"] == "Partial"
    assert output["result"]["status"] == "Partial"
    deferred = output["result"]["coverage"]["deferred_llm_calls"]
    assert len(deferred) == 1
    assert deferred[0]["logical_call_id"].startswith("l2:")
    assert deferred[0]["error_details"]["http_status"] == 429


def test_deferred_run_resumes_with_a_new_attempt_after_the_reset(tmp_path: Path) -> None:
    manifest = _resolve_existing_manifest(tmp_path)
    connection = _CountingConnection()
    dependencies = PipelineDependencies(
        opportunity_repository=PostgresOpportunityRepository(connection),
        run_checkpoint_repository=PostgresRunCheckpointRepository(connection),
        ledger=LLMCallLedger(),
        connection=connection,
        owns_connection=False,
        default_research={"basis": "offline_fixture"},
        default_verification_attempts=_verification_attempts(),
    )

    first = run_pipeline(
        run_id="run-deferred-resume",
        raw_listings=[_raw("1")],
        candidate={"schema_version": 1},
        preferences={},
        manifest=str(manifest),
        dependencies=dependencies,
        l2_handler=_deferred_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert first.status == "Partial"
    assert len(first.coverage["deferred_llm_calls"]) == 1
    assert dependencies is not None
    assert dependencies.ledger is not None

    for call in dependencies.ledger.calls.values():
        if call.status == "DEFERRED":
            call.next_eligible_at = "2020-01-01T00:00:00+00:00"

    second = run_pipeline(
        run_id="run-deferred-resume",
        raw_listings=[_raw("1")],
        candidate={"schema_version": 1},
        preferences={},
        manifest=str(manifest),
        dependencies=dependencies,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert second.status == "Completed"
    assert second.errors == []
    logical_id = first.coverage["deferred_llm_calls"][0]["logical_call_id"]
    attempts = dependencies.ledger.attempts_for("run-deferred-resume", logical_id)
    assert [attempt.attempt for attempt in attempts] == [1, 2]
    assert attempts[0].status == "DEFERRED"
    assert attempts[1].status == "SUCCEEDED"


def test_direct_pipeline_rejects_offline_defaults_in_operational_mode(
    tmp_path: Path,
) -> None:
    manifest = _resolve_existing_manifest(tmp_path)

    with pytest.raises(HandlerConfigurationError):
        run_pipeline(
            run_id="run-defaults",
            raw_listings=[_raw()],
            candidate={"schema_version": 1},
            preferences={},
            manifest=str(manifest),
            dependencies=PipelineDependencies(),
        )


def test_direct_pipeline_rejects_each_offline_default_individually(
    tmp_path: Path,
) -> None:
    manifest = _resolve_existing_manifest(tmp_path)

    with pytest.raises(HandlerConfigurationError):
        run_pipeline(
            run_id="run-default-l2",
            raw_listings=[_raw()],
            candidate={"schema_version": 1},
            preferences={},
            manifest=str(manifest),
            dependencies=PipelineDependencies(
                l2_handler=_default_l2_handler,
                evaluation_handler=_approved_evaluation_handler,
            ),
        )

    with pytest.raises(HandlerConfigurationError):
        run_pipeline(
            run_id="run-default-evaluation",
            raw_listings=[_raw()],
            candidate={"schema_version": 1},
            preferences={},
            manifest=str(manifest),
            dependencies=PipelineDependencies(
                l2_handler=_approved_l2_handler,
                evaluation_handler=_default_evaluation_handler,
            ),
        )


def test_runner_rejects_default_handler_specs_without_offline_allowance(
    tmp_path: Path,
) -> None:
    calls = 0

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        nonlocal calls
        calls += 1
        return _result()

    output, exit_code = run_request(
        _request(
            tmp_path,
            handlers={"l2": "default", "evaluation": "default"},
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
    )

    assert exit_code == 5
    assert output["ok"] is False
    assert output["error"]["code"] == "MISSING_HANDLER"
    assert calls == 0


def test_custom_pipeline_runner_cannot_bypass_handler_requirements(
    tmp_path: Path,
) -> None:
    calls = 0

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        nonlocal calls
        calls += 1
        return _result()

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
    )

    assert exit_code == 5
    assert output["ok"] is False
    assert output["error"]["code"] == "MISSING_HANDLER"
    assert calls == 0


def test_runner_explicit_offline_mode_uses_default_handlers(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        captured.update(kwargs)
        return _result()

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
        allow_offline_handlers=True,
    )

    assert exit_code == 0
    assert output["status"] == "Completed"
    assert captured["l2_handler"] is _default_l2_handler
    assert captured["evaluation_handler"] is _default_evaluation_handler


def test_runner_missing_verification_produces_partial_not_completed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")
    dependencies = PipelineDependencies(
        opportunity_repository=InMemoryOpportunityRepository(),
        run_checkpoint_repository=InMemoryRunCheckpointRepository(),
        ledger=JsonLLMCallLedger(tmp_path / "ledger.json"),
        default_verification_attempts=(),
        default_research=None,
    )

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=dependencies,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 3
    assert output["ok"] is True
    assert output["status"] == "Partial"
    assert len(output["result"]["evaluations"]) == 1
    assert output["result"]["evaluations"][0]["stage"] == "PRELIMINARY"


def test_runner_missing_research_produces_partial_not_completed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")
    raw = _raw()
    raw["description"] = ""
    dependencies = PipelineDependencies(
        opportunity_repository=InMemoryOpportunityRepository(),
        run_checkpoint_repository=InMemoryRunCheckpointRepository(),
        ledger=JsonLLMCallLedger(tmp_path / "ledger.json"),
        default_verification_attempts=_verification_attempts(),
        default_research=None,
    )

    output, exit_code = run_request(
        _request(tmp_path, raw=[raw]),
        dependencies=dependencies,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 3
    assert output["status"] == "Partial"
    assert len(output["result"]["evaluations"]) == 1
    assert output["result"]["evaluations"][0]["stage"] == "PRELIMINARY"


def test_runner_invalid_l2_without_correction_is_partial(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")

    def invalid_l2(
        opportunity: Mapping[str, Any],
        l1: Any,
    ) -> dict[str, Any]:
        return {"outcome": "BOGUS_OUTCOME"}

    dependencies = PipelineDependencies(
        opportunity_repository=InMemoryOpportunityRepository(),
        run_checkpoint_repository=InMemoryRunCheckpointRepository(),
        ledger=JsonLLMCallLedger(tmp_path / "ledger.json"),
        default_verification_attempts=_verification_attempts(),
        default_research={"basis": "offline_fixture"},
        allow_l2_correction=False,
    )

    output, exit_code = run_request(
        _request(tmp_path),
        dependencies=dependencies,
        l2_handler=invalid_l2,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 3
    assert output["status"] == "Partial"
    assert output["result"]["decisions"][0]["final_outcome"] == "NOT_EVALUATED"


def test_runner_surfaces_blocked_tasks_from_failed_tasks_and_preserves_metadata(
    tmp_path: Path,
) -> None:
    captured: dict[str, Any] = {}
    jobs = [_raw("1"), _raw("2")]
    blocked_from_failed = {
        "task_id": "f1",
        "status": "blocked",
        "error": {"category": "blocked"},
    }
    explicit_blocked = {"task_id": "b1", "status": "blocked"}
    pending = [{"task_id": "p1", "status": "planned"}]
    failed = [{"task_id": "f2", "status": "failed", "error": "offline"}]
    observations = [{"observation": "coverage gap"}]

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        captured.update(kwargs)
        return _result()

    output, exit_code = run_request(
        _request(
            tmp_path,
            raw=jobs,
            discovery={
                "job_count": 2,
                "summary": {"job_count": 2},
                "pending_tasks": pending,
                "failed_tasks": [blocked_from_failed, *failed],
                "blocked_tasks": [explicit_blocked],
                "observations": observations,
            },
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 0
    assert captured["raw_listings"] == jobs
    assert output["discovery"]["job_count"] == 2
    assert output["discovery"]["pending_tasks"] == pending
    assert output["discovery"]["failed_tasks"] == [blocked_from_failed, *failed]
    assert {task["task_id"] for task in output["discovery"]["blocked_tasks"]} == {
        "f1",
        "b1",
    }
    assert output["discovery"]["observations"] == observations


def test_runner_rejects_job_count_mismatch(tmp_path: Path) -> None:
    calls = 0

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        nonlocal calls
        calls += 1
        return _result()

    for discovery in (
        {"job_count": 2},
        {"summary": {"job_count": 2}},
        {"job_count": 0},
    ):
        output, exit_code = run_request(
            _request(
                tmp_path,
                discovery={**discovery, "pending_tasks": []},
            ),
            dependencies=PipelineDependencies(),
            pipeline_runner=fake_pipeline,
            l2_handler=_approved_l2_handler,
            evaluation_handler=_approved_evaluation_handler,
        )
        assert exit_code == 2, discovery
        assert output["ok"] is False
        assert output["error"]["code"] == "INVALID_REQUEST"

    assert calls == 0


def test_runner_correlates_discovery_id_with_run_id(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        captured.update(kwargs)
        return _result()

    output, exit_code = run_request(
        _request(
            tmp_path,
            discovery_id="run-runner-1",
            discovery={"job_count": 1},
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 0
    assert output["discovery_id"] == "run-runner-1"
    assert output["discovery"]["discovery_id"] == "run-runner-1"
    assert output["discovery"]["correlation"] == "discovery_id"
    assert captured["run_id"] == "run-runner-1"


def test_runner_rejects_mismatched_discovery_and_run_ids(tmp_path: Path) -> None:
    calls = 0

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        nonlocal calls
        calls += 1
        return _result()

    output, exit_code = run_request(
        _request(
            tmp_path,
            discovery_id="different-discovery",
            discovery={"job_count": 1},
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 2
    assert output["error"]["code"] == "INVALID_REQUEST"
    assert calls == 0


def test_runner_uses_run_id_as_correlation_when_discovery_has_no_identifier(
    tmp_path: Path,
) -> None:
    captured: dict[str, Any] = {}

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        captured.update(kwargs)
        return _result()

    output, exit_code = run_request(
        _request(tmp_path, discovery={"job_count": 1}),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 0
    assert output["discovery_id"] is None
    assert output["discovery"]["correlation"] == "run_id"
    assert captured["run_id"] == "run-runner-1"


def test_runner_rejects_empty_listing_array(tmp_path: Path) -> None:
    calls = 0

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        nonlocal calls
        calls += 1
        return _result()

    output, exit_code = run_request(
        _request(tmp_path, raw_listings=[]),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
    )

    assert exit_code == 2
    assert output["ok"] is False
    assert output["error"]["code"] == "INVALID_REQUEST"
    assert "raw_listings" in output["error"]["message"]
    assert calls == 0


def test_runner_rejects_empty_research_record(tmp_path: Path) -> None:
    calls = 0

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        nonlocal calls
        calls += 1
        return _result()

    output, exit_code = run_request(
        _request(
            tmp_path,
            raw=[{**_raw(), "linked_opportunity_id": "1"}],
            research={"1": {}},
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
    )

    assert exit_code == 2
    assert output["ok"] is False
    assert output["error"]["code"] == "INVALID_REQUEST"
    assert "must not be empty" in output["error"]["message"]
    assert calls == 0


def test_runner_respects_explicit_sheets_disabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Sheets service must not be built when disabled")

    monkeypatch.setattr(runner_module.jobquest_sheets, "get_service", forbidden)

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        return _result()

    output, exit_code = run_request(
        _request(
            tmp_path,
            reporting={
                "sheets_config": "config/local/sheets.json",
                "sheets_enabled": False,
            },
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert exit_code == 0
    assert output["ok"] is True


def test_runner_accepts_supplied_verification_attempts_after_identity_resolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")
    raw = _raw()
    dependencies = PipelineDependencies(
        opportunity_repository=InMemoryOpportunityRepository(),
        run_checkpoint_repository=InMemoryRunCheckpointRepository(),
        ledger=JsonLLMCallLedger(tmp_path / "ledger.json"),
        default_verification_attempts=(),
        default_research={"basis": "offline_fixture"},
    )

    first, first_code = run_request(
        _request(
            tmp_path,
            raw=[raw],
            run_id="run-evidence-first",
        ),
        dependencies=dependencies,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )
    assert first_code == 3
    assert first["status"] == "Partial"
    assert dependencies is not None
    assert dependencies.ledger is not None
    opportunity_id = first["result"]["evaluations"][0]["opportunity_id"]

    second, second_code = run_request(
        _request(
            tmp_path,
            raw=[{**raw, "linked_opportunity_id": opportunity_id}],
            run_id="run-evidence-second",
            verification_attempts={
                opportunity_id: [
                    {
                        "dimension": "listing_activity",
                        "attempted": True,
                        "outcome": "active",
                    },
                    {
                        "dimension": "application_destination",
                        "attempted": True,
                        "outcome": "verified_accepting",
                    },
                ]
            },
        ),
        dependencies=dependencies,
        l2_handler=_approved_l2_handler,
        evaluation_handler=_approved_evaluation_handler,
    )

    assert second_code == 0
    assert second["status"] == "Completed"
    logical_id = f"l2:{opportunity_id}:policy"
    first_attempts = dependencies.ledger.attempts_for("run-evidence-first", logical_id)
    second_attempts = dependencies.ledger.attempts_for("run-evidence-second", logical_id)
    assert len(first_attempts) == 1
    assert first_attempts[0].status == "SUCCEEDED"
    assert first_attempts[0].call_id == logical_id
    assert len(second_attempts) == 1
    assert second_attempts[0].status == "SUCCEEDED"
    assert second_attempts[0].call_id != logical_id
    assert len(second["result"]["evaluations"]) == 2


def test_runner_rejects_evidence_without_correlated_opportunity_link(
    tmp_path: Path,
) -> None:
    calls = 0

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        nonlocal calls
        calls += 1
        return _result()

    output, exit_code = run_request(
        _request(
            tmp_path,
            raw=[_raw()],
            verification_attempts={
                "1": [
                    {
                        "dimension": "listing_activity",
                        "attempted": True,
                        "outcome": "active",
                    }
                ]
            },
        ),
        dependencies=PipelineDependencies(),
        pipeline_runner=fake_pipeline,
    )

    assert exit_code == 2
    assert output["ok"] is False
    assert output["error"]["code"] == "INVALID_REQUEST"
    assert "linked_opportunity_id" in output["error"]["message"]
    assert calls == 0
