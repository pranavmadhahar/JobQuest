"""Offline tests for Hermes-supplied Resume Intelligence prepare/submit."""

from __future__ import annotations

import pytest

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts import resume_intelligence_core as core
from scripts import resume_intelligence_workflow as workflow
from tests.test_resume_intelligence_core_offline import (
    FOUR_JOBS,
    JOBS,
    RESUME,
    _payload,
    CANDIDATE,
)


def _prepare(
    data_dir: str,
    *,
    run_id: str = "resume-workflow-test",
    execution_id: str | None = None,
    supersedes_execution: dict[str, Any] | None = None,
    opportunities: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run_id": run_id,
        "candidate": CANDIDATE,
        "preferences": {},
        "resume_text": RESUME,
        "opportunities": opportunities if opportunities is not None else FOUR_JOBS,
        "level": 1,
        "data_dir": data_dir,
    }
    if execution_id is not None:
        payload["execution_id"] = execution_id
    if supersedes_execution is not None:
        payload["supersedes_execution"] = supersedes_execution
    return workflow.prepare_resume_intelligence(payload)


def _submit(
    data_dir: str,
    completion: dict[str, str] | str,
    *,
    correction_attempt: int = 0,
    run_id: str = "resume-workflow-test",
    execution_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run_id": run_id,
        "completion": completion,
        "correction_attempt": correction_attempt,
        "data_dir": data_dir,
    }
    if execution_id is not None:
        payload["execution_id"] = execution_id
    return workflow.submit_resume_intelligence(payload)


def test_prepare_uses_actual_resume_reference_in_resume_evidence(tmp_path) -> None:
    prepared = workflow.prepare_resume_intelligence(
        {
            "run_id": "resume-provenance-test",
            "candidate": CANDIDATE,
            "preferences": {},
            "resume_text": RESUME,
            "resume_reference": "canonical-resume-fixture.docx",
            "opportunities": JOBS,
            "level": 1,
            "data_dir": str(tmp_path),
        }
    )

    assert prepared["ok"], prepared.get("error")
    request = prepared["request"]
    assert request["resume_reference"] == "canonical-resume-fixture.docx"
    resume_records = [item for item in request["evidence"] if item["source_type"] == "RESUME"]
    assert resume_records
    assert {item["source_reference"] for item in resume_records} == {
        "canonical-resume-fixture.docx"
    }


def test_prepare_serializes_datetime_fields_from_postgres_opportunities(tmp_path) -> None:
    job = {
        **JOBS[0],
        "first_seen_at": datetime(2026, 12, 24, 12, 30, tzinfo=timezone.utc),
    }
    prepared = workflow.prepare_resume_intelligence(
        {
            "run_id": "resume-datetime-test",
            "candidate": CANDIDATE,
            "preferences": {},
            "resume_text": RESUME,
            "opportunities": [job],
            "level": 1,
            "data_dir": str(tmp_path),
        }
    )

    assert prepared["ok"], prepared.get("error")
    context_path = tmp_path / "resume_intelligence" / "resume-datetime-test" / "context.json"
    context = json.loads(context_path.read_text(encoding="utf-8"))
    assert context["opportunities"][0]["first_seen_at"] == "2026-12-24T12:30:00+00:00"


def test_prepare_then_hermes_submit_validates_and_persists(tmp_path) -> None:
    prepared = _prepare(str(tmp_path))
    assert prepared["ok"], prepared.get("error")
    assert prepared["correction_bound"] == 1
    request = prepared["request"]
    assert request["schema_version"] == workflow.REQUEST_SCHEMA
    assert request["prompt"]
    assert request["evidence"]

    submitted = _submit(
        str(tmp_path),
        {"content": json.dumps(_payload())},
    )
    assert submitted["ok"], submitted.get("error")
    result = submitted["result"]
    assert result["schema_version"] == core.SCHEMA_VERSION
    assert result["candidate_id"] == "synthetic-candidate-1"
    assert result["evidence"]
    assert (tmp_path / "resume_intelligence" / "resume-workflow-test" / "result.json").exists()


def test_invalid_first_attempt_requires_one_correction(tmp_path) -> None:
    assert _prepare(str(tmp_path))["ok"]
    invalid = _submit(str(tmp_path), {"content": "not json"})
    assert invalid["ok"] is False
    assert invalid["error"]["code"] == "INVALID_OUTPUT"
    assert invalid["error"]["correction_required"] is True

    missing_correction = _submit(str(tmp_path), {"content": "not json"})
    assert missing_correction["ok"] is False
    assert missing_correction["error"]["code"] == "CORRECTION_ALREADY_USED"

    corrected = _submit(
        str(tmp_path),
        {"content": json.dumps(_payload())},
        correction_attempt=1,
    )
    assert corrected["ok"], corrected.get("error")
    assert corrected["result"]["recommendations"] == []


