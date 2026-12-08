#!/usr/bin/env python3
"""Tests for the persistent-spreadsheet lifecycle rules.

These tests use mocked Sheets services and temporary configs. They do not create
a spreadsheet and do not write to the real JobQuest Tracker.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import jobquest_sheets as js  # noqa: E402


class FakeRequest:
    def __init__(self, payload):
        self.payload = payload

    def execute(self):
        return self.payload


class FakeResp:
    def __init__(self, status=404, reason="Not Found"):
        self.status = status
        self.status_code = status
        self.reason = reason
        self.content = b"{}"

    def read(self):
        return self.content


class FakeApiError(Exception):
    def __init__(self, status=404, reason="Not Found"):
        super().__init__(f"HTTP {status} {reason}")
        self.resp = FakeResp(status, reason)


class FakeSpreadsheets:
    def __init__(self, metadata=None, metadata_error=None, create_result=None):
        self.metadata = metadata or {}
        self.metadata_error = metadata_error
        self.create_result = create_result or {"spreadsheetId": "created-test-id"}
        self.create_calls = 0
        self.batch_updates = 0
        self.last_create_body = None
        self.last_batch_body = None

    def get(self, spreadsheetId=None, fields=None):
        if self.metadata_error:
            raise self.metadata_error
        return FakeRequest(self.metadata)

    def create(self, body=None):
        self.create_calls += 1
        self.last_create_body = body
        return FakeRequest(self.create_result)

    def batchUpdate(self, spreadsheetId=None, body=None):
        self.batch_updates += 1
        self.last_batch_body = body
        return FakeRequest({})


class FakeService:
    def __init__(self, **kwargs):
        self.spreadsheets_obj = FakeSpreadsheets(**kwargs)
        self.create_calls = 0

    def spreadsheets(self):
        return self.spreadsheets_obj


class LoadConfigTests(unittest.TestCase):
    def test_missing_id_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sheets.json"
            p.write_text(
                json.dumps({"google_sheets": {"spreadsheet_id": ""}}),
                encoding="utf-8",
            )
            with self.assertRaises(js.JobQuestSheetsError) as ctx:
                js.load_config(p)
            self.assertIn("spreadsheet_id is not set", str(ctx.exception))
            self.assertIn("never create a replacement", str(ctx.exception))

    def test_placeholder_or_invalid_id_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sheets.json"
            p.write_text(
                json.dumps({"google_sheets": {"spreadsheet_id": "not-a-valid-id"}}),
                encoding="utf-8",
            )
            with self.assertRaises(js.JobQuestSheetsError) as ctx:
                js.load_config(p)
            self.assertIn("not a valid Google Sheets file ID", str(ctx.exception))
            self.assertIn("never create a replacement", str(ctx.exception))

    def test_valid_config_id_is_returned(self):
        valid_id = "1" + "0" * 43
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sheets.json"
            p.write_text(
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
            self.assertEqual(js.load_config(p), (valid_id, "Tracker", "Run History"))

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / "config/local/sheets.json").exists(),
        "real local config not present",
    )
    def test_real_local_config_is_used_for_normal_runs(self):
        repo = Path(__file__).resolve().parents[1]
        cfg = json.loads((repo / "config/local/sheets.json").read_text(encoding="utf-8"))
        self.assertEqual(
            js.load_config(),
            (
                cfg["google_sheets"]["spreadsheet_id"],
                cfg["google_sheets"]["tracker_sheet"],
                cfg["google_sheets"]["run_history_sheet"],
            ),
        )


class NormalOverrideGuardTests(unittest.TestCase):
    def test_rejects_override_without_flag(self):
        args = argparse.Namespace(
            spreadsheet_id="1" + "0" * 43,
            tracker_sheet=None,
            run_history_sheet=None,
            allow_spreadsheet_override=False,
        )
        with self.assertRaises(js.JobQuestSheetsError) as ctx:
            js.enforce_normal_overrides(args)
        self.assertIn("refusing to override", str(ctx.exception))
        self.assertIn("config/local/sheets.json", str(ctx.exception))

    def test_accepts_explicit_override_flag(self):
        args = argparse.Namespace(
            spreadsheet_id="1" + "0" * 43,
            tracker_sheet=None,
            run_history_sheet=None,
            allow_spreadsheet_override=True,
        )
        js.enforce_normal_overrides(args)  # must not raise

    def test_rejects_non_default_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "other.json"
            p.write_text("{}", encoding="utf-8")
            args = argparse.Namespace(
                config=str(p),
                spreadsheet_id=None,
                tracker_sheet=None,
                run_history_sheet=None,
                allow_spreadsheet_override=False,
            )
            with self.assertRaises(js.JobQuestSheetsError) as ctx:
                js.enforce_normal_overrides(args)
            self.assertIn("non-default configuration", str(ctx.exception))


class CreateGuardTests(unittest.TestCase):
    def test_create_requires_confirmation_before_service_call(self):
        args = argparse.Namespace(
            title="Should Not Be Created",
            tracker_sheet="Tracker",
            run_history_sheet="Run History",
            confirm_create_new_spreadsheet=False,
        )
        original_get_service = js.get_service

        def fail_if_called():
            raise AssertionError("create must not touch the service without confirmation")

        js.get_service = fail_if_called
        try:
            with self.assertRaises(js.JobQuestSheetsError) as ctx:
                js.cmd_create(args)
        finally:
            js.get_service = original_get_service
        self.assertIn("refusing to create", str(ctx.exception))

    def test_create_flow_uses_create_and_does_not_touch_existing_spreadsheet(self):
        service = FakeService(
            create_result={"spreadsheetId": "created-test-id"},
        )
        args = argparse.Namespace(
            title="JobQuest Tracker Sync Test",
            tracker_sheet="Tracker",
            run_history_sheet="Run History",
            confirm_create_new_spreadsheet=True,
        )
        original_get_service = js.get_service
        original_write_values = js.write_values
        original_apply_formatting = js.apply_formatting
        original_verify_structure = js.verify_structure
        js.get_service = lambda: service
        js.write_values = lambda *a, **k: None
        js.apply_formatting = lambda *a, **k: None
        js.verify_structure = lambda *a, **k: None
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(js.cmd_create(args), 0)
        finally:
            js.get_service = original_get_service
            js.write_values = original_write_values
            js.apply_formatting = original_apply_formatting
            js.verify_structure = original_verify_structure
        self.assertEqual(service.spreadsheets_obj.create_calls, 1)
        self.assertEqual(
            service.spreadsheets_obj.last_create_body,
            {"properties": {"title": "JobQuest Tracker Sync Test"}},
        )
        self.assertEqual(service.spreadsheets_obj.batch_updates, 1)
        batch_body = service.spreadsheets_obj.last_batch_body
        assert batch_body is not None
        requests = batch_body["requests"]
        self.assertEqual(
            requests[0]["updateSheetProperties"]["properties"]["title"], "Tracker"
        )
        self.assertEqual(
            requests[1]["addSheet"]["properties"]["title"], "Run History"
        )
        self.assertIn("created-test-id", buf.getvalue())


class InaccessibleSpreadsheetTests(unittest.TestCase):
    def test_verify_reports_missing_spreadsheet_without_creating(self):
        service = FakeService(metadata_error=FakeApiError(404, "Not Found"))
        args = argparse.Namespace(
            config=None,
            spreadsheet_id=None,
            tracker_sheet=None,
            run_history_sheet=None,
            allow_spreadsheet_override=True,
            expect_empty=False,
        )
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        p = Path(tmpdir.name) / "sheets.json"
        p.write_text(
            json.dumps(
                {
                    "google_sheets": {
                        "spreadsheet_id": "1" + "0" * 43,
                        "tracker_sheet": "Tracker",
                        "run_history_sheet": "Run History",
                    }
                }
            ),
            encoding="utf-8",
        )
        args.config = str(p)
        original_get_service = js.get_service
        js.get_service = lambda: service
        try:
            with self.assertRaises(js.JobQuestSheetsError) as ctx:
                js.cmd_verify(args)
        finally:
            js.get_service = original_get_service
        message = str(ctx.exception)
        self.assertIn("was not found", message)
        self.assertIn("refusing to create a replacement", message)
        self.assertEqual(service.spreadsheets_obj.create_calls, 0)

    def test_init_does_not_create_when_spreadsheet_missing(self):
        service = FakeService(metadata_error=FakeApiError(404, "Not Found"))
        args = argparse.Namespace(
            config=None,
            spreadsheet_id=None,
            tracker_sheet=None,
            run_history_sheet=None,
        )
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        p = Path(tmpdir.name) / "sheets.json"
        p.write_text(
            json.dumps(
                {
                    "google_sheets": {
                        "spreadsheet_id": "1" + "0" * 43,
                        "tracker_sheet": "Tracker",
                        "run_history_sheet": "Run History",
                    }
                }
            ),
            encoding="utf-8",
        )
        args.config = str(p)
        original_get_service = js.get_service
        js.get_service = lambda: service
        try:
            with self.assertRaises(js.JobQuestSheetsError):
                js.cmd_init(args)
        finally:
            js.get_service = original_get_service
        self.assertEqual(service.spreadsheets_obj.create_calls, 0)


class NormalCommandsDoNotCreateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Path(self.tmp.name) / "sheets.json"
        self.config.write_text(
            json.dumps(
                {
                    "google_sheets": {
                        "spreadsheet_id": "1" + "0" * 43,
                        "tracker_sheet": "Tracker",
                        "run_history_sheet": "Run History",
                    }
                }
            ),
            encoding="utf-8",
        )
        self.service = FakeService(create_result={"spreadsheetId": "created-test-id"})
        self.opps = Path(self.tmp.name) / "opps.json"
        self.opps.write_text(
            json.dumps(
                [
                    {
                        "job_id": "TEST-001",
                        "job_title": "Test Role",
                        "company": "Test Company",
                        "location": "Remote",
                        "work_mode": "Remote",
                        "employment_type": "Full-time",
                        "experience_required": "N/A",
                        "key_skills": "Python",
                        "salary": "",
                        "job_sources": "example.com",
                        "job_url": "https://example.com/jobs/TEST-001",
                        "url_verification_status": "Available but not verified",
                        "date_discovered": "2026-12-07",
                        "suitability": "Good potential",
                        "confidence": "High",
                        "experience_assessment": "Test",
                        "match_explanation": "Test",
                        "key_gaps": "",
                        "company_research": "Test",
                        "research_sources": "https://example.com",
                    }
                ]
            ),
            encoding="utf-8",
        )
        self.run_record = Path(self.tmp.name) / "run.json"
        self.run_record.write_text(
            json.dumps({"run_status": "Completed"}), encoding="utf-8"
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_sync_dry_run_does_not_create(self):
        original_get_service = js.get_service
        original_require = js.require_header_rows
        original_upsert = js.upsert_opportunities
        js.get_service = lambda: self.service
        js.require_header_rows = lambda *a, **k: {}
        js.upsert_opportunities = lambda *a, **k: {
            "appended": 1,
            "updated": 0,
            "ambiguous": [],
            "errors": [],
        }
        try:
            args = argparse.Namespace(
                config=str(self.config),
                spreadsheet_id=None,
                tracker_sheet=None,
                run_history_sheet=None,
                allow_spreadsheet_override=True,
                opportunities=str(self.opps),
                run_record=str(self.run_record),
                dry_run=True,
            )
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(js.cmd_sync(args), 0)
        finally:
            js.get_service = original_get_service
            js.require_header_rows = original_require
            js.upsert_opportunities = original_upsert
        self.assertEqual(self.service.spreadsheets_obj.create_calls, 0)

    def test_upsert_dry_run_does_not_create(self):
        original_get_service = js.get_service
        original_require = js.require_header_rows
        original_upsert = js.upsert_opportunities
        js.get_service = lambda: self.service
        js.require_header_rows = lambda *a, **k: {}
        js.upsert_opportunities = lambda *a, **k: {
            "appended": 1,
            "updated": 0,
            "ambiguous": [],
            "errors": [],
        }
        try:
            args = argparse.Namespace(
                config=str(self.config),
                spreadsheet_id=None,
                tracker_sheet=None,
                run_history_sheet=None,
                allow_spreadsheet_override=True,
                opportunities=str(self.opps),
                dry_run=True,
            )
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(js.cmd_upsert(args), 0)
        finally:
            js.get_service = original_get_service
            js.require_header_rows = original_require
            js.upsert_opportunities = original_upsert
        self.assertEqual(self.service.spreadsheets_obj.create_calls, 0)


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


def _column_index(letters: str) -> int:
    index = 0
    for char in letters.upper():
        index = index * 26 + (ord(char) - ord("A") + 1)
    return index - 1


def _parse_sheet_range(range_text: str):
    sheet_part, cell_part = range_text.split("!", 1)
    sheet = sheet_part.strip().strip("'")
    match = re.fullmatch(r"([A-Z]+)(\d+)(?::([A-Z]+)(\d+)?)?", cell_part.upper())
    if not match:
        raise ValueError(f"unsupported fake range: {range_text!r}")
    start_col = _column_index(match.group(1))
    start_row = int(match.group(2))
    end_col = _column_index(match.group(3)) if match.group(3) else start_col
    end_row = int(match.group(4)) if match.group(4) else None
    return sheet, start_row, start_col, end_col, end_row


class FakeValues:
    def __init__(self, owner):
        self.owner = owner

    def _rows(self, sheet):
        return self.owner.tracker if sheet == "Tracker" else self.owner.run

    def get(self, spreadsheetId=None, range: str = ""):
        sheet, start_row, _, _, end_row = _parse_sheet_range(range)
        rows = self._rows(sheet)
        end = len(rows) if end_row is None else min(end_row, len(rows))
        return FakeRequest({"values": [list(row) for row in rows[start_row - 1 : end]]})

    def update(self, spreadsheetId=None, range=None, valueInputOption=None, body=None):
        sheet, start_row, start_col, end_col, _ = _parse_sheet_range(range)
        rows = self._rows(sheet)
        width = end_col - start_col + 1
        for offset, row_values in enumerate(body.get("values", [])):
            row_index = start_row - 1 + offset
            while len(rows) <= row_index:
                rows.append([])
            row = rows[row_index]
            if len(row) < start_col + width:
                row.extend([""] * (start_col + width - len(row)))
            row[start_col : start_col + width] = list(row_values[:width])
        self.owner.update_calls.append((sheet, range, body))
        return FakeRequest({})

    def append(
        self,
        spreadsheetId=None,
        range=None,
        valueInputOption=None,
        insertDataOption=None,
        body=None,
    ):
        sheet, _, _, _, _ = _parse_sheet_range(range)
        rows = self._rows(sheet)
        if sheet == "Run History" and self.owner.run_history_failures > 0:
            self.owner.run_history_failures -= 1
            self.owner.append_calls.append((sheet, range, body))
            raise FakeApiError(500, "Run History unavailable")
        start_row = len(rows) + 1
        width = 22 if sheet == "Tracker" else 20
        for row_values in body.get("values", []):
            rows.append(list(row_values) + [""] * max(0, width - len(row_values)))
        self.owner.append_calls.append((sheet, range, body))
        return FakeRequest(
            {"updates": {"updatedRange": f"'{sheet}'!A{start_row}:V{start_row}"}}
        )


class FakeTrackerService:
    def __init__(
        self,
        tracker_rows=None,
        run_rows=None,
        fail_validation=False,
        run_history_failures=0,
        fail_batch_update=False,
    ):
        self.tracker = [list(js.TRACKER_HEADERS)] + [
            list(row) for row in (tracker_rows or [])
        ]
        self.run = [list(js.RUN_HEADERS)] + [list(row) for row in (run_rows or [])]
        self.fail_validation = fail_validation
        self.run_history_failures = run_history_failures
        self.fail_batch_update = fail_batch_update
        self.append_calls = []
        self.update_calls = []
        self.batch_updates = []
        self.create_calls = 0
        self.last_create_body = None

    def spreadsheets(self):
        return self

    def get(self, spreadsheetId=None, fields=None):
        return FakeRequest(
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

    def batchUpdate(self, spreadsheetId=None, body=None):
        self.batch_updates.append(body)
        if self.fail_batch_update:
            raise RuntimeError("batch update failed")
        if self.fail_validation and any(
            "repeatCell" in request for request in body.get("requests", [])
        ):
            raise FakeApiError(500, "Validation failed")
        return FakeRequest({})

    def values(self):
        return FakeValues(self)

    def create(self, body=None):
        self.create_calls += 1
        self.last_create_body = body
        return FakeRequest({"spreadsheetId": "created-test-id"})


class UpsertBehaviorTests(unittest.TestCase):
    def run_upsert(self, service, opportunities, dry_run=False):
        return js.upsert_opportunities(
            service, "test-spreadsheet-id", "Tracker", opportunities, dry_run=dry_run
        )

    def test_appends_new_opportunity(self):
        service = FakeTrackerService()
        summary = self.run_upsert(service, [opportunity()])
        self.assertEqual(summary["appended"], 1)
        self.assertEqual(summary["updated"], 0)
        self.assertEqual(summary["duplicates_in_run"], 0)
        self.assertEqual(summary["errors"], [])
        self.assertEqual(summary["validation_errors"], [])
        self.assertEqual(len(service.tracker), 2)
        row = service.tracker[1]
        self.assertEqual(row[0], "NEW-1")
        self.assertEqual(row[10], "https://example.com/jobs/NEW-1")
        self.assertEqual(row[20], "Not Reviewed")
        self.assertEqual(row[21], "")

    def test_updates_existing_opportunity_in_place_and_preserves_managed_fields(self):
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
        service = FakeTrackerService(tracker_rows=[existing])
        summary = self.run_upsert(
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
        self.assertEqual(summary["appended"], 0)
        self.assertEqual(summary["updated"], 1)
        self.assertEqual(summary["duplicates_in_run"], 0)
        self.assertEqual(len(service.tracker), 2)
        row = service.tracker[1]
        self.assertEqual(row[1], "New Role")
        self.assertEqual(row[2], "New Company")
        self.assertEqual(row[3], "New Location")
        self.assertEqual(row[9], "old.example; example.com; postingId=111")
        self.assertEqual(row[19], "old-research.example; new-research.example")
        self.assertEqual(row[12], "2020-01-01")
        self.assertEqual(row[20], "Applied")
        self.assertEqual(row[21], "keep my note")

    def test_duplicate_inputs_in_same_run_append_once(self):
        service = FakeTrackerService()
        opp = opportunity()
        summary = self.run_upsert(service, [opp, opp])
        self.assertEqual(summary["appended"], 1)
        self.assertEqual(summary["updated"], 0)
        self.assertEqual(summary["duplicates_in_run"], 1)
        self.assertEqual(len(service.tracker), 2)

    def test_duplicate_existing_opportunity_updates_once(self):
        existing = tracker_row(job_id="JOB-1")
        service = FakeTrackerService(tracker_rows=[existing])
        opp = opportunity(job_id="JOB-1", job_title="Updated Role")
        summary = self.run_upsert(service, [opp, opp])
        self.assertEqual(summary["appended"], 0)
        self.assertEqual(summary["updated"], 1)
        self.assertEqual(summary["duplicates_in_run"], 1)
        self.assertEqual(len(service.tracker), 2)
        self.assertEqual(service.tracker[1][1], "Updated Role")

    def test_preserves_date_discovered_application_status_and_notes(self):
        existing = tracker_row(
            job_id="JOB-1",
            date_discovered="2019-05-05",
            application_status="Interview",
            notes="candidate note",
        )
        service = FakeTrackerService(tracker_rows=[existing])
        summary = self.run_upsert(
            service, [opportunity(job_id="JOB-1", job_title="Changed Role")]
        )
        self.assertEqual(summary["updated"], 1)
        row = service.tracker[1]
        self.assertEqual(row[1], "Changed Role")
        self.assertEqual(row[12], "2019-05-05")
        self.assertEqual(row[20], "Interview")
        self.assertEqual(row[21], "candidate note")

    def test_union_job_sources_without_duplicates(self):
        existing = tracker_row(
            job_id="JOB-1", job_sources="example.com; postingId=111"
        )
        service = FakeTrackerService(tracker_rows=[existing])
        summary = self.run_upsert(
            service,
            [
                opportunity(
                    job_id="JOB-1",
                    job_sources="example.com",
                    source_posting_id="111",
                )
            ],
        )
        self.assertEqual(summary["updated"], 1)
        self.assertEqual(
            service.tracker[1][9], "example.com; postingId=111"
        )

    def test_union_research_sources_without_duplicates(self):
        existing = tracker_row(
            job_id="JOB-1", research_sources="a.example; b.example"
        )
        service = FakeTrackerService(tracker_rows=[existing])
        summary = self.run_upsert(
            service,
            [
                opportunity(
                    job_id="JOB-1",
                    research_sources="b.example; c.example",
                )
            ],
        )
        self.assertEqual(summary["updated"], 1)
        self.assertEqual(
            service.tracker[1][19],
            "a.example; b.example; c.example",
        )

    def test_preserves_existing_url_and_status_when_url_changes(self):
        existing = tracker_row(
            job_id="JOB-1",
            job_url="https://example.com/old",
            url_verification_status="Verified",
        )
        service = FakeTrackerService(tracker_rows=[existing])
        summary = self.run_upsert(
            service,
            [
                opportunity(
                    job_id="JOB-1",
                    job_url="https://example.com/new",
                    url_verification_status="Unavailable",
                )
            ],
        )
        self.assertEqual(summary["appended"], 0)
        self.assertEqual(summary["updated"], 1)
        self.assertEqual(len(summary["url_changes"]), 1)
        change = summary["url_changes"][0]
        self.assertEqual(change["existing_url"], "https://example.com/old")
        self.assertEqual(change["new_url"], "https://example.com/new")
        self.assertEqual(change["existing_status"], "Verified")
        self.assertEqual(change["new_status"], "Unavailable")
        row = service.tracker[1]
        self.assertEqual(row[10], "https://example.com/old")
        self.assertEqual(row[11], "Verified")

    def test_empty_existing_url_accepts_new_url_and_status(self):
        existing = tracker_row(
            job_id="JOB-1", job_url="", url_verification_status=""
        )
        service = FakeTrackerService(tracker_rows=[existing])
        summary = self.run_upsert(
            service,
            [
                opportunity(
                    job_id="JOB-1",
                    job_url="https://example.com/new",
                    url_verification_status="Unavailable",
                )
            ],
        )
        self.assertEqual(summary["updated"], 1)
        self.assertEqual(summary["url_changes"], [])
        row = service.tracker[1]
        self.assertEqual(row[10], "https://example.com/new")
        self.assertEqual(row[11], "Unavailable")

    def test_unchanged_url_updates_verification_status(self):
        existing = tracker_row(
            job_id="JOB-1",
            job_url="https://example.com/JOB-1",
            url_verification_status="Verified",
        )
        service = FakeTrackerService(tracker_rows=[existing])
        summary = self.run_upsert(
            service,
            [
                opportunity(
                    job_id="JOB-1",
                    job_url="https://example.com/JOB-1",
                    url_verification_status="Unavailable",
                )
            ],
        )
        self.assertEqual(summary["updated"], 1)
        self.assertEqual(summary["url_changes"], [])
        self.assertEqual(service.tracker[1][11], "Unavailable")

    def test_ambiguous_match_does_not_merge(self):
        service = FakeTrackerService(
            tracker_rows=[
                tracker_row(job_id="JOB-1", job_title="First"),
                tracker_row(job_id="JOB-1", job_title="Second"),
            ]
        )
        summary = self.run_upsert(
            service, [opportunity(job_id="JOB-1", job_title="Third")]
        )
        self.assertEqual(len(summary["ambiguous"]), 1)
        self.assertEqual(summary["appended"], 0)
        self.assertEqual(summary["updated"], 0)
        self.assertEqual(len(service.tracker), 3)

    def test_dry_run_single_new_opportunity_is_accurately_counted(self):
        service = FakeTrackerService()
        summary = self.run_upsert(service, [opportunity()], dry_run=True)
        self.assertEqual(summary["appended"], 1)
        self.assertEqual(summary["updated"], 0)
        self.assertEqual(summary["duplicates_in_run"], 0)
        self.assertEqual(service.append_calls, [])
        self.assertEqual(service.update_calls, [])
        record = js.finalize_run_record(
            {}, summary, 1, "2026-12-07 00:00:00"
        )
        self.assertEqual(record["new_opportunities"], 1)
        self.assertEqual(record["previously_known_opportunities"], 0)
        self.assertEqual(record["run_status"], "Completed")

    def test_dry_run_duplicate_inputs_are_recognized(self):
        service = FakeTrackerService()
        opp = opportunity()
        summary = self.run_upsert(service, [opp, opp], dry_run=True)
        self.assertEqual(summary["appended"], 1)
        self.assertEqual(summary["updated"], 0)
        self.assertEqual(summary["duplicates_in_run"], 1)
        self.assertEqual(service.append_calls, [])
        self.assertEqual(service.update_calls, [])
        record = js.finalize_run_record(
            {}, summary, 2, "2026-12-07 00:00:00"
        )
        self.assertEqual(record["new_opportunities"], 1)
        self.assertEqual(record["previously_known_opportunities"], 0)
        self.assertEqual(record["jobs_discovered"], 1)
        self.assertEqual(record["run_status"], "Completed")
        self.assertIn("1 duplicate record", record["errors_and_limitations"])

    def test_validation_failure_after_append_still_counts_appended(self):
        service = FakeTrackerService(fail_validation=True)
        summary = self.run_upsert(service, [opportunity()])
        self.assertEqual(summary["appended"], 1)
        self.assertEqual(summary["updated"], 0)
        self.assertEqual(summary["errors"], [])
        self.assertEqual(len(summary["validation_errors"]), 1)
        self.assertEqual(len(service.tracker), 2)
        record = js.finalize_run_record(
            {}, summary, 1, "2026-12-07 00:00:00"
        )
        self.assertEqual(record["new_opportunities"], 1)
        self.assertEqual(record["run_status"], "Partial")
        self.assertEqual(record["google_sheets_status"], "PARTIAL")
        self.assertIn("post-append validation failed", record["errors_and_limitations"])

    def test_finalize_run_record_overrides_stale_derived_fields(self):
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
            record, summary, 5, "2026-12-07 00:00:00"
        )
        self.assertEqual(result["run_status"], "Completed")
        self.assertEqual(result["google_sheets_status"], "OK")
        self.assertEqual(result["new_opportunities"], 2)
        self.assertEqual(result["previously_known_opportunities"], 1)
        self.assertEqual(result["candidate_profile_version"], "candidate-v1")
        self.assertEqual(result["run_summary"], "operator summary")

    def test_finalize_run_record_reports_partial_and_notes(self):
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
            {}, summary, 3, "2026-12-07 00:00:00"
        )
        self.assertEqual(result["run_status"], "Partial")
        self.assertEqual(result["google_sheets_status"], "PARTIAL")
        self.assertEqual(result["new_opportunities"], 1)
        self.assertEqual(result["previously_known_opportunities"], 0)
        self.assertEqual(result["jobs_discovered"], 2)
        self.assertIn("post-append validation failed", result["errors_and_limitations"])
        self.assertIn("URL discrepancy", result["errors_and_limitations"])
        self.assertIn("1 duplicate record", result["errors_and_limitations"])

    def test_finalize_run_record_preserves_operator_supplied_jobs_discovered(self):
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
            {"jobs_discovered": 42}, summary, 5, "2026-12-07 00:00:00"
        )
        self.assertEqual(result["jobs_discovered"], 42)

    def test_failed_sync_record_blanks_stale_derived_counts(self):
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
        self.assertEqual(record["run_status"], "Failed")
        self.assertEqual(record["google_sheets_status"], "FAILED")
        self.assertIsNone(record["new_opportunities"])
        self.assertIsNone(record["previously_known_opportunities"])
        self.assertEqual(record["candidate_profile_version"], "candidate-v1")
        row = js.build_run_row(record)
        self.assertEqual(row[14], "")
        self.assertEqual(row[15], "")

    def test_add_source_id_normalizes_posting_id_formats(self):
        self.assertEqual(
            js.add_source_id("posting id: 111", "111"), "postingId=111"
        )
        self.assertEqual(
            js.add_source_id("postingId=111", "111"), "postingId=111"
        )
        self.assertEqual(js.add_source_id("111", "111"), "postingId=111")
        self.assertEqual(
            js.add_source_id("example.com; 111", "111"),
            "example.com; postingId=111",
        )
        self.assertEqual(
            js.add_source_id("example.com", "111"),
            "example.com; postingId=111",
        )
        self.assertEqual(
            js.union_sources("posting id: 111", "postingId=111"),
            "posting id: 111",
        )


class CreateSafetyTests(unittest.TestCase):
    def test_create_rejects_duplicate_sheet_names_before_creating(self):
        service = FakeTrackerService()
        args = argparse.Namespace(
            title="Test",
            tracker_sheet="Same",
            run_history_sheet="Same",
            confirm_create_new_spreadsheet=True,
        )
        original_get_service = js.get_service
        js.get_service = lambda: service
        try:
            with self.assertRaises(js.JobQuestSheetsError) as ctx:
                js.cmd_create(args)
        finally:
            js.get_service = original_get_service
        self.assertIn("distinct", str(ctx.exception))
        self.assertEqual(service.create_calls, 0)

    def test_create_rejects_empty_sheet_names_before_creating(self):
        service = FakeTrackerService()
        args = argparse.Namespace(
            title="Test",
            tracker_sheet="",
            run_history_sheet="Run History",
            confirm_create_new_spreadsheet=True,
        )
        original_get_service = js.get_service
        js.get_service = lambda: service
        try:
            with self.assertRaises(js.JobQuestSheetsError) as ctx:
                js.cmd_create(args)
        finally:
            js.get_service = original_get_service
        self.assertIn("non-empty", str(ctx.exception))
        self.assertEqual(service.create_calls, 0)

    def test_create_prints_id_before_later_failure(self):
        service = FakeTrackerService(fail_batch_update=True)
        args = argparse.Namespace(
            title="Test",
            tracker_sheet="Tracker",
            run_history_sheet="Run History",
            confirm_create_new_spreadsheet=True,
        )
        original_get_service = js.get_service
        js.get_service = lambda: service
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer):
                with self.assertRaises(RuntimeError):
                    js.cmd_create(args)
        finally:
            js.get_service = original_get_service
        self.assertEqual(service.create_calls, 1)
        self.assertIn("created-test-id", buffer.getvalue())


class LoadJsonErrorTests(unittest.TestCase):
    def test_invalid_utf8_is_wrapped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_bytes(b"\xff\xfe{")
            with self.assertRaises(js.JobQuestSheetsError) as ctx:
                js.load_json(path)
        self.assertIn("not valid UTF-8", str(ctx.exception))

    def test_unreadable_path_is_wrapped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "directory"
            path.mkdir()
            with self.assertRaises(js.JobQuestSheetsError) as ctx:
                js.load_json(path)
        self.assertIn("could not read", str(ctx.exception))


class SyncCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = Path(self.tmp.name) / "sheets.json"
        self.config.write_text(
            json.dumps(
                {
                    "google_sheets": {
                        "spreadsheet_id": "1" + "0" * 43,
                        "tracker_sheet": "Tracker",
                        "run_history_sheet": "Run History",
                    }
                }
            ),
            encoding="utf-8",
        )

    def make_args(self, opportunities, run_record, dry_run=False):
        opps = Path(self.tmp.name) / "opps.json"
        opps.write_text(json.dumps(opportunities), encoding="utf-8")
        run_path = Path(self.tmp.name) / "run.json"
        run_path.write_text(json.dumps(run_record), encoding="utf-8")
        return argparse.Namespace(
            config=str(self.config),
            spreadsheet_id=None,
            tracker_sheet=None,
            run_history_sheet=None,
            allow_spreadsheet_override=True,
            opportunities=str(opps),
            run_record=str(run_path),
            dry_run=dry_run,
        )

    def test_sync_run_history_failure_records_partial_and_keeps_tracker(self):
        service = FakeTrackerService()
        service.run_history_failures = 1
        args = self.make_args([opportunity()], {})
        original_get_service = js.get_service
        js.get_service = lambda: service
        stdout = io.StringIO()
        stderr = io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                exit_code = js.cmd_sync(args)
        finally:
            js.get_service = original_get_service
        self.assertEqual(exit_code, 1)
        self.assertEqual(len(service.tracker), 2)
        self.assertEqual(len(service.run), 2)
        partial = service.run[1]
        self.assertEqual(partial[2], "Partial")
        self.assertEqual(partial[16], "PARTIAL")
        self.assertEqual(partial[14], 1)
        self.assertEqual(partial[15], 0)
        self.assertIn("Run History could not be appended", partial[18])
        self.assertIn("Tracker updates were applied", stderr.getvalue())
        self.assertIn("tracker", stdout.getvalue())

    def test_sync_run_history_failure_without_partial_record_is_reported(self):
        service = FakeTrackerService(run_history_failures=99)
        args = self.make_args([opportunity()], {})
        original_get_service = js.get_service
        js.get_service = lambda: service
        stdout = io.StringIO()
        stderr = io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                exit_code = js.cmd_sync(args)
        finally:
            js.get_service = original_get_service
        self.assertEqual(exit_code, 1)
        self.assertEqual(len(service.tracker), 2)
        self.assertEqual(len(service.run), 1)
        self.assertIn("not_recorded", stdout.getvalue())
        self.assertIn("Tracker updates were applied", stderr.getvalue())
        self.assertIn("no Run History record could be written", stderr.getvalue())

    def test_sync_run_history_failure_with_existing_run_id_does_not_duplicate(self):
        service = FakeTrackerService(
            run_rows=[["RUN-CUSTOM"] + [""] * 19]
        )
        service.run_history_failures = 1
        args = self.make_args([opportunity()], {"run_id": "RUN-CUSTOM"})
        original_get_service = js.get_service
        js.get_service = lambda: service
        stdout = io.StringIO()
        stderr = io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                exit_code = js.cmd_sync(args)
        finally:
            js.get_service = original_get_service
        self.assertEqual(exit_code, 1)
        self.assertEqual(len(service.tracker), 2)
        self.assertEqual(len(service.run), 2)  # header + existing row only
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["run_history_status"], "already_present")
        self.assertEqual(service.run[1][0], "RUN-CUSTOM")
        self.assertIn("not appending a duplicate", stderr.getvalue())

    def test_sync_success_appends_tracker_and_run_history(self):
        service = FakeTrackerService()
        args = self.make_args([opportunity()], {})
        original_get_service = js.get_service
        js.get_service = lambda: service
        stdout = io.StringIO()
        stderr = io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                exit_code = js.cmd_sync(args)
        finally:
            js.get_service = original_get_service
        self.assertEqual(exit_code, 0)
        self.assertEqual(len(service.tracker), 2)
        self.assertEqual(len(service.run), 2)
        record = service.run[1]
        self.assertEqual(record[2], "Completed")
        self.assertEqual(record[16], "OK")
        self.assertEqual(record[7], 1)  # Jobs Discovered
        self.assertEqual(record[14], 1)  # New Opportunities
        self.assertEqual(record[15], 0)  # Previously Known Opportunities
        self.assertEqual(record[18], "")

    def test_sync_duplicate_inputs_are_counted_once_without_duplicate_rows(self):
        service = FakeTrackerService()
        opp = opportunity()
        args = self.make_args([opp, opp], {})
        original_get_service = js.get_service
        js.get_service = lambda: service
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
                io.StringIO()
            ):
                exit_code = js.cmd_sync(args)
        finally:
            js.get_service = original_get_service
        self.assertEqual(exit_code, 0)
        self.assertEqual(len(service.tracker), 2)
        record = service.run[1]
        self.assertEqual(record[7], 1)  # Jobs Discovered (one unique record)
        self.assertEqual(record[14], 1)  # New Opportunities
        self.assertEqual(record[15], 0)  # Previously Known Opportunities
        self.assertIn("1 duplicate record", record[18])

    def test_sync_dry_run_does_not_write_and_plans_accurate_counts(self):
        service = FakeTrackerService()
        opp = opportunity()
        args = self.make_args([opp, opp], {}, dry_run=True)
        original_get_service = js.get_service
        js.get_service = lambda: service
        stdout = io.StringIO()
        stderr = io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                exit_code = js.cmd_sync(args)
        finally:
            js.get_service = original_get_service
        self.assertEqual(exit_code, 0)
        self.assertEqual(service.append_calls, [])
        self.assertEqual(service.update_calls, [])
        self.assertEqual(service.batch_updates, [])
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["tracker"]["appended"], 1)
        self.assertEqual(payload["tracker"]["duplicates_in_run"], 1)
        self.assertEqual(payload["run_record"]["new_opportunities"], 1)
        self.assertEqual(payload["run_record"]["previously_known_opportunities"], 0)
        self.assertEqual(payload["run_record"]["jobs_discovered"], 1)
        self.assertEqual(payload["run_record"]["run_status"], "Completed")

    def test_sync_validation_failure_after_append_is_partial_with_row_present(self):
        service = FakeTrackerService(fail_validation=True)
        args = self.make_args([opportunity()], {})
        original_get_service = js.get_service
        js.get_service = lambda: service
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
                io.StringIO()
            ):
                exit_code = js.cmd_sync(args)
        finally:
            js.get_service = original_get_service
        self.assertEqual(exit_code, 2)
        self.assertEqual(len(service.tracker), 2)
        self.assertEqual(len(service.run), 2)
        record = service.run[1]
        self.assertEqual(record[2], "Partial")
        self.assertEqual(record[16], "PARTIAL")
        self.assertEqual(record[14], 1)
        self.assertIn("post-append validation failed", record[18])


if __name__ == "__main__":
    unittest.main()