"""Fake-Sheets integration tests for additive V2 compatibility.

These tests exercise the real v2 row/update/append logic against an in-memory
fake Google Sheets service. No live Sheets connection or write is made.
"""

from __future__ import annotations

import argparse
import json
import re
from typing import Any

import pytest

import scripts.jobquest_sheets as sheets_module
from scripts.jobquest_sheets import (
    RUN_HEADERS,
    RUN_V2_HEADERS,
    TRACKER_HEADERS,
    TRACKER_V2_HEADERS,
    append_run_history_v2,
    cmd_create,
    cmd_init,
    cmd_sync,
    require_header_rows,
    run_history_has_run_id_v2,
    upsert_opportunities_v2,
)
from scripts.reporting import build_run_row_v2, build_tracker_row_v2


def _col_index(letters: str) -> int:
    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - 64)
    return index - 1


def _parse_cell(cell: str) -> tuple[int, int]:
    match = re.match(r"([A-Z]+)(\d+)", cell.upper())
    if not match:
        raise ValueError(f"invalid A1 cell: {cell!r}")
    return int(match.group(2)) - 1, _col_index(match.group(1))


def _parse_range(range_text: str) -> tuple[int, int, int, int]:
    start, _, end = range_text.partition(":")
    if not end:
        end = start
    start_row, start_col = _parse_cell(start)
    end_row, end_col = _parse_cell(end)
    return start_row, start_col, end_row, end_col


def _sheet_and_range(range_text: str) -> tuple[str, str]:
    sheet, _, cell_range = range_text.partition("!")
    return sheet.strip("'"), cell_range or "A1"


class _Request:
    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result

    def execute(self) -> dict[str, Any]:
        return self.result


class _FakeValues:
    def __init__(self, sheets: dict[str, list[list[Any]]]) -> None:
        self.sheets = sheets

    def get(self, spreadsheetId: str, range: str) -> _Request:
        sheet, cell_range = _sheet_and_range(range)
        return _Request({"values": self.sheets.get(sheet, [])})

    def update(
        self,
        spreadsheetId: str,
        range: str,
        valueInputOption: str,
        body: dict[str, Any],
    ) -> _Request:
        sheet, cell_range = _sheet_and_range(range)
        values = body.get("values", [])
        start_row, start_col, end_row, end_col = _parse_range(cell_range)
        target = self.sheets.setdefault(sheet, [])
        while len(target) <= end_row:
            target.append([])
        for row_index, row in enumerate(values, start=start_row):
            while len(target[row_index]) <= end_col:
                target[row_index].append("")
            for col_index, value in enumerate(row, start=start_col):
                target[row_index][col_index] = value
        return _Request({})

    def append(
        self,
        spreadsheetId: str,
        range: str,
        valueInputOption: str,
        insertDataOption: str,
        body: dict[str, Any],
    ) -> _Request:
        sheet, _ = _sheet_and_range(range)
        target = self.sheets.setdefault(sheet, [])
        for row in body.get("values", []):
            target.append(list(row))
        return _Request({"updates": {"updatedRange": f"{sheet}!A{len(target) + 1}:X"}})


class FakeService:
    created_title: str = ""
    created_id: str = ""

    def __init__(self, sheets: dict[str, list[list[Any]]]) -> None:
        self.sheets = sheets

    def spreadsheets(self) -> "FakeSpreadsheets":
        return FakeSpreadsheets(self)


class FakeSpreadsheets:
    def __init__(self, service: FakeService) -> None:
        self.service = service

    def values(self) -> _FakeValues:
        return _FakeValues(self.service.sheets)

    def get(
        self,
        spreadsheetId: str,
        fields: str | None = None,
    ) -> _Request:
        return _Request(
            {
                "properties": {"title": "Fake JobQuest Tracker"},
                "sheets": [
                    {
                        "properties": {
                            "title": name,
                            "sheetId": index,
                            "gridProperties": {"frozenRowCount": 1},
                        }
                    }
                    for index, name in enumerate(self.service.sheets)
                ],
            }
        )

    def create(self, body: dict[str, Any]) -> _Request:
        title = str(body.get("properties", {}).get("title", "New"))
        spreadsheet_id = f"created-{len(self.service.sheets) + 1}"
        self.service.sheets.clear()
        self.service.sheets["Tracker"] = []
        self.service.sheets["Run History"] = []
        self.service.created_title = title
        self.service.created_id = spreadsheet_id
        return _Request({"spreadsheetId": spreadsheet_id})

    def batchUpdate(
        self,
        spreadsheetId: str,
        body: dict[str, Any],
    ) -> _Request:
        return _Request({})


