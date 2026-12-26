"""Focused tests for the D1 Tracker Key Gaps -> AR Missing Information mapping."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font

from scripts.maintenance.page2_gap_mapping_fix import (
    _build_parser,
    build_corrected_workbook,
    trace_workbook,
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_source(path: Path) -> None:
    workbook = Workbook()
    tracker = workbook.active
    assert tracker is not None
    tracker.title = "Tracker"
    tracker.append(["Job ID", "Key Gaps"])
    tracker.append(["opp_a", "alpha; beta; gamma; delta; epsilon"])
    tracker.append(["opp_b", "x; y"])
    tracker.append(["opp_c", "p; q; r"])
    tracker.append(["opp_d", "alpha; beta"])

    ar = workbook.create_sheet("Assessment Reconciliation")
    ar.append(["Opportunity ID", "Missing Information"])
    ar.append(["opp_a", "alpha; beta"])
    ar.append(["opp_b", "x"])
    ar.append(["opp_c", None])
    ar.append(["opp_d", "alpha; gamma"])

    summary = workbook.create_sheet("Run Summary")
    summary.append(["Field", "Value"])
    summary.append(["Run", "D1 fixture"])

    for sheet in (tracker, ar):
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = f"A1:B{sheet.max_row}"
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                cell.font = Font(name="Calibri", size=11)
    tracker.column_dimensions["A"].width = 30
    tracker.column_dimensions["B"].width = 90
    ar.column_dimensions["A"].width = 30
    ar.column_dimensions["B"].width = 90
    summary.column_dimensions["A"].width = 30
    summary.column_dimensions["B"].width = 60
    workbook.save(path)


def test_cli_requires_explicit_input_and_output_paths() -> None:
    with pytest.raises(SystemExit) as error:
        _build_parser().parse_args(["--audit", "audit.json"])

    assert error.value.code == 2

    args = _build_parser().parse_args(
        [
            "--source",
            "source.xlsx",
            "--destination",
            "corrected.xlsx",
            "--audit",
            "audit.json",
        ]
    )
    assert args.source == Path("source.xlsx")
    assert args.destination == Path("corrected.xlsx")


def test_corrects_all_rows_and_preserves_everything_else(tmp_path: Path) -> None:
    source = tmp_path / "source.xlsx"
    destination = tmp_path / "corrected.xlsx"
    _make_source(source)
    source_hash = _sha256(source)

    audit = build_corrected_workbook(source, destination)

    assert audit["trace"]["tracker_rows"] == 4
    assert audit["trace"]["incomplete_rows"] == 4
    assert audit["trace"]["prefix_rows"] == 3
    assert audit["complete_rows"] == 4
    assert audit["incomplete_rows"] == 0
    assert audit["changed_cells"] == 4
    assert audit["source_sha256"] == source_hash
    assert _sha256(source) == source_hash
    assert audit["preservation"]["style_changes"] == []
    assert audit["preservation"]["geometry_changes"] == []
    assert audit["preservation"]["unexpected_value_changes"] == []

    corrected = load_workbook(destination, data_only=False)
    try:
        assert corrected.sheetnames == ["Tracker", "Assessment Reconciliation", "Run Summary"]
        tracker = corrected["Tracker"]
        ar = corrected["Assessment Reconciliation"]
        tracker_gaps = {
            tracker.cell(row=row, column=1).value: tracker.cell(
                row=row, column=2
            ).value
            for row in range(2, tracker.max_row + 1)
        }
        ar_missing = {
            ar.cell(row=row, column=1).value: ar.cell(
                row=row, column=2
            ).value
            for row in range(2, ar.max_row + 1)
        }
        assert ar_missing == tracker_gaps
        assert tracker["A2"].value == "opp_a"
        assert tracker["B2"].value == "alpha; beta; gamma; delta; epsilon"
        assert tracker["B5"].value == "alpha; beta"
        assert ar["B5"].value == "alpha; beta"
        assert corrected["Run Summary"]["B2"].value == "D1 fixture"
        assert tracker.freeze_panes == "A2"
        assert ar.freeze_panes == "A2"
        assert tracker.auto_filter.ref == "A1:B5"
        assert ar.auto_filter.ref == "A1:B5"
    finally:
        corrected.close()


def test_trace_reports_partial_prefixes(tmp_path: Path) -> None:
    source = tmp_path / "source.xlsx"
    _make_source(source)

    trace = trace_workbook(source)

    assert trace["tracker_rows"] == 4
    assert trace["complete_rows"] == 0
    assert trace["incomplete_rows"] == 4
    assert trace["prefix_rows"] == 3
    by_id = {row["opportunity_id"]: row for row in trace["rows"]}
    assert by_id["opp_a"]["missing_items"] == [
        "gamma",
        "delta",
        "epsilon",
    ]
    assert by_id["opp_b"]["missing_items"] == ["y"]
    assert by_id["opp_c"]["missing_items"] == ["p", "q", "r"]
    assert by_id["opp_d"]["missing_items"] == ["beta"]
    assert by_id["opp_d"]["extra_items"] == ["gamma"]
    assert by_id["opp_a"]["extra_items"] == []
    assert by_id["opp_c"]["ar_item_count"] == 0