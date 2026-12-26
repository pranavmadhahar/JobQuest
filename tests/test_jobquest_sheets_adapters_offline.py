"""Offline tests for the full-pipeline Sheets adapters.

These tests exercise the actual _SheetsTrackerWriter and
_SheetsRunHistoryWriter classes against an in-memory fake Google Sheets API.
They cover base 22/20 and v2 32/24 workbooks, row conversion, protected-field
preservation, header compatibility, and failure handling.
"""

from __future__ import annotations

import pytest

import scripts.jobquest_sheets as jobquest_sheets
from scripts.jobquest_run import (
    _SheetsRunHistoryWriter,
    _SheetsTrackerWriter,
)
from scripts.jobquest_sheets import (
    RUN_HEADERS,
    RUN_V2_HEADERS,
    TRACKER_HEADERS,
    TRACKER_V2_HEADERS,
)
from scripts.reporting import build_run_row_v2, build_tracker_row_v2
from tests.test_jobquest_sheets_v2_fake import FakeService


def _service(
    tracker_headers: list[str],
    run_headers: list[str],
    tracker_rows: list[list[object]] | None = None,
    run_rows: list[list[object]] | None = None,
) -> FakeService:
    return FakeService(
        {
            "Tracker": [list(tracker_headers), *(tracker_rows or [])],
            "Run History": [list(run_headers), *(run_rows or [])],
        }
    )


def _tracker_row(**overrides: object) -> list[object]:
    values: dict[str, object] = {
        "opportunity_id": "opp-1",
        "job_title": "Old Title",
        "company": "Old Co",
        "location": "Remote",
        "canonical_url": "https://example.com/old",
        "job_url": "https://example.com/old",
        "first_seen_at": "2026-01-01",
        "date_discovered": "2026-01-01",
        "suitability": "Good potential",
        "confidence": "High",
        "job_sources": "LinkedIn",
    }
    values.update(overrides)
    row = build_tracker_row_v2(
        values,
        application_status=str(overrides.get("application_status", "Not Reviewed")),
        notes=str(overrides.get("notes", "")),
    )
    # build_tracker_row_v2 exposes the base suitability/confidence/URL-status
    # columns separately from the v2 evaluation fields. Fill the base-required
    # values so the same fixture can be used for both 22- and 32-column rows.
    row[11] = str(overrides.get("url_verification_status", "Available but not verified"))
    row[13] = str(overrides.get("suitability", "Good potential"))
    row[14] = str(overrides.get("confidence", "High"))
    return row


def _final_tracker_row(
    opportunity_id: str,
    job_url: str,
    overall_suitability: str,
) -> list[object]:
    row = build_tracker_row_v2(
        {
            "opportunity_id": opportunity_id,
            "job_title": "Final Job",
            "company": "Final Co",
            "location": "Remote",
            "job_url": job_url,
            "canonical_url": job_url,
            "confidence": "Medium",
        },
        evaluation={
            "stage": "FINAL",
            "finalization_status": "FINALIZED",
            "technical_alignment": "Insufficient Evidence",
            "experience_eligibility": "Insufficient Evidence",
            "overall_suitability": overall_suitability,
            "experience_flexibility": "Not Established",
            "recommendation": "Further Review",
            "confidence": "Medium",
        },
    )
    row[11] = "Available but not verified"
    return row


def _run_row(run_id: str, **overrides: object) -> list[object]:
    record: dict[str, object] = {
        "run_id": run_id,
        "run_status": "Completed",
        "run_summary": "adapter test",
    }
    record.update(overrides)
    return build_run_row_v2(record)