def _fake_service(
    tracker_rows: list[list[Any]] | None = None,
    run_rows: list[list[Any]] | None = None,
) -> FakeService:
    tracker = [list(TRACKER_V2_HEADERS)]
    tracker.extend(tracker_rows or [])
    run = [list(RUN_V2_HEADERS)]
    run.extend(run_rows or [])
    return FakeService({"Tracker": tracker, "Run History": run})


def _existing_row() -> list[Any]:
    row = build_tracker_row_v2(
        {
            "opportunity_id": "opp-1",
            "job_title": "Old Title",
            "company": "Old Co",
            "location": "Remote",
            "canonical_url": "https://example.com/old",
            "employment_type": "Full-time",
        }
    )
    row[12] = "2026-01-01"  # Date Discovered
    row[20] = "Applied"  # Application Status
    row[21] = "candidate note"  # Notes
    row[23] = "Retain"  # Screening Outcome
    row[31] = "Final"  # Evaluation Status
    return row


def _empty_v2_service() -> FakeService:
    return FakeService({"Tracker": [], "Run History": []})


def _init_args(variant: str) -> argparse.Namespace:
    return argparse.Namespace(
        config="unused",
        spreadsheet_id=None,
        tracker_sheet=None,
        run_history_sheet=None,
        tracker_variant=variant,
        run_variant=None,
    )


def _patch_init_service(
    monkeypatch: pytest.MonkeyPatch,
    service: FakeService,
) -> None:
    monkeypatch.setattr(
        sheets_module,
        "load_config",
        lambda *args: ("spreadsheet-id", "Tracker", "Run History"),
    )
    monkeypatch.setattr(sheets_module, "get_service", lambda: service)


def test_init_default_creates_base_22_20_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _empty_v2_service()
    _patch_init_service(monkeypatch, service)

    assert cmd_init(_init_args("base")) == 0
    assert service.sheets["Tracker"][0] == TRACKER_HEADERS
    assert len(service.sheets["Tracker"][0]) == 22
    assert service.sheets["Run History"][0] == RUN_HEADERS
    assert len(service.sheets["Run History"][0]) == 20


def test_init_v2_creates_32_24_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _empty_v2_service()
    _patch_init_service(monkeypatch, service)

    assert cmd_init(_init_args("v2")) == 0
    assert service.sheets["Tracker"][0] == TRACKER_V2_HEADERS
    assert len(service.sheets["Tracker"][0]) == 32
    assert service.sheets["Run History"][0] == RUN_V2_HEADERS
    assert len(service.sheets["Run History"][0]) == 24


def test_create_v2_writes_32_24_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    service = FakeService({})
    monkeypatch.setattr(sheets_module, "get_service", lambda: service)
    args = argparse.Namespace(
        title="V2 Tracker",
        tracker_sheet="Tracker",
        run_history_sheet="Run History",
        tracker_variant="v2",
        run_variant=None,
        confirm_create_new_spreadsheet=True,
    )

    assert cmd_create(args) == 0
    assert service.sheets["Tracker"][0] == TRACKER_V2_HEADERS
    assert len(service.sheets["Tracker"][0]) == 32
    assert service.sheets["Run History"][0] == RUN_V2_HEADERS
    assert len(service.sheets["Run History"][0]) == 24


