"""Commit 5: plugin/CLI assessment contracts and base 22/20 reporting widths."""

from __future__ import annotations

import json

from plugins.hermes import tools
from scripts import jobquest_cli
from scripts.jobquest_sheets import (
    RUN_HEADERS,
    TRACKER_HEADERS,
    build_new_row,
    build_run_row,
)


class FakeState:
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def get(self, key: str, default: object = None) -> object:
        return self.values.get(key, default)

    def set(self, key: str, value: object) -> None:
        self.values[key] = value


def _cli_success(result: dict) -> dict:
    return {"ok": True, "result": result}


def _request(operation: str, payload: dict) -> dict:
    return {
        "version": 1,
        "request_id": "commit5-cli-request",
        "operation": operation,
        "payload": payload,
    }


def test_plugin_prepare_assessment_dispatches_full_context(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_run_cli(operation: str, payload: dict) -> dict:
        calls.append((operation, payload))
        return _cli_success(
            {
                "ok": True,
                "scope": {"opportunity_ids": ["opp-1"]},
                "counts": {"total_work_items": 1},
            }
        )

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)
    handlers = tools.build_handlers(FakeState())
    payload = {
        "run_id": "plugin-prepare",
        "raw_listings": [],
        "candidate": {"schema_version": 1},
        "preferences": {},
        "manifest": "references/manifest.yaml",
    }

    response = json.loads(
        handlers["jobquest_prepare_assessment"](payload)
    )

    assert response["ok"] is True
    assert response["operation"] == "jobquest_prepare_assessment"
    assert response["counts"]["total_work_items"] == 1
    assert response["scope"]["opportunity_ids"] == ["opp-1"]
    assert calls == [("assessment.prepare", payload)]


def test_plugin_prepare_assessment_requires_full_context_before_cli(
    monkeypatch,
) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_run_cli(operation: str, payload: dict) -> dict:
        calls.append((operation, payload))
        return _cli_success({})

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)
    handlers = tools.build_handlers(FakeState())

    response = json.loads(
        handlers["jobquest_prepare_assessment"]({"run_id": "missing-context"})
    )

    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_ARGUMENT"
    assert "raw_listings" in response["error"]["message"]
    assert "candidate" in response["error"]["message"]
    assert "preferences" in response["error"]["message"]
    assert "manifest" in response["error"]["message"]
    assert calls == []


def test_cli_prepare_and_submit_dispatch_to_workflow(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_prepare(payload: dict) -> dict:
        calls.append(("prepare", payload))
        return {"ok": True, "status": "Partial"}

    def fake_submit(payload: dict) -> dict:
        calls.append(("submit", payload))
        return {"ok": True, "status": "ReadyToFinalize"}

    monkeypatch.setattr(
        jobquest_cli.assessment_workflow,
        "prepare_assessment",
        fake_prepare,
    )
    monkeypatch.setattr(
        jobquest_cli.assessment_workflow,
        "submit_assessment",
        fake_submit,
    )

    prepare_payload = {
        "run_id": "cli-prepare",
        "raw_listings": [],
        "candidate": {"schema_version": 1},
        "preferences": {},
        "manifest": "references/manifest.yaml",
    }
    submit_payload = {
        "run_id": "cli-submit",
        "raw_listings": [],
        "submissions": [{"opportunity_id": "opp-1"}],
        "candidate": {"schema_version": 1},
        "preferences": {},
        "manifest": "references/manifest.yaml",
    }

    prepare_response, prepare_code = jobquest_cli.handle_request(
        _request("assessment.prepare", prepare_payload)
    )
    submit_response, submit_code = jobquest_cli.handle_request(
        _request("assessment.submit", submit_payload)
    )

    assert prepare_code == jobquest_cli.EXIT_SUCCESS
    assert submit_code == jobquest_cli.EXIT_SUCCESS
    assert prepare_response["ok"] is True
    assert submit_response["ok"] is True
    assert calls == [("prepare", prepare_payload), ("submit", submit_payload)]


def test_base_tracker_is_22_columns_and_run_history_is_20() -> None:
    assert len(TRACKER_HEADERS) == 22
    assert len(RUN_HEADERS) == 20

    tracker_row = build_new_row(
        {
            "job_url": "https://example.com/jobs/reporting-1",
            "job_title": "Reporting Engineer",
            "company": "Reporting Co",
            "suitability": "Good potential",
            "confidence": "High",
            "url_verification_status": "Verified",
        }
    )
    assert len(tracker_row) == 22
    assert tracker_row[10] == "https://example.com/jobs/reporting-1"

    scoped_row = build_run_row(
        {
            "run_id": "reporting-scoped",
            "assessment_scope": True,
            "run_status": "Completed",
            "run_summary": "reporting must not promote an assessment scope",
        }
    )
    assert len(scoped_row) == 20
    assert scoped_row[2] == "Partial"

    unscoped_row = build_run_row(
        {"run_id": "reporting-unscoped", "run_status": "Completed"}
    )
    assert len(unscoped_row) == 20
    assert unscoped_row[2] == "Completed"