def test_base_tracker_adapter_converts_v2_rows_to_base_upserts() -> None:
    existing = _tracker_row(
        application_status="Applied",
        notes="candidate note",
    )[:22]
    existing[12] = "2026-01-01"
    service = _service(TRACKER_HEADERS, RUN_HEADERS, [existing])
    writer = _SheetsTrackerWriter(service, "spreadsheet-id", "Tracker")

    updated = _tracker_row(
        job_title="New Title",
        company="New Co",
        job_url="https://example.com/new",
        canonical_url="https://example.com/new",
    )
    new = _tracker_row(
        opportunity_id="opp-2",
        job_title="New Job",
        company="New Co 2",
        job_url="https://example.com/new-job",
        canonical_url="https://example.com/new-job",
        evaluation_status="Final",
        recommendation="Recommended",
    )

    assert writer.write("run-1", {"tracker_rows": [updated, new]}) == "written"

    rows = service.sheets["Tracker"]
    assert len(rows) == 3
    assert len(rows[1]) == 22
    assert rows[1][1] == "New Title"
    assert rows[1][2] == "New Co"
    assert rows[1][10] == "https://example.com/old"  # URL preserved
    assert rows[1][12] == "2026-01-01"  # Date Discovered preserved
    assert rows[1][20] == "Applied"  # Application Status preserved
    assert rows[1][21] == "candidate note"  # Notes preserved
    assert len(rows[2]) == 22
    assert rows[2][0] == "opp-2"
    assert rows[2][20] == "Not Reviewed"
    assert rows[2][21] == ""


def test_base_tracker_adapter_accepts_base_input_rows() -> None:
    existing = _tracker_row(
        application_status="Applied",
        notes="candidate note",
    )[:22]
    service = _service(TRACKER_HEADERS, RUN_HEADERS, [existing])
    writer = _SheetsTrackerWriter(service, "spreadsheet-id", "Tracker")

    updated = _tracker_row(
        job_title="Updated Title",
        job_url="https://example.com/old",
        canonical_url="https://example.com/old",
    )[:22]
    new = _tracker_row(
        opportunity_id="opp-2",
        job_title="New Job",
        job_url="https://example.com/new-job",
        canonical_url="https://example.com/new-job",
        evaluation_status="Final",
        recommendation="Recommended",
    )[:22]

    assert writer.write("run-1", {"tracker_rows": [updated, new]}) == "written"

    rows = service.sheets["Tracker"]
    assert len(rows[1]) == 22
    assert rows[1][1] == "Updated Title"
    assert rows[1][12] == "2026-01-01"
    assert rows[1][20] == "Applied"
    assert rows[1][21] == "candidate note"
    assert len(rows[2]) == 22
    assert rows[2][0] == "opp-2"


def test_base_tracker_append_uses_final_insufficient_evidence_without_fabrication() -> None:
    pending = build_tracker_row_v2(
        {
            "opportunity_id": "opp-final",
            "job_title": "Final Job",
            "company": "Final Co",
            "location": "Remote",
            "job_url": "https://example.com/final",
            "canonical_url": "https://example.com/final",
            "confidence": "High",
        }
    )
    pending[11] = "Available but not verified"
    final = _final_tracker_row(
        "opp-final",
        "https://example.com/final",
        "Insufficient Evidence",
    )
    assert final[13] == "Insufficient Evidence"
    # Existing finalized checkpoints have blank column 14 but retain column 28.
    final[13] = ""
    final[11] = "not_checked"
    service = _service(TRACKER_HEADERS, RUN_HEADERS)
    writer = _SheetsTrackerWriter(service, "spreadsheet-id", "Tracker")

    assert writer.write("run-final", {"tracker_rows": [pending, final]}) == "written"

    rows = service.sheets["Tracker"]
    assert len(rows) == 2
    assert rows[1][0] == "opp-final"
    assert rows[1][13] == "Insufficient Evidence"
    assert rows[1][20] == "Not Reviewed"
    assert rows[1][21] == ""
    assert writer.last_summary["appended"] == 1
    assert writer.last_summary["updated"] == 0
    assert writer.last_summary["seen"] == 2
    assert writer.last_summary["duplicates_in_run"] == 1
    assert writer.last_summary["errors"] == []


