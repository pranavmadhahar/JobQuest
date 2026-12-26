"""Repair D1 in the page-2 Excel report: Tracker Key Gaps -> AR Missing Information.

The page-2 workbook is a local derived artifact. Its Assessment Reconciliation
sheet has a Missing Information column that was populated from a partial/prefix
list rather than the complete Tracker Key Gaps list. This module rebuilds only
that mapping: it copies the original workbook and writes the authoritative
Tracker Key Gaps value into the AR Missing Information cell for every row,
keyed by opportunity ID.

It does not change assessment logic, add sheets, or modify any other cell.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.worksheet.worksheet import Worksheet

TRACKER_SHEET = "Tracker"
AR_SHEET = "Assessment Reconciliation"
RUN_SUMMARY_SHEET = "Run Summary"
TRACKER_ID_HEADER = "Job ID"
TRACKER_GAPS_HEADER = "Key Gaps"
AR_ID_HEADER = "Opportunity ID"
AR_MISSING_HEADER = "Missing Information"


class GapMappingError(ValueError):
    """Raised when the workbook cannot be mapped safely."""


@dataclass(frozen=True)
class GapComparison:
    """One row's Tracker Key Gaps versus AR Missing Information."""

    tracker_items: tuple[str, ...]
    ar_items: tuple[str, ...]
    missing: tuple[str, ...]
    extra: tuple[str, ...]
    complete: bool
    is_prefix: bool

    @property
    def tracker_count(self) -> int:
        return len(self.tracker_items)

    @property
    def ar_count(self) -> int:
        return len(self.ar_items)