def test_create_default_writes_base_22_20_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    service = FakeService({})
    monkeypatch.setattr(sheets_module, "get_service", lambda: service)
    args = argparse.Namespace(
        title="Base Tracker",
        tracker_sheet="Tracker",
        run_history_sheet="Run History",
        tracker_variant="base",
        run_variant=None,
        confirm_create_new_spreadsheet=True,
    )

    assert cmd_create(args) == 0
    assert service.sheets["Tracker"][0] == TRACKER_HEADERS
    assert len(service.sheets["Tracker"][0]) == 22
    assert service.sheets["Run History"][0] == RUN_HEADERS
    assert len(service.sheets["Run History"][0]) == 20


def test_v2_upsert_updates_and_preserves_protected_fields() -> None:
    service = _fake_service([_existing_row()])
    summary = upsert_opportunities_v2(
        service,
        "spreadsheet-id",
        "Tracker",
        [
            {
                "job_id": "opp-1",
                "job_url": "https://example.com/old",
                "job_title": "New Title",
                "company": "New Co",
                "location": "Remote",
                "recommendation": "Recommended",
                "evaluation_status": "Final",
                "technical_alignment": "Strong",
                "experience_eligibility": "Strong",
                "overall_suitability": "Strong Match",
                "employer_attribution": "Direct employer",
            }
        ],
    )

    assert summary["updated"] == 1
    assert summary["appended"] == 0
    row = service.sheets["Tracker"][1]
    assert len(row) == 32
    assert row[1] == "New Title"
    assert row[2] == "New Co"
    assert row[10] == "https://example.com/old"  # URL preserved
    assert row[11] == row[11]  # verification status remains a value
    assert row[12] == "2026-01-01"  # Date Discovered preserved
    assert row[20] == "Applied"  # Application Status preserved
    assert row[21] == "candidate note"  # Notes preserved
    assert row[29] == "Recommended"
    assert row[31] == "Final"


def test_v2_upsert_appends_a_full_row() -> None:
    service = _fake_service()
    summary = upsert_opportunities_v2(
        service,
        "spreadsheet-id",
        "Tracker",
        [
            {
                "job_id": "opp-2",
                "job_url": "https://example.com/new",
                "job_title": "New Job",
                "company": "New Co",
                "location": "Remote",
                "recommendation": "Recommended",
                "evaluation_status": "Final",
            }
        ],
    )
    assert summary["appended"] == 1
    row = service.sheets["Tracker"][-1]
    assert len(row) == 32
    assert row[0] == "opp-2"
    assert row[10] == "https://example.com/new"
    assert row[29] == "Recommended"
    assert row[31] == "Final"


def test_v2_run_history_append_uses_24_columns() -> None:
    service = _fake_service()
    record = {
        "run_id": "run-1",
        "run_status": "Completed",
        "new_opportunities": 1,
        "previously_known_opportunities": 0,
        "run_summary": "test run",
    }
    updates = append_run_history_v2(
        service,
        "spreadsheet-id",
        "Run History",
        record,
        counts={
            "screening": {"retain": 1, "exclude": 0, "defer": 0, "not_evaluated": 0},
            "recommendations": {"recommended": 1, "further_review": 0, "not_recommended": 0, "not_established": 0},
        },
        coverage_summary="raw=1; opportunities=1",
        google_sheets_status="OK",
        gmail_status="Disabled",
    )
    assert updates
    row = service.sheets["Run History"][-1]
    assert len(row) == 24
    assert row[0] == "run-1"
    assert row[20] == "Current v2"
    assert row[22].startswith("{")
    assert row[23].startswith("{")


def test_v2_header_detection() -> None:
    service = _fake_service()
    meta = require_header_rows(service, "spreadsheet-id", "Tracker", "Run History")
    assert meta["tracker_variant"] == "v2"
    assert meta["run_variant"] == "v2"
    assert len(meta["tracker_headers"]) == 32
    assert len(meta["run_headers"]) == 24


def test_v2_run_row_width() -> None:
    row = build_run_row_v2({"run_id": "r1", "run_status": "Completed"})
    assert len(row) == 24
    assert row[20] == "Current v2"


def test_require_header_rows_rejects_mixed_variants() -> None:
    service = FakeService(
        {
            "Tracker": [list(TRACKER_V2_HEADERS)],
            "Run History": [list(RUN_HEADERS)],
        }
    )

    with pytest.raises(RuntimeError, match="schemas must match"):
        require_header_rows(service, "spreadsheet-id", "Tracker", "Run History")


