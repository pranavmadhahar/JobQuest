"""Offline tests for the frozen JobQuest V1 implementation.

No network, PostgreSQL, Google Sheets, Gmail, provider, LLM, URL-verification,
or employer-research calls are made. All inputs are synthetic and all transports
are injected or disabled.
"""

from __future__ import annotations

import json
import multiprocessing
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

import pytest

from scripts.assessment_repository import InMemoryAssessmentRepository
from scripts.evaluation import (
    EvaluationError,
    build_evaluation_record,
    matrix_lookup,
)
from scripts.gmail import (
    DisabledGmailSender,
    GmailPilotState,
    build_gmail_report,
    default_gmail_state,
    load_gmail_state,
    save_gmail_state,
    send_gmail_report,
    validate_gmail_report,
)
from scripts.jobquest_sheets import build_update_parts_v2
from scripts.llm_calls import (
    JsonLLMCallLedger,
    LLMCallDeferred,
    LLMCallError,
    LLMCallLedger,
    LLMCallRateLimited,
)
from scripts.opportunity_repository import (
    IdentityDecision,
    InMemoryOpportunityRepository,
    JsonOpportunityRepository,
)
from scripts.pipeline import (
    InMemoryRunRepository,
    PipelineDependencies,
    _default_evaluation_handler,
    _ledger_invoke,
    run_pipeline,
)
from scripts.run_checkpoint import (
    InMemoryRunCheckpointRepository,
    JsonRunCheckpointRepository,
)
from scripts.reporting import (
    RUN_V2_HEADERS,
    TRACKER_V2_HEADERS,
    build_run_row_v2,
    build_tracker_row_v2,
)
from scripts.screening import evaluate_l1, load_l1_rules
from scripts.verification import URLAttempt


TEST_RECIPIENT = "approved-recipient@example.com"
TEST_SENDER = "sender@example.com"


