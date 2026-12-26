"""Offline regression tests for Resume Intelligence audit hashes and recovery.

These tests exercise the canonical hash contract without a model: native JSON
objects and serialized JSON must hash identically, malformed/ambiguous content
must consume the correction bound, altered audit artifacts must fail lineage
preparation, and a fresh lineage-linked execution must persist and return a
result through the existing workflow.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from scripts import resume_intelligence_audit as audit
from scripts import resume_intelligence_core as core
from scripts import resume_intelligence_workflow as workflow
from tests.test_resume_intelligence_core_offline import (
    FOUR_JOBS,
    JOBS,
    RESUME,
    CANDIDATE,
    _payload,
    _recommendation,
    _claim,
    _eid,
    _FakeModel,
)


def _prepare(
    data_dir: Path,
    run_id: str,
    *,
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
    run_id: str,
    completion: dict[str, Any] | str,
    *,
    correction_attempt: int = 0,
    execution_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run_id": run_id,
        "completion": completion,
        "correction_attempt": correction_attempt,
        "data_dir": str(data_dir),
    }
    if execution_id is not None:
        payload["execution_id"] = execution_id
    return workflow.submit_resume_intelligence(payload)


def _ledger(
    data_dir: Path, run_id: str, execution_id: str | None = None
) -> dict[str, Any]:
    state = data_dir / "resume_intelligence" / run_id
    if execution_id is not None:
        state = state / "executions" / execution_id
    return json.loads((state / "ledger.json").read_text(encoding="utf-8"))


def _write_audit_artifact(
    data_dir: Path,
    relative_path: str,
    completion: dict[str, Any],
) -> dict[str, Any]:
    path = data_dir / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(completion), encoding="utf-8")
    return {
        "path": relative_path,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def _lineage(
    run_id: str,
    artifacts: list[dict[str, Any]],
    *,
    execution_id: str | None = None,
) -> dict[str, Any]:
    return {"run_id": run_id, "execution_id": execution_id, "audit_artifacts": artifacts}


def _exhausted_base(
    data_dir: Path,
    run_id: str,
    completions: tuple[dict[str, Any], dict[str, Any]],
) -> None:
    assert _prepare(data_dir, run_id)["ok"]
    first = _submit(data_dir, run_id, completions[0])
    assert first["ok"] is False
    assert first["error"]["code"] == "INVALID_OUTPUT"
    second = _submit(
        data_dir,
        run_id,
        completions[1],
        correction_attempt=1,
    )
    assert second["ok"] is False
    assert second["error"]["code"] == "CORRECTION_EXHAUSTED"
    ledger = _ledger(data_dir, run_id)
    assert [item["status"] for item in ledger["attempts"]] == [
        "INVALID_OUTPUT",
        "INVALID_OUTPUT",
    ]


def test_native_and_serialized_content_share_canonical_hash_and_result(
    tmp_path: Path,
) -> None:
    base_run = "audit-native-vs-string-base"
    _exhausted_base(
        tmp_path,
        base_run,
        ({"content": "not json"}, {"content": "still invalid"}),
    )
    artifacts: list[dict[str, Any]] = []
    for attempt, content in enumerate(("not json", "still invalid"), 1):
        artifacts.append(
            _write_audit_artifact(
                tmp_path,
                f"audit/base-{attempt}.json",
                {"content": content},
            ) | {"ledger_attempt": attempt}
        )
    lineage = _lineage(base_run, artifacts)

    child_a = "recovery-native"
    child_b = "recovery-string"
    prepared_a = _prepare(
        tmp_path, "audit-native-vs-string-a", execution_id=child_a, supersedes_execution=lineage
    )
    prepared_b = _prepare(
        tmp_path, "audit-native-vs-string-b", execution_id=child_b, supersedes_execution=lineage
    )
    assert prepared_a["ok"], prepared_a.get("error")
    assert prepared_b["ok"], prepared_b.get("error")

    native = {"content": _payload()}
    serialized = {
        "content": json.dumps(
            _payload(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
    }
    result_a = _submit(
        tmp_path, "audit-native-vs-string-a", native, execution_id=child_a
    )
    result_b = _submit(
        tmp_path, "audit-native-vs-string-b", serialized, execution_id=child_b
    )
    assert result_a["ok"], result_a.get("error")
    assert result_b["ok"], result_b.get("error")
    assert {
        key: value for key, value in result_a["result"].items() if key != "execution"
    } == {key: value for key, value in result_b["result"].items() if key != "execution"}

    hash_a = _ledger(tmp_path, "audit-native-vs-string-a", child_a)["attempts"][-1][
        "completion_hash"
    ]
    hash_b = _ledger(tmp_path, "audit-native-vs-string-b", child_b)["attempts"][-1][
        "completion_hash"
    ]
    assert hash_a == hash_b
    assert hash_a == audit.completion_sha256(native)
    assert hash_a == audit.completion_sha256(serialized)
    idempotent = _submit(
        tmp_path,
        "audit-native-vs-string-a",
        serialized,
        execution_id=child_a,
    )
    assert idempotent["ok"]
    assert idempotent["reused"] is True
    assert idempotent["result"]["execution"]["completion_hash"] == hash_a
    assert idempotent["result"]["execution"]["completion_canonicalization"] == "v2"
    for run_id, execution_id in (
        ("audit-native-vs-string-a", child_a),
        ("audit-native-vs-string-b", child_b),
    ):
        entry = _ledger(tmp_path, run_id, execution_id)["attempts"][-1]
        assert entry["canonicalization"] == audit.CANONICALIZATION_VERSION


def test_legacy_object_ledger_accepts_serialized_audit_artifact(tmp_path: Path) -> None:
    """The reported mismatch: ledger hashed a native object, artifact was a string."""

    base_run = "audit-object-to-string-base"
    assert _prepare(tmp_path, base_run)["ok"]
    object_one = {"content": {"unexpected": True}}
    object_two = {"content": {"also": "invalid"}}
    assert _submit(tmp_path, base_run, object_one)["ok"] is False
    assert (
        _submit(
            tmp_path,
            base_run,
            object_two,
            correction_attempt=1,
        )["ok"]
        is False
    )
    ledger = _ledger(tmp_path, base_run)
    assert ledger["attempts"][0]["completion_hash"] == audit.completion_sha256(
        object_one, version=audit.LEGACY_CANONICALIZATION_VERSION
    )

    serialized_one = {
        "content": json.dumps(
            object_one["content"],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    }
    artifacts = [
        _write_audit_artifact(tmp_path, "audit/object-one.json", serialized_one)
        | {"ledger_attempt": 1},
        _write_audit_artifact(tmp_path, "audit/object-two.json", object_two)
        | {"ledger_attempt": 2},
    ]
    prepared = _prepare(
        tmp_path,
        "audit-object-to-string-child",
        execution_id="recovery-object-string",
        supersedes_execution=_lineage(base_run, artifacts),
    )
    assert prepared["ok"], prepared.get("error")
    assert prepared["supersedes_execution"]["audit_artifacts"][0]["ledger_attempt"] == 1


def test_altered_audit_artifact_is_rejected_when_file_hash_is_updated(
    tmp_path: Path,
) -> None:
    base_run = "audit-altered-artifact-base"
    _exhausted_base(
        tmp_path,
        base_run,
        ({"content": "not json"}, {"content": "still invalid"}),
    )
    artifacts = [
        _write_audit_artifact(tmp_path, "audit/one.json", {"content": "not json altered"})
        | {"ledger_attempt": 1},
        _write_audit_artifact(tmp_path, "audit/two.json", {"content": "still invalid"})
        | {"ledger_attempt": 2},
    ]
    prepared = _prepare(
        tmp_path,
        "audit-altered-artifact-child",
        execution_id="recovery-altered",
        supersedes_execution=_lineage(base_run, artifacts),
    )
    assert prepared["ok"] is False
    assert "audit completion does not match ledger attempt 1" in prepared["error"][
        "message"
    ]


def test_malformed_and_duplicate_json_consume_correction_bound(tmp_path: Path) -> None:
    run_id = "audit-malformed-bound"
    assert _prepare(tmp_path, run_id)["ok"]

    malformed = {"content": "{not json"}
    first = _submit(tmp_path, run_id, malformed)
    assert first["ok"] is False
    assert first["error"]["code"] == "INVALID_OUTPUT"
    assert first["error"]["correction_required"] is True
    ledger = _ledger(tmp_path, run_id)
    assert len(ledger["attempts"]) == 1
    assert ledger["attempts"][0]["canonicalization"] == audit.INVALID_OUTPUT_CANONICALIZATION_VERSION
    assert ledger["attempts"][0]["completion_hash"] == audit.invalid_completion_sha256(malformed)

    duplicate = (
        '{"schema_version":"x","schema_version":"y",'
        '"recommendations":[],"ats":{}}'
    )
    second = _submit(tmp_path, run_id, {"content": duplicate}, correction_attempt=1)
    assert second["ok"] is False
    assert second["error"]["code"] == "CORRECTION_EXHAUSTED"
    ledger = _ledger(tmp_path, run_id)
    assert len(ledger["attempts"]) == 2
    assert "duplicate JSON key" in ledger["attempts"][1]["error"]


def test_native_and_serialized_resubmission_is_reused(tmp_path: Path) -> None:
    run_id = "audit-idempotent-native-string"
    assert _prepare(tmp_path, run_id)["ok"]
    native = {"content": _payload()}
    first = _submit(tmp_path, run_id, native)
    assert first["ok"], first.get("error")
    serialized = {
        "content": json.dumps(
            _payload(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
    }
    second = _submit(tmp_path, run_id, serialized)
    assert second["ok"] is True
    assert second["reused"] is True
    assert second["result"] == first["result"]
    ledger = _ledger(tmp_path, run_id)
    assert len(ledger["attempts"]) == 1
    assert ledger["attempts"][0]["canonicalization"] == audit.CANONICALIZATION_VERSION
    assert ledger["attempts"][0]["completion_hash"] == audit.completion_sha256(native)


def test_supported_and_unsupported_fields_are_enforced(tmp_path: Path) -> None:
    run_id = "audit-unsupported-fields"
    assert _prepare(tmp_path, run_id)["ok"]

    bad_finding = json.loads(json.dumps(_payload()))
    bad_finding["ats"]["findings"][0]["document_inspection"] = {
        "input_format": "PLAIN_TEXT",
        "inspected": True,
        "parser_tested": False,
        "structure_metadata": {},
        "limitations": "Document inspection only; no ATS parser was run.",
    }
    invalid = _submit(tmp_path, run_id, {"content": bad_finding})
    assert invalid["ok"] is False
    assert invalid["error"]["code"] == "INVALID_OUTPUT"
    assert "unknown keys" in invalid["error"]["message"]
    assert "document_inspection" in invalid["error"]["message"]

    extra_top_level = {**_payload(), "unexpected_top_level": True}
    assert _prepare(tmp_path, "audit-unsupported-fields-extra")["ok"]
    invalid_extra = _submit(
        tmp_path, "audit-unsupported-fields-extra", {"content": extra_top_level}
    )
    assert invalid_extra["ok"] is False
    assert invalid_extra["error"]["code"] == "INVALID_OUTPUT"
    assert "exactly schema_version, recommendations, and ats" in invalid_extra[
        "error"
    ]["message"]


def test_previous_executions_cannot_be_overwritten(tmp_path: Path) -> None:
    base_run = "audit-no-overwrite-base"
    _exhausted_base(
        tmp_path,
        base_run,
        ({"content": "not json"}, {"content": "still invalid"}),
    )
    artifacts = [
        _write_audit_artifact(tmp_path, "audit/one.json", {"content": "not json"})
        | {"ledger_attempt": 1},
        _write_audit_artifact(tmp_path, "audit/two.json", {"content": "still invalid"})
        | {"ledger_attempt": 2},
    ]
    lineage = _lineage(base_run, artifacts)
    child_run = "audit-no-overwrite-child"
    assert _prepare(
        tmp_path,
        child_run,
        execution_id="recovery-01",
        supersedes_execution=lineage,
    )["ok"]
    assert _submit(
        tmp_path,
        child_run,
        {"content": _payload()},
        execution_id="recovery-01",
    )["ok"]

    again = _prepare(
        tmp_path,
        child_run,
        execution_id="recovery-01",
        supersedes_execution=lineage,
    )
    assert again["ok"] is False
    assert "refusing to overwrite an existing" in again["error"]["message"]

    # A succeeded execution is not a valid correction-bound parent.
    grand = _prepare(
        tmp_path,
        child_run,
        execution_id="recovery-02",
        supersedes_execution=_lineage(
            child_run,
            [
                _write_audit_artifact(tmp_path, "audit/child.json", {"content": "x"})
                | {"ledger_attempt": 1}
            ],
            execution_id="recovery-01",
        ),
    )
    assert grand["ok"] is False
    assert "does not prove correction exhaustion" in grand["error"]["message"]


def test_transferable_strength_rejects_training_only_evidence() -> None:
    resume_with_training = RESUME + "\nTraining\nAWS Certified Cloud Practitioner (2024)\n"
    evidence = core.build_evidence(CANDIDATE, resume_with_training, JOBS)
    training = [
        record
        for record in evidence
        if record.experience_context == "TRAINING"
        and record.source_type in core.CANDIDATE_EVIDENCE_SOURCES
    ]
    assert training, "fixture must contain candidate training evidence"
    record = training[0]
    recommendation = _recommendation(
        recommendation_id="ri-training-only",
        category="TRANSFERABLE_STRENGTHS",
        priority="MEDIUM",
        evidence_ids=[record.evidence_id],
        issue_or_opportunity="TRANSFERABLE_STRENGTH",
        claims=[_claim("c-training", record.claim_or_capability, [record.evidence_id])],
        suggested_wording=record.claim_or_capability,
        target_roles_or_specialisations=["Data Engineer"],
        rationale="EVIDENCE_DOCUMENTED",
        established_vs_inference="ESTABLISHED",
        candidate_confirmation_required=False,
    )

    with pytest.raises(
        core.AnalysisValidationError,
        match="unsupported candidate contexts",
    ):
        core.run_analysis(
            candidate=CANDIDATE,
            resume_text=resume_with_training,
            opportunities=JOBS,
            model=_FakeModel(_payload(recommendation)),
        )


def test_transferable_strength_rejects_mixed_training_and_project_evidence() -> None:
    resume_with_training = RESUME + "\nTraining\nAWS Certified Cloud Practitioner (2024)\n"
    evidence = core.build_evidence(CANDIDATE, resume_with_training, JOBS)
    training_id = _eid(evidence, source_type="RESUME", contains="AWS Certified")
    project_id = _eid(evidence, source_type="RESUME", contains="Built a Python/SQL dashboard")
    training_record = next(item for item in evidence if item.evidence_id == training_id)
    project_record = next(item for item in evidence if item.evidence_id == project_id)
    recommendation = _recommendation(
        recommendation_id="ri-mixed-training-project",
        category="TRANSFERABLE_STRENGTHS",
        priority="MEDIUM",
        evidence_ids=[training_id, project_id],
        issue_or_opportunity="TRANSFERABLE_STRENGTH",
        claims=[
            _claim("c-training", training_record.claim_or_capability, [training_id]),
            _claim("c-project", project_record.claim_or_capability, [project_id]),
        ],
        suggested_wording=project_record.claim_or_capability,
        target_roles_or_specialisations=["Data Engineer"],
        rationale="EVIDENCE_DOCUMENTED",
        established_vs_inference="ESTABLISHED",
        candidate_confirmation_required=False,
    )

    with pytest.raises(core.AnalysisValidationError, match="unsupported candidate contexts"):
        core.run_analysis(
            candidate=CANDIDATE,
            resume_text=resume_with_training,
            opportunities=JOBS,
            model=_FakeModel(_payload(recommendation)),
        )


def test_entrepreneurship_is_distinct_and_can_support_transferability() -> None:
    candidate = json.loads(json.dumps(CANDIDATE))
    history = candidate["candidate"]["background"]["professional_history"]
    history[0]["role"] = "Founder / Business Owner"
    evidence = core.build_evidence(candidate, RESUME, JOBS)
    entrepreneur_record = next(
        record
        for record in evidence
        if record.source_type == "CANDIDATE_PROFILE"
        and record.source_reference.endswith("background.professional_history")
    )
    assert entrepreneur_record.experience_context == "ENTREPRENEURSHIP"
    assert entrepreneur_record.claim_or_capability.startswith("Entrepreneurship:")

    recommendation = _recommendation(
        recommendation_id="ri-entrepreneurship-transfer",
        category="TRANSFERABLE_STRENGTHS",
        priority="MEDIUM",
        evidence_ids=[entrepreneur_record.evidence_id],
        issue_or_opportunity="TRANSFERABLE_STRENGTH",
        claims=[
            _claim("c-entrepreneurship", entrepreneur_record.claim_or_capability, [entrepreneur_record.evidence_id])
        ],
        suggested_wording=entrepreneur_record.claim_or_capability,
        target_roles_or_specialisations=["Data Engineer"],
        rationale="EVIDENCE_DOCUMENTED",
        established_vs_inference="ESTABLISHED",
        candidate_confirmation_required=False,
    )
    result = core.run_analysis(
        candidate=candidate,
        resume_text=RESUME,
        opportunities=JOBS,
        model=_FakeModel(_payload(recommendation)),
    )
    assert result.recommendations[0].category == "TRANSFERABLE_STRENGTHS"
    assert entrepreneur_record.experience_context != "EMPLOYMENT"


def test_mixed_recommendation_requires_confirmation_and_names_the_recommendation() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    project = _eid(
        evidence,
        source_type="CANDIDATE_PROFILE",
        contains="Stakeholder communication",
    )
    record = next(item for item in evidence if item.evidence_id == project)
    recommendation = _recommendation(
        recommendation_id="ri-mixed-no-confirmation",
        category="UNDERREPRESENTED_EXPERIENCE",
        priority="MEDIUM",
        evidence_ids=[project],
        issue_or_opportunity="UNDERREPRESENTED_EVIDENCE",
        claims=[_claim("c-mixed", record.claim_or_capability, [project])],
        suggested_wording=record.claim_or_capability,
        target_roles_or_specialisations=["Data Engineer"],
        rationale="EVIDENCE_DOCUMENTED",
        established_vs_inference="MIXED",
        candidate_confirmation_required=False,
    )

    with pytest.raises(core.AnalysisValidationError, match="ri-mixed-no-confirmation"):
        core.run_analysis(
            candidate=CANDIDATE,
            resume_text=RESUME,
            opportunities=JOBS,
            model=_FakeModel(_payload(recommendation)),
        )


def test_canonical_hash_contract_nested_arrays_unicode_and_key_order() -> None:
    native = {
        "content": {
            "z": 1,
            "a": {"y": [1, 2, {"m": "é"}], "n": None},
            "b": [3, 2, 1],
        }
    }
    reordered = {
        "content": {
            "b": [3, 2, 1],
            "a": {"n": None, "y": [1, 2, {"m": "é"}]},
            "z": 1,
        }
    }
    assert audit.completion_sha256(native) == audit.completion_sha256(reordered)

    escaped = {"content": json.dumps({"x": "é"}, ensure_ascii=True)}
    literal = {"content": {"x": "é"}}
    assert audit.completion_sha256(escaped) == audit.completion_sha256(literal)
    canonical = audit.canonical_json_dumps({"x": "é"})
    assert "é" in canonical
    assert "\\u00e9" not in canonical


def test_canonical_hash_rejects_malformed_duplicate_and_non_finite_json() -> None:
    for text in (
        "{not json",
        '{"a": 1, "a": 2}',
        '{"a": NaN}',
        '{"a": Infinity}',
    ):
        with pytest.raises(audit.CompletionCanonicalizationError):
            audit.strict_json_loads(text)
        with pytest.raises(audit.CompletionCanonicalizationError):
            audit.completion_sha256({"content": text})

    with pytest.raises(audit.CompletionCanonicalizationError):
        audit.canonical_json_dumps({"invalid": chr(0xD800)})
    with pytest.raises(audit.CompletionCanonicalizationError):
        audit.canonical_json_dumps({1: "non-string key"})
    with pytest.raises(audit.CompletionCanonicalizationError):
        audit.canonical_json_dumps({1, 2})


def test_altered_content_changes_canonical_hash() -> None:
    base = {"content": _payload()}
    altered_recommendations = {
        **_payload(),
        "recommendations": [_payload()["recommendations"][0] if _payload()["recommendations"] else {}],
    }
    assert audit.completion_sha256(base) != audit.completion_sha256(
        {"content": altered_recommendations}
    )
    altered_text = json.loads(json.dumps(base))
    altered_text["content"]["schema_version"] = "changed"
    assert audit.completion_sha256(base) != audit.completion_sha256(altered_text)