def test_second_invalid_correction_is_exhausted(tmp_path) -> None:
    assert _prepare(str(tmp_path))["ok"]
    assert _submit(str(tmp_path), {"content": "not json"})["ok"] is False
    second_invalid = _submit(
        str(tmp_path),
        {"content": "still invalid"},
        correction_attempt=1,
    )
    assert second_invalid["ok"] is False
    assert second_invalid["error"]["code"] == "CORRECTION_EXHAUSTED"
    assert second_invalid["error"]["correction_required"] is False
    exhausted = _submit(
        str(tmp_path),
        {"content": json.dumps(_payload())},
        correction_attempt=1,
    )
    assert exhausted["ok"] is False
    assert exhausted["error"]["code"] == "CORRECTION_EXHAUSTED"


def test_successful_resubmission_is_idempotent(tmp_path) -> None:
    assert _prepare(str(tmp_path))["ok"]
    first = _submit(str(tmp_path), {"content": json.dumps(_payload())})
    assert first["ok"]
    second = _submit(str(tmp_path), {"content": json.dumps(_payload())})
    assert second["ok"] is True
    assert second["reused"] is True
    assert second["result"] == first["result"]


def test_prepare_then_hermes_submit_validates_native_json_object(tmp_path) -> None:
    prepared = _prepare(str(tmp_path), run_id="resume-native-json-test")
    assert prepared["ok"], prepared.get("error")

    submitted = workflow.submit_resume_intelligence(
        {
            "run_id": "resume-native-json-test",
            "completion": {"content": _payload()},
            "data_dir": str(tmp_path),
        }
    )
    assert submitted["ok"], submitted.get("error")
    result = submitted["result"]
    assert result["schema_version"] == core.SCHEMA_VERSION
    assert result["recommendations"] == []
    assert (tmp_path / "resume_intelligence" / "resume-native-json-test" / "result.json").exists()


def test_native_json_object_transport_does_not_bypass_strict_validation(tmp_path) -> None:
    assert _prepare(str(tmp_path), run_id="resume-native-json-invalid")["ok"]
    invalid = workflow.submit_resume_intelligence(
        {
            "run_id": "resume-native-json-invalid",
            "completion": {
                "content": {
                    **_payload(),
                    "unexpected_top_level": True,
                }
            },
            "data_dir": str(tmp_path),
        }
    )
    assert invalid["ok"] is False
    assert invalid["error"]["code"] == "INVALID_OUTPUT"
    assert "exactly schema_version, recommendations, and ats" in invalid["error"]["message"]