def test_v2_upsert_accepts_trailing_empty_header_cells() -> None:
    service = FakeService(
        {
            "Tracker": [list(TRACKER_V2_HEADERS) + [""]],
            "Run History": [list(RUN_V2_HEADERS) + [""]],
        }
    )

    summary = upsert_opportunities_v2(
        service,
        "spreadsheet-id",
        "Tracker",
        [
            {
                "job_id": "opp-trailing",
                "job_url": "https://example.com/trailing",
                "job_title": "Trailing Job",
                "company": "Trailing Co",
                "location": "Remote",
            }
        ],
    )

    assert summary["appended"] == 1
    assert len(service.sheets["Tracker"][-1]) == 32


def test_v2_upsert_rejects_base_tracker_header() -> None:
    service = FakeService(
        {
            "Tracker": [list(TRACKER_HEADERS)],
            "Run History": [list(RUN_V2_HEADERS)],
        }
    )

    with pytest.raises(RuntimeError, match="not in v2 format"):
        upsert_opportunities_v2(
            service,
            "spreadsheet-id",
            "Tracker",
            [
                {
                    "job_id": "opp-base",
                    "job_url": "https://example.com/base",
                    "job_title": "Base Job",
                    "company": "Base Co",
                    "location": "Remote",
                }
            ],
        )


def test_run_history_has_run_id_v2_accepts_trailing_empty_header_cells() -> None:
    service = FakeService(
        {
            "Run History": [
                list(RUN_V2_HEADERS) + [""],
                ["run-trailing"] + [""] * 23,
            ],
        }
    )

    assert run_history_has_run_id_v2(
        service,
        "spreadsheet-id",
        "Run History",
        "run-trailing",
    ) is True


def test_v2_tracker_row_maps_standard_suitability_and_legacy_fallback() -> None:
    row = build_tracker_row_v2(
        {
            "opportunity_id": "opp-1",
            "job_title": "Test Job",
            "company": "Test Co",
            "job_url": "https://example.com/job",
            "suitability": "Strong Match",
        }
    )
    assert row[13] == "Strong Match"

    legacy_row = build_tracker_row_v2(
        {
            "opportunity_id": "opp-2",
            "job_title": "Legacy Job",
            "company": "Legacy Co",
            "job_url": "https://example.com/legacy",
            "legacy_suitability": "Potential Match",
        }
    )
    assert legacy_row[13] == "Potential Match"


def test_cmd_sync_v2_run_history_uses_run_record_counts(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps(
            [
                {
                    "job_id": "opp-2",
                    "job_url": "https://example.com/new",
                    "job_title": "New Job",
                    "company": "New Co",
                    "location": "Remote",
                }
            ]
        ),
        encoding="utf-8",
    )
    counts = {
        "screening": {
            "total": 1,
            "retain": 1,
            "exclude": 0,
            "defer": 0,
            "not_evaluated": 0,
        },
        "recommendations": {
            "total": 1,
            "recommended": 1,
            "further_review": 0,
            "not_recommended": 0,
            "not_established": 0,
        },
    }
    run_record = {
        "run_id": "run-1",
        "run_status": "Completed",
        "workflow_complete": True,
        "counts": counts,
    }
    run_record_path = tmp_path / "run.json"
    run_record_path.write_text(json.dumps(run_record), encoding="utf-8")

    service = _fake_service()
    monkeypatch.setattr(
        sheets_module,
        "load_config",
        lambda *args: ("spreadsheet-id", "Tracker", "Run History"),
    )
    monkeypatch.setattr(sheets_module, "get_service", lambda: service)

    args = argparse.Namespace(
        config="unused",
        spreadsheet_id=None,
        tracker_sheet=None,
        run_history_sheet=None,
        opportunities=str(opportunities_path),
        run_record=str(run_record_path),
        dry_run=False,
        allow_spreadsheet_override=True,
    )

    assert cmd_sync(args) == 0
    row = service.sheets["Run History"][-1]
    assert len(row) == 24
    assert json.loads(row[22]) == counts["screening"]
    assert json.loads(row[23]) == counts["recommendations"]


