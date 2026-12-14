"""Build the Excel workbook attached to a JobQuest Gmail report.

The workbook is the production Tracker schema: the existing 22-column base
header written by the pipeline's base rows. It is not a separate email-report
schema. The headers and column order come from
``jobquest_sheets.TRACKER_HEADERS``; the cell values are the same tracker rows
used for the report. The v2 32-column assessment fields are pipeline-internal
and are projected away before the workbook is built.
"""

from __future__ import annotations

import re
from io import BytesIO
from typing import Any, Mapping, Sequence

from openpyxl import Workbook

from scripts.jobquest_sheets import TRACKER_HEADERS

XLSX_MIME_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)

_REQUIRED_ROW_LENGTH = len(TRACKER_HEADERS)


def _safe_run_id(run_id: str) -> str:
    sanitized = re.sub(r"[^A-Za-z0-9._-]+", "_", str(run_id)).strip("._")
    return sanitized or "report"


def build_gmail_attachment(
    report: Mapping[str, Any],
    *,
    run_id: str,
) -> dict[str, str | bytes]:
    """Build an .xlsx attachment from the report's recommended Tracker rows.

    The attachment is deliberately derived from ``report["tracker_rows"]``,
    never from a separately authored email schema. Every row must be a
    URL-verified base Tracker row with a direct posting URL.
    """

    rows = report.get("tracker_rows")
    if not isinstance(rows, list) or not rows:
        raise ValueError("report has no tracker_rows for the Excel attachment")

    workbook = Workbook()
    worksheet = workbook.active
    assert worksheet is not None
    worksheet.title = "Tracker"
    worksheet.append(list(TRACKER_HEADERS))

    for index, row in enumerate(rows, start=2):
        if (
            not isinstance(row, Sequence)
            or isinstance(row, str)
            or len(row) != _REQUIRED_ROW_LENGTH
        ):
            raise ValueError(
                f"tracker row {index - 1} does not have "
                f"{_REQUIRED_ROW_LENGTH} base Tracker columns"
            )
        if str(row[11] or "") != "verified":
            raise ValueError(
                f"tracker row {index - 1} is not URL-verified"
            )
        if not str(row[10] or "").strip():
            raise ValueError(f"tracker row {index - 1} has no job URL")

        worksheet.append(["" if value is None else value for value in row])

    worksheet.freeze_panes = "A2"

    buffer = BytesIO()
    workbook.save(buffer)
    data = buffer.getvalue()
    if not data.startswith(b"PK\x03\x04"):
        raise ValueError("generated workbook is not a valid xlsx package")

    return {
        "filename": f"JobQuest_Report_{_safe_run_id(run_id)}.xlsx",
        "content_type": XLSX_MIME_TYPE,
        "data": data,
    }