@pytest.fixture(autouse=True)
def _configured_gmail_recipient(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", TEST_RECIPIENT)
    return TEST_RECIPIENT


@pytest.fixture
def gmail_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enable the independent C7 feature for authorized-send tests only."""
    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "true")


def _verification_attempts() -> list[URLAttempt]:
    return [
        URLAttempt("accessibility", True, "reachable", http_status=200),
        URLAttempt("listing_activity", True, "active"),
        URLAttempt("application_destination", True, "verified_accepting"),
    ]


def _strong_raw(job_id: str = "1") -> dict[str, object]:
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


def _pipeline(**kwargs):
    defaults = dict(
        run_id="run-1",
        raw_listings=[_strong_raw()],
        candidate={"schema_version": 1},
        preferences={},
        manifest="references/manifest.yaml",
        allow_offline_handlers=True,
        dependencies=PipelineDependencies(
            default_verification_attempts=_verification_attempts(),
            default_research={"basis": "offline_fixture"},
        ),
    )
    defaults.update(kwargs)
    return run_pipeline(**defaults)


class _Sender:
    def __init__(self, response: dict[str, object] | None = None):
        self.calls = 0
        self.response = response or {"status": "sent", "message_id": "m1"}
        self.sent: dict[str, str] = {}
        self.messages: list[dict[str, object]] = []

    def send(self, message: dict[str, object]) -> dict[str, object]:
        self.calls += 1
        self.messages.append(message)
        message_id = self.response.get("message_id")
        if message_id is not None:
            self.sent[str(message["send_id"])] = str(message_id)
        return dict(self.response or {})

    def read_back(self, context: dict[str, object]) -> dict[str, object] | None:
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


def _tracker_row(job_url: str = "https://example.com/jobs/1") -> list[object]:
    row: list[object] = [None] * 22
    row[0] = "opp-test"
    row[1] = "Engineer"
    row[2] = "Acme"
    row[3] = "Remote"
    row[10] = job_url
    row[11] = "verified"
    return row


def _report(run_id: str = "run-1", run_status: str = "Completed") -> dict[str, object]:
    return {
        "run_id": run_id,
        "run_status": run_status,
        "run_number": 1,
        "generated_at": "2026-12-13T20:30:00+00:00",
        "recommendations": [
            {
                "job_title": "Engineer",
                "company": "Acme",
                "location": "Remote",
                "job_url": "https://example.com/jobs/1",
                "url_verification_status": "verified",
                "overall_suitability": "Good Match",
                "recommendation": "Recommended",
                "employer_attribution": "Direct",
                "evaluation_status": "Final",
            }
        ],
        "tracker_rows": [_tracker_row()],
        "session_finding_count": 1,
    }


def _enabled_state(
    path: Path,
    *,
    enabled: bool = True,
    count: int = 0,
    pilot_runs: int = 0,
) -> None:
    state = default_gmail_state()
    state.enabled = enabled
    state.recipient = TEST_RECIPIENT
    state.authorization_count = count
    state.pilot_run_count = pilot_runs
    save_gmail_state(path, state)


def test_gmail_defaults_to_disabled(tmp_path: Path) -> None:
    sender = _Sender()
    result = send_gmail_report(
        _report(),
        state_path=tmp_path / "gmail-state.json",
        run_id="run-1",
        run_number=1,
        sender=sender,
        send_authorized=True,
    )
    assert result.allowed is False
    assert result.status == "Denied"
    assert sender.calls == 0


def test_gmail_third_report_auto_disables(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    sender = _Sender()

    for index in range(1, 4):
        result = send_gmail_report(
            _report(run_id=f"run-{index}"),
            state_path=path,
            run_id=f"run-{index}",
            run_number=index,
            sender=sender,
            send_authorized=True,
        )
        assert result.allowed is True
        assert result.status == "Sent"

    state = load_gmail_state(path)
    assert state.authorization_count == 3
    assert state.enabled is False
    assert "third pilot report" in state.disabled_reason
    assert sender.calls == 3

    fourth = send_gmail_report(
        _report(run_id="run-4"),
        state_path=path,
        run_id="run-4",
        run_number=4,
        sender=sender,
        send_authorized=True,
    )
    assert fourth.allowed is False
    assert sender.calls == 3


def test_gmail_duplicate_run_is_rejected(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    sender = _Sender()

    first = send_gmail_report(
        _report("run-1"),
        state_path=path,
        run_id="run-1",
        run_number=1,
        sender=sender,
        send_authorized=True,
    )
    assert first.allowed is True

    second = send_gmail_report(
        _report("run-1"),
        state_path=path,
        run_id="run-1",
        run_number=1,
        sender=sender,
        send_authorized=True,
    )
    assert second.allowed is True
    assert second.status == "Reconciled"
    assert sender.calls == 1

    mutated = _report("run-1")
    mutated["recommendations"][0]["job_url"] = "https://example.com/jobs/2"  # type: ignore[index]
    third = send_gmail_report(
        mutated,
        state_path=path,
        run_id="run-1",
        run_number=1,
        sender=sender,
        send_authorized=True,
    )
    assert third.allowed is False
    assert third.status == "Denied"
    assert sender.calls == 1


def test_gmail_rejects_failed_run_and_bad_content(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    sender = _Sender()

    failed = send_gmail_report(
        _report(run_status="Failed"),
        state_path=path,
        run_id="run-failed",
        run_number=1,
        sender=sender,
        send_authorized=True,
    )
    assert failed.allowed is False
    assert "Failed" in failed.message

    raw = _report()
    raw["raw_listings"] = [{"job_title": "leak"}]
    raw_send = send_gmail_report(
        raw,
        state_path=path,
        run_id="run-2",
        run_number=2,
        sender=sender,
        send_authorized=True,
    )
    assert raw_send.allowed is False
    assert sender.calls == 0


def test_gmail_rejects_missing_direct_url(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    report = _report()
    report["recommendations"][0]["job_url"] = ""
    result = send_gmail_report(
        report,
        state_path=path,
        run_id="run-url",
        run_number=1,
        sender=_Sender(),
        send_authorized=True,
    )
    assert result.allowed is False
    assert "job_url" in result.message


def test_gmail_wrong_recipient_is_rejected() -> None:
    state = GmailPilotState(recipient="someone-else@example.com")
    reasons = validate_gmail_report(
        _report(),
        state=state,
        run_id="run-1",
        run_number=1,
        configured_recipient=TEST_RECIPIENT,
    )
    assert not any("someone-else@example.com" in reason for reason in reasons)
    assert any("recipient" in reason for reason in reasons)


def test_gmail_uncertain_send_is_not_success(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    sender = _Sender({"status": "uncertain"})
    result = send_gmail_report(
        _report("run-u"),
        state_path=path,
        run_id="run-u",
        run_number=1,
        sender=sender,
        send_authorized=True,
    )
    assert result.allowed is False
    assert result.status == "Uncertain"
    state = load_gmail_state(path)
    assert state.authorization_count == 0
    assert state.uncertain_run_id == "run-u"


def test_pipeline_offline_completed_and_final_recommendation() -> None:
    result = _pipeline()
    assert result.status == "Completed"
    assert result.generated_at
    assert len(result.evaluations) == 2
    assert len(result.ranking) == 1
    assert result.tracker_rows[0][29] == "Recommended"
    assert result.tracker_rows[0][31] == "Final"
    assert result.run_row[2] == "Completed"
    assert result.run_row[20] == "Current v2"


def test_pipeline_sends_excel_attachment(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _Sender()
    result = _pipeline(
        run_id="run-xlsx-pipeline",
        dependencies=PipelineDependencies(
            default_verification_attempts=_verification_attempts(),
            default_research={"basis": "offline_fixture"},
            gmail_state_path=str(state_path),
            gmail_sender=sender,
            gmail_read_back=sender.read_back,
            gmail_run_number=1,
            gmail_send_authorized=True,
        ),
    )

    assert result.status == "Completed"
    assert result.gmail_status == "Sent"
    assert sender.calls == 1
    message = sender.messages[0]
    assert isinstance(message, dict)
    report = message["report"]
    assert isinstance(report, dict)
    assert report["generated_at"]
    assert report["session_finding_count"] == 1
    assert len(report["tracker_rows"]) == 1
    attachment = message["attachment"]
    assert isinstance(attachment, dict)
    assert attachment["filename"] == "JobQuest_Report_run-xlsx-pipeline.xlsx"
    assert attachment["content_type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert isinstance(attachment["data"], bytes)
    assert attachment["data"].startswith(b"PK\x03\x04")


def test_pipeline_offline_pending_verification_is_partial() -> None:
    result = run_pipeline(
        run_id="run-pending",
        raw_listings=[_strong_raw()],
        candidate={"schema_version": 1},
        preferences={},
        manifest="references/manifest.yaml",
            allow_offline_handlers=True,
            dependencies=PipelineDependencies(
                default_research={"basis": "offline_fixture"}
            ),
        )
    assert result.status == "Partial"
    assert len(result.evaluations) == 1
    assert result.evaluations[0]["stage"] == "PRELIMINARY"
    assert result.tracker_rows[0][31] == "Preliminary"
    assert "retain_final_evaluation_completeness" in result.checklist_failures


def _preliminary_failing_handler(
    opportunity: Mapping[str, Any],
    *,
    stage: str,
    prior: Mapping[str, Any] | None = None,
) -> Mapping[str, Any]:
    if stage == "PRELIMINARY":
        raise EvaluationError("preliminary evaluation unavailable")
    return _default_evaluation_handler(opportunity, stage="FINAL", prior=prior)


def test_preliminary_failure_stays_pending_when_final_succeeds() -> None:
    result = _pipeline(
        run_id="run-preliminary-failure",
        evaluation_handler=_preliminary_failing_handler,
    )

    assert result.status == "Partial"
    assert result.stages["preliminary"] == "pending"
    assert result.stages["final"] == "completed"

    opportunity_id = result.tracker_rows[0][0]
    assert opportunity_id in result.coverage["preliminary_missing_evaluation"]
    assert result.coverage["mandatory_work_pending"] is True
    assert any("preliminary evaluation failed" in error for error in result.errors)
    assert any(
        item["stage"] == "FINAL" and item["opportunity_id"] == opportunity_id
        for item in result.evaluations
    )
    assert result.tracker_rows[0][31] == "Final"


def test_invalid_raw_listing_is_visible_in_coverage_and_blocks_completion() -> None:
    result = _pipeline(
        run_id="run-invalid-raw",
        raw_listings=[_strong_raw(), "not-a-mapping"],
    )

    assert result.coverage["raw_listings"] == 2
    assert result.coverage["valid_raw_listings"] == 1
    assert result.coverage["invalid_raw_listings"] == ["raw_listing_1"]
    assert len(result.coverage["invalid_raw_listings"]) == 1
    assert "raw_identity_accounting" in result.checklist_failures
    assert result.status == "Partial"
    assert any("raw listing 1 is not an object" in error for error in result.errors)
    assert len(result.tracker_rows) == 1
    # Run History must not count the invalid raw listing as a successful search
    # or hide the source error.
    assert result.run_row[4] == 2  # Sources Configured
    assert result.run_row[5] == 1  # Sources Successfully Searched
    assert result.run_row[6] == 1  # Sources With Errors
    assert result.run_row[7] == 1  # Jobs Discovered


def test_pipeline_hard_rule_match_does_not_bypass_l2() -> None:
    l2_calls: list[tuple[str, str, bool]] = []

    def l2_handler(
        opportunity: object, l1: object
    ) -> dict[str, object]:
        l2_calls.append(
            (
                str(opportunity["job_title"]),  # type: ignore[index]
                str(l1.result),  # type: ignore[attr-defined]
                bool(l1.evidence.get("hard_rule_matched")),  # type: ignore[attr-defined]
            )
        )
        return {
            "outcome": "RETAIN",
            "evidence": {"basis": "offline_test"},
        }

    rules = [
        {
            "rule_id": "internship",
            "field": "employment_type",
            "operator": "equals",
            "value": "Internship",
            "reason_code": "internship",
            "reason_summary": "Internship is flagged for L2 review",
        }
    ]
    internship = dict(_strong_raw("2"))
    internship["job_title"] = "Intern"
    internship["employment_type"] = "Internship"
    result = run_pipeline(
        run_id="run-hard",
        raw_listings=[_strong_raw("1"), internship],
        candidate={"schema_version": 1},
        preferences={},
        manifest="references/manifest.yaml",
        l1_rules=rules,
        l2_handler=l2_handler,
        allow_offline_handlers=True,
        dependencies=PipelineDependencies(
            default_verification_attempts=_verification_attempts(),
            default_research={"basis": "offline_fixture"},
        ),
    )

    assert result.status == "Completed"
    assert len(l2_calls) == 2
    assert all(call[1] == "PASSED" for call in l2_calls)
    assert any(call[2] is True for call in l2_calls)

    intern_row = next(
        row for row in result.tracker_rows if row[1] == "Intern"
    )
    assert intern_row[23] == "Retain"
    assert any(
        item.get("opportunity_id") == intern_row[0]
        and item.get("stage") == "FINAL"
        and item.get("finalization_status") == "FINALIZED"
        for item in result.evaluations
    )
    assert result.counts["screening"]["exclude"] == 0
    assert result.coverage["l1_review_required_count"] == 0


def test_sheets_v2_update_preserves_protected_columns_and_url() -> None:
    existing = [f"col{i}" for i in range(32)]
    existing[0] = "opp-1"
    existing[10] = "https://old.example/job"
    existing[11] = "verified"
    existing[12] = "2026-01-01"
    existing[20] = "Applied"
    existing[21] = "user note"
    existing[29] = "Recommended"

    left, middle, right, url_preserved, url_change = build_update_parts_v2(
        existing,
        {
            "job_title": "Senior Engineer",
            "company": "New Co",
            "job_url": "https://new.example/job",
            "url_verification_status": "verified",
            "recommendation": "Recommended",
            "evaluation_status": "Final",
        },
    )

    assert url_preserved is True
    assert url_change is not None
    assert left[0] == "opp-1"
    assert left[1] == "Senior Engineer"
    assert left[2] == "New Co"
    assert left[10] == "https://old.example/job"
    assert left[11] == "verified"
    assert len(left) == 12
    assert len(middle) == 7
    assert len(right) == 10
    assert right[-1] == "Final"

    merged = list(existing)
    merged[:12] = left
    merged[13:20] = middle
    merged[22:32] = right
    assert merged[12] == "2026-01-01"
    assert merged[20] == "Applied"
    assert merged[21] == "user note"
    assert merged[10] == "https://old.example/job"


def test_sheets_v2_row_widths() -> None:
    assert len(TRACKER_V2_HEADERS) == 32
    assert len(RUN_V2_HEADERS) == 24
    assert len(build_tracker_row_v2(_strong_raw())) == 32
    assert len(build_run_row_v2({"run_id": "r1", "run_status": "Completed"})) == 24


def test_evaluation_matrix_and_not_suitable_basis() -> None:
    assert matrix_lookup("Strong", "Weak") == "Weak Match"
    assert matrix_lookup("Weak", "Weak") == "Weak Match"
    record = build_evaluation_record(
        {
            "technical_alignment": "Weak",
            "experience_eligibility": "Weak",
            "overall_suitability": "Not Suitable",
            "recommendation": "Not Recommended",
            "confidence": "High",
            "experience_flexibility": "Not Established",
            "employer_attribution": "Direct employer",
            "mandatory_barrier": True,
            "barrier_evidence": {"requirement": "legal right to work"},
            "barrier_confidence": "High",
            "reason_codes": ["mandatory_barrier"],
            "evidence": {"basis": "test"},
        },
        opportunity_id="opp-1",
        candidate_id="candidate",
        policy_id="policy",
        version=1,
        stage="FINAL",
        finalization_status="FINALIZED",
    )
    assert record.to_dict()["overall_suitability"] == "Not Suitable"
    assert record.to_dict()["recommendation"] == "Not Recommended"


def test_evaluation_professional_project_and_alternative_evidence() -> None:
    def record(**overrides: object) -> dict[str, object]:
        payload = {
            "technical_alignment": "Strong",
            "experience_eligibility": "Weak",
            "overall_suitability": "Weak Match",
            "recommendation": "Further Review",
            "confidence": "High",
            "experience_flexibility": "Not Established",
            "employer_attribution": "Direct employer",
            "mandatory_barrier": False,
            "reason_codes": [],
            "evidence": {"basis": "test"},
        }
        payload.update(overrides)
        if payload["overall_suitability"] in {
            "Weak Match",
            "Potential Match",
            "Insufficient Evidence",
        }:
            evidence = dict(payload["evidence"])
            evidence.setdefault(
                "limitations",
                ["The available evaluation evidence does not establish suitability."],
            )
            payload["evidence"] = evidence
        return build_evaluation_record(
            payload,
            opportunity_id="opp-evidence",
            candidate_id="candidate",
            policy_id="policy",
            version=1,
            stage="FINAL",
            finalization_status="FINALIZED",
        ).to_dict()

    # Projects only do not automatically satisfy a mandatory professional
    # requirement, but they are not a categorical barrier without evidence.
    projects_only = record(
        evidence={
            "basis": "test",
            "professional_experience_only": True,
            "project_evidence": ["agentic platform"],
        }
    )
    assert projects_only["overall_suitability"] == "Weak Match"
    assert projects_only["recommendation"] == "Further Review"

    # A genuinely mandatory, categorically unmet requirement is a barrier.
    barrier = record(
        technical_alignment="Strong",
        experience_eligibility="Weak",
        overall_suitability="Not Suitable",
        recommendation="Not Recommended",
        mandatory_barrier=True,
        barrier_evidence={"requirement": "mandatory professional employment"},
        barrier_confidence="High",
        evidence={"basis": "test", "professional_experience_only": True},
    )
    assert barrier["overall_suitability"] == "Not Suitable"
    assert barrier["recommendation"] == "Not Recommended"

    # An accepted alternative can make the requirement non-blocking while
    # remaining distinct from experience-alternatives evidence.
    accepted = record(
        technical_alignment="Strong",
        experience_eligibility="Strong",
        overall_suitability="Strong Match",
        recommendation="Recommended",
        evidence={
            "basis": "test",
            "alternative_accepted": "equivalent project experience",
            "alternative_scope": "exact requirement",
        },
    )
    assert accepted["overall_suitability"] == "Strong Match"
    assert accepted["evidence"]["alternative_accepted"] == (
        "equivalent project experience"
    )

    # Contrary flexibility is preserved, not conflated with accepted
    # alternatives or used as an eligibility determination.
    contrary = record(
        experience_eligibility="Weak",
        overall_suitability="Weak Match",
        recommendation="Further Review",
        evidence={
            "basis": "test",
            "contrary_flexibility": "employer rules out proposed alternative",
        },
    )
    assert contrary["overall_suitability"] == "Weak Match"
    assert contrary["evidence"]["contrary_flexibility"] == (
        "employer rules out proposed alternative"
    )


def _gmail_dependencies(tmp_path: Path, **overrides):
    dependencies = PipelineDependencies(
        default_verification_attempts=_verification_attempts(),
        default_research={"basis": "offline_fixture"},
        gmail_state_path=str(tmp_path / "gmail-state.json"),
        gmail_run_number=1,
        gmail_send_authorized=True,
    )
    for key, value in overrides.items():
        setattr(dependencies, key, value)
    return dependencies


def test_pipeline_with_postgres_repository_offline() -> None:
    from scripts.opportunity_repository import PostgresOpportunityRepository

    from tests.test_jobquest_pg_repository_offline import FakeConnection

    connection = FakeConnection()
    repository = PostgresOpportunityRepository(connection)
    result = _pipeline(
        dependencies=PipelineDependencies(
            default_verification_attempts=_verification_attempts(),
            default_research={"basis": "offline_fixture"},
            opportunity_repository=repository,
        )
    )
    assert result.status == "Completed"
    assert connection.raw_by_id
    assert connection.opportunities
    assert any(
        row["identity_status"] == "linked"
        for row in connection.raw_by_id.values()
    )


def test_pipeline_unconfigured_gmail_records_disabled() -> None:
    result = _pipeline()
    assert result.gmail_status == "Disabled"
    assert result.run_row[17] == "Disabled"


def _l2_raw(outcome: str, *, job_id: str = "1", **overrides: object) -> dict[str, object]:
    raw = _strong_raw(job_id)
    raw["l2_outcome"] = outcome
    if outcome == "EXCLUDE":
        raw["l2_exclusion_rule_id"] = "ctx-1"
        raw["l2_reason_codes"] = ["MISSING_MANDATORY_LICENCE"]
        raw["l2_evidence"] = {"basis": "offline_fixture"}
    if outcome == "DEFER":
        raw["l2_processing_reason"] = "MISSING_CONTEXT"
        raw["l2_missing_information"] = ["company", "responsibilities"]
        raw["l2_retryable"] = False
        raw["l2_evidence"] = {"basis": "offline_fixture"}
    raw.update(overrides)
    return raw


def _l1_not_evaluated_raw(**overrides: object) -> dict[str, object]:
    raw = _strong_raw()
    raw.pop("mandatory_licence", None)
    raw.update(overrides)
    return raw


class _ForcedIdentityRepository(InMemoryOpportunityRepository):
    forced_status: str = "ambiguous"

    def resolve_raw_listing(
        self,
        raw_listing_id: str,
        **kwargs: Any,
    ) -> IdentityDecision:
        decision = super().resolve_raw_listing(raw_listing_id, **kwargs)
        if decision.status == "linked":
            return IdentityDecision(
                raw_listing_id=raw_listing_id,
                status=self.forced_status,
                candidates=[decision.opportunity_id] if decision.opportunity_id else [],
                evidence={"forced_identity_status": self.forced_status},
            )
        return decision


def test_pipeline_ambiguous_identity_blocks_completed() -> None:
    repository = _ForcedIdentityRepository()
    repository.forced_status = "ambiguous"
    result = _pipeline(
        run_id="run-ambiguous",
        raw_listings=[_strong_raw()],
        dependencies=_pipeline_dependencies(opportunity_repository=repository),
    )
    assert result.status == "Partial"
    assert result.coverage["material_unresolved_identity"] is True
    assert result.coverage["ambiguous_raw_listings"]
    assert result.decisions[0]["final_outcome"] == "RETAIN"
    assert result.tracker_rows[0][23] == "Retain"
    assert "material_unresolved_identity" in result.checklist_failures


def test_pipeline_unidentified_identity_blocks_completed() -> None:
    repository = _ForcedIdentityRepository()
    repository.forced_status = "unidentified"
    result = _pipeline(
        run_id="run-unidentified",
        raw_listings=[_strong_raw()],
        dependencies=_pipeline_dependencies(opportunity_repository=repository),
    )
    assert result.status == "Partial"
    assert result.coverage["material_unresolved_identity"] is True
    assert result.coverage["unidentified_raw_listings"]
    assert result.decisions[0]["final_outcome"] == "RETAIN"
    assert result.tracker_rows[0][23] == "Retain"
    assert "material_unresolved_identity" in result.checklist_failures


def _pipeline_dependencies(**overrides: object) -> PipelineDependencies:
    values = {
        "default_verification_attempts": _verification_attempts(),
        "default_research": {"basis": "offline_fixture"},
    }
    values.update(overrides)
    return PipelineDependencies(**values)  # type: ignore[arg-type]


def _child_process(workdir: str, slow_reporting: bool) -> None:
    """Child-process target: finish opportunity work, then block in reporting."""

    from scripts.llm_calls import JsonLLMCallLedger
    from scripts.opportunity_repository import JsonOpportunityRepository
    from scripts.pipeline import run_pipeline
    from scripts.run_checkpoint import JsonRunCheckpointRepository

    tmp = Path(workdir)
    repository = JsonOpportunityRepository(tmp / "opportunities.json")
    ledger = JsonLLMCallLedger(tmp / "ledger.json")
    checkpoint = JsonRunCheckpointRepository(tmp / "checkpoint.json")

    class _BlockingSheets:
        def write(self, run_id: str, result: dict[str, object]) -> str:
            (tmp / "sheets-marker").write_text("started", encoding="utf-8")
            if slow_reporting:
                time.sleep(30)
            return "written"

        def read(self, run_id: str) -> dict[str, object] | None:
            return None

    dependencies = _pipeline_dependencies(
        opportunity_repository=repository,
        run_checkpoint_repository=checkpoint,
        ledger=ledger,
        sheets_writer=_BlockingSheets(),
    )
    run_pipeline(
        run_id="run-kill",
        raw_listings=[_strong_raw("1")],
        candidate={"schema_version": 1},
        preferences={},
        manifest="references/manifest.yaml",
        dependencies=dependencies,
        allow_offline_handlers=True,
    )


def test_process_termination_resumes_without_duplicates(tmp_path: Path) -> None:
    context = multiprocessing.get_context("fork")
    process = context.Process(
        target=_child_process,
        args=(str(tmp_path), True),
    )
    process.start()

    marker = tmp_path / "sheets-marker"
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not marker.exists():
        time.sleep(0.05)
    assert marker.exists()

    process.terminate()
    process.join(5)
    assert process.exitcode is not None

    repository = JsonOpportunityRepository(tmp_path / "opportunities.json")
    ledger = JsonLLMCallLedger(tmp_path / "ledger.json")
    checkpoint = JsonRunCheckpointRepository(tmp_path / "checkpoint.json")
    sheets = _SheetsRecorder()
    history = _RunHistoryRecorder()

    result = _pipeline(
        run_id="run-kill",
        raw_listings=[_strong_raw("1")],
        dependencies=_pipeline_dependencies(
            opportunity_repository=repository,
            run_checkpoint_repository=checkpoint,
            ledger=ledger,
            sheets_writer=sheets,
            run_history_writer=history,
        ),
    )

    assert result.status == "Completed"
    assert len(repository.list_opportunities()) == 1
    assert len(result.tracker_rows) == 1
    assert len(result.evaluations) == 2
    assert len(result.decisions) == 1
    assert len(history.rows) == 1
    l2_calls = [call for call in ledger.calls.values() if call.stage == "L2"]
    assert len(l2_calls) == 1
    assert all(call.status == "SUCCEEDED" for call in l2_calls)


def test_json_persistence_round_trips_and_fails_closed(tmp_path: Path) -> None:
    from scripts.llm_calls import LLMCallError
    from scripts.run_checkpoint import RunCheckpointError, checkpoint_payload

    ledger_path = tmp_path / "ledger.json"
    ledger = JsonLLMCallLedger(ledger_path)
    ledger.record_intent(
        call_id="call-1",
        stage="L2",
        scope="run-json",
        purpose="test",
        prompt_hash="p",
        input_hash="i",
    )
    ledger.mark_in_flight("call-1")
    ledger.mark_succeeded(
        "call-1", output_hash="o", cost=None, cost_known=False
    )
    restarted_ledger = JsonLLMCallLedger(ledger_path)
    assert restarted_ledger.get("call-1") is not None
    assert restarted_ledger.get("call-1").status == "SUCCEEDED"

    checkpoint_path = tmp_path / "checkpoint.json"
    checkpoint_repo = JsonRunCheckpointRepository(checkpoint_path)
    checkpoint_repo.put(
        "run-json",
        checkpoint_payload(
            run_id="run-json",
            status="Partial",
            stages={"l2": "completed"},
            evaluations=[],
            decisions=[],
            tracker_rows=[],
            opportunity_states={},
        ),
    )
    restarted_checkpoint = JsonRunCheckpointRepository(checkpoint_path)
    restored = restarted_checkpoint.get("run-json")
    assert restored is not None
    assert restored["status"] == "Partial"

    ledger_path.write_text("{not json", encoding="utf-8")
    with pytest.raises(LLMCallError):
        JsonLLMCallLedger(ledger_path)

    checkpoint_path.write_text("{not json", encoding="utf-8")
    with pytest.raises(RunCheckpointError):
        JsonRunCheckpointRepository(checkpoint_path)


def test_run_pipeline_default_uses_json_persistence(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")
    monkeypatch.setenv("JOBQUEST_DATA_DIR", str(tmp_path))
    calls = {"l2": 0}

    def l2_handler(opportunity: object, l1: object) -> dict[str, object]:
        calls["l2"] += 1
        return {
            "outcome": "DEFER",
            "evidence": {"basis": "test"},
            "processing_reason": "MISSING_CONTEXT",
            "missing_information": ["company"],
        }

    kwargs = dict(
        run_id="run-default-json",
        raw_listings=[_strong_raw()],
        candidate={"schema_version": 1},
        preferences={},
        manifest="references/manifest.yaml",
        l2_handler=l2_handler,
        allow_offline_handlers=True,
    )
    first = run_pipeline(**kwargs)
    assert first.status == "Completed"
    assert calls == {"l2": 1}
    assert (tmp_path / "ledger.json").is_file()
    assert (tmp_path / "opportunities.json").is_file()
    assert (tmp_path / "checkpoint.json").is_file()

    second = run_pipeline(**kwargs)
    assert second.status == "Completed"
    assert calls == {"l2": 1}
    assert len(second.tracker_rows) == 1


def test_json_opportunity_repository_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "opportunities.json"
    repository = JsonOpportunityRepository(path)
    repository.upsert_raw_listing(
        {
            "raw_listing_id": "raw-1",
            "ingest_key": "ingest-1",
            "source_id": "test",
            "source_posting_id": "1",
            "canonical_url": "https://example.com/jobs/1",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Python role",
        }
    )
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp-1",
            "canonical_url": "https://example.com/jobs/1",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Python role",
        }
    )
    # The raw carries both a URL and a posting ID; expose the posting-ID
    # alias so the conservative identity rule sees both strong identifiers
    # agree instead of treating the listing as ambiguous.
    repository.add_alias("opp-1", "source_posting_id", "1")
    decision = repository.resolve_raw_listing("raw-1")
    assert decision.status == "linked"

    restarted = JsonOpportunityRepository(path)
    assert restarted.get_opportunity("opp-1") is not None
    assert restarted.coverage_counts()["linked"] == 1
    assert restarted.resolve_raw_listing("raw-1").status == "linked"


def test_json_repository_closure_persists_and_clears_material_unresolved(tmp_path: Path) -> None:
    path = tmp_path / "opportunities.json"
    repository = JsonOpportunityRepository(path)
    for opportunity_id, description in (
        ("opp-1", "Backend payments role."),
        ("opp-2", "Frontend analytics role."),
    ):
        repository.upsert_opportunity(
            {
                "opportunity_id": opportunity_id,
                "job_title": "Engineer",
                "company": "Acme",
                "location": "Remote",
                "description": description,
            }
        )
    raw = repository.upsert_raw_listing(
        {
            "raw_listing_id": "",
            "ingest_key": "ingest-json-close",
            "source_id": "test",
            "source_posting_id": "",
            "canonical_url": "",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Platform reliability role.",
        }
    )
    decision = repository.resolve_raw_listing(raw["raw_listing_id"])
    assert decision.status == "ambiguous"
    repository.close_identity_review(decision.review_id, "confirmed_irrelevant")
    restarted = JsonOpportunityRepository(path)
    counts = restarted.coverage_counts()
    assert counts["open_identity_reviews"] == 0
    assert counts["closed_identity_reviews"] == 1
    assert counts["material_unresolved_identity"] is False


def test_pipeline_exclude_completed_screening() -> None:
    result = _pipeline(
        raw_listings=[_l2_raw("EXCLUDE")],
        dependencies=_pipeline_dependencies(),
    )
    assert result.status == "Completed"
    assert result.stages["l2"] == "completed"
    assert result.decisions[0]["final_outcome"] == "EXCLUDE"
    assert result.tracker_rows[0][23] == "Exclude"
    assert result.tracker_rows[0][29] == "Not Established"


def test_pipeline_mixed_exclude_defer_and_retain_outcomes() -> None:
    assessments = InMemoryAssessmentRepository()
    result = _pipeline(
        run_id="run-mixed-screening",
        raw_listings=[
            _l2_raw("EXCLUDE", job_id="2"),
            _l2_raw("DEFER", job_id="3"),
            _l2_raw("RETAIN", job_id="4"),
        ],
        dependencies=_pipeline_dependencies(assessment_repository=assessments),
    )

    assert result.status == "Completed"
    assert result.stages["l2"] == "completed"
    assert result.coverage["l2_pending_count"] == 0
    assert result.coverage["l1_review_required_count"] == 0

    assert len(result.tracker_rows) == 3
    outcomes_by_opportunity = {
        row[0]: row[23] for row in result.tracker_rows
    }
    assert set(outcomes_by_opportunity.values()) == {
        "Exclude",
        "Defer",
        "Retain",
    }
    decisions_by_opportunity = {
        decision["opportunity_id"]: decision
        for decision in result.decisions
    }
    l2_by_id = {str(item.id): item for item in assessments.l2_results}

    assert set(decisions_by_opportunity) == set(outcomes_by_opportunity)
    expected_outcomes = {
        "Exclude": "EXCLUDE",
        "Defer": "DEFER",
        "Retain": "RETAIN",
    }
    for opportunity_id, tracker_outcome in outcomes_by_opportunity.items():
        decision = decisions_by_opportunity[opportunity_id]
        assert decision["final_outcome"] == expected_outcomes[tracker_outcome]
        assert decision["l2_id"] in l2_by_id
        assert l2_by_id[decision["l2_id"]].opportunity_id == opportunity_id

    exclude_decision = next(
        decision for decision in result.decisions
        if decision["final_outcome"] == "EXCLUDE"
    )
    defer_decision = next(
        decision for decision in result.decisions
        if decision["final_outcome"] == "DEFER"
    )
    exclude_l2 = l2_by_id[exclude_decision["l2_id"]]
    defer_l2 = l2_by_id[defer_decision["l2_id"]]
    assert exclude_l2.evidence
    assert exclude_l2.exclusion_rule_id
    assert exclude_l2.exclusion_reason_codes
    assert not exclude_l2.retryable and not exclude_l2.review_required
    assert defer_l2.evidence
    assert defer_l2.processing_reason == "MISSING_CONTEXT"
    assert defer_l2.missing_information
    assert not defer_l2.retryable and not defer_l2.review_required

    final_evaluations = [
        evaluation for evaluation in result.evaluations
        if evaluation.get("stage") == "FINAL"
        and evaluation.get("finalization_status") == "FINALIZED"
    ]
    assert len(final_evaluations) == 1
    retain_decision = next(
        decision for decision in result.decisions
        if decision["final_outcome"] == "RETAIN"
    )
    assert final_evaluations[0]["opportunity_id"] == retain_decision["opportunity_id"]



def test_pipeline_retryable_defer_remains_pending() -> None:
    assessments = InMemoryAssessmentRepository()

    def l2_handler(opportunity: object, l1: object) -> dict[str, object]:
        return {
            "outcome": "DEFER",
            "evidence": {"source": "offline_retry_fixture"},
            "processing_reason": "RETRY_REQUIRED",
            "retryable": True,
        }

    result = _pipeline(
        run_id="run-retryable-defer",
        raw_listings=[_strong_raw("retryable-defer")],
        l2_handler=l2_handler,
        dependencies=_pipeline_dependencies(assessment_repository=assessments),
    )

    assert result.status == "Partial"
    assert result.coverage["l2_pending_count"] == 1
    assert result.coverage["missing_l2_for_passed"]
    assert result.decisions[0]["final_outcome"] == "NOT_EVALUATED"
    assert result.decisions[0]["derivation_rule"] == "L2_DEFER_RETRYABLE"
    assert not [
        evaluation
        for evaluation in result.evaluations
        if evaluation.get("stage") == "FINAL"
        and evaluation.get("finalization_status") == "FINALIZED"
    ]
    l2 = assessments.l2_results[-1]
    assert l2.retryable is True
    assert l2.evidence
    assert l2.processing_reason == "RETRY_REQUIRED"



def test_pipeline_l1_not_evaluated_blocks_completed() -> None:
    result = _pipeline(
        raw_listings=[_l1_not_evaluated_raw()],
        l1_rules=[
            {
                "rule_id": "missing_licence",
                "field": "mandatory_licence",
                "operator": "equals",
                "value": "required",
                "reason_code": "MISSING_MANDATORY_LICENCE",
                "reason_summary": "Mandatory licence input is unavailable.",
            }
        ],
        dependencies=_pipeline_dependencies(),
    )
    assert result.status == "Partial"
    assert result.coverage["l1_not_evaluated_count"] == 1
    assert result.decisions[0]["final_outcome"] == "NOT_EVALUATED"
    assert result.tracker_rows[0][23] == "Not Evaluated"
    assert not [
        item for item in result.evaluations if item.get("stage") == "FINAL"
    ]


def test_pipeline_optional_verification_omission_records_and_completes() -> None:
    repository = InMemoryOpportunityRepository()
    setup = _pipeline(
        run_id="run-optional-setup",
        raw_listings=[_strong_raw()],
        dependencies=_pipeline_dependencies(opportunity_repository=repository),
    )
    assert setup.status == "Completed"
    opportunity_id = repository.list_opportunities()[0]["opportunity_id"]

    result = _pipeline(
        run_id="run-optional-omit",
        raw_listings=[_strong_raw()],
        dependencies=_pipeline_dependencies(
            opportunity_repository=repository,
            optional_verification_opportunities={opportunity_id},
            default_verification_attempts=(),
        ),
    )
    assert result.status == "Completed"
    assert result.coverage["mandatory_work_pending"] is False
    verification = result.tracker_rows[0][11]
    assert str(verification).lower() in {"not_checked", "unknown"}


def test_pipeline_incomplete_mandatory_work_is_partial() -> None:
    result = _pipeline(
        raw_listings=[_strong_raw()],
        dependencies=_pipeline_dependencies(
            default_verification_attempts=(),
        ),
    )
    assert result.status == "Partial"
    assert result.stages["research_verification"] == "pending"
    assert result.stages["final"] == "pending"
    assert result.coverage["retain_missing_final_evaluation"]
    preliminary = [
        item for item in result.evaluations if item.get("stage") == "PRELIMINARY"
    ]
    assert preliminary
    assert not [
        item for item in result.evaluations if item.get("stage") == "FINAL"
    ]


def test_pipeline_recovery_completes_after_verification() -> None:
    partial = _pipeline(
        run_id="run-recovery",
        raw_listings=[_strong_raw()],
        dependencies=_pipeline_dependencies(
            default_verification_attempts=(),
        ),
    )
    assert partial.status == "Partial"

    recovered = _pipeline(
        run_id="run-recovery",
        raw_listings=[_strong_raw()],
        dependencies=_pipeline_dependencies(),
    )
    assert recovered.status == "Completed"
    assert recovered.stages["research_verification"] == "completed"
    assert recovered.stages["final"] == "completed"
    assert recovered.decisions[0]["final_outcome"] == "RETAIN"
    assert recovered.tracker_rows[0][31] == "Final"


def test_pipeline_recovery_from_persisted_partial_checkpoint() -> None:
    checkpoint_repository = InMemoryRunCheckpointRepository()
    opportunity_repository = InMemoryOpportunityRepository()
    partial_dependencies = _pipeline_dependencies(
        run_checkpoint_repository=checkpoint_repository,
        opportunity_repository=opportunity_repository,
        default_verification_attempts=(),
    )
    partial = _pipeline(
        run_id="run-persisted-recovery",
        raw_listings=[_strong_raw()],
        dependencies=partial_dependencies,
    )
    assert partial.status == "Partial"
    stored = checkpoint_repository.get("run-persisted-recovery")
    assert stored is not None
    assert stored["status"] == "Partial"
    assert len(stored["tracker_rows"]) == 1
    assert len(stored["evaluations"]) == 1
    assert stored["opportunity_states"][
        next(iter(stored["opportunity_states"]))
    ]["preliminary"] is True

    recovered_dependencies = _pipeline_dependencies(
        run_checkpoint_repository=checkpoint_repository,
        opportunity_repository=opportunity_repository,
        default_verification_attempts=_verification_attempts(),
    )
    recovered = _pipeline(
        run_id="run-persisted-recovery",
        raw_listings=[_strong_raw()],
        dependencies=recovered_dependencies,
    )
    assert recovered.status == "Completed"
    assert len(recovered.tracker_rows) == 1
    assert len(recovered.evaluations) == 2
    assert len(recovered.decisions) == 1
    assert recovered.tracker_rows[0][31] == "Final"


def test_llm_ledger_unknown_cost_is_not_zero() -> None:
    ledger = LLMCallLedger()
    ledger.record_intent(
        call_id="call-unknown-cost",
        stage="L2",
        scope="run-cost",
        purpose="contextual_screening",
        prompt_hash="prompt",
        input_hash="input",
    )
    ledger.mark_in_flight("call-unknown-cost")
    ledger.mark_succeeded(
        "call-unknown-cost",
        output_hash="output",
        cost=None,
        cost_known=False,
    )
    call = ledger.get("call-unknown-cost")
    assert call is not None
    assert call.cost is None
    assert call.cost_known is False
    assert "call-unknown-cost" in {item.call_id for item in ledger.unknown_cost_calls()}


def test_pipeline_llm_ledger_prevents_duplicate_calls_across_restart(tmp_path: Path) -> None:
    repository = InMemoryOpportunityRepository()
    ledger = JsonLLMCallLedger(tmp_path / "ledger.json")
    calls = {"l2": 0, "preliminary": 0, "final": 0}

    def l2_handler(opportunity: object, l1: object) -> dict[str, object]:
        calls["l2"] += 1
        return {"outcome": "RETAIN", "evidence": {"basis": "test"}}

    def evaluation_handler(
        opportunity: object, *, stage: str, prior: object = None
    ) -> dict[str, object]:
        calls[stage.lower()] += 1
        return _default_evaluation_handler(  # type: ignore[name-defined]
            opportunity,  # type: ignore[arg-type]
            stage=stage,
            prior=prior,  # type: ignore[arg-type]
        )

    dependencies = _pipeline_dependencies(
        opportunity_repository=repository,
        ledger=ledger,
        l2_handler=l2_handler,
        evaluation_handler=evaluation_handler,
    )
    first = _pipeline(
        run_id="run-ledger-dup",
        raw_listings=[_strong_raw()],
        dependencies=dependencies,
    )
    assert first.status == "Completed"
    assert calls == {"l2": 1, "preliminary": 1, "final": 1}

    restarted_ledger = JsonLLMCallLedger(tmp_path / "ledger.json")
    second_dependencies = _pipeline_dependencies(
        opportunity_repository=repository,
        ledger=restarted_ledger,
        l2_handler=l2_handler,
        evaluation_handler=evaluation_handler,
    )
    second = _pipeline(
        run_id="run-ledger-dup",
        raw_listings=[_strong_raw()],
        dependencies=second_dependencies,
    )
    assert second.status == "Completed"
    assert calls == {"l2": 1, "preliminary": 1, "final": 1}
    assert len(second.tracker_rows) == 1
    assert len(second.evaluations) == 2
    assert all(call.status == "SUCCEEDED" for call in restarted_ledger.calls.values())


def test_pipeline_llm_ledger_uncertain_call_does_not_retry() -> None:
    repository = InMemoryOpportunityRepository()
    setup_dependencies = _pipeline_dependencies(opportunity_repository=repository)
    setup = _pipeline(
        run_id="run-ledger-setup",
        raw_listings=[_strong_raw()],
        dependencies=setup_dependencies,
    )
    assert setup.status == "Completed"
    opportunity_id = repository.list_opportunities()[0]["opportunity_id"]

    ledger = LLMCallLedger()
    ledger.record_intent(
        call_id=f"l2:{opportunity_id}:policy",
        stage="L2",
        scope="run-ledger-uncertain",
        purpose="contextual_screening",
        prompt_hash="prompt",
        input_hash="input",
        idempotency_key=f"l2:{opportunity_id}:policy",
    )
    ledger.mark_in_flight(f"l2:{opportunity_id}:policy")
    ledger.mark_interrupted(f"l2:{opportunity_id}:policy", reason="provider timeout")

    calls = {"l2": 0, "preliminary": 0, "final": 0}

    def l2_handler(opportunity: object, l1: object) -> dict[str, object]:
        calls["l2"] += 1
        return {"outcome": "RETAIN", "evidence": {"basis": "test"}}

    def evaluation_handler(
        opportunity: object, *, stage: str, prior: object = None
    ) -> dict[str, object]:
        calls[stage.lower()] += 1
        return _default_evaluation_handler(  # type: ignore[name-defined]
            opportunity,  # type: ignore[arg-type]
            stage=stage,
            prior=prior,  # type: ignore[arg-type]
        )

    result = _pipeline(
        run_id="run-ledger-uncertain",
        raw_listings=[_strong_raw()],
        dependencies=_pipeline_dependencies(
            opportunity_repository=repository,
            ledger=ledger,
            l2_handler=l2_handler,
            evaluation_handler=evaluation_handler,
        ),
    )
    assert result.status == "Partial"
    assert calls == {"l2": 0, "preliminary": 0, "final": 0}
    assert result.decisions[0]["final_outcome"] == "NOT_EVALUATED"
    assert any("uncertain" in error.lower() for error in result.errors)


def test_ledger_deferred_retry_resumes_after_provider_due() -> None:
    ledger = LLMCallLedger()
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    attempts = 0

    def invoke() -> dict[str, object]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise LLMCallRateLimited(
                "rate limited",
                headers={"Retry-After": "0"},
            )
        return {"answer": "ok"}

    with pytest.raises(LLMCallDeferred):
        _ledger_invoke(
            ledger,
            None,
            call_id="call-resume",
            stage="L2",
            scope="run-resume",
            purpose="test",
            input_value={"attempt": 1},
            invoke=invoke,
            now=now,
        )
    assert attempts == 1

    result = _ledger_invoke(
        ledger,
        None,
        call_id="call-resume",
        stage="L2",
        scope="run-resume",
        purpose="test",
        input_value={"attempt": 1},
        invoke=invoke,
        now=now + timedelta(seconds=60),
    )
    assert result == {"answer": "ok"}
    assert attempts == 2
    attempt_calls = [
        call
        for call in ledger.calls.values()
        if call.logical_call_id == "call-resume"
    ]
    assert len(attempt_calls) == 2
    assert attempt_calls[-1].status == "SUCCEEDED"


def test_ledger_retry_exhaustion_is_bounded() -> None:
    ledger = LLMCallLedger()
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    attempts = 0

    def invoke() -> dict[str, object]:
        nonlocal attempts
        attempts += 1
        raise LLMCallRateLimited(
            "rate limited",
            headers={"Retry-After": "0"},
        )

    current = now
    for attempt_number in range(1, 5):
        with pytest.raises(LLMCallDeferred) as exc_info:
            _ledger_invoke(
                ledger,
                None,
                call_id="call-exhaust",
                stage="L2",
                scope="run-exhaust",
                purpose="test",
                input_value={"attempt": attempt_number},
                invoke=invoke,
                now=current,
            )
        assert exc_info.value.retry_exhausted is (attempt_number == 4)
        current += timedelta(minutes=10)

    assert attempts == 4
    with pytest.raises(LLMCallDeferred) as exc_info:
        _ledger_invoke(
            ledger,
            None,
            call_id="call-exhaust",
            stage="L2",
            scope="run-exhaust",
            purpose="test",
            input_value={"attempt": attempts + 1},
            invoke=invoke,
            now=now + timedelta(minutes=20),
        )
    assert exc_info.value.retry_exhausted is True
    assert attempts == 4


def test_ledger_known_failure_is_not_retried() -> None:
    ledger = LLMCallLedger()
    ledger.record_intent(
        call_id="call-permanent",
        stage="L2",
        scope="run-permanent",
        purpose="test",
        prompt_hash="prompt",
        input_hash="input",
    )
    ledger.mark_failed(
        "call-permanent",
        error_category="invalid_request",
        error_message="permanent provider rejection",
    )
    attempts = 0

    def invoke() -> dict[str, object]:
        nonlocal attempts
        attempts += 1
        raise AssertionError("permanent failure must not invoke again")

    with pytest.raises(LLMCallError, match="non-retryable"):
        _ledger_invoke(
            ledger,
            None,
            call_id="call-permanent",
            stage="L2",
            scope="run-permanent",
            purpose="test",
            input_value={"attempt": 1},
            invoke=invoke,
        )
    assert attempts == 0


def test_pipeline_l2_invalid_output_is_corrected_once(tmp_path: Path) -> None:
    repository = InMemoryOpportunityRepository()
    ledger = JsonLLMCallLedger(tmp_path / "ledger.json")
    calls = {"initial": 0, "correction": 0}

    def l2_handler(opportunity: object, l1: object) -> dict[str, object]:
        calls["initial"] += 1
        if calls["initial"] == 1:
            return {"outcome": "BOGUS_OUTCOME"}
        return {"outcome": "RETAIN", "evidence": {"basis": "test"}}

    def correction_handler(
        opportunity: object,
        l1: object,
        reason: str,
    ) -> dict[str, object]:
        calls["correction"] += 1
        assert "invalid" in reason.lower()
        return {"outcome": "RETAIN", "evidence": {"basis": "corrected"}}

    result = _pipeline(
        run_id="run-l2-correction",
        raw_listings=[_strong_raw()],
        dependencies=_pipeline_dependencies(
            opportunity_repository=repository,
            ledger=ledger,
            l2_handler=l2_handler,
            l2_correction_handler=correction_handler,
        ),
    )
    assert result.status == "Completed"
    assert calls == {"initial": 1, "correction": 1}
    assert any(
        call.stage == "L2" and call.status == "INVALID_OUTPUT"
        for call in ledger.calls.values()
    )
    assert any(
        call.stage == "L2_CORRECTION" and call.status == "SUCCEEDED"
        for call in ledger.calls.values()
    )
    restarted = JsonLLMCallLedger(tmp_path / "ledger.json")
    assert restarted.get(
        next(
            call_id
            for call_id, call in restarted.calls.items()
            if call.stage == "L2" and call.status == "INVALID_OUTPUT"
        )
    ).status == "INVALID_OUTPUT"
    assert any(
        call.stage == "L2_CORRECTION" and call.status == "SUCCEEDED"
        for call in restarted.calls.values()
    )


def test_pipeline_l2_invalid_output_without_correction_is_not_evaluated() -> None:
    repository = InMemoryOpportunityRepository()
    calls = {"initial": 0}

    def l2_handler(opportunity: object, l1: object) -> dict[str, object]:
        calls["initial"] += 1
        return {"outcome": "BOGUS_OUTCOME"}

    result = _pipeline(
        run_id="run-l2-invalid",
        raw_listings=[_strong_raw()],
        dependencies=_pipeline_dependencies(
            opportunity_repository=repository,
            l2_handler=l2_handler,
            allow_l2_correction=False,
        ),
    )
    assert result.status == "Partial"
    assert result.decisions[0]["final_outcome"] == "NOT_EVALUATED"
    assert calls == {"initial": 1}


def test_pipeline_l2_invalid_output_without_correction_handler_is_not_evaluated() -> None:
    repository = InMemoryOpportunityRepository()
    calls = {"initial": 0}

    def l2_handler(opportunity: object, l1: object) -> dict[str, object]:
        calls["initial"] += 1
        return {"outcome": "BOGUS_OUTCOME"}

    result = _pipeline(
        run_id="run-l2-invalid-no-handler",
        raw_listings=[_strong_raw()],
        dependencies=_pipeline_dependencies(
            opportunity_repository=repository,
            l2_handler=l2_handler,
        ),
    )
    assert result.status == "Partial"
    assert result.decisions[0]["final_outcome"] == "NOT_EVALUATED"
    assert calls == {"initial": 1}


class _SheetsRecorder:
    def __init__(self) -> None:
        self.data: dict[str, dict[str, object]] = {}

    def write(self, run_id: str, result: dict[str, object]) -> str:
        if run_id in self.data:
            return "duplicate"
        self.data[run_id] = dict(result)
        return "written"

    def read(self, run_id: str) -> dict[str, object] | None:
        return self.data.get(run_id)


class _RunHistoryRecorder:
    def __init__(self) -> None:
        self.rows: dict[str, list[object]] = {}
        self.fail_next = False

    def append(self, run_id: str, row: list[object]) -> str:
        if run_id in self.rows:
            return "duplicate"
        self.rows[run_id] = list(row)
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("interrupted after run-history write")
        return "appended"

    def get(self, run_id: str) -> list[object] | None:
        return self.rows.get(run_id)


def test_pipeline_recovers_after_run_history_write_interrupt() -> None:
    sheets = _SheetsRecorder()
    history = _RunHistoryRecorder()
    history.fail_next = True
    repository = InMemoryOpportunityRepository()
    dependencies = _pipeline_dependencies(
        opportunity_repository=repository,
        sheets_writer=sheets,
        run_history_writer=history,
    )
    first = _pipeline(
        run_id="run-reporting-recovery",
        raw_listings=[_strong_raw()],
        dependencies=dependencies,
    )
    assert first.status == "Partial"
    assert any("Run History append is uncertain" in error for error in first.errors)
    assert "run-reporting-recovery" in history.rows

    second = _pipeline(
        run_id="run-reporting-recovery",
        raw_listings=[_strong_raw()],
        dependencies=dependencies,
    )
    assert second.status == "Completed"
    assert len(history.rows) == 1
    assert sheets.read("run-reporting-recovery") is not None


def test_pipeline_gmail_uncertain_is_partial_and_reconciles(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _Sender({"status": "uncertain"})
    repository = InMemoryOpportunityRepository()
    dependencies = _pipeline_dependencies(
        opportunity_repository=repository,
        gmail_state_path=str(state_path),
        gmail_sender=sender,
        gmail_run_number=1,
        gmail_send_authorized=True,
    )
    first = _pipeline(
        run_id="run-gmail-recover",
        raw_listings=[_strong_raw()],
        dependencies=dependencies,
    )
    assert first.status == "Partial"
    assert first.gmail_status == "Uncertain"
    assert sender.calls == 1

    # Reconcile by read-back: the provider did accept the message.
    dependencies.gmail_read_back = lambda context: {
            "status": "sent",
            "message_id": "m1",
            "send_id": context["send_id"],
            "run_id": context["run_id"],
            "report_hash": context["report_hash"],
        }
    second = _pipeline(
        run_id="run-gmail-recover",
        raw_listings=[_strong_raw()],
        dependencies=dependencies,
    )
    assert second.status == "Completed"
    assert second.gmail_status == "Sent"
    assert sender.calls == 1


def test_pipeline_idempotent_completed_run_does_not_duplicate() -> None:
    repository = InMemoryRunRepository()
    dependencies = _pipeline_dependencies(run_repository=repository)
    first = _pipeline(
        run_id="run-idempotent",
        dependencies=dependencies,
    )
    assert first.status == "Completed"

    second = _pipeline(
        run_id="run-idempotent",
        dependencies=dependencies,
    )
    assert second.status == "Completed"
    assert second is first
    assert len(second.tracker_rows) == 1
    assert len(second.evaluations) == len(first.evaluations)


def test_pipeline_gmail_disabled_by_default(tmp_path: Path) -> None:
    state = default_gmail_state()
    state.enabled = False
    save_gmail_state(tmp_path / "gmail-state.json", state)
    sender = _Sender()
    result = _pipeline(
        dependencies=_gmail_dependencies(
            tmp_path,
            gmail_sender=None,
        )
    )
    assert result.gmail_status == "Disabled"
    assert result.run_row[17] == "Disabled"
    assert sender.calls == 0


def test_pipeline_enabled_without_sender_fails_closed(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    _enabled_state(tmp_path / "gmail-state.json")
    sender = _Sender()
    result = _pipeline(
        dependencies=_gmail_dependencies(
            tmp_path,
            gmail_sender=None,
        )
    )
    assert result.status == "Partial"
    assert result.gmail_status == "Misconfigured"
    assert sender.calls == 0


def test_pipeline_gmail_sends_only_with_explicit_sender(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    _enabled_state(tmp_path / "gmail-state.json")
    sender = _Sender()
    result = _pipeline(
        dependencies=_gmail_dependencies(
            tmp_path,
            gmail_sender=sender,
        )
    )
    assert result.gmail_status == "Sent"
    assert result.run_row[17] == "Sent"
    assert sender.calls == 1


def test_pipeline_missing_gmail_state_fails_closed(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    sender = _Sender()
    result = _pipeline(
        dependencies=_gmail_dependencies(
            tmp_path,
            gmail_sender=sender,
        )
    )
    assert result.status == "Partial"
    assert result.gmail_status == "Misconfigured"
    assert sender.calls == 0


def test_pipeline_gmail_dry_run_does_not_send_or_mutate(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    before_bytes = state_path.read_bytes()
    ledger_path = state_path.with_name(f"{state_path.stem}.ledger.jsonl")
    assert not ledger_path.exists()
    sender = _Sender()

    result = _pipeline(
        run_id="run-gmail-dry",
        dependencies=_gmail_dependencies(
            tmp_path,
            gmail_sender=sender,
            gmail_run_number=1,
            gmail_dry_run=True,
        ),
    )

    assert result.status == "DryRun"
    assert result.gmail_status == "DryRun"
    assert sender.calls == 0
    assert not ledger_path.exists()
    assert state_path.read_bytes() == before_bytes
    state = load_gmail_state(state_path)
    assert state.authorization_count == 0
    assert state.pilot_run_count == 0
    assert state.last_send_status == "Disabled"


def test_pipeline_gmail_denied_is_partial(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    _enabled_state(tmp_path / "gmail-state.json")

    class _DenyingSender:
        def __init__(self) -> None:
            self.calls = 0
            self.messages: list[dict[str, Any]] = []

        def send(self, message: dict[str, Any]) -> dict[str, Any]:
            self.calls += 1
            self.messages.append(message)
            return {"status": "denied", "reason": "policy test denial"}

        def read_back(
            self,
            context: Mapping[str, Any],
        ) -> dict[str, Any] | None:
            return None

    sender = _DenyingSender()
    result = _pipeline(
        dependencies=_gmail_dependencies(
            tmp_path,
            gmail_sender=sender,
        )
    )
    assert result.status == "Partial"
    assert result.gmail_status == "Denied"
    assert result.run_row[17] == "Denied"
    assert sender.calls == 1
    assert sender.messages[0]["to"] == TEST_RECIPIENT
    assert "cc" not in sender.messages[0]
    assert "bcc" not in sender.messages[0]


def test_pipeline_gmail_uncertain_is_partial(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    _enabled_state(tmp_path / "gmail-state.json")

    class _UncertainSender:
        def __init__(self) -> None:
            self.calls = 0

        def send(self, message: dict[str, Any]) -> dict[str, Any]:
            self.calls += 1
            return {"status": "uncertain", "message_id": "msg-uncertain"}

        def read_back(
            self,
            context: Mapping[str, Any],
        ) -> dict[str, Any] | None:
            return None

    sender = _UncertainSender()
    result = _pipeline(
        dependencies=_gmail_dependencies(
            tmp_path,
            gmail_sender=sender,
        )
    )
    assert result.status == "Partial"
    assert result.gmail_status == "Uncertain"
    assert result.run_row[17] == "Uncertain"
    assert sender.calls == 1


def test_pipeline_gmail_third_report_auto_disables(
    tmp_path: Path,
    gmail_enabled: None,
) -> None:
    _enabled_state(tmp_path / "gmail-state.json")
    sender = _Sender()

    for index in range(1, 4):
        result = _pipeline(
            run_id=f"run-gmail-{index}",
            dependencies=_gmail_dependencies(
                tmp_path,
                gmail_sender=sender,
                gmail_run_number=index,
            ),
        )
        assert result.gmail_status == "Sent"
        assert result.run_row[17] == "Sent"

    state = load_gmail_state(tmp_path / "gmail-state.json")
    assert state.authorization_count == 3
    assert state.enabled is False
    assert "third pilot report" in state.disabled_reason
    assert sender.calls == 3


def test_l1_rule_evaluation() -> None:
    rules = load_l1_rules(
        {
            "l1_rules": [
                {
                    "rule_id": "internship",
                    "field": "employment_type",
                    "operator": "equals",
                    "value": "Internship",
                    "reason_code": "internship",
                    "reason_summary": "Internship is excluded",
                }
            ]
        }
    )
    result = evaluate_l1(
        {"employment_type": "Internship"},
        rules,
        candidate_id="candidate",
        policy_id="policy",
    )
    assert result.result == "PASSED"
    assert result.evidence["hard_rule_matched"] is True
    assert result.evidence["rule_id"] == "internship"