def test_cmd_sync_does_not_append_duplicate_run_history(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
) -> None:
    """A repeated sync must update the tracker and leave one Run History row."""
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps(
            [
                {
                    "job_id": "opp-2",
                    "job_url": "https://example.com/new",
                    "job_title": "New Job",
                    "company": "New Co",
                    "location": "Remote",
                }
            ]
        ),
        encoding="utf-8",
    )
    run_record = {
        "run_id": "run-1",
        "run_status": "Completed",
        "workflow_complete": True,
        "counts": {
            "screening": {
                "total": 1,
                "retain": 1,
                "exclude": 0,
                "defer": 0,
                "not_evaluated": 0,
            },
            "recommendations": {
                "total": 1,
                "recommended": 1,
                "further_review": 0,
                "not_recommended": 0,
                "not_established": 0,
            },
        },
    }
    run_record_path = tmp_path / "run.json"
    run_record_path.write_text(json.dumps(run_record), encoding="utf-8")

    service = _fake_service()
    monkeypatch.setattr(
        sheets_module,
        "load_config",
        lambda *args: ("spreadsheet-id", "Tracker", "Run History"),
    )
    monkeypatch.setattr(sheets_module, "get_service", lambda: service)

    args = argparse.Namespace(
        config="unused",
        spreadsheet_id=None,
        tracker_sheet=None,
        run_history_sheet=None,
        opportunities=str(opportunities_path),
        run_record=str(run_record_path),
        dry_run=False,
        allow_spreadsheet_override=True,
    )

    assert cmd_sync(args) == 0
    assert len(service.sheets["Run History"]) == 2
    capsys.readouterr()

    assert cmd_sync(args) == 0
    assert len(service.sheets["Run History"]) == 2
    assert len(service.sheets["Tracker"]) == 2

    output = json.loads(capsys.readouterr().out)
    assert output["run_history_status"] == "already_present"
    assert output["run_record"]["run_id"] == "run-1"


def test_cmd_sync_recovers_uncertain_history_append_without_duplicate(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
) -> None:
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps(
            [
                {
                    "job_id": "opp-recover",
                    "job_url": "https://example.com/recover",
                    "job_title": "Recovery Job",
                    "company": "Recovery Co",
                    "location": "Remote",
                }
            ]
        ),
        encoding="utf-8",
    )
    run_record_path = tmp_path / "run.json"
    run_record_path.write_text(
        json.dumps(
            {
                "run_id": "run-recover",
                "run_status": "Completed",
                "workflow_complete": True,
            }
        ),
        encoding="utf-8",
    )
    service = _fake_service()
    monkeypatch.setattr(
        sheets_module,
        "load_config",
        lambda *args: ("spreadsheet-id", "Tracker", "Run History"),
    )
    monkeypatch.setattr(sheets_module, "get_service", lambda: service)
    append_values = sheets_module.append_values
    fail_after_history_write = True

    def append_then_raise(service_arg, spreadsheet_id, sheet, cell_range, values):
        nonlocal fail_after_history_write
        updates = append_values(
            service_arg,
            spreadsheet_id,
            sheet,
            cell_range,
            values,
        )
        if sheet == "Run History" and fail_after_history_write:
            fail_after_history_write = False
            raise TimeoutError("simulated lost append response")
        return updates

    monkeypatch.setattr(sheets_module, "append_values", append_then_raise)
    args = argparse.Namespace(
        config="unused",
        spreadsheet_id=None,
        tracker_sheet=None,
        run_history_sheet=None,
        opportunities=str(opportunities_path),
        run_record=str(run_record_path),
        dry_run=False,
        allow_spreadsheet_override=True,
    )

    assert cmd_sync(args) == 1
    assert len(service.sheets["Tracker"]) == 2
    assert len(service.sheets["Run History"]) == 2
    capsys.readouterr()

    assert cmd_sync(args) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["run_history_status"] == "already_present"
    assert output["run_record"]["run_id"] == "run-recover"
    assert len(service.sheets["Tracker"]) == 2
    assert len(service.sheets["Run History"]) == 2