def test_fresh_execution_requires_exhausted_parent_and_preserves_its_ledger(tmp_path) -> None:
    parent_run_id = "resume-failed-parent"
    assert _prepare(str(tmp_path), run_id=parent_run_id)["ok"]
    assert _submit(str(tmp_path), {"content": "not json"}, run_id=parent_run_id)["ok"] is False
    assert _submit(
        str(tmp_path),
        {"content": "still not json"},
        correction_attempt=1,
        run_id=parent_run_id,
    )["ok"] is False

    parent_dir = tmp_path / "resume_intelligence" / parent_run_id
    ledger_path = parent_dir / "ledger.json"
    ledger_before = ledger_path.read_bytes()
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir()
    audit_artifacts = []
    for attempt, completion in enumerate(
        ({"content": "not json"}, {"content": "still not json"}),
        1,
    ):
        path = audit_dir / f"attempt{attempt}.json"
        path.write_text(json.dumps(completion), encoding="utf-8")
        audit_artifacts.append(
            {
                "path": str(path.relative_to(tmp_path)),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "ledger_attempt": attempt,
            }
        )
    lineage = {
        "run_id": parent_run_id,
        "execution_id": None,
        "audit_artifacts": audit_artifacts,
    }

    missing_lineage = _prepare(
        str(tmp_path),
        run_id=parent_run_id,
        execution_id="recovery-01",
    )
    assert missing_lineage["ok"] is False
    assert "explicit supersedes_execution provenance" in missing_lineage["error"]["message"]

    prepared = _prepare(
        str(tmp_path),
        run_id=parent_run_id,
        execution_id="recovery-01",
        supersedes_execution=lineage,
    )
    assert prepared["ok"], prepared.get("error")
    assert prepared["execution_id"] == "recovery-01"
    assert prepared["supersedes_execution"]["ledger_sha256"] == hashlib.sha256(
        ledger_before
    ).hexdigest()
    assert ledger_path.read_bytes() == ledger_before

    child_dir = (
        tmp_path
        / "resume_intelligence"
        / parent_run_id
        / "executions"
        / "recovery-01"
    )
    execution = json.loads((child_dir / "execution.json").read_text(encoding="utf-8"))
    assert execution["supersedes_execution"]["attempts"] == json.loads(
        ledger_before
    )["attempts"]
    assert len(execution["supersedes_execution"]["audit_artifacts"]) == 2

    submitted = _submit(
        str(tmp_path),
        {"content": json.dumps(_payload())},
        run_id=parent_run_id,
        execution_id="recovery-01",
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["result"]["execution"]["execution_id"] == "recovery-01"
    assert (child_dir / "result.json").is_file()
    assert ledger_path.read_bytes() == ledger_before


def test_fresh_execution_refuses_non_exhausted_parent_and_existing_child(tmp_path) -> None:
    parent_run_id = "resume-not-exhausted"
    assert _prepare(str(tmp_path), run_id=parent_run_id)["ok"]
    audit = tmp_path / "audit.json"
    audit.write_text(json.dumps({"content": "not json"}), encoding="utf-8")
    lineage = {
        "run_id": parent_run_id,
        "execution_id": None,
        "audit_artifacts": [
            {
                "path": "audit.json",
                "sha256": hashlib.sha256(audit.read_bytes()).hexdigest(),
                "disposition": "not-submitted",
            },
            {
                "path": "audit.json",
                "sha256": hashlib.sha256(audit.read_bytes()).hexdigest(),
                "disposition": "not-submitted",
            },
        ],
    }
    not_exhausted = _prepare(
        str(tmp_path),
        run_id=parent_run_id,
        execution_id="recovery-02",
        supersedes_execution=lineage,
    )
    assert not_exhausted["ok"] is False
    assert "not proven correction-bound exhausted" in not_exhausted["error"]["message"]

    assert _prepare(str(tmp_path), run_id="resume-existing-child")["ok"]
    existing = _prepare(str(tmp_path), run_id="resume-existing-child")
    assert existing["ok"] is False
    assert "refusing to overwrite an existing" in existing["error"]["message"]


def _state_dir(
    data_dir: Path,
    execution_id: str | None,
    *,
    run_id: str = "resume-workflow-test",
) -> Path:
    base = data_dir / "resume_intelligence" / run_id
    if execution_id is None:
        return base
    return base / "executions" / execution_id


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def test_prepare_exposes_four_opportunity_ids_and_source_provenance(tmp_path) -> None:
    prepared = _prepare(str(tmp_path))
    assert prepared["ok"], prepared.get("error")
    request = prepared["request"]
    expected_ids = [job["opportunity_id"] for job in FOUR_JOBS]
    assert request["opportunity_ids"] == expected_ids
    assert len(request["opportunities"]) == 4
    by_id = {entry["opportunity_id"]: entry for entry in request["opportunities"]}
    for opportunity_id in expected_ids:
        entry = by_id[opportunity_id]
        assert entry["present"] is True
        assert entry["job_evidence_ids"], opportunity_id
        assert entry["employer_intelligence"]["source_urls"], opportunity_id
        assert entry["employer_intelligence"]["limitations"], opportunity_id
        assert opportunity_id in request["prompt"]
    assert request["evidence_summary"]["total"] == len(request["evidence"])
    assert set(request["experience_contexts"]) <= {
        "EMPLOYMENT",
        "ENTREPRENEURSHIP",
        "PROJECT",
        "TRAINING",
        "EDUCATION",
        "TRANSFERABLE",
        "UNKNOWN",
        "MIXED",
    }
    state_dir = _state_dir(tmp_path, None)
    manifest = json.loads((state_dir / "request_manifest.json").read_text(encoding="utf-8"))
    meta = json.loads((state_dir / "prepare_meta.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == workflow.REQUEST_MANIFEST_SCHEMA
    assert manifest["opportunity_ids"] == expected_ids
    assert prepared["request"]["request_manifest_sha256"] == meta[
        "request_manifest_sha256"
    ]
    assert prepared["request"]["prompt_sha256"] == manifest["prompt_sha256"]


def test_submit_binds_exact_request_and_persists_binding(tmp_path) -> None:
    prepared = _prepare(str(tmp_path))
    assert prepared["ok"], prepared.get("error")
    state_dir = _state_dir(tmp_path, None)
    manifest = json.loads((state_dir / "request_manifest.json").read_text(encoding="utf-8"))
    request = json.loads((state_dir / "request.json").read_text(encoding="utf-8"))
    assert hashlib.sha256(request["prompt"].encode("utf-8")).hexdigest() == manifest[
        "prompt_sha256"
    ]
    submitted = _submit(
        str(tmp_path),
        {"content": json.dumps(_payload())},
    )
    assert submitted["ok"], submitted.get("error")
    result = submitted["result"]
    ledger = json.loads((state_dir / "ledger.json").read_text(encoding="utf-8"))
    binding = ledger["attempts"][0]["request_binding"]
    assert binding["request_manifest_sha256"] == prepared["request"][
        "request_manifest_sha256"
    ]
    assert binding["opportunity_ids"] == manifest["opportunity_ids"]
    persisted = json.loads((state_dir / "result.json").read_text(encoding="utf-8"))
    assert persisted == result


def test_submit_rejects_tampered_prompt_and_manifest(tmp_path) -> None:
    prepared = _prepare(str(tmp_path))
    assert prepared["ok"], prepared.get("error")
    state_dir = _state_dir(tmp_path, None)
    manifest_path = state_dir / "request_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tampered = json.loads(json.dumps(manifest))
    tampered["opportunities"][0]["opportunity_id"] = "opp_test_9999"
    manifest_path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
    rejected = _submit(
        str(tmp_path),
        {"content": json.dumps(_payload())},
    )
    assert rejected["ok"] is False
    assert "manifest hash mismatch" in rejected["error"]["message"]

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    meta = json.loads((state_dir / "prepare_meta.json").read_text(encoding="utf-8"))
    meta["request_manifest_sha256"] = hashlib.sha256(
        manifest_path.read_bytes()
    ).hexdigest()
    (state_dir / "prepare_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False), encoding="utf-8"
    )
    request_path = state_dir / "request.json"
    request = json.loads(request_path.read_text(encoding="utf-8"))
    request["prompt"] = request["prompt"].replace(
        manifest["opportunity_ids"][0], manifest["opportunity_ids"][0] + "_x", 1
    )
    request_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
    rejected = _submit(
        str(tmp_path),
        {"content": json.dumps(_payload())},
    )
    assert rejected["ok"] is False
    assert "manifest prompt hash" in rejected["error"]["message"]


def test_acceptance_rejects_missing_duplicated_and_misassociated_opportunity_ids(
    tmp_path: Path,
) -> None:
    prepared = _prepare(str(tmp_path))
    assert prepared["ok"], prepared.get("error")
    state_dir = _state_dir(tmp_path, None)
    manifest = json.loads((state_dir / "request_manifest.json").read_text(encoding="utf-8"))
    request = json.loads((state_dir / "request.json").read_text(encoding="utf-8"))

    duplicate_request = json.loads(json.dumps(request))
    duplicate_request["opportunity_ids"] = list(request["opportunity_ids"]) + [
        request["opportunity_ids"][0]
    ]
    with pytest.raises(workflow.ResumeWorkflowError, match="exactly four unique"):
        workflow._validate_request_manifest(manifest, duplicate_request)

    missing_request = json.loads(json.dumps(request))
    missing_request["opportunity_ids"] = request["opportunity_ids"][1:]
    with pytest.raises(workflow.ResumeWorkflowError, match="exactly four unique"):
        workflow._validate_request_manifest(manifest, missing_request)

    misassociated = json.loads(json.dumps(manifest))
    misassociated["opportunities"][0], misassociated["opportunities"][1] = (
        misassociated["opportunities"][1],
        misassociated["opportunities"][0],
    )
    with pytest.raises(workflow.ResumeWorkflowError, match="altered, or misordered"):
        workflow._validate_request_manifest(misassociated, request)

    altered_request = json.loads(json.dumps(request))
    altered_request["opportunity_ids"][0] = "opp_test_9999"
    with pytest.raises(workflow.ResumeWorkflowError, match="manifest opportunity IDs"):
        workflow._validate_request_manifest(manifest, altered_request)

    duplicate_context = json.loads(json.dumps(manifest))
    duplicate_context["model_context"]["opportunities"][3]["opportunity_id"] = (
        duplicate_context["model_context"]["opportunities"][0]["opportunity_id"]
    )
    with pytest.raises(workflow.ResumeWorkflowError, match="missing, duplicated, or out of order"):
        workflow._validate_request_manifest(duplicate_context, request)

    missing_evidence = json.loads(json.dumps(manifest))
    missing_evidence["opportunities"][0]["job_evidence_ids"] = []
    with pytest.raises(
        workflow.ResumeWorkflowError, match="no associated job-description evidence"
    ):
        workflow._validate_request_manifest(missing_evidence, request)
