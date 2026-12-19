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

from scripts.assessment_workflow import prepare_assessment, submit_assessment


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


def test_prepare_returns_deterministic_final_work_item() -> None:
    _, opportunity_id, prepared = _prepare_one()
    stages = [item["stage"] for item in prepared["work_items"]]
    assert stages == ["L2"]
    assert prepared["work_items"][0]["opportunity_id"] == opportunity_id
    assert prepared["work_items"][0]["logical_call_id"] == (
        f"l2:{opportunity_id}:policy"
    )
    assert prepared["work_items"][0]["correction_bound"] == 1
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
    assert final["status"] == "Completed"
    assert final["work_items"] == []
    assert final["coverage"]["missing_l2_for_passed"] == []
    assert final["coverage"]["retain_missing_final_evaluation"] == []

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
    assert corrected["status"] == "Completed"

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
    assert first["ok"] and first["status"] == "Completed"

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
    assert replay["ok"] and replay["status"] == "Completed"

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