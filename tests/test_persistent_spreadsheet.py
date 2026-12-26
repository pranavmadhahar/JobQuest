#!/usr/bin/env python3
"""Tests for the persistent-spreadsheet lifecycle rules.

These tests use function-based pytest tests, mocked Sheets services, and
temporary configs. They do not create a spreadsheet or write to the real
JobQuest Tracker.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import jobquest_sheets as js  # noqa: E402


# ---------------------------------------------------------------------------
# Function-based fake Google Sheets API
# ---------------------------------------------------------------------------

def test_completion_ledger_keeps_base_sheet_schemas_unchanged():
    assert len(js.TRACKER_HEADERS) == 22
    assert len(js.RUN_HEADERS) == 20
    assert js.build_run_row(
        {"run_id": "scoped", "assessment_scope": True, "run_status": "Completed"}
    )[2] == "Partial"


def fake_request(payload):
    return SimpleNamespace(execute=lambda: payload)


def fake_response(status=404, reason="Not Found"):
    return SimpleNamespace(
        status=status,
        status_code=status,
        reason=reason,
        content=b"{}",
        read=lambda: b"{}",
    )


class FakeAPIError(RuntimeError):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(f"HTTP {status} {reason}")
        self.resp = fake_response(status, reason)


def fake_api_error(status=404, reason="Not Found"):
    return FakeAPIError(status, reason)


def fake_spreadsheets(
    metadata=None,
    metadata_error=None,
    create_result=None,
):
    state = {
        "metadata": metadata or {},
        "metadata_error": metadata_error,
        "create_result": create_result or {
            "spreadsheetId": "created-test-id"
        },
        "create_calls": 0,
        "batch_updates": 0,
        "last_create_body": None,
        "last_batch_body": None,
    }

    def get(spreadsheetId=None, fields=None):
        if state["metadata_error"]:
            raise state["metadata_error"]
        return fake_request(state["metadata"])

    def create(body=None):
        state["create_calls"] += 1
        state["last_create_body"] = body
        return fake_request(state["create_result"])

    def batch_update(spreadsheetId=None, body=None):
        state["batch_updates"] += 1
        state["last_batch_body"] = body
        return fake_request({})

    api = SimpleNamespace(
        get=get,
        create=create,
        batchUpdate=batch_update,
    )

    return api, state


def fake_service(**kwargs):
    spreadsheets, state = fake_spreadsheets(**kwargs)

    service = SimpleNamespace(
        spreadsheets=lambda: spreadsheets,
        create_calls=0,
    )

    return service, state


# ---------------------------------------------------------------------------
# Shared test helpers
# ---------------------------------------------------------------------------

def write_sheets_config(path, spreadsheet_id=None):
    if spreadsheet_id is None:
        spreadsheet_id = "1" + "0" * 43

    path.write_text(
        json.dumps(
            {
                "google_sheets": {
                    "spreadsheet_id": spreadsheet_id,
                    "tracker_sheet": "Tracker",
                    "run_history_sheet": "Run History",
                }
            }
        ),
        encoding="utf-8",
    )

    return path


def make_normal_command_args(config, **overrides):
    values = {
        "config": str(config),
        "spreadsheet_id": None,
        "tracker_sheet": None,
        "run_history_sheet": None,
        "allow_spreadsheet_override": True,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


# ---------------------------------------------------------------------------
# Config loading tests
# ---------------------------------------------------------------------------

def test_missing_id_is_rejected(tmp_path):
    path = tmp_path / "sheets.json"
    path.write_text(
        json.dumps({"google_sheets": {"spreadsheet_id": ""}}),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError) as exc_info:
        js.load_config(path)

    message = str(exc_info.value)
    assert "spreadsheet_id is not set" in message
    assert "never create a replacement" in message


def test_placeholder_or_invalid_id_is_rejected(tmp_path):
    path = tmp_path / "sheets.json"
    path.write_text(
        json.dumps(
            {"google_sheets": {"spreadsheet_id": "not-a-valid-id"}}
        ),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError) as exc_info:
        js.load_config(path)

    message = str(exc_info.value)
    assert "not a valid Google Sheets file ID" in message
    assert "never create a replacement" in message


def test_valid_config_id_is_returned(tmp_path):
    valid_id = "1" + "0" * 43
    path = tmp_path / "sheets.json"

    path.write_text(
        json.dumps(
            {
                "google_sheets": {
                    "spreadsheet_id": valid_id,
                    "tracker_sheet": "Tracker",
                    "run_history_sheet": "Run History",
                }
            }
        ),
        encoding="utf-8",
    )

    assert js.load_config(path) == (
        valid_id,
        "Tracker",
        "Run History",
    )


def test_real_local_config_is_used_for_normal_runs():
    repo = Path(__file__).resolve().parents[1]
    config_path = repo / "config/local/sheets.json"

    if not config_path.exists():
        pytest.skip("real local config not present")

    config = json.loads(config_path.read_text(encoding="utf-8"))

    assert js.load_config() == (
        config["google_sheets"]["spreadsheet_id"],
        config["google_sheets"]["tracker_sheet"],
        config["google_sheets"]["run_history_sheet"],
    )


# ---------------------------------------------------------------------------
# Normal override guard tests
# ---------------------------------------------------------------------------

def test_rejects_override_without_flag():
    args = argparse.Namespace(
        spreadsheet_id="1" + "0" * 43,
        tracker_sheet=None,
        run_history_sheet=None,
        allow_spreadsheet_override=False,
    )

    with pytest.raises(RuntimeError) as exc_info:
        js.enforce_normal_overrides(args)

    message = str(exc_info.value)
    assert "refusing to override" in message
    assert "config/local/sheets.json" in message


def test_accepts_explicit_override_flag():
    args = argparse.Namespace(
        spreadsheet_id="1" + "0" * 43,
        tracker_sheet=None,
        run_history_sheet=None,
        allow_spreadsheet_override=True,
    )

    js.enforce_normal_overrides(args)


def test_rejects_non_default_config(tmp_path):
    path = tmp_path / "other.json"
    path.write_text("{}", encoding="utf-8")

    args = argparse.Namespace(
        config=str(path),
        spreadsheet_id=None,
        tracker_sheet=None,
        run_history_sheet=None,
        allow_spreadsheet_override=False,
    )

    with pytest.raises(RuntimeError) as exc_info:
        js.enforce_normal_overrides(args)

    assert "non-default configuration" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Spreadsheet creation guard tests
# ---------------------------------------------------------------------------

def test_create_requires_confirmation_before_service_call(monkeypatch):
    args = argparse.Namespace(
        title="Should Not Be Created",
        tracker_sheet="Tracker",
        run_history_sheet="Run History",
        confirm_create_new_spreadsheet=False,
    )

    def fail_if_called():
        raise AssertionError(
            "create must not touch the service without confirmation"
        )

    monkeypatch.setattr(js, "get_service", fail_if_called)

    with pytest.raises(RuntimeError) as exc_info:
        js.cmd_create(args)

    assert "refusing to create" in str(exc_info.value)


def test_create_flow_uses_create_and_does_not_touch_existing_spreadsheet(
    monkeypatch,
    capsys,
):
    service, state = fake_service(
        create_result={"spreadsheetId": "created-test-id"}
    )

    args = argparse.Namespace(
        title="JobQuest Tracker Sync Test",
        tracker_sheet="Tracker",
        run_history_sheet="Run History",
        confirm_create_new_spreadsheet=True,
    )

    monkeypatch.setattr(js, "get_service", lambda: service)
    monkeypatch.setattr(js, "write_values", lambda *a, **k: None)
    monkeypatch.setattr(js, "apply_formatting", lambda *a, **k: None)
    monkeypatch.setattr(js, "verify_structure", lambda *a, **k: None)

    assert js.cmd_create(args) == 0

    output = capsys.readouterr().out

    assert state["create_calls"] == 1
    assert state["last_create_body"] == {
        "properties": {"title": "JobQuest Tracker Sync Test"}
    }
    assert state["batch_updates"] == 1

    batch_body = state["last_batch_body"]
    assert batch_body is not None

    requests = batch_body["requests"]

    assert (
        requests[0]["updateSheetProperties"]["properties"]["title"]
        == "Tracker"
    )
    assert requests[1]["addSheet"]["properties"]["title"] == "Run History"
    assert "created-test-id" in output


# ---------------------------------------------------------------------------
# Inaccessible spreadsheet tests
# ---------------------------------------------------------------------------

def test_verify_reports_missing_spreadsheet_without_creating(
    tmp_path,
    monkeypatch,
):
    service, state = fake_service(
        metadata_error=fake_api_error(404, "Not Found")
    )

    config = write_sheets_config(tmp_path / "sheets.json")

    args = make_normal_command_args(
        config,
        expect_empty=False,
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    with pytest.raises(RuntimeError) as exc_info:
        js.cmd_verify(args)

    message = str(exc_info.value)

    assert "was not found" in message
    assert "refusing to create a replacement" in message
    assert state["create_calls"] == 0


def test_init_does_not_create_when_spreadsheet_missing(
    tmp_path,
    monkeypatch,
):
    service, state = fake_service(
        metadata_error=fake_api_error(404, "Not Found")
    )

    config = write_sheets_config(tmp_path / "sheets.json")

    args = argparse.Namespace(
        config=str(config),
        spreadsheet_id=None,
        tracker_sheet=None,
        run_history_sheet=None,
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    with pytest.raises(RuntimeError):
        js.cmd_init(args)

    assert state["create_calls"] == 0


# ---------------------------------------------------------------------------
# Fake tracker service
# ---------------------------------------------------------------------------

def column_index(letters: str) -> int:
    index = 0

    for char in letters.upper():
        index = index * 26 + (ord(char) - ord("A") + 1)

    return index - 1


def parse_sheet_range(range_text: str):
    sheet_part, cell_part = range_text.split("!", 1)
    sheet = sheet_part.strip().strip("'")

    match = re.fullmatch(
        r"([A-Z]+)(\d+)(?::([A-Z]+)(\d+)?)?",
        cell_part.upper(),
    )

    if not match:
        raise ValueError(f"unsupported fake range: {range_text!r}")

    start_col = column_index(match.group(1))
    start_row = int(match.group(2))
    end_col = (
        column_index(match.group(3))
        if match.group(3)
        else start_col
    )
    end_row = int(match.group(4)) if match.group(4) else None

    return sheet, start_row, start_col, end_col, end_row




def fake_tracker_service(
    tracker_rows=None,
    run_rows=None,
    fail_validation=False,
    run_history_failures=0,
    fail_batch_update=False,
):
    state = {
        "tracker": [list(js.TRACKER_HEADERS)]
        + [list(row) for row in (tracker_rows or [])],
        "run": [list(js.RUN_HEADERS)]
        + [list(row) for row in (run_rows or [])],
        "fail_validation": fail_validation,
        "run_history_failures": run_history_failures,
        "fail_batch_update": fail_batch_update,
        "append_calls": [],
        "update_calls": [],
        "batch_updates": [],
        "create_calls": 0,
        "last_create_body": None,
    }

    def get_rows(sheet):
        return state["tracker"] if sheet == "Tracker" else state["run"]

    def get(spreadsheetId=None, fields=None):
        return fake_request(
            {
                "sheets": [
                    {
                        "properties": {
                            "sheetId": 0,
                            "title": "Tracker",
                            "gridProperties": {"frozenRowCount": 1},
                        }
                    },
                    {
                        "properties": {
                            "sheetId": 1,
                            "title": "Run History",
                            "gridProperties": {"frozenRowCount": 1},
                        }
                    },
                ]
            }
        )

    def batch_update(spreadsheetId=None, body: dict[str, Any] | None = None):
        body = body if isinstance(body, dict) else {}
        state["batch_updates"].append(body)

        if state["fail_batch_update"]:
            raise RuntimeError("batch update failed")

        if state["fail_validation"] and any(
            "repeatCell" in request
            for request in body.get("requests", [])
        ):
            raise fake_api_error(500, "Validation failed")

        return fake_request({})

    def create(body=None):
        state["create_calls"] += 1
        state["last_create_body"] = body
        return fake_request({"spreadsheetId": "created-test-id"})

    def values_get(spreadsheetId=None, range: str = ""):
        sheet, start_row, _, _, end_row = parse_sheet_range(range)
        rows = get_rows(sheet)

        end = (
            len(rows)
            if end_row is None
            else min(end_row, len(rows))
        )

        return fake_request(
            {
                "values": [
                    list(row)
                    for row in rows[start_row - 1:end]
                ]
            }
        )

    def values_update(
        spreadsheetId=None,
        range: str | None = None,
        valueInputOption=None,
        body: dict[str, Any] | None = None,
    ):
        if not isinstance(range, str):
            raise ValueError("range must be a string")
        body = body if isinstance(body, dict) else {}
        sheet, start_row, start_col, end_col, _ = parse_sheet_range(range)
        rows = get_rows(sheet)
        width = end_col - start_col + 1

        for offset, row_values in enumerate(body.get("values", [])):
            row_index = start_row - 1 + offset

            while len(rows) <= row_index:
                rows.append([])

            row = rows[row_index]

            if len(row) < start_col + width:
                row.extend(
                    [""] * (start_col + width - len(row))
                )

            row[start_col:start_col + width] = list(
                row_values[:width]
            )

        state["update_calls"].append((sheet, range, body))
        return fake_request({})

    def values_append(
        spreadsheetId=None,
        range: str | None = None,
        valueInputOption=None,
        insertDataOption=None,
        body: dict[str, Any] | None = None,
    ):
        if not isinstance(range, str):
            raise ValueError("range must be a string")
        body = body if isinstance(body, dict) else {}
        sheet, _, _, _, _ = parse_sheet_range(range)
        rows = get_rows(sheet)

        if (
            sheet == "Run History"
            and state["run_history_failures"] > 0
        ):
            state["run_history_failures"] -= 1
            state["append_calls"].append((sheet, range, body))
            raise fake_api_error(500, "Run History unavailable")

        start_row = len(rows) + 1
        width = 22 if sheet == "Tracker" else 20

        for row_values in body.get("values", []):
            rows.append(
                list(row_values)
                + [""] * max(0, width - len(row_values))
            )

        state["append_calls"].append((sheet, range, body))

        return fake_request(
            {
                "updates": {
                    "updatedRange": (
                        f"'{sheet}'!A{start_row}:V{start_row}"
                    )
                }
            }
        )

    values_api = SimpleNamespace(
        get=values_get,
        update=values_update,
        append=values_append,
    )

    spreadsheets_api = SimpleNamespace(
        get=get,
        values=lambda: values_api,
        batchUpdate=batch_update,
        create=create,
    )

    service = SimpleNamespace(
        spreadsheets=lambda: spreadsheets_api,
    )

    return service, state



# ---------------------------------------------------------------------------
# Tracker row helpers
# ---------------------------------------------------------------------------

TRACKER_COLUMN_INDEX = {
    "job_id": 0,
    "job_title": 1,
    "company": 2,
    "location": 3,
    "work_mode": 4,
    "employment_type": 5,
    "experience_required": 6,
    "key_skills": 7,
    "salary": 8,
    "job_sources": 9,
    "job_url": 10,
    "url_verification_status": 11,
    "date_discovered": 12,
    "suitability": 13,
    "confidence": 14,
    "experience_assessment": 15,
    "match_explanation": 16,
    "key_gaps": 17,
    "company_research": 18,
    "research_sources": 19,
    "application_status": 20,
    "notes": 21,
}


def tracker_row(**overrides):
    row = [""] * 22

    defaults = {
        "job_id": "JOB-1",
        "job_title": "Role",
        "company": "Company",
        "location": "Remote",
        "job_sources": "example.com",
        "job_url": "https://example.com/jobs/JOB-1",
        "url_verification_status": "Verified",
        "date_discovered": "2020-01-01",
        "suitability": "Good potential",
        "confidence": "High",
        "research_sources": "research.example",
        "application_status": "Applied",
        "notes": "note",
    }

    for name, value in defaults.items():
        row[TRACKER_COLUMN_INDEX[name]] = value

    for name, value in overrides.items():
        row[TRACKER_COLUMN_INDEX[name]] = value

    return row


def opportunity(**overrides):
    data = {
        "job_id": "NEW-1",
        "job_title": "New Role",
        "company": "New Co",
        "location": "Remote",
        "work_mode": "Remote",
        "employment_type": "Full-time",
        "experience_required": "N/A",
        "key_skills": "Python",
        "salary": "",
        "job_sources": "example.com",
        "job_url": "https://example.com/jobs/NEW-1",
        "url_verification_status": "Verified",
        "date_discovered": "2026-12-07",
        "suitability": "Good potential",
        "confidence": "High",
        "experience_assessment": "Assessment",
        "match_explanation": "Explanation",
        "key_gaps": "",
        "company_research": "Research",
        "research_sources": "research.example",
    }

    data.update(overrides)
    return data


def run_upsert(service, opportunities, dry_run=False):
    return js.upsert_opportunities(
        service,
        "test-spreadsheet-id",
        "Tracker",
        opportunities,
        dry_run=dry_run,
    )


# ---------------------------------------------------------------------------
# Upsert behavior tests
# ---------------------------------------------------------------------------

def test_appends_new_opportunity():
    service, state = fake_tracker_service()

    summary = run_upsert(service, [opportunity()])

    assert summary["appended"] == 1
    assert summary["updated"] == 0
    assert summary["duplicates_in_run"] == 0
    assert summary["errors"] == []
    assert summary["validation_errors"] == []
    assert len(state["tracker"]) == 2

    row = state["tracker"][1]

    assert row[0] == "NEW-1"
    assert row[10] == "https://example.com/jobs/NEW-1"
    assert row[20] == "Not Reviewed"
    assert row[21] == ""


def test_updates_existing_opportunity_in_place_and_preserves_managed_fields():
    existing = tracker_row(
        job_id="JOB-1",
        job_title="Old Role",
        company="Old Company",
        location="Old Location",
        job_sources="old.example",
        research_sources="old-research.example",
        date_discovered="2020-01-01",
        application_status="Applied",
        notes="keep my note",
    )

    service, state = fake_tracker_service(tracker_rows=[existing])

    summary = run_upsert(
        service,
        [
            opportunity(
                job_id="JOB-1",
                job_title="New Role",
                company="New Company",
                location="New Location",
                job_sources="example.com",
                source_posting_id="111",
                job_url="https://example.com/jobs/JOB-1",
                url_verification_status="Verified",
                research_sources="new-research.example",
            )
        ],
    )

    assert summary["appended"] == 0
    assert summary["updated"] == 1
    assert summary["duplicates_in_run"] == 0
    assert len(state["tracker"]) == 2

    row = state["tracker"][1]

    assert row[1] == "New Role"
    assert row[2] == "New Company"
    assert row[3] == "New Location"
    assert row[9] == "old.example; example.com; postingId=111"
    assert row[19] == "old-research.example; new-research.example"
    assert row[12] == "2020-01-01"
    assert row[20] == "Applied"
    assert row[21] == "keep my note"


def test_duplicate_inputs_in_same_run_append_once():
    service, state = fake_tracker_service()
    opp = opportunity()

    summary = run_upsert(service, [opp, opp])

    assert summary["appended"] == 1
    assert summary["updated"] == 0
    assert summary["duplicates_in_run"] == 1
    assert len(state["tracker"]) == 2


def test_duplicate_existing_opportunity_updates_once():
    existing = tracker_row(job_id="JOB-1")
    service, state = fake_tracker_service(tracker_rows=[existing])

    opp = opportunity(job_id="JOB-1", job_title="Updated Role")
    summary = run_upsert(service, [opp, opp])

    assert summary["appended"] == 0
    assert summary["updated"] == 1
    assert summary["duplicates_in_run"] == 1
    assert len(state["tracker"]) == 2
    assert state["tracker"][1][1] == "Updated Role"


def test_preserves_date_discovered_application_status_and_notes():
    existing = tracker_row(
        job_id="JOB-1",
        date_discovered="2019-05-05",
        application_status="Interview",
        notes="candidate note",
    )

    service, state = fake_tracker_service(tracker_rows=[existing])

    summary = run_upsert(
        service,
        [opportunity(job_id="JOB-1", job_title="Changed Role")],
    )

    assert summary["updated"] == 1

    row = state["tracker"][1]

    assert row[1] == "Changed Role"
    assert row[12] == "2019-05-05"
    assert row[20] == "Interview"
    assert row[21] == "candidate note"


def test_union_job_sources_without_duplicates():
    existing = tracker_row(
        job_id="JOB-1",
        job_sources="example.com; postingId=111",
    )

    service, state = fake_tracker_service(tracker_rows=[existing])

    summary = run_upsert(
        service,
        [
            opportunity(
                job_id="JOB-1",
                job_sources="example.com",
                source_posting_id="111",
            )
        ],
    )

    assert summary["updated"] == 1
    assert state["tracker"][1][9] == "example.com; postingId=111"


def test_union_research_sources_without_duplicates():
    existing = tracker_row(
        job_id="JOB-1",
        research_sources="a.example; b.example",
    )

    service, state = fake_tracker_service(tracker_rows=[existing])

    summary = run_upsert(
        service,
        [
            opportunity(
                job_id="JOB-1",
                research_sources="b.example; c.example",
            )
        ],
    )

    assert summary["updated"] == 1
    assert state["tracker"][1][19] == (
        "a.example; b.example; c.example"
    )


def test_preserves_existing_url_and_status_when_url_changes():
    existing = tracker_row(
        job_id="JOB-1",
        job_url="https://example.com/old",
        url_verification_status="Verified",
    )

    service, state = fake_tracker_service(tracker_rows=[existing])

    summary = run_upsert(
        service,
        [
            opportunity(
                job_id="JOB-1",
                job_url="https://example.com/new",
                url_verification_status="Unavailable",
            )
        ],
    )

    assert summary["appended"] == 0
    assert summary["updated"] == 1
    assert len(summary["url_changes"]) == 1

    change = summary["url_changes"][0]

    assert change["existing_url"] == "https://example.com/old"
    assert change["new_url"] == "https://example.com/new"
    assert change["existing_status"] == "Verified"
    assert change["new_status"] == "Unavailable"

    row = state["tracker"][1]

    assert row[10] == "https://example.com/old"
    assert row[11] == "Verified"


def test_empty_existing_url_accepts_new_url_and_status():
    existing = tracker_row(
        job_id="JOB-1",
        job_url="",
        url_verification_status="",
    )

    service, state = fake_tracker_service(tracker_rows=[existing])

    summary = run_upsert(
        service,
        [
            opportunity(
                job_id="JOB-1",
                job_url="https://example.com/new",
                url_verification_status="Unavailable",
            )
        ],
    )

    assert summary["updated"] == 1
    assert summary["url_changes"] == []

    row = state["tracker"][1]

    assert row[10] == "https://example.com/new"
    assert row[11] == "Unavailable"


def test_unchanged_url_updates_verification_status():
    existing = tracker_row(
        job_id="JOB-1",
        job_url="https://example.com/JOB-1",
        url_verification_status="Verified",
    )

    service, state = fake_tracker_service(tracker_rows=[existing])

    summary = run_upsert(
        service,
        [
            opportunity(
                job_id="JOB-1",
                job_url="https://example.com/JOB-1",
                url_verification_status="Unavailable",
            )
        ],
    )

    assert summary["updated"] == 1
    assert summary["url_changes"] == []
    assert state["tracker"][1][11] == "Unavailable"


def test_ambiguous_match_does_not_merge():
    service, state = fake_tracker_service(
        tracker_rows=[
            tracker_row(job_id="JOB-1", job_title="First"),
            tracker_row(job_id="JOB-1", job_title="Second"),
        ]
    )

    summary = run_upsert(
        service,
        [opportunity(job_id="JOB-1", job_title="Third")],
    )

    assert len(summary["ambiguous"]) == 1
    assert summary["appended"] == 0
    assert summary["updated"] == 0
    assert len(state["tracker"]) == 3


def test_dry_run_single_new_opportunity_is_accurately_counted():
    service, state = fake_tracker_service()

    summary = run_upsert(service, [opportunity()], dry_run=True)

    assert summary["appended"] == 1
    assert summary["updated"] == 0
    assert summary["duplicates_in_run"] == 0
    assert state["append_calls"] == []
    assert state["update_calls"] == []

    record = js.finalize_run_record(
        {},
        summary,
        1,
        "2026-12-07 00:00:00",
    )

    assert record["new_opportunities"] == 1
    assert record["previously_known_opportunities"] == 0
    assert record["run_status"] == "Completed"


def test_dry_run_duplicate_inputs_are_recognized():
    service, state = fake_tracker_service()
    opp = opportunity()

    summary = run_upsert(service, [opp, opp], dry_run=True)

    assert summary["appended"] == 1
    assert summary["updated"] == 0
    assert summary["duplicates_in_run"] == 1
    assert state["append_calls"] == []
    assert state["update_calls"] == []

    record = js.finalize_run_record(
        {},
        summary,
        2,
        "2026-12-07 00:00:00",
    )

    assert record["new_opportunities"] == 1
    assert record["previously_known_opportunities"] == 0
    assert record["jobs_discovered"] == 1
    assert record["run_status"] == "Completed"
    assert "1 duplicate record" in record["errors_and_limitations"]


def test_validation_failure_after_append_still_counts_appended():
    service, state = fake_tracker_service(fail_validation=True)

    summary = run_upsert(service, [opportunity()])

    assert summary["appended"] == 1
    assert summary["updated"] == 0
    assert summary["errors"] == []
    assert len(summary["validation_errors"]) == 1
    assert len(state["tracker"]) == 2

    record = js.finalize_run_record(
        {},
        summary,
        1,
        "2026-12-07 00:00:00",
    )

    assert record["new_opportunities"] == 1
    assert record["run_status"] == "Partial"
    assert record["google_sheets_status"] == "PARTIAL"
    assert "post-append validation failed" in (
        record["errors_and_limitations"]
    )


def test_finalize_run_record_overrides_stale_derived_fields():
    summary = {
        "appended": 2,
        "updated": 1,
        "ambiguous": [],
        "errors": [],
        "validation_errors": [],
        "url_changes": [],
        "duplicates_in_run": 0,
    }

    record = {
        "run_status": "Failed",
        "new_opportunities": 999,
        "previously_known_opportunities": 888,
        "candidate_profile_version": "candidate-v1",
        "run_summary": "operator summary",
    }

    result = js.finalize_run_record(
        record,
        summary,
        5,
        "2026-12-07 00:00:00",
    )

    assert result["run_status"] == "Completed"
    assert result["google_sheets_status"] == "OK"
    assert result["new_opportunities"] == 2
    assert result["previously_known_opportunities"] == 1
    assert result["candidate_profile_version"] == "candidate-v1"
    assert result["run_summary"] == "operator summary"


def test_finalize_run_record_reports_partial_and_notes():
    summary = {
        "appended": 1,
        "updated": 0,
        "ambiguous": [],
        "errors": [],
        "validation_errors": [
            {
                "job_id": "JOB-1",
                "row_number": 2,
                "error": "validation failed",
            }
        ],
        "url_changes": [
            {
                "job_id": "JOB-1",
                "existing_url": "https://example.com/old",
                "new_url": "https://example.com/new",
                "existing_status": "Verified",
                "new_status": "Unavailable",
            }
        ],
        "duplicates_in_run": 1,
    }

    result = js.finalize_run_record(
        {},
        summary,
        3,
        "2026-12-07 00:00:00",
    )

    assert result["run_status"] == "Partial"
    assert result["google_sheets_status"] == "PARTIAL"
    assert result["new_opportunities"] == 1
    assert result["previously_known_opportunities"] == 0
    assert result["jobs_discovered"] == 2
    assert "post-append validation failed" in (
        result["errors_and_limitations"]
    )
    assert "URL discrepancy" in result["errors_and_limitations"]
    assert "1 duplicate record" in result["errors_and_limitations"]


def test_finalize_run_record_preserves_operator_supplied_jobs_discovered():
    summary = {
        "appended": 1,
        "updated": 0,
        "ambiguous": [],
        "errors": [],
        "validation_errors": [],
        "url_changes": [],
        "duplicates_in_run": 2,
    }

    result = js.finalize_run_record(
        {"jobs_discovered": 42},
        summary,
        5,
        "2026-12-07 00:00:00",
    )

    assert result["jobs_discovered"] == 42


def test_failed_sync_record_blanks_stale_derived_counts():
    record = js.failed_sync_record(
        {
            "run_status": "Completed",
            "new_opportunities": 999,
            "previously_known_opportunities": 888,
            "candidate_profile_version": "candidate-v1",
        },
        "2026-12-07 00:00:00",
        RuntimeError("boom"),
    )

    assert record["run_status"] == "Failed"
    assert record["google_sheets_status"] == "FAILED"
    assert record["new_opportunities"] is None
    assert record["previously_known_opportunities"] is None
    assert record["candidate_profile_version"] == "candidate-v1"

    row = js.build_run_row(record)

    assert row[14] == ""
    assert row[15] == ""


def test_add_source_id_normalizes_posting_id_formats():
    assert (
        js.add_source_id("posting id: 111", "111")
        == "postingId=111"
    )
    assert (
        js.add_source_id("postingId=111", "111")
        == "postingId=111"
    )
    assert js.add_source_id("111", "111") == "postingId=111"
    assert (
        js.add_source_id("example.com; 111", "111")
        == "example.com; postingId=111"
    )
    assert (
        js.add_source_id("example.com", "111")
        == "example.com; postingId=111"
    )
    assert (
        js.union_sources("posting id: 111", "postingId=111")
        == "posting id: 111"
    )


# ---------------------------------------------------------------------------
# Create safety tests
# ---------------------------------------------------------------------------

def test_create_rejects_duplicate_sheet_names_before_creating(monkeypatch):
    service, state = fake_tracker_service()

    args = argparse.Namespace(
        title="Test",
        tracker_sheet="Same",
        run_history_sheet="Same",
        confirm_create_new_spreadsheet=True,
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    with pytest.raises(RuntimeError) as exc_info:
        js.cmd_create(args)

    assert "distinct" in str(exc_info.value)
    assert state["create_calls"] == 0


def test_create_rejects_empty_sheet_names_before_creating(monkeypatch):
    service, state = fake_tracker_service()

    args = argparse.Namespace(
        title="Test",
        tracker_sheet="",
        run_history_sheet="Run History",
        confirm_create_new_spreadsheet=True,
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    with pytest.raises(RuntimeError) as exc_info:
        js.cmd_create(args)

    assert "non-empty" in str(exc_info.value)
    assert state["create_calls"] == 0


def test_create_prints_id_before_later_failure(monkeypatch, capsys):
    service, state = fake_tracker_service(fail_batch_update=True)

    args = argparse.Namespace(
        title="Test",
        tracker_sheet="Tracker",
        run_history_sheet="Run History",
        confirm_create_new_spreadsheet=True,
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    with pytest.raises(RuntimeError):
        js.cmd_create(args)

    output = capsys.readouterr().out

    assert state["create_calls"] == 1
    assert "created-test-id" in output


# ---------------------------------------------------------------------------
# JSON loading error tests
# ---------------------------------------------------------------------------

def test_invalid_utf8_is_wrapped(tmp_path):
    path = tmp_path / "bad.json"
    path.write_bytes(b"\xff\xfe{")

    with pytest.raises(RuntimeError) as exc_info:
        js.load_json(path)

    assert "not valid UTF-8" in str(exc_info.value)


def test_unreadable_path_is_wrapped(tmp_path):
    path = tmp_path / "directory"
    path.mkdir()

    with pytest.raises(RuntimeError) as exc_info:
        js.load_json(path)

    assert "could not read" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Normal commands do not create spreadsheets
# ---------------------------------------------------------------------------

def prepare_normal_command_files(tmp_path):
    config = write_sheets_config(tmp_path / "sheets.json")

    opportunities_path = tmp_path / "opps.json"
    opportunities_path.write_text(
        json.dumps([opportunity()]),
        encoding="utf-8",
    )

    run_record_path = tmp_path / "run.json"
    run_record_path.write_text(
        json.dumps(
            {
                "run_status": "Completed",
                "workflow_complete": True,
            }
        ),
        encoding="utf-8",
    )

    return config, opportunities_path, run_record_path


def test_sync_dry_run_does_not_create(tmp_path, monkeypatch):
    config, opportunities_path, run_record_path = (
        prepare_normal_command_files(tmp_path)
    )

    service, state = fake_tracker_service()

    monkeypatch.setattr(js, "get_service", lambda: service)
    monkeypatch.setattr(js, "require_header_rows", lambda *a, **k: {})
    monkeypatch.setattr(
        js,
        "upsert_opportunities",
        lambda *a, **k: {
            "appended": 1,
            "updated": 0,
            "ambiguous": [],
            "errors": [],
        },
    )

    args = make_normal_command_args(
        config,
        opportunities=str(opportunities_path),
        run_record=str(run_record_path),
        dry_run=True,
    )

    with contextlib.redirect_stdout(io.StringIO()):
        assert js.cmd_sync(args) == 0

    assert state["create_calls"] == 0


def test_upsert_dry_run_does_not_create(tmp_path, monkeypatch):
    config, opportunities_path, _ = prepare_normal_command_files(tmp_path)

    service, state = fake_tracker_service()

    monkeypatch.setattr(js, "get_service", lambda: service)
    monkeypatch.setattr(js, "require_header_rows", lambda *a, **k: {})
    monkeypatch.setattr(
        js,
        "upsert_opportunities",
        lambda *a, **k: {
            "appended": 1,
            "updated": 0,
            "ambiguous": [],
            "errors": [],
        },
    )

    args = make_normal_command_args(
        config,
        opportunities=str(opportunities_path),
        dry_run=True,
    )

    with contextlib.redirect_stdout(io.StringIO()):
        assert js.cmd_upsert(args) == 0

    assert state["create_calls"] == 0


# ---------------------------------------------------------------------------
# Sync command tests
# ---------------------------------------------------------------------------

def make_sync_args(
    config,
    tmp_path,
    opportunities,
    run_record,
    dry_run=False,
):
    opportunities_path = tmp_path / "opps.json"
    opportunities_path.write_text(
        json.dumps(opportunities),
        encoding="utf-8",
    )

    run_path = tmp_path / "run.json"
    run_path.write_text(
        json.dumps(run_record),
        encoding="utf-8",
    )

    return make_normal_command_args(
        config,
        opportunities=str(opportunities_path),
        run_record=str(run_path),
        dry_run=dry_run,
    )


def test_sync_run_history_failure_records_partial_and_keeps_tracker(
    tmp_path,
    monkeypatch,
    capsys,
):
    config = write_sheets_config(tmp_path / "sheets.json")

    service, state = fake_tracker_service(run_history_failures=1)

    args = make_sync_args(
        config,
        tmp_path,
        [opportunity()],
        {},
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    exit_code = js.cmd_sync(args)

    captured = capsys.readouterr()

    assert exit_code == 1
    assert len(state["tracker"]) == 2
    assert len(state["run"]) == 2

    partial = state["run"][1]

    assert partial[2] == "Partial"
    assert partial[16] == "PARTIAL"
    assert partial[14] == 1
    assert partial[15] == 0
    assert "Run History could not be appended" in partial[18]
    assert "Tracker updates were applied" in captured.err
    assert "tracker" in captured.out


def test_sync_run_history_failure_without_partial_record_is_reported(
    tmp_path,
    monkeypatch,
    capsys,
):
    config = write_sheets_config(tmp_path / "sheets.json")

    service, state = fake_tracker_service(run_history_failures=99)

    args = make_sync_args(
        config,
        tmp_path,
        [opportunity()],
        {},
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    exit_code = js.cmd_sync(args)

    captured = capsys.readouterr()

    assert exit_code == 1
    assert len(state["tracker"]) == 2
    assert len(state["run"]) == 1
    assert "not_recorded" in captured.out
    assert "Tracker updates were applied" in captured.err
    assert "no Run History record could be written" in captured.err


def test_sync_run_history_failure_with_existing_run_id_does_not_duplicate(
    tmp_path,
    monkeypatch,
    capsys,
):
    config = write_sheets_config(tmp_path / "sheets.json")

    service, state = fake_tracker_service(
        run_rows=[["RUN-CUSTOM"] + [""] * 19],
        run_history_failures=1,
    )

    args = make_sync_args(
        config,
        tmp_path,
        [opportunity()],
        {"run_id": "RUN-CUSTOM"},
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    exit_code = js.cmd_sync(args)

    captured = capsys.readouterr()

    assert exit_code == 1
    assert len(state["tracker"]) == 2
    assert len(state["run"]) == 2

    payload = json.loads(captured.out)

    assert payload["run_history_status"] == "already_present"
    assert state["run"][1][0] == "RUN-CUSTOM"
    assert "not appending a duplicate" in captured.err


def test_sync_success_appends_tracker_and_run_history(
    tmp_path,
    monkeypatch,
    capsys,
):
    config = write_sheets_config(tmp_path / "sheets.json")

    service, state = fake_tracker_service()

    args = make_sync_args(
        config,
        tmp_path,
        [opportunity()],
        {"workflow_complete": True},
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    exit_code = js.cmd_sync(args)

    captured = capsys.readouterr()

    assert exit_code == 0
    assert len(state["tracker"]) == 2
    assert len(state["run"]) == 2

    record = state["run"][1]

    assert record[2] == "Completed"
    assert record[16] == "OK"
    assert record[7] == 1
    assert record[14] == 1
    assert record[15] == 0
    assert record[18] == ""


def test_sync_without_workflow_completion_is_partial(
    tmp_path,
    monkeypatch,
):
    config = write_sheets_config(tmp_path / "sheets.json")

    service, state = fake_tracker_service()

    args = make_sync_args(
        config,
        tmp_path,
        [opportunity()],
        {},
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    exit_code = js.cmd_sync(args)

    assert exit_code == 2
    assert len(state["tracker"]) == 2
    assert len(state["run"]) == 2

    record = state["run"][1]
    assert record[2] == "Partial"
    assert record[16] == "PARTIAL"
    assert "workflow completeness" in record[18]


def test_sync_with_explicit_workflow_status_complete_is_completed(
    tmp_path,
    monkeypatch,
):
    config = write_sheets_config(tmp_path / "sheets.json")

    service, state = fake_tracker_service()

    args = make_sync_args(
        config,
        tmp_path,
        [opportunity()],
        {"workflow_status": "Complete"},
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    exit_code = js.cmd_sync(args)

    assert exit_code == 0
    record = state["run"][1]
    assert record[2] == "Completed"
    assert record[16] == "OK"


def test_sync_duplicate_inputs_are_counted_once_without_duplicate_rows(
    tmp_path,
    monkeypatch,
):
    config = write_sheets_config(tmp_path / "sheets.json")

    service, state = fake_tracker_service()
    opp = opportunity()

    args = make_sync_args(
        config,
        tmp_path,
        [opp, opp],
        {"workflow_complete": True},
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
        io.StringIO()
    ):
        exit_code = js.cmd_sync(args)

    assert exit_code == 0
    assert len(state["tracker"]) == 2

    record = state["run"][1]

    assert record[7] == 1
    assert record[14] == 1
    assert record[15] == 0
    assert "1 duplicate record" in record[18]


def test_sync_dry_run_does_not_write_and_plans_accurate_counts(
    tmp_path,
    monkeypatch,
    capsys,
):
    config = write_sheets_config(tmp_path / "sheets.json")

    service, state = fake_tracker_service()
    opp = opportunity()

    args = make_sync_args(
        config,
        tmp_path,
        [opp, opp],
        {"workflow_complete": True},
        dry_run=True,
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    exit_code = js.cmd_sync(args)

    captured = capsys.readouterr()

    assert exit_code == 0
    assert state["append_calls"] == []
    assert state["update_calls"] == []
    assert state["batch_updates"] == []

    payload = json.loads(captured.out)

    assert payload["dry_run"] is True
    assert payload["tracker"]["appended"] == 1
    assert payload["tracker"]["duplicates_in_run"] == 1
    assert payload["run_record"]["new_opportunities"] == 1
    assert payload["run_record"]["previously_known_opportunities"] == 0
    assert payload["run_record"]["jobs_discovered"] == 1
    assert payload["run_record"]["run_status"] == "Completed"


def test_sync_validation_failure_after_append_is_partial_with_row_present(
    tmp_path,
    monkeypatch,
):
    config = write_sheets_config(tmp_path / "sheets.json")

    service, state = fake_tracker_service(fail_validation=True)

    args = make_sync_args(
        config,
        tmp_path,
        [opportunity()],
        {},
    )

    monkeypatch.setattr(js, "get_service", lambda: service)

    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
        io.StringIO()
    ):
        exit_code = js.cmd_sync(args)

    assert exit_code == 2
    assert len(state["tracker"]) == 2
    assert len(state["run"]) == 2

    record = state["run"][1]

    assert record[2] == "Partial"
    assert record[16] == "PARTIAL"
    assert record[14] == 1
    assert "post-append validation failed" in record[18]
