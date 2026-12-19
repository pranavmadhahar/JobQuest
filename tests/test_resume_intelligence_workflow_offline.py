"""Offline tests for Hermes-supplied Resume Intelligence prepare/submit."""

from __future__ import annotations

import json
from typing import Any

from scripts import resume_intelligence_core as core
from scripts import resume_intelligence_workflow as workflow
from tests.test_resume_intelligence_core_offline import (
    JOBS,
    RESUME,
    _payload,
    CANDIDATE,
)


def _prepare(data_dir: str, *, run_id: str = "resume-workflow-test") -> dict[str, Any]:
    return workflow.prepare_resume_intelligence(
        {
            "run_id": run_id,
            "candidate": CANDIDATE,
            "preferences": {},
            "resume_text": RESUME,
            "opportunities": JOBS,
            "level": 1,
            "data_dir": data_dir,
        }
    )


def _submit(
    data_dir: str,
    completion: dict[str, str] | str,
    *,
    correction_attempt: int = 0,
    run_id: str = "resume-workflow-test",
) -> dict[str, Any]:
    return workflow.submit_resume_intelligence(
        {
            "run_id": run_id,
            "completion": completion,
            "correction_attempt": correction_attempt,
            "data_dir": data_dir,
        }
    )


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
    assert _submit(
        str(tmp_path),
        {"content": "still invalid"},
        correction_attempt=1,
    )["ok"] is False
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