def test_base_tracker_update_preserves_user_fields_and_writes_exact_final_suitability() -> None:
    existing = _tracker_row(
        opportunity_id="opp-final",
        job_url="https://example.com/final",
        canonical_url="https://example.com/final",
        application_status="Applied",
        notes="user-owned note",
    )[:22]
    existing[12] = "2026-01-01"
    service = _service(TRACKER_HEADERS, RUN_HEADERS, [existing])
    writer = _SheetsTrackerWriter(service, "spreadsheet-id", "Tracker")
    final = _final_tracker_row(
        "opp-final",
        "https://example.com/final",
        "Weak Match",
    )
    final[11] = "not_checked"

    assert writer.write("run-final", {"tracker_rows": [final]}) == "written"

    updated = service.sheets["Tracker"][1]
    assert updated[13] == "Weak Match"
    assert updated[11] == "Available but not verified"
    assert updated[12] == "2026-01-01"
    assert updated[20] == "Applied"
    assert updated[21] == "user-owned note"
    assert writer.last_summary["updated"] == 1
    assert writer.last_summary["appended"] == 0


def test_find_existing_row_does_not_merge_distinct_same_title_locations() -> None:
    existing_raw = {
        "job_id": "opp-1",
        "job_title": "Java Fullstack Developer",
        "company": "Citi",
        "location": "Chennai",
        "job_url": "https://example.com/one",
        "suitability": "Not suitable",
        "confidence": "High",
        "url_verification_status": "Available but not verified",
    }
    existing = {"row_number": 2, "values": jobquest_sheets.build_new_row(existing_raw)}
    rows = [existing]

    distinct_raw = {
        "job_id": "opp-2",
        "job_title": "Java Fullstack Developer",
        "company": "Citi",
        "location": "Chennai",
        "source_posting_id": "two",
        "job_url": "https://example.com/two",
        "suitability": "Not suitable",
        "confidence": "High",
        "url_verification_status": "Available but not verified",
    }
    assert jobquest_sheets.find_existing_row(rows, distinct_raw) == (None, [])

    same_url_raw = dict(distinct_raw, job_id="opp-1", job_url="https://example.com/one")
    match, ambiguous = jobquest_sheets.find_existing_row(rows, same_url_raw)
    assert match is existing
    assert ambiguous == []

    legacy = {"job_title": "Java Fullstack Developer", "company": "Citi", "location": "Chennai"}
    match, ambiguous = jobquest_sheets.find_existing_row(rows, legacy)
    assert match is existing
    assert ambiguous == []


def test_update_parts_replaces_stale_job_id_with_current_identity() -> None:
    existing_raw = {
        "job_id": "opp-old",
        "job_title": "Java Fullstack Developer",
        "company": "Citi",
        "location": "Chennai",
        "job_url": "https://example.com/one",
        "suitability": "Not suitable",
        "confidence": "High",
        "url_verification_status": "Available but not verified",
    }
    existing = jobquest_sheets.build_new_row(existing_raw)
    incoming = dict(existing_raw, job_id="opp-current", key_gaps="current final")
    left, right, url_preserved, url_change = jobquest_sheets.build_update_parts(
        existing, incoming
    )
    assert left[0] == "opp-current"
    assert left[10] == "https://example.com/one"
    assert url_preserved is True
    assert url_change is None
    assert right[0] == "Not suitable"


def test_v2_update_parts_replaces_stale_job_id_with_current_identity() -> None:
    existing_raw = {
        "job_id": "opp-old",
        "job_title": "Java Fullstack Developer",
        "company": "Citi",
        "location": "Chennai",
        "job_url": "https://example.com/one",
        "suitability": "Not suitable",
        "confidence": "High",
        "url_verification_status": "Available but not verified",
        "recommendation": "Not Recommended",
        "evaluation_status": "Final",
    }
    existing = jobquest_sheets.build_new_row_v2(existing_raw)
    incoming = dict(existing_raw, job_id="opp-current", key_gaps="current final")
    left, middle, right, url_preserved, url_change = jobquest_sheets.build_update_parts_v2(
        existing, incoming
    )
    assert left[0] == "opp-current"
    assert left[10] == "https://example.com/one"
    assert url_preserved is True
    assert url_change is None
    assert middle[0] == "Not suitable"