def sha256(path: Path) -> str:
    """Return the SHA-256 hex digest for a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def split_items(value: Any) -> tuple[str, ...]:
    """Split a semicolon-separated gap list into trimmed non-empty items."""
    if value is None:
        return ()
    return tuple(part.strip() for part in str(value).split(";") if part.strip())


def compare_gaps(tracker_gaps: Any, ar_missing: Any) -> GapComparison:
    """Compare the authoritative gap list with the AR gap list by item set."""
    tracker_items = split_items(tracker_gaps)
    ar_items = split_items(ar_missing)
    missing = tuple(item for item in tracker_items if item not in ar_items)
    extra = tuple(item for item in ar_items if item not in tracker_items)
    complete = not missing and not extra
    is_prefix = ar_items == tracker_items[: len(ar_items)]
    return GapComparison(
        tracker_items=tracker_items,
        ar_items=ar_items,
        missing=missing,
        extra=extra,
        complete=complete,
        is_prefix=is_prefix,
    )


def _header_indices(ws: Worksheet) -> dict[str, int]:
    """Map non-empty header text to its 1-based column index."""
    indices: dict[str, int] = {}
    for cell in ws[1]:
        if cell.value is None:
            continue
        header = str(cell.value).strip()
        if header in indices:
            raise GapMappingError(f"duplicate header {header!r} in sheet {ws.title!r}")
        indices[header] = cell.column
    return indices


def _require_headers(ws: Worksheet, headers: Iterable[str]) -> dict[str, int]:
    indices = _header_indices(ws)
    missing = [header for header in headers if header not in indices]
    if missing:
        raise GapMappingError(
            f"sheet {ws.title!r} is missing required headers: {missing!r}"
        )
    return indices


def _data_rows(
    ws: Worksheet,
    indices: Mapping[str, int],
    headers: Sequence[str],
) -> list[dict[str, Any]]:
    """Read data rows that contain an ID, skipping fully blank trailing rows."""
    rows: list[dict[str, Any]] = []
    id_header = headers[0]
    id_index = indices[id_header]
    for row_index in range(2, ws.max_row + 1):
        values = {
            header: ws.cell(row=row_index, column=indices[header]).value
            for header in headers
        }
        if values[id_header] is None:
            if all(
                ws.cell(row=row_index, column=column).value is None
                for column in range(1, ws.max_column + 1)
            ):
                continue
            raise GapMappingError(
                f"row {row_index} in sheet {ws.title!r} has no {id_header!r}"
            )
        rows.append(values)
    return rows


def _comparisons_by_id(
    tracker_ws: Worksheet,
    ar_ws: Worksheet,
) -> tuple[dict[str, GapComparison], list[dict[str, Any]]]:
    """Return AR rows and a comparison keyed by opportunity ID."""
    tracker_indices = _require_headers(
        tracker_ws, (TRACKER_ID_HEADER, TRACKER_GAPS_HEADER)
    )
    ar_indices = _require_headers(ar_ws, (AR_ID_HEADER, AR_MISSING_HEADER))

    tracker_rows = _data_rows(
        tracker_ws,
        tracker_indices,
        (TRACKER_ID_HEADER, TRACKER_GAPS_HEADER),
    )
    ar_rows = _data_rows(
        ar_ws,
        ar_indices,
        (AR_ID_HEADER, AR_MISSING_HEADER),
    )

    tracker_by_id: dict[str, dict[str, Any]] = {}
    for row in tracker_rows:
        job_id = str(row[TRACKER_ID_HEADER])
        if job_id in tracker_by_id:
            raise GapMappingError(f"duplicate Tracker Job ID {job_id!r}")
        tracker_by_id[job_id] = row

    ar_by_id: dict[str, dict[str, Any]] = {}
    for row in ar_rows:
        opportunity_id = str(row[AR_ID_HEADER])
        if opportunity_id in ar_by_id:
            raise GapMappingError(f"duplicate AR Opportunity ID {opportunity_id!r}")
        ar_by_id[opportunity_id] = row

    tracker_ids = set(tracker_by_id)
    ar_ids = set(ar_by_id)
    if tracker_ids != ar_ids:
        missing = sorted(tracker_ids - ar_ids)
        extra = sorted(ar_ids - tracker_ids)
        raise GapMappingError(
            "Tracker and AR opportunity ID sets differ; "
            f"missing from AR={missing!r}, extra in AR={extra!r}"
        )

    comparisons: dict[str, GapComparison] = {}
    audit_rows: list[dict[str, Any]] = []
    for opportunity_id in sorted(ar_ids):
        tracker_row = tracker_by_id[opportunity_id]
        ar_row = ar_by_id[opportunity_id]
        comparison = compare_gaps(
            tracker_row[TRACKER_GAPS_HEADER],
            ar_row[AR_MISSING_HEADER],
        )
        comparisons[opportunity_id] = comparison
        audit_rows.append(
            {
                "opportunity_id": opportunity_id,
                "tracker_key_gaps": tracker_row[TRACKER_GAPS_HEADER],
                "ar_missing_information": ar_row[AR_MISSING_HEADER],
                "tracker_item_count": comparison.tracker_count,
                "ar_item_count": comparison.ar_count,
                "missing_items": list(comparison.missing),
                "extra_items": list(comparison.extra),
                "complete": comparison.complete,
                "is_prefix": comparison.is_prefix,
            }
        )
    return comparisons, audit_rows


def trace_workbook(source: Path) -> dict[str, Any]:
    """Trace the existing Tracker -> AR gap mapping in a workbook."""
    workbook = load_workbook(source, data_only=True)
    try:
        for sheet_name in (TRACKER_SHEET, AR_SHEET):
            if sheet_name not in workbook.sheetnames:
                raise GapMappingError(f"missing sheet {sheet_name!r} in {source}")
        comparisons, rows = _comparisons_by_id(
            workbook[TRACKER_SHEET],
            workbook[AR_SHEET],
        )
    finally:
        workbook.close()

    complete = sum(1 for row in rows if row["complete"])
    incomplete = len(rows) - complete
    prefixes = sum(1 for row in rows if row["is_prefix"])
    return {
        "source": str(source),
        "tracker_rows": len(rows),
        "ar_rows": len(rows),
        "complete_rows": complete,
        "incomplete_rows": incomplete,
        "prefix_rows": prefixes,
        "rows": rows,
    }


def _style_signature(cell: Any) -> tuple[Any, ...]:
    """Return a comparable tuple of the visual properties of a cell."""
    font = cell.font
    fill = cell.fill
    alignment = cell.alignment
    border = cell.border
    protection = cell.protection

    def color(value: Any) -> str | None:
        if value is None:
            return None
        rgb = getattr(value, "rgb", None)
        return None if rgb is None else str(rgb)

    def side(side_name: str) -> tuple[str | None, str | None]:
        item = getattr(border, side_name)
        if item is None:
            return (None, None)
        return (item.style, color(item.color))

    return (
        cell.value,
        cell.number_format,
        font.name,
        font.sz,
        font.bold,
        font.italic,
        font.underline,
        color(font.color),
        fill.patternType,
        color(fill.fgColor),
        color(fill.bgColor),
        alignment.horizontal,
        alignment.vertical,
        alignment.wrap_text,
        alignment.indent,
        alignment.shrink_to_fit,
        side("left"),
        side("right"),
        side("top"),
        side("bottom"),
        protection.locked,
    )


def _sheet_geometry(ws: Worksheet) -> dict[str, Any]:
    """Return sheet dimensions and view/pane settings that affect usability."""
    return {
        "max_row": ws.max_row,
        "max_column": ws.max_column,
        "freeze_panes": ws.freeze_panes,
        "auto_filter": ws.auto_filter.ref,
        "sheet_state": ws.sheet_state,
        "tab_color": ws.sheet_properties.tabColor.rgb
        if ws.sheet_properties.tabColor is not None
        else None,
        "merged_cells": sorted(str(range_) for range_ in ws.merged_cells.ranges),
        "tables": sorted(name for name in ws.tables),
        "data_validations": len(ws.data_validations.dataValidation),
        "conditional_formatting": len(ws.conditional_formatting),
        "hyperlinks": sum(
            1 for row in ws.iter_rows() for cell in row if cell.hyperlink is not None
        ),
        "formulas": sum(
            1
            for row in ws.iter_rows()
            for cell in row
            if isinstance(cell.value, str) and cell.value.startswith("=")
        ),
        "column_dimensions": {
            key: {
                "width": column.width,
                "hidden": column.hidden,
            }
            for key, column in ws.column_dimensions.items()
        },
        "row_dimensions": {
            key: {
                "height": row.height,
                "hidden": row.hidden,
            }
            for key, row in ws.row_dimensions.items()
            if row.height is not None or row.hidden
        },
        "print_area": ws.print_area,
        "page_setup_orientation": ws.page_setup.orientation,
        "fit_to_width": ws.page_setup.fitToWidth,
        "fit_to_height": ws.page_setup.fitToHeight,
    }


def _cell_changes(
    source_ws: Worksheet,
    destination_ws: Worksheet,
    allowed_cells: set[tuple[int, int]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return value/style differences, split into allowed and unexpected."""
    value_changes: list[dict[str, Any]] = []
    style_changes: list[dict[str, Any]] = []
    max_row = max(source_ws.max_row, destination_ws.max_row)
    max_column = max(source_ws.max_column, destination_ws.max_column)
    for row_index in range(1, max_row + 1):
        for column_index in range(1, max_column + 1):
            source_cell = source_ws.cell(row=row_index, column=column_index)
            destination_cell = destination_ws.cell(row=row_index, column=column_index)
            if source_cell.value != destination_cell.value:
                if (row_index, column_index) in allowed_cells:
                    value_changes.append(
                        {
                            "sheet": destination_ws.title,
                            "row": row_index,
                            "column": column_index,
                            "old": source_cell.value,
                            "new": destination_cell.value,
                        }
                    )
                else:
                    value_changes.append(
                        {
                            "sheet": destination_ws.title,
                            "row": row_index,
                            "column": column_index,
                            "old": source_cell.value,
                            "new": destination_cell.value,
                            "unexpected": True,
                        }
                    )
            source_style = _style_signature(source_cell)
            destination_style = _style_signature(destination_cell)
            if source_style != destination_style:
                # The value is part of the signature; compare the style fields only.
                source_style_without_value = source_style[1:]
                destination_style_without_value = destination_style[1:]
                if source_style_without_value != destination_style_without_value:
                    style_changes.append(
                        {
                            "sheet": destination_ws.title,
                            "row": row_index,
                            "column": column_index,
                            "old": source_style_without_value,
                            "new": destination_style_without_value,
                        }
                    )
    return value_changes, style_changes


