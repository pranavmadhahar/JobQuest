"""Offline tests for Resume Intelligence persistence helpers and conflicts.

Live PostgreSQL coverage lives in
``tests/test_resume_intelligence_persistence_postgres.py`` and runs only against
an explicitly designated disposable database. These tests use JSON persistence
or in-memory objects so the default suite never opens PostgreSQL.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from scripts import (
    resume_intelligence_audit as audit,
    resume_intelligence_core as core,
    resume_intelligence_integration as integration,
    resume_intelligence_persistence as persistence,
    resume_intelligence_workflow as workflow,
)
from scripts.resume_intelligence_persistence import PersistedResumeResult, PersistenceError
from tests.test_resume_intelligence_core_offline import (
    CANDIDATE,
    FOUR_JOBS,
    JOBS,
    RESUME,
    _claim,
    _eid,
    _payload,
    _recommendation,
)


def _prepare(
    data_dir: Path,
    *,
    run_id: str,
    execution_id: str | None = None,
    supersedes_execution: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run_id": run_id,
        "candidate": CANDIDATE,
        "preferences": {},
        "resume_text": RESUME,
        "opportunities": FOUR_JOBS,
        "level": 1,
        "data_dir": str(data_dir),
    }
    if execution_id is not None:
        payload["execution_id"] = execution_id
    if supersedes_execution is not None:
        payload["supersedes_execution"] = supersedes_execution
    return workflow.prepare_resume_intelligence(payload)


def _submit(
    data_dir: Path,
    *,
    run_id: str,
    execution_id: str | None = None,
    completion: dict[str, Any],
    postgres: bool = False,
    correction_attempt: int = 0,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run_id": run_id,
        "completion": json.dumps(completion),
        "data_dir": str(data_dir),
        "correction_attempt": correction_attempt,
        "postgres": postgres,
    }
    if execution_id is not None:
        payload["execution_id"] = execution_id
    return workflow.submit_resume_intelligence(payload)


def _valid_completion(
    *,
    recommendation_id: str = "ri-001",
    wording: str = "Presented findings to stakeholders",
    claim_id: str = "c-001",
) -> dict[str, Any]:
    evidence = core.build_evidence(CANDIDATE, RESUME, FOUR_JOBS)
    presented = _eid(evidence, source_type="RESUME", contains="Presented findings")
    return _payload(
        _recommendation(
            recommendation_id=recommendation_id,
            category="UNDERREPRESENTED_EXPERIENCE",
            priority="HIGH",
            evidence_ids=[presented],
            issue_or_opportunity="UNDERREPRESENTED_EVIDENCE",
            claims=[_claim(claim_id, wording, [presented])],
            suggested_wording=wording,
            rationale="EVIDENCE_DOCUMENTED",
        )
    )


def _persisted_from_core(
    result: core.AnalysisResult,
    completion: dict[str, Any],
    *,
    run_id: str,
    execution_id: str,
) -> PersistedResumeResult:
    payload = result.to_dict()
    completion_hash = audit.completion_sha256(completion)
    payload["execution"] = {
        "execution_id": execution_id,
        "completion_hash": completion_hash,
        "completion_canonicalization": "v2",
        "supersedes_execution": None,
        "request_binding": {
            "request_manifest_sha256": "0" * 64,
            "prompt_sha256": "1" * 64,
            "opportunity_ids": list(payload["opportunity_ids"]),
            "evidence_fingerprint": "2" * 64,
        },
    }
    return PersistedResumeResult(
        run_id=run_id,
        execution_id=execution_id,
        schema_version="jobquest.resume_intelligence.execution.v1",
        result=payload,
        result_sha256=persistence._result_sha256(payload),
        completion_hash=completion_hash,
        completion_canonicalization="v2",
        request_manifest_sha256="0" * 64,
        prompt_sha256="1" * 64,
        evidence_fingerprint="2" * 64,
        opportunity_ids=tuple(payload["opportunity_ids"]),
        candidate_id=payload["candidate_id"],
        resume_reference=payload["resume_reference"],
        supersedes_execution=None,
        execution_sha256="3" * 64,
        ledger_sha256="4" * 64,
    )


def test_reconstructed_result_matches_core_and_supports_downstream_report() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, FOUR_JOBS)
    presented = _eid(evidence, source_type="RESUME", contains="Presented findings")
    recommendation = _recommendation(
        recommendation_id="ri-001",
        category="UNDERREPRESENTED_EXPERIENCE",
        priority="HIGH",
        evidence_ids=[presented],
        issue_or_opportunity="UNDERREPRESENTED_EVIDENCE",
        claims=[_claim("c-001", "Presented findings to stakeholders", [presented])],
        suggested_wording="Presented findings to stakeholders",
        rationale="EVIDENCE_DOCUMENTED",
    )
    completion = _payload(recommendation)
    completion_input = {"content": json.dumps(completion)}
    request = core.build_resume_request(
        candidate=CANDIDATE,
        resume_text=RESUME,
        opportunities=FOUR_JOBS,
        level=core.LEVEL,
    )
    result = core.submit_resume_result(request, completion_input)
    persisted = _persisted_from_core(
        result,
        completion_input,
        run_id="offline-readback",
        execution_id="offline-execution",
    )

    assert persisted.verify()["ok"] is True
    assert persisted.analysis().to_dict() == result.to_dict()
    report = integration.build_report(
        persisted.analysis(),
        opportunities=FOUR_JOBS,
        resume_source="offline test resume",
        resume_evidence=integration.load_resume_for_integration(
            CANDIDATE,
            resume_text=RESUME,
            resume_reference="resume.txt",
        ),
        opportunity_source="offline test opportunities",
        level=core.LEVEL,
    )
    assert "Presented findings to stakeholders" in report
    assert "ATS assessment" in report


def _prepare_recovery(
    data_dir: Path,
    *,
    run_id: str,
    child_execution_id: str,
) -> str:
    """Prepare a parent exhausted by two invalid attempts, then its child execution.

    Mirrors the recovery lineage used by execution 08: the parent ledger ends with
    two INVALID_OUTPUT attempts and no result, and the child carries explicit
    supersedes_execution audit artifacts.
    """
    assert _prepare(data_dir, run_id=run_id)["ok"]
    audit_dir = data_dir / "audit"
    audit_dir.mkdir(exist_ok=True)
    invalid_completions = [
        {"schema_version": core.SCHEMA_VERSION, "recommendations": []},
        {
            "schema_version": core.SCHEMA_VERSION,
            "recommendations": [],
            "ats": {"schema_version": core.ATS_SCHEMA_VERSION},
        },
    ]
    artifacts = []
    for index, completion in enumerate(invalid_completions, 1):
        # The workflow hashes the submitted completion map (content -> JSON text);
        # the audit artifact must use that same map so the child's provenance check
        # can re-hash it against the parent ledger attempt.
        artifact = {"content": json.dumps(completion)}
        path = audit_dir / f"attempt{index}.json"
        path.write_text(json.dumps(artifact), encoding="utf-8")
        artifacts.append(
            {
                "path": str(path.relative_to(data_dir)),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "ledger_attempt": index,
            }
        )
    first = _submit(data_dir, run_id=run_id, completion=invalid_completions[0])
    assert first["ok"] is False
    second = _submit(
        data_dir,
        run_id=run_id,
        completion=invalid_completions[1],
        correction_attempt=1,
    )
    assert second["ok"] is False
    lineage = {
        "run_id": run_id,
        "execution_id": None,
        "audit_artifacts": artifacts,
    }
    prepared = _prepare(
        data_dir,
        run_id=run_id,
        execution_id=child_execution_id,
        supersedes_execution=lineage,
    )
    assert prepared["ok"], prepared.get("error")
    return child_execution_id


def test_persist_result_from_state_requires_all_state_files(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    with pytest.raises(PersistenceError, match="missing Resume Intelligence state file"):
        persistence.persist_result_from_state(
            None,
            state_dir=state_dir,
            run_id="run",
            execution_id="execution",
        )


def test_persist_result_from_state_rejects_tampered_result_hash(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    run_id = "offline-tampered"
    execution_id = _prepare_recovery(
        data_dir, run_id=run_id, child_execution_id="offline-tampered-execution"
    )
    completion = _valid_completion()
    submitted = _submit(
        data_dir,
        run_id=run_id,
        execution_id=execution_id,
        completion=completion,
        postgres=False,
    )
    assert submitted["ok"], submitted.get("error")

    state_dir = (
        data_dir / "resume_intelligence" / run_id / "executions" / execution_id
    )
    execution_path = state_dir / "execution.json"
    execution = json.loads(execution_path.read_text(encoding="utf-8"))
    execution["result_sha256"] = "0" * 64
    execution_path.write_text(json.dumps(execution), encoding="utf-8")

    with pytest.raises(PersistenceError, match="execution result hash does not match"):
        persistence.persist_result_from_state(
            None,
            state_dir=state_dir,
            run_id=run_id,
            execution_id=execution_id,
        )


def test_readback_fails_closed_without_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JOBQUEST_DATABASE_URL", raising=False)
    result = workflow.read_resume_intelligence(
        {"run_id": "run", "execution_id": "execution"}
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert "refusing to fall back to JSON state" in result["error"]["message"]


def test_different_result_after_success_is_rejected_without_overwrite(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    run_id = "offline-conflict"
    execution_id = _prepare_recovery(
        data_dir, run_id=run_id, child_execution_id="offline-conflict-execution"
    )

    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    presented = _eid(evidence, source_type="RESUME", contains="Presented findings")
    first_completion = _payload(
        _recommendation(
            recommendation_id="ri-001",
            category="UNDERREPRESENTED_EXPERIENCE",
            priority="HIGH",
            evidence_ids=[presented],
            issue_or_opportunity="UNDERREPRESENTED_EVIDENCE",
            claims=[_claim("c-001", "Presented findings to stakeholders", [presented])],
            suggested_wording="Presented findings to stakeholders",
            rationale="EVIDENCE_DOCUMENTED",
        )
    )
    first = _submit(
        data_dir,
        run_id=run_id,
        execution_id=execution_id,
        completion=first_completion,
        postgres=False,
    )
    assert first["ok"], first.get("error")

    result_path = (
        data_dir / "resume_intelligence" / run_id / "executions" / execution_id / "result.json"
    )
    before = result_path.read_bytes()

    second_completion = _payload(
        _recommendation(
            recommendation_id="ri-002",
            category="UNDERREPRESENTED_EXPERIENCE",
            priority="MEDIUM",
            evidence_ids=[presented],
            issue_or_opportunity="UNDERREPRESENTED_EVIDENCE",
            claims=[_claim("c-002", "Presented findings to stakeholders", [presented])],
            suggested_wording="A different suggested wording",
            rationale="EVIDENCE_DOCUMENTED",
        )
    )
    second = _submit(
        data_dir,
        run_id=run_id,
        execution_id=execution_id,
        completion=second_completion,
        postgres=False,
    )
    assert second["ok"] is False
    assert "successful result already exists" in second["error"]["message"]
    assert result_path.read_bytes() == before


def test_postgres_submit_without_dsn_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "postgres")
    monkeypatch.delenv("JOBQUEST_DATABASE_URL", raising=False)
    data_dir = tmp_path / "data"
    run_id = "offline-no-dsn"
    execution_id = _prepare_recovery(
        data_dir, run_id=run_id, child_execution_id="offline-no-dsn-execution"
    )
    completion = _valid_completion()
    submitted = _submit(
        data_dir,
        run_id=run_id,
        execution_id=execution_id,
        completion=completion,
        postgres=True,
    )
    assert submitted["ok"] is False
    assert submitted["error"]["code"] == "DATABASE_PERSISTENCE_UNAVAILABLE"
    assert submitted["persistence"]["stored"] is False