def test_base_run_history_adapter_appends_20_columns_and_reads_base_rows() -> None:
    service = _service(
        TRACKER_HEADERS,
        RUN_HEADERS,
        [],
        [_run_row("run-0")[:20]],
    )
    writer = _SheetsRunHistoryWriter(service, "spreadsheet-id", "Run History")
    row = _run_row("run-1")
    assert len(row) == 24

    assert writer.append("run-1", row) == "appended"

    appended = service.sheets["Run History"][-1]
    assert len(appended) == 20
    assert appended[0] == "run-1"
    assert writer.get("run-1") is not None
    existing_run = writer.get("run-1")
    assert existing_run is not None
    assert len(existing_run["values"]) == 20
    assert writer.append("run-1", row) == "existing"


def test_v2_adapters_preserve_v2_row_widths() -> None:
    existing = _tracker_row(
        application_status="Applied",
        notes="candidate note",
    )
    service = _service(
        TRACKER_V2_HEADERS,
        RUN_V2_HEADERS,
        [existing],
        [_run_row("run-0")],
    )
    tracker_writer = _SheetsTrackerWriter(
        service,
        "spreadsheet-id",
        "Tracker",
    )
    history_writer = _SheetsRunHistoryWriter(
        service,
        "spreadsheet-id",
        "Run History",
    )

    updated = _tracker_row(
        job_title="New Title",
        company="New Co",
        job_url="https://example.com/new",
        canonical_url="https://example.com/new",
    )
    new = _tracker_row(
        opportunity_id="opp-2",
        job_title="New Job",
        job_url="https://example.com/new-job",
        canonical_url="https://example.com/new-job",
        evaluation_status="Final",
        recommendation="Recommended",
    )

    assert tracker_writer.write(
        "run-1",
        {"tracker_rows": [updated, new]},
    ) == "written"
    assert len(service.sheets["Tracker"][1]) == 32
    assert service.sheets["Tracker"][1][12] == "2026-01-01"
    assert service.sheets["Tracker"][1][20] == "Applied"
    assert service.sheets["Tracker"][1][21] == "candidate note"
    assert len(service.sheets["Tracker"][2]) == 32

    row = _run_row("run-1")
    assert history_writer.append("run-1", row) == "appended"
    assert len(service.sheets["Run History"][-1]) == 24
    assert history_writer.get("run-1") is not None
    existing_history = history_writer.get("run-1")
    assert existing_history is not None
    assert len(existing_history["values"]) == 24
    assert history_writer.append("run-1", row) == "existing"


def test_adapters_return_uncertain_on_header_mismatch() -> None:
    tracker_service = _service(TRACKER_HEADERS[:21], RUN_HEADERS, [], [])
    tracker_writer = _SheetsTrackerWriter(
        tracker_service,
        "spreadsheet-id",
        "Tracker",
    )
    assert tracker_writer.write(
        "run-1",
        {"tracker_rows": [_tracker_row()]},
    ) == "uncertain"

    run_service = _service(TRACKER_HEADERS, RUN_HEADERS[:19], [], [])
    run_writer = _SheetsRunHistoryWriter(
        run_service,
        "spreadsheet-id",
        "Run History",
    )
    assert run_writer.append("run-1", _run_row("run-1")) == "uncertain"


def test_adapter_failures_are_uncertain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracker_service = _service(TRACKER_HEADERS, RUN_HEADERS, [], [])
    tracker_writer = _SheetsTrackerWriter(
        tracker_service,
        "spreadsheet-id",
        "Tracker",
    )

    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(jobquest_sheets, "upsert_opportunities", fail)
    assert tracker_writer.write(
        "run-1",
        {"tracker_rows": [_tracker_row()]},
    ) == "uncertain"

    run_service = _service(TRACKER_HEADERS, RUN_HEADERS, [], [])
    run_writer = _SheetsRunHistoryWriter(
        run_service,
        "spreadsheet-id",
        "Run History",
    )
    monkeypatch.setattr(jobquest_sheets, "append_values", fail)
    assert run_writer.append("run-1", _run_row("run-1")) == "uncertain"