def verify_corrected(
    source: Path,
    destination: Path,
    *,
    expected_changed_cells: int,
) -> dict[str, Any]:
    """Verify that only the AR Missing Information cells changed and formatting survived."""
    source_wb = load_workbook(source, data_only=False)
    destination_wb = load_workbook(destination, data_only=False)
    try:
        if source_wb.sheetnames != destination_wb.sheetnames:
            raise GapMappingError(
                "sheet names/order changed: "
                f"{source_wb.sheetnames!r} != {destination_wb.sheetnames!r}"
            )

        ar_indices = _require_headers(
            destination_wb[AR_SHEET],
            (AR_ID_HEADER, AR_MISSING_HEADER),
        )
        missing_column = ar_indices[AR_MISSING_HEADER]
        allowed_cells = {
            (row_index, missing_column)
            for row_index in range(2, destination_wb[AR_SHEET].max_row + 1)
        }

        value_changes, style_changes = _cell_changes(
            source_wb[AR_SHEET],
            destination_wb[AR_SHEET],
            allowed_cells,
        )
        for sheet_name in source_wb.sheetnames:
            if sheet_name == AR_SHEET:
                continue
            other_value_changes, other_style_changes = _cell_changes(
                source_wb[sheet_name],
                destination_wb[sheet_name],
                set(),
            )
            value_changes.extend(other_value_changes)
            style_changes.extend(other_style_changes)

        geometry_changes: list[dict[str, Any]] = []
        for sheet_name in source_wb.sheetnames:
            source_geometry = _sheet_geometry(source_wb[sheet_name])
            destination_geometry = _sheet_geometry(destination_wb[sheet_name])
            if source_geometry != destination_geometry:
                geometry_changes.append(
                    {
                        "sheet": sheet_name,
                        "old": source_geometry,
                        "new": destination_geometry,
                    }
                )

        unexpected_values = [item for item in value_changes if item.get("unexpected")]
        unexpected_styles = style_changes
        if unexpected_values or unexpected_styles or geometry_changes:
            raise GapMappingError(
                "corrected workbook changed more than the AR Missing Information "
                f"values: unexpected_values={unexpected_values!r}, "
                f"unexpected_styles={unexpected_styles!r}, "
                f"geometry_changes={geometry_changes!r}"
            )

        if len(value_changes) != expected_changed_cells:
            raise GapMappingError(
                "expected "
                f"{expected_changed_cells} changed AR Missing Information cells, "
                f"observed {len(value_changes)}"
            )

        # Re-read the result and verify all 20 rows reconcile exactly.
        result_wb = load_workbook(destination, data_only=True)
        try:
            comparisons, rows = _comparisons_by_id(
                result_wb[TRACKER_SHEET],
                result_wb[AR_SHEET],
            )
        finally:
            result_wb.close()

        incomplete = [row for row in rows if not row["complete"]]
        if incomplete:
            raise GapMappingError(
                "corrected workbook still has incomplete gap rows: "
                f"{[row['opportunity_id'] for row in incomplete]!r}"
            )
        return {
            "sheets_preserved": True,
            "changed_cells": len(value_changes),
            "value_changes": value_changes,
            "unexpected_value_changes": unexpected_values,
            "style_changes": unexpected_styles,
            "geometry_changes": geometry_changes,
            "row_comparisons": rows,
            "incomplete_rows": len(incomplete),
        }
    finally:
        source_wb.close()
        destination_wb.close()


def build_corrected_workbook(
    source: Path,
    destination: Path,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Copy the original and rebuild AR Missing Information from Tracker Key Gaps."""
    source = source.resolve()
    destination = destination.resolve()
    if source == destination:
        raise GapMappingError("source and destination must be different files")
    if destination.exists() and not overwrite:
        raise GapMappingError(f"destination already exists: {destination}")

    trace = trace_workbook(source)
    if trace["incomplete_rows"] == 0:
        raise GapMappingError("source workbook has no D1 gap mismatches to fix")

    shutil.copy2(source, destination)
    try:
        source_wb = load_workbook(source, data_only=True)
        try:
            source_sheetnames = list(source_wb.sheetnames)
            tracker_indices = _require_headers(
                source_wb[TRACKER_SHEET],
                (TRACKER_ID_HEADER, TRACKER_GAPS_HEADER),
            )
            tracker_rows = _data_rows(
                source_wb[TRACKER_SHEET],
                tracker_indices,
                (TRACKER_ID_HEADER, TRACKER_GAPS_HEADER),
            )
        finally:
            source_wb.close()

        tracker_by_id: dict[str, str] = {}
        for row in tracker_rows:
            job_id = str(row[TRACKER_ID_HEADER])
            if job_id in tracker_by_id:
                raise GapMappingError(f"duplicate Tracker Job ID {job_id!r}")
            tracker_by_id[job_id] = str(row[TRACKER_GAPS_HEADER] or "")

        destination_wb = load_workbook(destination, data_only=False)
        try:
            if destination_wb.sheetnames != source_sheetnames:
                raise GapMappingError("sheet names changed unexpectedly after copy")
            ar_ws = destination_wb[AR_SHEET]
            ar_indices = _require_headers(
                ar_ws,
                (AR_ID_HEADER, AR_MISSING_HEADER),
            )
            id_column = ar_indices[AR_ID_HEADER]
            missing_column = ar_indices[AR_MISSING_HEADER]

            changed_cells = 0
            for row_index in range(2, ar_ws.max_row + 1):
                opportunity_id = ar_ws.cell(row=row_index, column=id_column).value
                if opportunity_id is None:
                    if all(
                        ar_ws.cell(row=row_index, column=column).value is None
                        for column in range(1, ar_ws.max_column + 1)
                    ):
                        continue
                    raise GapMappingError(
                        f"AR row {row_index} has no {AR_ID_HEADER!r}"
                    )
                opportunity_id = str(opportunity_id)
                if opportunity_id not in tracker_by_id:
                    raise GapMappingError(
                        f"AR Opportunity ID {opportunity_id!r} has no Tracker row"
                    )
                new_value = tracker_by_id[opportunity_id]
                old_value = ar_ws.cell(row=row_index, column=missing_column).value
                if old_value != new_value:
                    target = ar_ws.cell(row=row_index, column=missing_column)
                    if isinstance(target, MergedCell):
                        raise GapMappingError(
                            f"AR Missing Information cell at row {row_index} is merged; "
                            "cannot write the corrected gap list"
                        )
                    target.value = new_value
                    changed_cells += 1
            destination_wb.save(destination)
        finally:
            destination_wb.close()
    except Exception:
        if destination.exists():
            destination.unlink()
        raise

    verification = verify_corrected(
        source,
        destination,
        expected_changed_cells=changed_cells,
    )
    original_hash = sha256(source)
    corrected_hash = sha256(destination)
    return {
        "source": str(source),
        "destination": str(destination),
        "source_sha256": original_hash,
        "destination_sha256": corrected_hash,
        "source_size": source.stat().st_size,
        "destination_size": destination.stat().st_size,
        "trace": trace,
        "changed_cells": verification["changed_cells"],
        "value_changes": verification["value_changes"],
        "row_comparisons": verification["row_comparisons"],
        "preservation": {
            "sheets_preserved": verification["sheets_preserved"],
            "unexpected_value_changes": verification[
                "unexpected_value_changes"
            ],
            "style_changes": verification["style_changes"],
            "geometry_changes": verification["geometry_changes"],
        },
        "complete_rows": sum(
            1 for row in verification["row_comparisons"] if row["complete"]
        ),
        "incomplete_rows": sum(
            1 for row in verification["row_comparisons"] if not row["complete"]
        ),
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Repair D1 by mapping Tracker Key Gaps into AR Missing Information."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(
            "reports/JobQuest_Control_Discovery_Page2_20261221t123000z.xlsx"
        ),
        help="Original page-2 workbook (read-only).",
    )
    parser.add_argument(
        "--destination",
        type=Path,
        default=Path(
            "reports/JobQuest_Control_Discovery_Page2_20261221t123000z_D1_fixed.xlsx"
        ),
        help="New corrected workbook path.",
    )
    parser.add_argument(
        "--audit",
        type=Path,
        required=True,
        help="Machine-readable audit output path.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite an existing destination/audit artifact.",
    )
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    audit = build_corrected_workbook(
        args.source,
        args.destination,
        overwrite=args.overwrite,
    )
    args.audit.parent.mkdir(parents=True, exist_ok=True)
    args.audit.write_text(
        json.dumps(audit, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    print(f"corrected workbook: {audit['destination']}")
    print(f"source SHA-256:     {audit['source_sha256']}")
    print(f"corrected SHA-256:  {audit['destination_sha256']}")
    print(f"complete rows:      {audit['complete_rows']}/{audit['trace']['tracker_rows']}")
    print(f"incomplete rows:    {audit['incomplete_rows']}")
    print(f"changed cells:      {audit['changed_cells']}")
    print(f"audit:              {args.audit}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())