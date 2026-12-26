#!/usr/bin/env python3
"""JobQuest Google Sheets synchronization helper.

This script uses JobQuest's own Google Workspace credential integration
(`scripts/google_workspace.py`) for authentication and the Sheets API client.
It does not read a token or client secret from a globally modified Hermes
Google Workspace setup and does not create a separate authentication module.

Rules enforced here:
- Tracker has exactly 22 columns; Run History has exactly 20 columns.
- New rows get Application Status "Not Reviewed" and blank Notes.
- Updates write only JobQuest-owned ranges A:L and N:T, leaving
  Date Discovered (M), Application Status (U), and Notes (V) untouched.
- Existing Job Source(s) and Research Sources are unioned, not replaced.
- An existing non-empty Job URL is not silently replaced.
- Ambiguous matches are skipped and reported, never merged automatically.
- Run History is append-only.
- There is one persistent production spreadsheet, configured in `config/local/sheets.json`.
- Normal commands (`verify`, `upsert`, `run-history`, `sync`) use that existing spreadsheet ID and never call `spreadsheets().create`.
- If the spreadsheet ID is missing, invalid, or inaccessible, normal commands stop with an error and never create a replacement.
- `init` configures an existing spreadsheet; it never creates one.
- `create` is the only creation path and requires an explicit confirmation flag for an approved initialization/test operation.
"""



from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

try:
    from scripts.google_workspace import build_google_service  # noqa: E402
except ImportError:  # pragma: no cover - direct script execution
    from google_workspace import build_google_service  # noqa: E402

try:
    from reporting import (  # noqa: E402
        RUN_V2_HEADERS,
        TRACKER_V2_HEADERS,
        build_run_row_v2,
        build_tracker_row_v2,
        derive_counts,
        run_checklist,
        ChecklistInputs,
    )
except ImportError:  # pragma: no cover - direct script execution
    from scripts.reporting import (  # noqa: E402
        RUN_V2_HEADERS,
        TRACKER_V2_HEADERS,
        build_run_row_v2,
        build_tracker_row_v2,
        derive_counts,
        run_checklist,
        ChecklistInputs,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SHEETS_CONFIG = REPO_ROOT / "config" / "local" / "sheets.json"

TRACKER_HEADERS = [
    "Job ID", "Job Title", "Company", "Location", "Work Mode",
    "Employment Type", "Experience Required", "Key Skills", "Salary",
    "Job Source(s)", "Job URL", "URL Verification Status",
    "Date Discovered", "Suitability", "Confidence",
    "Experience Assessment", "Match Explanation", "Key Gaps",
    "Company Research", "Research Sources", "Application Status", "Notes",
]

RUN_HEADERS = [
    "Run ID", "Run Date", "Run Status", "Candidate Profile Version",
    "Sources Configured", "Sources Successfully Searched",
    "Sources With Errors", "Jobs Discovered", "Jobs Evaluated",
    "Good Potential", "Not Suitable", "Insufficient Information",
    "Excluded by Role Profile", "Jobs Recommended", "New Opportunities",
    "Previously Known Opportunities", "Google Sheets Status",
    "Gmail Status", "Errors and Limitations", "Run Summary",
]

URL_VALUES = [
    "Verified",
    "Available but not verified",
    "Unavailable",
    "Expired or inaccessible",
]

SUITABILITY_VALUES = [
    "Good potential",
    "Not suitable",
    "Insufficient information",
    "Excluded by role profile",
]

CONFIDENCE_VALUES = ["High", "Medium", "Low"]

APPLICATION_VALUES = [
    "Not Reviewed",
    "Interested",
    "To Apply",
    "Applied",
    "Interview",
    "Rejected",
    "Offer",
    "Withdrawn",
    "On Hold",
]

V2_SCREENING_VALUES = ["Retain", "Exclude", "Defer", "Not Evaluated"]
V2_TECHNICAL_VALUES = ["Strong", "Moderate", "Weak", "Insufficient Evidence"]
V2_EXPERIENCE_VALUES = ["Strong", "Moderate", "Weak", "Insufficient Evidence"]
V2_SUITABILITY_VALUES = [
    "Strong Match",
    "Potential Match",
    "Weak Match",
    "Insufficient Evidence",
    "Not Suitable",
]
TRACKER_SUITABILITY_VALUES = list(
    dict.fromkeys([*SUITABILITY_VALUES, *V2_SUITABILITY_VALUES])
)
V2_FLEXIBILITY_VALUES = ["Confirmed Flexible", "Potentially Flexible", "Not Established"]
V2_RECOMMENDATION_VALUES = [
    "Recommended",
    "Further Review",
    "Not Recommended",
    "Not Established",
]
V2_ATTRIBUTION_VALUES = [
    "Direct employer",
    "Recruitment agency",
    "Job-board publisher",
    "End client",
    "Unknown",
]
V2_EVALUATION_STATUS_VALUES = [
    "Preliminary",
    "Final",
    "Blocked",
    "Pending research/verification",
    "No enrichment needed",
    "Not Evaluated",
]

TRACKER_DATA_RANGE = "A1:AF"
RUN_DATA_RANGE = "A1:X"


def fail(message: str) -> NoReturn:
    """Raise a standard exception for predictable user-facing failures."""
    raise RuntimeError(message)


def load_json(path: str | Path) -> Any:
    p = Path(path)
    if not p.exists():
        fail(f"file not found: {p}")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        fail(f"invalid JSON in {p}: {exc}")
    except UnicodeDecodeError as exc:
        fail(f"file {p} is not valid UTF-8: {exc}")
    except OSError as exc:
        fail(f"could not read {p}: {exc}")


SPREADSHEET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{20,}$")


def validate_spreadsheet_id(
    spreadsheet_id: str | None,
    config_path: str | Path,
) -> str:
    """Validate the configured spreadsheet ID without creating a replacement."""
    value = str(spreadsheet_id or "").strip()
    if not value:
        fail(
            f"spreadsheet_id is not set in {config_path}. "
            "Normal runs never create a replacement spreadsheet. "
            "Set the existing JobQuest Tracker ID and re-run, "
            "or use an explicitly approved initialization/test operation."
        )
    if not SPREADSHEET_ID_RE.fullmatch(value):
        fail(
            f"spreadsheet_id in {config_path} is not a valid Google Sheets file ID. "
            "Refusing to run. Fix the ID or use an explicitly approved "
            "initialization/test operation; normal runs never create a replacement spreadsheet."
        )
    return value


def spreadsheet_error(
    exc: Exception,
    spreadsheet_id: str,
) -> RuntimeError:
    """Build a clear error for a configured spreadsheet that cannot be accessed."""
    response = getattr(exc, "resp", None)
    status = getattr(response, "status", None)
    if status is None:
        status = getattr(response, "status_code", None)

    if status in (404, 410):
        reason = "was not found"
    elif status in (401, 403):
        reason = "is not accessible"
    else:
        reason = "is inaccessible"

    status_text = f"HTTP {status}" if status else "the connection failed"
    original = str(exc).strip()
    detail = (
        ""
        if status in (404, 410, 401, 403) or not original
        else f" Detail: {original}"
    )

    return RuntimeError(
        f"configured spreadsheet {spreadsheet_id!r} {reason} ({status_text});"
        f"{detail} refusing to create a replacement spreadsheet. "
        "Check the spreadsheet ID in the local configuration or run an explicitly "
        "approved initialization/test operation."
    )


def load_config(
    config_path: str | Path | None = None,
    spreadsheet_id: str | None = None,
    tracker_sheet: str | None = None,
    run_history_sheet: str | None = None,
) -> tuple[str, str, str]:
    p = Path(config_path) if config_path else DEFAULT_SHEETS_CONFIG
    if not p.exists():
        fail(f"sheets config not found: {p}")

    data = load_json(p)
    gs = data.get("google_sheets", data) if isinstance(data, dict) else {}

    sid = spreadsheet_id or gs.get("spreadsheet_id")
    tracker = tracker_sheet or gs.get("tracker_sheet") or "Tracker"
    run_sheet = run_history_sheet or gs.get("run_history_sheet") or "Run History"

    sid = validate_spreadsheet_id(sid, p)
    return sid, str(tracker), str(run_sheet)


def enforce_normal_overrides(args: argparse.Namespace) -> None:
    """Require the production config and ID for normal discovery/sync commands."""
    if getattr(args, "allow_spreadsheet_override", False):
        return

    config_path = Path(getattr(args, "config", DEFAULT_SHEETS_CONFIG))
    try:
        same_config = config_path.resolve() == DEFAULT_SHEETS_CONFIG.resolve()
    except OSError:
        same_config = config_path == DEFAULT_SHEETS_CONFIG

    if not same_config:
        fail(
            "refusing to use a non-default configuration for a normal run. "
            "Normal discovery/synchronization runs must use config/local/sheets.json. "
            "For an approved test or initialization operation, add "
            "--allow-spreadsheet-override."
        )

    provided = [
        name
        for name in ("spreadsheet_id", "tracker_sheet", "run_history_sheet")
        if getattr(args, name, None) is not None
    ]
    if provided:
        fail(
            "refusing to override the configured spreadsheet for a normal run. "
            "Normal discovery/synchronization runs must use spreadsheet_id and worksheet names "
            "from config/local/sheets.json. For an approved test or initialization operation, "
            "add --allow-spreadsheet-override and use an explicit test configuration."
        )


def get_service():
    return build_google_service("sheets", "v4")


def quote_sheet(name: str) -> str:
    return "'" + name.replace("'", "''") + "'"


def read_values(
    service,
    spreadsheet_id: str,
    sheet: str,
    cell_range: str,
) -> list[list[Any]]:
    result = (
        service.spreadsheets()
        .values()
        .get(
            spreadsheetId=spreadsheet_id,
            range=f"{quote_sheet(sheet)}!{cell_range}",
        )
        .execute()
    )
    return result.get("values", [])


def write_values(
    service,
    spreadsheet_id: str,
    sheet: str,
    cell_range: str,
    values: list[list[Any]],
    value_input_option: str = "RAW",
) -> None:
    service.spreadsheets().values().update(
        spreadsheetId=spreadsheet_id,
        range=f"{quote_sheet(sheet)}!{cell_range}",
        valueInputOption=value_input_option,
        body={"values": values},
    ).execute()


def append_values(
    service,
    spreadsheet_id: str,
    sheet: str,
    cell_range: str,
    values: list[list[Any]],
) -> dict[str, Any]:
    result = (
        service.spreadsheets()
        .values()
        .append(
            spreadsheetId=spreadsheet_id,
            range=f"{quote_sheet(sheet)}!{cell_range}",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": values},
        )
        .execute()
    )
    return result.get("updates", {})


def get_metadata(service, spreadsheet_id: str) -> dict[str, Any]:
    try:
        return (
            service.spreadsheets()
            .get(
                spreadsheetId=spreadsheet_id,
                fields=(
                    "spreadsheetId,properties(title),"
                    "sheets(properties(sheetId,title,index,"
                    "gridProperties(rowCount,columnCount,frozenRowCount)))"
                ),
            )
            .execute()
        )
    except Exception as exc:
        raise spreadsheet_error(exc, spreadsheet_id) from exc


def pad_row(row: list[Any], width: int) -> list[Any]:
    return list(row) + [""] * max(0, width - len(row))


def read_sheet_rows(
    service,
    spreadsheet_id: str,
    sheet: str,
    headers: list[str],
    data_range: str,
) -> list[dict[str, Any]]:
    values = read_values(service, spreadsheet_id, sheet, data_range)
    if not values:
        fail(f"sheet {sheet!r} is empty; expected a header row")

    actual = [str(v) if v is not None else "" for v in values[0]]
    if actual != headers:
        lines = []
        for i, (expected, observed) in enumerate(
            zip(headers, actual),
            start=1,
        ):
            if expected != observed:
                lines.append(
                    f"column {i}: expected {expected!r}, found {observed!r}"
                )
        if len(actual) != len(headers):
            lines.append(
                f"column count: expected {len(headers)}, found {len(actual)}"
            )
        fail(f"header mismatch in {sheet!r}; " + "; ".join(lines))

    rows: list[dict[str, Any]] = []
    for offset, row in enumerate(values[1:], start=2):
        values_padded = pad_row(
            ["" if v is None else v for v in row],
            len(headers),
        )
        if not any(str(v).strip() for v in values_padded):
            continue
        rows.append(
            {
                "row_number": offset,
                "values": values_padded,
            }
        )
    return rows


def read_sheet_rows_compatible(
    service,
    spreadsheet_id: str,
    sheet: str,
    *,
    base_headers: list[str],
    v2_headers: list[str],
    data_range: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    values = read_values(service, spreadsheet_id, sheet, data_range)
    if not values:
        fail(f"sheet {sheet!r} is empty; expected a header row")

    actual = [str(v) if v is not None else "" for v in values[0]]
    expected: list[str] | None = None
    # Check the longer variant first: v2 is the additive extension of base,
    # so a v2 header must not be misread as a base header with trailing blanks.
    for variant in (v2_headers, base_headers):
        if len(actual) >= len(variant) and actual[: len(variant)] == variant and all(
            cell == "" for cell in actual[len(variant):]
        ):
            expected = variant
            break

    if expected is None:
        details = []
        for label, variant in (("base", base_headers), ("v2", v2_headers)):
            if len(actual) != len(variant):
                details.append(
                    f"{label}: expected {len(variant)} columns, "
                    f"found {len(actual)}"
                )
                continue
            diffs = [
                f"column {index}: expected {expected_header!r}, "
                f"found {observed!r}"
                for index, (expected_header, observed) in enumerate(
                    zip(variant, actual), start=1
                )
                if expected_header != observed
            ]
            if diffs:
                details.append(f"{label}: " + "; ".join(diffs[:3]))
        fail(f"header mismatch in {sheet!r}; " + "; ".join(details))

    rows: list[dict[str, Any]] = []
    for offset, row in enumerate(values[1:], start=2):
        values_padded = pad_row(
            ["" if v is None else v for v in row],
            len(expected),
        )
        if not any(str(v).strip() for v in values_padded):
            continue
        rows.append(
            {
                "row_number": offset,
                "values": values_padded,
            }
        )
    return rows, expected


def _read_tracker_rows_compatible(
    service,
    spreadsheet_id: str,
    tracker: str,
    *,
    expected_v2: bool,
) -> list[dict[str, Any]]:
    rows, headers = read_sheet_rows_compatible(
        service,
        spreadsheet_id,
        tracker,
        base_headers=TRACKER_HEADERS,
        v2_headers=TRACKER_V2_HEADERS,
        data_range=TRACKER_DATA_RANGE,
    )
    expected = TRACKER_V2_HEADERS if expected_v2 else TRACKER_HEADERS
    if headers != expected:
        fail(
            f"Tracker sheet is not in "
            f"{'v2' if expected_v2 else 'base'} format"
        )
    return rows


def _read_run_rows_compatible(
    service,
    spreadsheet_id: str,
    run_sheet: str,
    *,
    expected_v2: bool,
) -> list[dict[str, Any]]:
    rows, headers = read_sheet_rows_compatible(
        service,
        spreadsheet_id,
        run_sheet,
        base_headers=RUN_HEADERS,
        v2_headers=RUN_V2_HEADERS,
        data_range=RUN_DATA_RANGE,
    )
    expected = RUN_V2_HEADERS if expected_v2 else RUN_HEADERS
    if headers != expected:
        fail(
            f"Run History sheet is not in "
            f"{'v2' if expected_v2 else 'base'} format"
        )
    return rows


def require_header_rows(
    service,
    spreadsheet_id: str,
    tracker: str,
    run_sheet: str,
) -> dict[str, Any]:
    meta = get_metadata(service, spreadsheet_id)
    sheets = meta.get("sheets", [])
    names = [s["properties"].get("title") for s in sheets]

    if names != [tracker, run_sheet]:
        fail(
            "unexpected worksheet list: "
            f"found {names!r}, expected {[tracker, run_sheet]!r}"
        )

    tracker_rows, tracker_headers = read_sheet_rows_compatible(
        service,
        spreadsheet_id,
        tracker,
        base_headers=TRACKER_HEADERS,
        v2_headers=TRACKER_V2_HEADERS,
        data_range=TRACKER_DATA_RANGE,
    )
    run_rows, run_headers = read_sheet_rows_compatible(
        service,
        spreadsheet_id,
        run_sheet,
        base_headers=RUN_HEADERS,
        v2_headers=RUN_V2_HEADERS,
        data_range=RUN_DATA_RANGE,
    )
    tracker_variant = "v2" if tracker_headers == TRACKER_V2_HEADERS else "base"
    run_variant = "v2" if run_headers == RUN_V2_HEADERS else "base"
    if tracker_variant != run_variant:
        fail(
            "Tracker and Run History schemas must match; "
            f"found Tracker {tracker_variant} and Run History {run_variant}"
        )
    return {
        **meta,
        "tracker_rows": tracker_rows,
        "run_rows": run_rows,
        "tracker_headers": tracker_headers,
        "run_headers": run_headers,
        "tracker_variant": tracker_variant,
        "run_variant": run_variant,
    }


IST = ZoneInfo("Asia/Kolkata")


def run_timestamp() -> str:
    """Return the current run start time in Asia/Kolkata, second precision."""
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


def today_iso() -> str:
    """Return the current local date in Asia/Kolkata as YYYY-MM-DD."""
    return datetime.now(IST).date().isoformat()


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""

    try:
        parts = urlsplit(url)
    except ValueError:
        return url

    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/")
    query = urlencode(
        [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith(
                ("utm_", "gclid", "fbclid", "mc_cid", "mc_eid")
            )
        ]
    )
    return urlunsplit((scheme, netloc, path, query, ""))


def normalize_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def source_tokens(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        raw_items = value
    else:
        raw_items = re.split(r"[;\n]", str(value))
    return [
        str(item).strip()
        for item in raw_items
        if str(item).strip()
    ]


def join_sources(items: list[str]) -> str:
    return "; ".join(items)


POSTING_ID_RE = re.compile(
    r"^posting\s*id\s*[:=]\s*(.+)$",
    re.IGNORECASE,
)


def normalize_posting_id_token(token: str) -> str:
    """Return a canonical postingId token for recognised posting IDs."""
    match = POSTING_ID_RE.fullmatch(token.strip())
    if match:
        return f"postingId={match.group(1).strip()}"
    return token.strip()


def source_token_key(token: str) -> str:
    """Key used to identify duplicate source entries, normalising posting IDs."""
    return normalize_posting_id_token(token).casefold()


def union_sources(existing: Any, raw: Any) -> str:
    items: list[str] = []
    seen: set[str] = set()

    for item in source_tokens(existing) + source_tokens(raw):
        key = source_token_key(item)
        if key not in seen:
            seen.add(key)
            items.append(item)

    return join_sources(items)


def add_source_id(job_sources: Any, source_posting_id: Any) -> str:
    items = source_tokens(job_sources)

    if source_posting_id:
        canonical = f"postingId={source_posting_id}"
        normalised: list[str] = []

        for item in items:
            match = POSTING_ID_RE.fullmatch(item.strip())
            if match:
                item = f"postingId={match.group(1).strip()}"
            elif item.casefold() == source_posting_id.casefold():
                item = canonical
            normalised.append(item)

        items = normalised

        if not any(
            source_token_key(item) == canonical.casefold()
            for item in items
        ):
            items.append(canonical)

    return join_sources(items)


def source_posting_id_match(
    existing_sources: Any,
    source_posting_id: str,
) -> bool:
    if not source_posting_id:
        return False

    target = source_posting_id.casefold()
    for token in source_tokens(existing_sources):
        if token.casefold() == target:
            return True
        if token.casefold() == f"postingid={target}":
            return True
        if token.casefold() == f"posting id: {target}":
            return True

    return False


def pick(raw: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in raw and raw[name] not in (None, ""):
            return raw[name]
    return ""


def text_value(raw: dict[str, Any], *names: str) -> str:
    value = pick(raw, *names)
    return "" if value is None else str(value).strip()


def list_or_text(raw: dict[str, Any], *names: str) -> Any:
    value = pick(raw, *names)
    if isinstance(value, list):
        return value
    return value


def generate_job_id(job_url: str) -> str:
    digest = hashlib.sha256(
        normalize_url(job_url).encode("utf-8")
    ).hexdigest()
    return f"job_{digest[:20]}"


def validate_new_row(raw: dict[str, Any]) -> None:
    job_url = text_value(raw, "job_url", "Job URL")
    suitability = text_value(raw, "suitability", "Suitability")
    confidence = text_value(raw, "confidence", "Confidence")
    url_status = text_value(
        raw,
        "url_verification_status",
        "URL Verification Status",
    )

    if not job_url:
        fail("new opportunity requires Job URL")

    if not suitability:
        fail("new opportunity requires Suitability")
    if suitability not in TRACKER_SUITABILITY_VALUES:
        fail(
            f"invalid Suitability {suitability!r}; "
            f"expected one of {TRACKER_SUITABILITY_VALUES}"
        )

    if not confidence:
        fail("new opportunity requires Confidence")
    if confidence not in CONFIDENCE_VALUES:
        fail(
            f"invalid Confidence {confidence!r}; "
            f"expected one of {CONFIDENCE_VALUES}"
        )

    if not url_status:
        fail("new opportunity requires URL Verification Status")
    if url_status not in URL_VALUES:
        fail(
            f"invalid URL Verification Status {url_status!r}; "
            f"expected one of {URL_VALUES}"
        )


def build_new_row(raw: dict[str, Any]) -> list[Any]:
    validate_new_row(raw)

    job_url = text_value(raw, "job_url", "Job URL")
    job_id = (
        text_value(raw, "job_id", "Job ID")
        or generate_job_id(job_url)
    )
    source_posting_id = text_value(
        raw,
        "source_posting_id",
        "Source Posting ID",
    )
    job_sources = add_source_id(
        list_or_text(raw, "job_sources", "Job Source(s)"),
        source_posting_id,
    )
    research_sources = list_or_text(
        raw,
        "research_sources",
        "Research Sources",
    )
    date_discovered = (
        text_value(raw, "date_discovered", "Date Discovered")
        or today_iso()
    )

    return [
        job_id,
        text_value(raw, "job_title", "Job Title"),
        text_value(raw, "company", "Company"),
        text_value(raw, "location", "Location"),
        text_value(raw, "work_mode", "Work Mode"),
        text_value(raw, "employment_type", "Employment Type"),
        text_value(raw, "experience_required", "Experience Required"),
        text_value(raw, "key_skills", "Key Skills"),
        text_value(raw, "salary", "Salary"),
        job_sources,
        job_url,
        text_value(
            raw,
            "url_verification_status",
            "URL Verification Status",
        ),
        date_discovered,
        text_value(raw, "suitability", "Suitability"),
        text_value(raw, "confidence", "Confidence"),
        text_value(raw, "experience_assessment", "Experience Assessment"),
        text_value(raw, "match_explanation", "Match Explanation"),
        text_value(raw, "key_gaps", "Key Gaps"),
        text_value(raw, "company_research", "Company Research"),
        join_sources(source_tokens(research_sources)),
        "Not Reviewed",
        "",
    ]


def build_new_row_v2(raw: dict[str, Any]) -> list[Any]:
    """Build one 32-column Tracker row for a new opportunity."""

    row = build_tracker_row_v2(raw)
    if len(row) != len(TRACKER_V2_HEADERS):
        fail(
            f"internal error: v2 Tracker row has {len(row)} columns, "
            f"expected {len(TRACKER_V2_HEADERS)}"
        )
    return row


def build_update_parts_v2(
    existing: list[Any],
    raw: dict[str, Any],
) -> tuple[list[Any], list[Any], list[Any], bool, dict[str, Any] | None]:
    """Return v2 write parts: A:L, N:T, W:AF, URL retained, URL change.

    Columns M (Date Discovered), U (Application Status), and V (Notes) are
    outside all write ranges and remain protected. Existing URLs and their
    verification status are never silently replaced.
    """

    if len(existing) < 32:
        fail("existing v2 Tracker row has fewer than 32 columns")

    left = list(existing[:12])
    middle = list(existing[13:20])
    right = list(existing[22:32])

    job_id = text_value(raw, "job_id", "Job ID")
    if job_id and str(existing[0]).strip() != job_id:
        # Keep the tracker keyed to the current opportunity identity; do not
        # leave a reidentified row pointing at a stale/provisional Job ID.
        left[0] = job_id

    def update_left(index: int, *names: str) -> None:
        value = text_value(raw, *names)
        if value:
            left[index] = value

    def update_middle(index: int, *names: str) -> None:
        value = text_value(raw, *names)
        if value:
            middle[index] = value

    def update_right(index: int, *names: str) -> None:
        value = text_value(raw, *names)
        if value:
            right[index] = value

    update_left(1, "job_title", "Job Title")
    update_left(2, "company", "Company")
    update_left(3, "location", "Location")
    update_left(4, "work_mode", "Work Mode")
    update_left(5, "employment_type", "Employment Type")
    update_left(6, "experience_required", "Experience Required")
    update_left(7, "key_skills", "Key Skills")
    update_left(8, "salary", "Salary")

    source_posting_id = text_value(
        raw,
        "source_posting_id",
        "Source Posting ID",
    )
    left[9] = union_sources(
        existing[9],
        add_source_id(
            list_or_text(raw, "job_sources", "Job Source(s)"),
            source_posting_id,
        ),
    )

    existing_url = str(existing[10]).strip()
    new_url = text_value(raw, "job_url", "Job URL")
    existing_status = str(existing[11]).strip()
    new_status = text_value(
        raw,
        "url_verification_status",
        "URL Verification Status",
    )

    url_changed = (
        bool(existing_url)
        and bool(new_url)
        and normalize_url(existing_url) != normalize_url(new_url)
    )

    if not existing_url:
        left[10] = new_url
        if new_status:
            left[11] = new_status
    elif not url_changed:
        if new_status:
            left[11] = new_status

    url_change = None
    if url_changed:
        url_change = {
            "job_id": text_value(raw, "job_id", "Job ID"),
            "existing_url": existing_url,
            "new_url": new_url,
            "existing_status": existing_status,
            "new_status": new_status,
        }

    update_middle(0, "suitability", "Suitability")
    update_middle(1, "confidence", "Confidence")
    update_middle(2, "experience_assessment", "Experience Assessment")
    update_middle(3, "match_explanation", "Match Explanation")
    update_middle(4, "key_gaps", "Key Gaps")
    update_middle(5, "company_research", "Company Research")
    middle[6] = union_sources(
        existing[19],
        list_or_text(raw, "research_sources", "Research Sources"),
    )

    # Appended columns 23-32. Empty incoming values leave the existing value
    # untouched, except that a new final recommendation should be authoritative.
    update_right(0, "record_source", "Record Source")
    update_right(1, "screening_outcome", "Screening Outcome")
    update_right(2, "screening_note", "Screening Note")
    update_right(3, "technical_alignment", "Technical Alignment")
    update_right(4, "experience_eligibility", "Experience Eligibility")
    update_right(5, "overall_suitability", "Overall Suitability")
    update_right(6, "experience_flexibility", "Experience Flexibility")
    update_right(7, "recommendation", "Recommendation")
    update_right(8, "employer_attribution", "Employer Attribution")
    update_right(9, "evaluation_status", "Evaluation Status")

    return left, middle, right, bool(existing_url), url_change


def upsert_opportunities_v2(
    service,
    spreadsheet_id: str,
    tracker: str,
    opportunities: list[dict[str, Any]],
    dry_run: bool = False,
) -> dict[str, Any]:
    """Upsert opportunities into the additive 32-column Tracker schema."""

    rows = _read_tracker_rows_compatible(
        service,
        spreadsheet_id,
        tracker,
        expected_v2=True,
    )

    summary: dict[str, Any] = {
        "seen": len(opportunities),
        "updated": 0,
        "appended": 0,
        "duplicates_in_run": 0,
        "ambiguous": [],
        "errors": [],
        "validation_errors": [],
        "url_preserved": 0,
        "url_changes": [],
        "dry_run": dry_run,
    }

    processed_row_numbers: set[int] = set()

    for raw in opportunities:
        if not isinstance(raw, dict):
            summary["errors"].append(
                {"job_id": "", "error": "opportunity is not a JSON object"}
            )
            continue

        try:
            match, ambiguous_rows = find_existing_row(rows, raw)

            if ambiguous_rows:
                summary["ambiguous"].append(
                    {
                        "job_id": text_value(raw, "job_id", "Job ID"),
                        "job_url": text_value(raw, "job_url", "Job URL"),
                        "candidate_rows": ambiguous_rows,
                    }
                )
                continue

            if match is None:
                row = build_new_row_v2(raw)
                match_row = len(rows) + 2

                if not dry_run:
                    updates = append_values(
                        service,
                        spreadsheet_id,
                        tracker,
                        "A1:AF",
                        [row],
                    )
                    parsed_row = _row_from_updates(
                        updates.get("updatedRange", "")
                    )
                    if parsed_row is not None:
                        match_row = parsed_row

                rows.append(
                    {
                        "row_number": match_row,
                        "values": pad_row(row, len(TRACKER_V2_HEADERS)),
                    }
                )
                processed_row_numbers.add(match_row)
                summary["appended"] += 1

                if not dry_run:
                    try:
                        apply_tracker_row_validation(
                            service,
                            spreadsheet_id,
                            tracker,
                            [match_row],
                        )
                    except Exception as exc:
                        summary["validation_errors"].append(
                            {
                                "job_id": text_value(raw, "job_id", "Job ID"),
                                "job_url": text_value(raw, "job_url", "Job URL"),
                                "row_number": match_row,
                                "error": str(exc),
                            }
                        )
            else:
                if match["row_number"] in processed_row_numbers:
                    summary["duplicates_in_run"] += 1
                    continue

                existing = match["values"]
                left, middle, right, url_preserved, url_change = (
                    build_update_parts_v2(existing, raw)
                )

                if not dry_run:
                    write_values(
                        service,
                        spreadsheet_id,
                        tracker,
                        f"A{match['row_number']}:L{match['row_number']}",
                        [left],
                    )
                    write_values(
                        service,
                        spreadsheet_id,
                        tracker,
                        f"N{match['row_number']}:T{match['row_number']}",
                        [middle],
                    )
                    write_values(
                        service,
                        spreadsheet_id,
                        tracker,
                        f"W{match['row_number']}:AF{match['row_number']}",
                        [right],
                    )

                    updated_values = list(existing)
                    updated_values[:12] = left
                    updated_values[13:20] = middle
                    updated_values[22:32] = right
                    match["values"] = updated_values

                processed_row_numbers.add(match["row_number"])

                if url_preserved:
                    summary["url_preserved"] += 1
                if url_change:
                    summary["url_changes"].append(url_change)
                summary["updated"] += 1

        except Exception as exc:  # noqa: BLE001 - report per-row and continue
            summary["errors"].append(
                {
                    "job_id": text_value(raw, "job_id", "Job ID"),
                    "job_url": text_value(raw, "job_url", "Job URL"),
                    "error": str(exc),
                }
            )

    return summary


def append_run_history_v2(
    service,
    spreadsheet_id: str,
    run_sheet: str,
    record: dict[str, Any],
    *,
    counts: dict[str, Any] | None = None,
    coverage_summary: str = "",
    google_sheets_status: str = "Not recorded",
    gmail_status: str = "Disabled",
) -> dict[str, Any]:
    row = build_run_row_v2(
        record,
        counts=counts,
        coverage_summary=coverage_summary,
        google_sheets_status=google_sheets_status,
        gmail_status=gmail_status,
    )
    if len(row) != len(RUN_V2_HEADERS):
        fail(
            f"internal error: v2 Run History row has {len(row)} columns, "
            f"expected {len(RUN_V2_HEADERS)}"
        )
    return append_values(
        service,
        spreadsheet_id,
        run_sheet,
        "A1:X",
        [row],
    )


def run_history_has_run_id_v2(
    service,
    spreadsheet_id: str,
    run_sheet: str,
    run_id: str | None,
) -> bool:
    if not run_id:
        return False
    rows = _read_run_rows_compatible(
        service,
        spreadsheet_id,
        run_sheet,
        expected_v2=True,
    )
    target = str(run_id).strip()
    return any(
        str(row["values"][0]).strip() == target for row in rows
    )


def verify_structure_v2(
    service,
    spreadsheet_id: str,
    tracker: str,
    run_sheet: str,
) -> None:
    """Verify the additive v2 header widths without modifying the sheet."""

    tracker_rows = _read_tracker_rows_compatible(
        service,
        spreadsheet_id,
        tracker,
        expected_v2=True,
    )
    run_rows = _read_run_rows_compatible(
        service,
        spreadsheet_id,
        run_sheet,
        expected_v2=True,
    )

    if len(TRACKER_V2_HEADERS) != 32:
        fail("Tracker v2 header must contain exactly 32 columns")
    if len(RUN_V2_HEADERS) != 24:
        fail("Run History v2 header must contain exactly 24 columns")

    print(f"v2 Tracker data rows: {len(tracker_rows)}")
    print(f"v2 Run History data rows: {len(run_rows)}")


def find_existing_row(
    rows: list[dict[str, Any]],
    raw: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[int]]:
    """Return (matching row, ambiguous row numbers).

    A unique match is returned as the first tuple element.
    No match returns (None, []).
    Multiple matches return (None, [candidate row numbers]).
    """
    job_id = text_value(raw, "job_id", "Job ID")
    source_id = text_value(raw, "source_posting_id", "Source Posting ID")
    job_url = normalize_url(text_value(raw, "job_url", "Job URL"))

    candidates: list[dict[str, Any]] = []

    for row in rows:
        values = row["values"]

        if job_id and str(values[0]).strip() == job_id:
            candidates.append(row)
            continue

        if source_id and source_posting_id_match(values[9], source_id):
            candidates.append(row)
            continue

        if job_url and normalize_url(str(values[10])) == job_url:
            candidates.append(row)
            continue

    if not candidates:
        # Company/title/location alone must not merge a new opportunity into an
        # existing row. Distinct roles can share an employer, title and location,
        # while a supplied URL/source/job ID is an exact identity signal. Only
        # legacy rows with no identifier at all may use the descriptive fallback.
        if job_id or source_id or job_url:
            return None, []
        company = normalize_text(text_value(raw, "company", "Company"))
        title = normalize_text(text_value(raw, "job_title", "Job Title"))
        location = normalize_text(text_value(raw, "location", "Location"))

        if company and title and location:
            fallback = [
                row
                for row in rows
                if normalize_text(row["values"][2]) == company
                and normalize_text(row["values"][1]) == title
                and normalize_text(row["values"][3]) == location
            ]

            if len(fallback) == 1:
                return fallback[0], []

            if len(fallback) > 1:
                return None, [
                    row["row_number"]
                    for row in fallback
                ]

    if len(candidates) == 1:
        return candidates[0], []

    if len(candidates) > 1:
        return None, [
            row["row_number"]
            for row in candidates
        ]

    return None, []


def build_update_parts(
    existing: list[Any],
    raw: dict[str, Any],
) -> tuple[list[Any], list[Any], bool, dict[str, Any] | None]:
    """Return (A:L values, N:T values, existing URL retained, URL change or None).

    An existing non-empty Job URL is never replaced. If the incoming URL differs,
    the existing URL and its verification status are retained and the discrepancy
    is returned for manual review instead of applying the new status to the old URL.
    """
    left = list(existing[:12])
    right = list(existing[13:20])

    job_id = text_value(raw, "job_id", "Job ID")
    if job_id and str(existing[0]).strip() != job_id:
        # The current opportunity ID is the identity key. A reidentified
        # record must not remain keyed to a stale/provisional ID; preserve the
        # prior ID in Key Gaps/Notes by the caller when auditability matters.
        left[0] = job_id

    def update(index: int, *names: str) -> None:
        value = text_value(raw, *names)
        if value:
            left[index] = value

    # A:L: Job ID through URL Verification Status. Date Discovered is column M
    # (index 12) and is intentionally not included in either write range.
    update(1, "job_title", "Job Title")
    update(2, "company", "Company")
    update(3, "location", "Location")
    update(4, "work_mode", "Work Mode")
    update(5, "employment_type", "Employment Type")
    update(6, "experience_required", "Experience Required")
    update(7, "key_skills", "Key Skills")
    update(8, "salary", "Salary")

    source_posting_id = text_value(
        raw,
        "source_posting_id",
        "Source Posting ID",
    )
    left[9] = union_sources(
        existing[9],
        add_source_id(
            list_or_text(raw, "job_sources", "Job Source(s)"),
            source_posting_id,
        ),
    )

    existing_url = str(existing[10]).strip()
    new_url = text_value(raw, "job_url", "Job URL")
    existing_status = str(existing[11]).strip()
    new_status = text_value(
        raw,
        "url_verification_status",
        "URL Verification Status",
    )

    url_changed = (
        bool(existing_url)
        and bool(new_url)
        and normalize_url(existing_url) != normalize_url(new_url)
    )

    # Never silently replace an existing non-empty Job URL or its status.
    if not existing_url:
        left[10] = new_url
        if new_status:
            left[11] = new_status
    elif not url_changed:
        # Same URL: a fresh verification status applies to that URL.
        if new_status:
            left[11] = new_status
    # Changed URL: retain the old URL and the status associated with it.

    url_change = None
    if url_changed:
        url_change = {
            "job_id": text_value(raw, "job_id", "Job ID"),
            "existing_url": existing_url,
            "new_url": new_url,
            "existing_status": existing_status,
            "new_status": new_status,
        }

    # N:T: Suitability through Research Sources. Date Discovered (M) and
    # Application Status/Notes (U/V) are outside these write ranges.
    right_update = {
        0: ("suitability", "Suitability"),
        1: ("confidence", "Confidence"),
        2: ("experience_assessment", "Experience Assessment"),
        3: ("match_explanation", "Match Explanation"),
        4: ("key_gaps", "Key Gaps"),
        5: ("company_research", "Company Research"),
    }

    for offset, names in right_update.items():
        value = text_value(raw, *names)
        if value:
            right[offset] = value

    right[6] = union_sources(
        existing[19],
        list_or_text(raw, "research_sources", "Research Sources"),
    )

    return left, right, bool(existing_url), url_change


def _row_from_updates(updated_range: str) -> int | None:
    match = re.search(r"!A(\d+):V\1$", updated_range or "")
    return int(match.group(1)) if match else None


def upsert_opportunities(
    service,
    spreadsheet_id: str,
    tracker: str,
    opportunities: list[dict[str, Any]],
    dry_run: bool = False,
) -> dict[str, Any]:
    rows = _read_tracker_rows_compatible(
        service,
        spreadsheet_id,
        tracker,
        expected_v2=False,
    )

    summary: dict[str, Any] = {
        "seen": len(opportunities),
        "updated": 0,
        "appended": 0,
        "duplicates_in_run": 0,
        "ambiguous": [],
        "errors": [],
        "validation_errors": [],
        "url_preserved": 0,
        "url_changes": [],
        "dry_run": dry_run,
    }

    processed_row_numbers: set[int] = set()
    suitability_validation_rows: set[int] = set()

    for raw in opportunities:
        if not isinstance(raw, dict):
            summary["errors"].append(
                {
                    "job_id": "",
                    "error": "opportunity is not a JSON object",
                }
            )
            continue

        try:
            match, ambiguous_rows = find_existing_row(rows, raw)

            if ambiguous_rows:
                summary["ambiguous"].append(
                    {
                        "job_id": text_value(raw, "job_id", "Job ID"),
                        "job_url": text_value(raw, "job_url", "Job URL"),
                        "candidate_rows": ambiguous_rows,
                    }
                )
                continue

            if match is None:
                row = build_new_row(raw)
                match_row = len(rows) + 2

                if not dry_run:
                    updates = append_values(
                        service,
                        spreadsheet_id,
                        tracker,
                        "A1:V",
                        [row],
                    )
                    parsed_row = _row_from_updates(
                        updates.get("updatedRange", "")
                    )
                    if parsed_row is not None:
                        match_row = parsed_row

                rows.append(
                    {
                        "row_number": match_row,
                        "values": pad_row(row, len(TRACKER_HEADERS)),
                    }
                )

                processed_row_numbers.add(match_row)
                summary["appended"] += 1

                if not dry_run:
                    try:
                        apply_tracker_row_validation(
                            service,
                            spreadsheet_id,
                            tracker,
                            [match_row],
                        )
                    except Exception as exc:
                        # The row is already appended. Report the validation
                        # failure separately without reporting the row as absent.
                        summary["validation_errors"].append(
                            {
                                "job_id": text_value(raw, "job_id", "Job ID"),
                                "job_url": text_value(raw, "job_url", "Job URL"),
                                "row_number": match_row,
                                "error": str(exc),
                            }
                        )

            else:
                if match["row_number"] in processed_row_numbers:
                    summary["duplicates_in_run"] += 1
                    continue

                existing = match["values"]
                left, right, url_preserved, url_change = build_update_parts(
                    existing,
                    raw,
                )

                if not dry_run:
                    write_values(
                        service,
                        spreadsheet_id,
                        tracker,
                        f"A{match['row_number']}:L{match['row_number']}",
                        [left],
                    )
                    write_values(
                        service,
                        spreadsheet_id,
                        tracker,
                        f"N{match['row_number']}:T{match['row_number']}",
                        [right],
                    )

                    updated_values = list(existing)
                    updated_values[:12] = left
                    updated_values[13:20] = right
                    match["values"] = updated_values

                processed_row_numbers.add(match["row_number"])
                if text_value(raw, "suitability", "Suitability") in V2_SUITABILITY_VALUES:
                    suitability_validation_rows.add(match["row_number"])

                if url_preserved:
                    summary["url_preserved"] += 1

                if url_change:
                    summary["url_changes"].append(url_change)

                summary["updated"] += 1

        except Exception as exc:  # noqa: BLE001 - report per-row and continue
            summary["errors"].append(
                {
                    "job_id": text_value(raw, "job_id", "Job ID"),
                    "job_url": text_value(raw, "job_url", "Job URL"),
                    "error": str(exc),
                }
            )

    if not dry_run and suitability_validation_rows:
        try:
            apply_tracker_suitability_validation(
                service,
                spreadsheet_id,
                tracker,
                sorted(suitability_validation_rows),
            )
        except Exception as exc:  # noqa: BLE001 - report a partial write
            summary["validation_errors"].append(
                {
                    "row_numbers": sorted(suitability_validation_rows),
                    "error": str(exc),
                }
            )

    return summary


def build_run_row(record: dict[str, Any]) -> list[Any]:
    def value(*names: str) -> Any:
        return pick(record, *names)

    gmail_status = value("gmail_status", "Gmail Status") or "Disabled"

    return [
        value("run_id", "Run ID")
        or f"RUN-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}",
        value("run_date", "Run Date") or run_timestamp(),
        (
            "Partial"
            if record.get("assessment_scope")
            and not record.get("assessment_complete")
            else value("run_status", "Run Status") or "Completed"
        ),
        value("candidate_profile_version", "Candidate Profile Version"),
        value("sources_configured", "Sources Configured"),
        value("sources_successfully_searched", "Sources Successfully Searched"),
        value("sources_with_errors", "Sources With Errors"),
        value("jobs_discovered", "Jobs Discovered"),
        value("jobs_evaluated", "Jobs Evaluated"),
        value("good_potential", "Good Potential"),
        value("not_suitable", "Not Suitable"),
        value("insufficient_information", "Insufficient Information"),
        value("excluded_by_role_profile", "Excluded by Role Profile"),
        value("jobs_recommended", "Jobs Recommended"),
        value("new_opportunities", "New Opportunities"),
        value("previously_known_opportunities", "Previously Known Opportunities"),
        value("google_sheets_status", "Google Sheets Status") or "Not recorded",
        gmail_status,
        value("errors_and_limitations", "Errors and Limitations"),
        value("run_summary", "Run Summary"),
    ]


def append_run_history(
    service,
    spreadsheet_id: str,
    run_sheet: str,
    record: dict[str, Any],
) -> dict[str, Any]:
    row = build_run_row(record)
    if len(row) != len(RUN_HEADERS):
        fail(
            f"internal error: run row has {len(row)} columns, "
            f"expected {len(RUN_HEADERS)}"
        )
    return append_values(
        service,
        spreadsheet_id,
        run_sheet,
        "A1:T",
        [row],
    )


def update_run_history_row(
    service,
    spreadsheet_id: str,
    run_sheet: str,
    run_id: str,
    row: list[Any],
) -> str:
    """Update the single existing Run History row for run_id in place.

    Returns "updated" after a successful write, "conflict" when the run ID is
    absent or appears more than once, and "uncertain" when the row width does
    not match the sheet variant. This helper never appends.
    """
    rows, headers = read_sheet_rows_compatible(
        service,
        spreadsheet_id,
        run_sheet,
        base_headers=RUN_HEADERS,
        v2_headers=RUN_V2_HEADERS,
        data_range=RUN_DATA_RANGE,
    )
    target = str(run_id).strip()
    matches = [
        row_item
        for row_item in rows
        if str((row_item.get("values") or [""])[0]).strip() == target
    ]
    if len(matches) != 1:
        return "conflict"
    expected = len(RUN_V2_HEADERS) if headers == RUN_V2_HEADERS else len(RUN_HEADERS)
    if len(row) != expected:
        return "uncertain"
    row_number = matches[0]["row_number"]
    end_column = "X" if headers == RUN_V2_HEADERS else "T"
    write_values(
        service,
        spreadsheet_id,
        run_sheet,
        f"A{row_number}:{end_column}{row_number}",
        [list(row)],
    )
    return "updated"


def run_history_has_run_id(
    service,
    spreadsheet_id: str,
    run_sheet: str,
    run_id: str | None,
) -> bool:
    """Return True if a Run History row already carries this run ID."""
    if not run_id:
        return False

    rows = _read_run_rows_compatible(
        service,
        spreadsheet_id,
        run_sheet,
        expected_v2=False,
    )
    target = str(run_id).strip()
    return any(
        str(row["values"][0]).strip() == target
        for row in rows
    )


def cmd_init(args: argparse.Namespace) -> int:
    spreadsheet_id, tracker, run_sheet = load_config(
        args.config,
        args.spreadsheet_id,
        args.tracker_sheet,
        args.run_history_sheet,
    )

    service = get_service()
    meta = get_metadata(service, spreadsheet_id)
    names = [
        s["properties"].get("title")
        for s in meta.get("sheets", [])
    ]

    if names != [tracker, run_sheet]:
        fail(
            "unexpected worksheet list: "
            f"found {names!r}, expected {[tracker, run_sheet]!r}"
        )

    # Preserve an existing base or v2 header row. Only an empty worksheet is
    # initialized with the original base 22/20 schema; never rewrite v2 columns
    # or existing data.
    tracker_values = read_values(
        service, spreadsheet_id, tracker, "A1:AF1"
    )
    run_values = read_values(service, spreadsheet_id, run_sheet, "A1:X1")
    tracker_header = tracker_values[0] if tracker_values else []
    run_header = run_values[0] if run_values else []
    tracker_variant, run_variant = _validate_variants(args)
    if tracker_header == TRACKER_V2_HEADERS:
        tracker_variant = "v2"
    if run_header == RUN_V2_HEADERS:
        run_variant = "v2"
    tracker_headers, run_headers = _headers_for_variant(tracker_variant)

    if tracker_header not in (TRACKER_HEADERS, TRACKER_V2_HEADERS):
        if tracker_header:
            fail(
                "unexpected Tracker header row; refusing to rewrite it. "
                f"found {len(tracker_header)} columns"
            )
        write_values(
            service,
            spreadsheet_id,
            tracker,
            "A1:AF1" if tracker_variant == "v2" else "A1:V1",
            [tracker_headers],
        )

    if run_header not in (RUN_HEADERS, RUN_V2_HEADERS):
        if run_header:
            fail(
                "unexpected Run History header row; refusing to rewrite it. "
                f"found {len(run_header)} columns"
            )
        write_values(
            service,
            spreadsheet_id,
            run_sheet,
            "A1:X1" if run_variant == "v2" else "A1:T1",
            [run_headers],
        )

    # Reapply usability settings idempotently.
    apply_formatting(
        service,
        spreadsheet_id,
        tracker,
        run_sheet,
        tracker_variant=tracker_variant,
        run_variant=run_variant,
    )

    verify_structure(
        service,
        spreadsheet_id,
        tracker,
        run_sheet,
        expect_empty=False,
    )
    print(f"initialized spreadsheet {spreadsheet_id}")
    return 0


def _validate_variants(args: argparse.Namespace) -> tuple[str, str]:
    tracker_variant = getattr(args, "tracker_variant", None) or "base"
    run_variant = getattr(args, "run_variant", None) or tracker_variant
    if tracker_variant not in ("base", "v2"):
        fail("--tracker-variant must be 'base' or 'v2'")
    if run_variant not in ("base", "v2"):
        fail("--run-variant must be 'base' or 'v2'")
    if tracker_variant != run_variant:
        fail("--tracker-variant and --run-variant must match")
    return tracker_variant, run_variant


def _headers_for_variant(
    variant: str,
) -> tuple[list[str], list[str]]:
    if variant == "v2":
        return list(TRACKER_V2_HEADERS), list(RUN_V2_HEADERS)
    return list(TRACKER_HEADERS), list(RUN_HEADERS)


# Approved, explicit creation path only. Normal commands never call this.
def cmd_create(args: argparse.Namespace) -> int:
    if not args.confirm_create_new_spreadsheet:
        fail(
            "refusing to create a new spreadsheet: spreadsheet creation is reserved for an "
            "explicitly approved initialization or test operation. Re-run with "
            "--confirm-create-new-spreadsheet if this is intentional. Normal discovery and "
            "synchronization runs never create a spreadsheet."
        )

    if not args.title or not str(args.title).strip():
        fail("--title is required when creating a new spreadsheet")

    tracker = (
        args.tracker_sheet
        if args.tracker_sheet is not None
        else "Tracker"
    )
    run_sheet = (
        args.run_history_sheet
        if args.run_history_sheet is not None
        else "Run History"
    )

    tracker = str(tracker).strip()
    run_sheet = str(run_sheet).strip()

    if not tracker:
        fail("--tracker-sheet must be non-empty")
    if not run_sheet:
        fail("--run-history-sheet must be non-empty")
    if tracker.casefold() == run_sheet.casefold():
        fail("--tracker-sheet and --run-history-sheet must be distinct")

    tracker_variant, run_variant = _validate_variants(args)
    tracker_headers, run_headers = _headers_for_variant(tracker_variant)

    service = get_service()
    created = service.spreadsheets().create(
        body={"properties": {"title": str(args.title).strip()}}
    ).execute()

    spreadsheet_id = created.get("spreadsheetId")
    if not spreadsheet_id:
        fail(
            "approved spreadsheet creation did not return a spreadsheet ID: "
            f"{created!r}"
        )

    # Print the identity immediately so the operator can recover the new
    # spreadsheet even if a later formatting or verification step fails.
    print(f"created spreadsheet: {args.title}")
    print(f"spreadsheet_id: {spreadsheet_id}")
    print(
        "url: "
        f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    )

    service.spreadsheets().batchUpdate(
        spreadsheetId=spreadsheet_id,
        body={
            "requests": [
                {
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": 0,
                            "title": tracker,
                        },
                        "fields": "title",
                    }
                },
                {
                    "addSheet": {
                        "properties": {"title": run_sheet}
                    }
                },
            ]
        },
    ).execute()

    if tracker_variant == "v2":
        write_values(
            service,
            spreadsheet_id,
            tracker,
            "A1:AF1",
            [tracker_headers],
        )
        write_values(
            service,
            spreadsheet_id,
            run_sheet,
            "A1:X1",
            [run_headers],
        )
    else:
        write_values(
            service,
            spreadsheet_id,
            tracker,
            "A1:V1",
            [TRACKER_HEADERS],
        )
        write_values(
            service,
            spreadsheet_id,
            run_sheet,
            "A1:T1",
            [RUN_HEADERS],
        )

    apply_formatting(
        service,
        spreadsheet_id,
        tracker,
        run_sheet,
        tracker_variant=tracker_variant,
        run_variant=run_variant,
    )
    verify_structure(
        service,
        spreadsheet_id,
        tracker,
        run_sheet,
        expect_empty=True,
    )

    print(
        "Next: deliberately set spreadsheet_id in config/local/sheets.json "
        "(or your approved test configuration). Normal runs never create a spreadsheet."
    )
    return 0


def validation_rule(values: list[str]) -> dict[str, Any]:
    return {
        "dataValidation": {
            "showCustomUi": True,
            "strict": True,
            "condition": {
                "type": "ONE_OF_LIST",
                "values": [
                    {"userEnteredValue": value}
                    for value in values
                ],
            },
        }
    }


def apply_formatting(
    service,
    spreadsheet_id: str,
    tracker: str,
    run_sheet: str,
    tracker_variant: str = "base",
    run_variant: str | None = None,
) -> None:
    if run_variant is None:
        run_variant = tracker_variant
    if tracker_variant not in ("base", "v2") or run_variant not in ("base", "v2"):
        fail("formatting variants must be 'base' or 'v2'")
    if tracker_variant != run_variant:
        fail("tracker and run formatting variants must match")
    meta = get_metadata(service, spreadsheet_id)
    sheet_ids = {
        sheet["properties"]["title"]: sheet["properties"]["sheetId"]
        for sheet in meta["sheets"]
    }

    tracker_id = sheet_ids[tracker]
    run_id = sheet_ids[run_sheet]

    def sheet_range(
        sid: int,
        c1: int,
        r1: int,
        c2: int,
        r2: int,
    ) -> dict[str, Any]:
        return {
            "sheetId": sid,
            "startRowIndex": r1,
            "endRowIndex": r2,
            "startColumnIndex": c1,
            "endColumnIndex": c2,
        }

    tracker_widths = [
        110, 240, 180, 160, 120, 150, 180, 260, 140, 220, 320,
        180, 120, 160, 110, 360, 420, 300, 500, 360, 160, 300,
        160, 200, 300, 180, 220, 240, 240, 220, 240, 240,
    ]
    run_widths = [
        140, 120, 140, 200, 180, 240, 180, 140, 140, 140,
        140, 200, 220, 160, 160, 220, 180, 140, 400, 500,
        160, 360, 360, 360,
    ]

    requests: list[dict[str, Any]] = []

    for sid in (tracker_id, run_id):
        requests.append(
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sid,
                        "gridProperties": {"frozenRowCount": 1},
                    },
                    "fields": "gridProperties.frozenRowCount",
                }
            }
        )

    header_fmt = {
        "userEnteredFormat": {
            "textFormat": {
                "bold": True,
                "foregroundColor": {
                    "red": 1,
                    "green": 1,
                    "blue": 1,
                },
            },
            "backgroundColor": {
                "red": 0.12,
                "green": 0.30,
                "blue": 0.47,
            },
        }
    }

    if tracker_variant == "v2":
        tracker_header_end = 32
        run_header_end = 24
    else:
        tracker_header_end = 22
        run_header_end = 20

    requests.append(
        {
            "repeatCell": {
                "range": sheet_range(tracker_id, 0, 0, tracker_header_end, 1),
                "cell": header_fmt,
                "fields": (
                    "userEnteredFormat.textFormat.bold,"
                    "userEnteredFormat.textFormat.foregroundColor,"
                    "userEnteredFormat.backgroundColor"
                ),
            }
        }
    )

    requests.append(
        {
            "repeatCell": {
                "range": sheet_range(run_id, 0, 0, run_header_end, 1),
                "cell": header_fmt,
                "fields": (
                    "userEnteredFormat.textFormat.bold,"
                    "userEnteredFormat.textFormat.foregroundColor,"
                    "userEnteredFormat.backgroundColor"
                ),
            }
        }
    )

    wrap_columns = [15, 16, 17, 18, 19, 21]
    if tracker_variant == "v2":
        wrap_columns.extend([23, 24, 25, 26, 27, 28, 29, 30, 31, 32])
    for column in wrap_columns:
        requests.append(
            {
                "repeatCell": {
                    "range": sheet_range(
                        tracker_id,
                        column,
                        1,
                        column + 1,
                        1000,
                    ),
                    "cell": {
                        "userEnteredFormat": {
                            "wrapStrategy": "WRAP"
                        }
                    },
                    "fields": "userEnteredFormat.wrapStrategy",
                }
            }
        )

    for column in [18, 19]:
        requests.append(
            {
                "repeatCell": {
                    "range": sheet_range(
                        run_id,
                        column,
                        1,
                        column + 1,
                        1000,
                    ),
                    "cell": {
                        "userEnteredFormat": {
                            "wrapStrategy": "WRAP"
                        }
                    },
                    "fields": "userEnteredFormat.wrapStrategy",
                }
            }
        )

    def validation(values: list[str]) -> dict[str, Any]:
        return validation_rule(values)

    validation_columns = [
        (11, URL_VALUES),
        (13, TRACKER_SUITABILITY_VALUES),
        (14, CONFIDENCE_VALUES),
        (20, APPLICATION_VALUES),
    ]
    if tracker_variant == "v2":
        validation_columns.extend(
            [
                (24, V2_SCREENING_VALUES),
                (26, V2_TECHNICAL_VALUES),
                (27, V2_EXPERIENCE_VALUES),
                (28, V2_SUITABILITY_VALUES),
                (29, V2_FLEXIBILITY_VALUES),
                (30, V2_RECOMMENDATION_VALUES),
                (31, V2_ATTRIBUTION_VALUES),
                (32, V2_EVALUATION_STATUS_VALUES),
            ]
        )
    for column, values in validation_columns:
        requests.append(
            {
                "repeatCell": {
                    "range": sheet_range(
                        tracker_id,
                        column,
                        1,
                        column + 1,
                        1000,
                    ),
                    "cell": validation(values),
                    "fields": "dataValidation",
                }
            }
        )

    for index, width in enumerate(tracker_widths):
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": tracker_id,
                        "dimension": "COLUMNS",
                        "startIndex": index,
                        "endIndex": index + 1,
                    },
                    "properties": {"pixelSize": width},
                    "fields": "pixelSize",
                }
            }
        )

    for index, width in enumerate(run_widths):
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": run_id,
                        "dimension": "COLUMNS",
                        "startIndex": index,
                        "endIndex": index + 1,
                    },
                    "properties": {"pixelSize": width},
                    "fields": "pixelSize",
                }
            }
        )

    for sid in (tracker_id, run_id):
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sid,
                        "dimension": "ROWS",
                        "startIndex": 0,
                        "endIndex": 1,
                    },
                    "properties": {"pixelSize": 32},
                    "fields": "pixelSize",
                }
            }
        )

    filter_columns = 32 if tracker_variant == "v2" else 22
    filter_run_columns = 24 if run_variant == "v2" else 20
    for sid, columns in ((tracker_id, filter_columns), (run_id, filter_run_columns)):
        requests.append(
            {
                "setBasicFilter": {
                    "filter": {
                        "range": {
                            "sheetId": sid,
                            "startRowIndex": 0,
                            "endRowIndex": 1000,
                            "startColumnIndex": 0,
                            "endColumnIndex": columns,
                        },
                        "filterSpecs": [],
                    }
                }
            }
        )

    service.spreadsheets().batchUpdate(
        spreadsheetId=spreadsheet_id,
        body={"requests": requests},
    ).execute()


def apply_tracker_row_validation(
    service,
    spreadsheet_id: str,
    tracker: str,
    row_numbers: list[int],
) -> None:
    """Reapply Tracker dropdown validation to specific data rows."""
    meta = get_metadata(service, spreadsheet_id)
    sheet = next(
        (
            item
            for item in meta.get("sheets", [])
            if item["properties"].get("title") == tracker
        ),
        None,
    )

    if sheet is None:
        fail(f"worksheet {tracker!r} not found")

    sheet_id = sheet["properties"]["sheetId"]
    requests = []

    for row_number in row_numbers:
        for column, values in [
            (11, URL_VALUES),
            (13, TRACKER_SUITABILITY_VALUES),
            (14, CONFIDENCE_VALUES),
            (20, APPLICATION_VALUES),
        ]:
            requests.append(
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": row_number - 1,
                            "endRowIndex": row_number,
                            "startColumnIndex": column,
                            "endColumnIndex": column + 1,
                        },
                        "cell": validation_rule(values),
                        "fields": "dataValidation",
                    }
                }
            )

    if requests:
        service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"requests": requests},
        ).execute()


def apply_tracker_suitability_validation(
    service,
    spreadsheet_id: str,
    tracker: str,
    row_numbers: list[int],
) -> None:
    """Allow exact final-suitability values on updated base Tracker rows."""
    if not row_numbers:
        return

    meta = get_metadata(service, spreadsheet_id)
    sheet = next(
        (
            item
            for item in meta.get("sheets", [])
            if item["properties"].get("title") == tracker
        ),
        None,
    )
    if sheet is None:
        fail(f"worksheet {tracker!r} not found")

    sheet_id = sheet["properties"]["sheetId"]
    requests = [
        {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": row_number - 1,
                    "endRowIndex": row_number,
                    "startColumnIndex": 13,
                    "endColumnIndex": 14,
                },
                "cell": validation_rule(TRACKER_SUITABILITY_VALUES),
                "fields": "dataValidation",
            }
        }
        for row_number in row_numbers
    ]
    service.spreadsheets().batchUpdate(
        spreadsheetId=spreadsheet_id,
        body={"requests": requests},
    ).execute()


def verify_structure(
    service,
    spreadsheet_id: str,
    tracker: str,
    run_sheet: str,
    expect_empty: bool = False,
) -> None:
    meta = get_metadata(service, spreadsheet_id)
    sheets = meta.get("sheets", [])
    names = [
        sheet["properties"].get("title")
        for sheet in sheets
    ]

    if names != [tracker, run_sheet]:
        fail(
            f"unexpected worksheets: found {names!r}, "
            f"expected {[tracker, run_sheet]!r}"
        )

    for sheet in sheets:
        props = sheet["properties"]
        frozen_rows = int(
            props.get("gridProperties", {}).get("frozenRowCount", 0)
        )
        if frozen_rows != 1:
            fail(f"{props.get('title')!r} header row is not frozen")

    tracker_rows, tracker_headers = read_sheet_rows_compatible(
        service,
        spreadsheet_id,
        tracker,
        base_headers=TRACKER_HEADERS,
        v2_headers=TRACKER_V2_HEADERS,
        data_range=TRACKER_DATA_RANGE,
    )
    run_rows, run_headers = read_sheet_rows_compatible(
        service,
        spreadsheet_id,
        run_sheet,
        base_headers=RUN_HEADERS,
        v2_headers=RUN_V2_HEADERS,
        data_range=RUN_DATA_RANGE,
    )

    print(f"spreadsheet: {spreadsheet_id}")
    print(f"title: {meta.get('properties', {}).get('title', '')}")
    print(f"worksheets: {names}")
    print(
        "Tracker schema: "
        f"{len(tracker_headers)} columns "
        f"({'v2' if tracker_headers == TRACKER_V2_HEADERS else 'base'})"
    )
    print(
        "Run History schema: "
        f"{len(run_headers)} columns "
        f"({'v2' if run_headers == RUN_V2_HEADERS else 'base'})"
    )
    print(f"Tracker data rows: {len(tracker_rows)}")
    print(f"Run History data rows: {len(run_rows)}")

    if expect_empty and (tracker_rows or run_rows):
        fail("expected an empty tracker; data rows were found")


def cmd_verify(args: argparse.Namespace) -> int:
    enforce_normal_overrides(args)

    spreadsheet_id, tracker, run_sheet = load_config(
        args.config,
        args.spreadsheet_id,
        args.tracker_sheet,
        args.run_history_sheet,
    )

    service = get_service()
    verify_structure(
        service,
        spreadsheet_id,
        tracker,
        run_sheet,
        expect_empty=args.expect_empty,
    )

    print("verify: OK")
    return 0


def cmd_upsert(args: argparse.Namespace) -> int:
    enforce_normal_overrides(args)

    spreadsheet_id, tracker, run_sheet = load_config(
        args.config,
        args.spreadsheet_id,
        args.tracker_sheet,
        args.run_history_sheet,
    )

    data = load_json(args.opportunities)
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        fail("opportunities JSON must be an object or an array of objects")

    service = get_service()
    meta = require_header_rows(
        service,
        spreadsheet_id,
        tracker,
        run_sheet,
    )

    if meta.get("tracker_variant", "base") == "v2":
        summary = upsert_opportunities_v2(
            service,
            spreadsheet_id,
            tracker,
            data,
            dry_run=args.dry_run,
        )
    else:
        summary = upsert_opportunities(
            service,
            spreadsheet_id,
            tracker,
            data,
            dry_run=args.dry_run,
        )

    print(json.dumps(summary, ensure_ascii=False, indent=2))

    clean = not (
        summary["ambiguous"]
        or summary["errors"]
        or summary.get("validation_errors")
    )
    return 0 if clean else 2


def finalize_run_record(
    run_record: dict[str, Any],
    summary: dict[str, Any],
    opportunities_count: int,
    run_started: str,
    *,
    assessment_complete: bool = False,
) -> dict[str, Any]:
    """Attach run totals and the actual start timestamp to a Run History record.

    Tracker-derived fields are always recalculated from the summary. Operator
    metadata (candidate profile, sources, discovery counts, custom summary) is
    preserved, except that duplicate records within the input reduce the fallback
    jobs-discovered count.
    """
    record = dict(run_record)
    record["run_date"] = run_started

    duplicates_in_run = int(
        summary.get("duplicates_in_run", 0) or 0
    )

    if record.get("jobs_discovered") is None:
        record["jobs_discovered"] = max(
            0,
            opportunities_count - duplicates_in_run,
        )

    record["new_opportunities"] = summary["appended"]
    record["previously_known_opportunities"] = summary["updated"]
    record["assessment_complete"] = bool(assessment_complete)

    validation_errors = summary.get("validation_errors", [])
    partial = bool(
        summary["ambiguous"]
        or summary["errors"]
        or validation_errors
    )
    notes: list[str] = []

    if record.get("assessment_scope"):
        if assessment_complete:
            record["run_status"] = "Partial" if partial else "Completed"
            record["google_sheets_status"] = "PARTIAL" if partial else "OK"
        else:
            # Run History synchronization is never a completion authority for
            # an incomplete assessment scope. A committed COMPLETE ledger is
            # the only thing that may promote an assessment-scope row.
            record["run_status"] = "Partial"
            record["google_sheets_status"] = "PARTIAL"
            notes.append(
                "assessment completion is tracked by its durable ledger; synchronization cannot mark the run Completed"
            )
    else:
        record["run_status"] = "Partial" if partial else "Completed"
        record["google_sheets_status"] = "PARTIAL" if partial else "OK"

    if summary["ambiguous"]:
        notes.append(
            f"{len(summary['ambiguous'])} ambiguous match(es) skipped"
        )
    if summary["errors"]:
        notes.append(f"{len(summary['errors'])} error(s)")
    if validation_errors:
        notes.append(
            f"{len(validation_errors)} post-append validation error(s)"
        )

    url_changes = summary.get("url_changes", [])
    if url_changes:
        notes.append(
            f"{len(url_changes)} URL discrepancy(ies) require manual review"
        )
    if duplicates_in_run:
        notes.append(
            f"{duplicates_in_run} duplicate record(s) within the same run skipped"
        )

    detail_lines: list[str] = []

    for item in summary["errors"]:
        label = item.get("job_id") or item.get("job_url") or "opportunity"
        detail_lines.append(
            f"{label}: {item.get('error', 'unknown error')}"
        )

    for item in summary["ambiguous"]:
        label = item.get("job_id") or item.get("job_url") or "opportunity"
        detail_lines.append(
            f"{label}: ambiguous match at rows "
            f"{item.get('candidate_rows')}"
        )

    for item in validation_errors:
        label = item.get("job_id") or item.get("job_url") or "opportunity"
        detail_lines.append(
            f"{label} (row {item.get('row_number', '?')}): "
            f"post-append validation failed: "
            f"{item.get('error', 'unknown error')}"
        )

    for item in url_changes:
        detail_lines.append(
            f"{item.get('job_id') or 'opportunity'}: URL changed from "
            f"{item.get('existing_url')!r} "
            f"(status {item.get('existing_status')!r}) "
            f"to {item.get('new_url')!r} "
            f"(status {item.get('new_status')!r}); "
            "existing URL/status retained for manual review"
        )

    existing_errors = record.get("errors_and_limitations") or ""
    if not isinstance(existing_errors, str):
        existing_errors = json.dumps(
            existing_errors,
            ensure_ascii=False,
        )

    record["errors_and_limitations"] = "\n".join(
        filter(
            None,
            [
                existing_errors,
                "; ".join(notes),
                *detail_lines,
            ],
        )
    )

    if not record.get("run_summary"):
        record["run_summary"] = (
            f"Tracker upsert: {summary['appended']} appended, "
            f"{summary['updated']} updated, "
            f"{len(summary['ambiguous'])} ambiguous, "
            f"{len(summary['errors'])} errors, "
            f"{len(validation_errors)} validation error(s), "
            f"{duplicates_in_run} duplicate(s)."
        )

        if url_changes:
            record["run_summary"] += (
                f" {len(url_changes)} URL discrepancy(ies) "
                "require manual review."
            )

    return record


def failed_sync_record(
    run_record: dict[str, Any],
    run_started: str,
    exc: Exception,
) -> dict[str, Any]:
    """Build the Run History record for an unexpected sync failure."""
    record = dict(run_record) if isinstance(run_record, dict) else {}

    record.update(
        {
            "run_date": run_started,
            "run_status": "Failed",
            "google_sheets_status": "FAILED",
            "new_opportunities": None,
            "previously_known_opportunities": None,
            "New Opportunities": None,
            "Previously Known Opportunities": None,
            "gmail_status": record.get("gmail_status") or "Disabled",
            "errors_and_limitations": str(exc),
            "run_summary": "Run failed before completion.",
        }
    )

    return record


def cmd_run_history(args: argparse.Namespace) -> int:
    enforce_normal_overrides(args)
    run_started = run_timestamp()

    spreadsheet_id, tracker, run_sheet = load_config(
        args.config,
        args.spreadsheet_id,
        args.tracker_sheet,
        args.run_history_sheet,
    )

    record = load_json(args.run_record)
    if not isinstance(record, dict):
        fail("run record JSON must be an object")

    record["run_date"] = run_started

    service = get_service()
    require_header_rows(service, spreadsheet_id, tracker, run_sheet)

    updates = append_run_history(
        service,
        spreadsheet_id,
        run_sheet,
        record,
    )

    print(
        json.dumps(
            {"appended": True, "updates": updates},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _workflow_record_complete(record: dict[str, Any]) -> bool:
    """Return True only when the run record explicitly claims workflow completion.

    A clean spreadsheet sync is not evidence that discovery, evaluation,
    research, or verification completed. cmd_sync requires an explicit
    workflow_complete flag or workflow_status of complete/completed/final
    before it writes Completed/OK.
    """
    value = record.get("workflow_complete")
    if value is True or str(value).strip().lower() in {"true", "yes", "1"}:
        return True
    status = str(record.get("workflow_status") or "").strip().lower()
    return status in {"complete", "completed", "final"}


def _run_history_counts(record: dict[str, Any]) -> dict[str, Any]:
    """Return the run's screening/recommendation counts for Run History.

    The pipeline records a nested ``counts`` object. Older run records may
    carry ``screening_counts``/``recommendation_counts`` instead; support both
    so the authoritative v2 columns are populated from the run record rather
    than silently left empty.
    """

    counts = record.get("counts")
    if isinstance(counts, dict):
        return dict(counts)

    screening = record.get("screening_counts")
    recommendations = record.get("recommendation_counts")
    if screening is not None or recommendations is not None:
        return {
            "screening": dict(screening or {}),
            "recommendations": dict(recommendations or {}),
        }
    return {}


def cmd_sync(args: argparse.Namespace) -> int:
    enforce_normal_overrides(args)
    run_started = run_timestamp()

    spreadsheet_id: str | None = None
    tracker: str | None = None
    run_sheet: str | None = None
    run_record: dict[str, Any] = {}
    opportunities_data: list[Any] = []
    tracker_summary: dict[str, Any] | None = None
    tracker_work_completed = False
    history_appended = False
    tracker_variant = "base"
    run_row: list[Any] | None = None

    def run_is_clean(summary: dict[str, Any]) -> bool:
        return not (
            summary["ambiguous"]
            or summary["errors"]
            or summary.get("validation_errors")
        )

    try:
        spreadsheet_id, tracker, run_sheet = load_config(
            args.config,
            args.spreadsheet_id,
            args.tracker_sheet,
            args.run_history_sheet,
        )

        opportunities_data = load_json(args.opportunities)
        if isinstance(opportunities_data, dict):
            opportunities_data = [opportunities_data]
        if not isinstance(opportunities_data, list):
            fail(
                "opportunities JSON must be an object or an array of objects"
            )

        run_record = load_json(args.run_record)
        if not isinstance(run_record, dict):
            fail("run record JSON must be an object")

        if not str(run_record.get("run_id") or "").strip():
            run_record["run_id"] = (
                f"RUN-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
            )

        service = get_service()
        meta = require_header_rows(
            service,
            spreadsheet_id,
            tracker,
            run_sheet,
        )
        tracker_variant = meta.get("tracker_variant", "base")

        # A Run History row is the durable record that this run was already
        # synchronized. Check before the tracker upsert so a repeated sync is a
        # no-op rather than updating tracker data while omitting a new history
        # row. The fallback path below still guards the race after a partial write.
        existing_run_id = str(run_record.get("run_id") or "").strip()
        existing_incomplete_run_id = ""
        if existing_run_id:
            has_run_id = (
                run_history_has_run_id_v2
                if tracker_variant == "v2"
                else run_history_has_run_id
            )
            if has_run_id(
                service,
                spreadsheet_id,
                run_sheet,
                existing_run_id,
            ):
                if _workflow_record_complete(run_record):
                    # A complete run record is an idempotent no-op.
                    print(
                        json.dumps(
                            {
                                "run_history_status": "already_present",
                                "run_record": run_record,
                            },
                            ensure_ascii=False,
                            indent=2,
                        )
                    )
                    return 0
                # An incomplete record for an existing run ID is a duplicate or
                # conflicting sync. Apply the idempotent tracker update, but do
                # not append a second Run History row.
                existing_incomplete_run_id = existing_run_id

        if meta.get("tracker_variant", "base") == "v2":
            summary = upsert_opportunities_v2(
                service,
                spreadsheet_id,
                tracker,
                opportunities_data,
                dry_run=args.dry_run,
            )
        else:
            summary = upsert_opportunities(
                service,
                spreadsheet_id,
                tracker,
                opportunities_data,
                dry_run=args.dry_run,
            )

        tracker_summary = summary
        tracker_work_completed = True

        if existing_incomplete_run_id:
            if args.dry_run:
                print(
                    json.dumps(
                        {
                            "dry_run": True,
                            "tracker": summary,
                            "run_history_status": "already_present",
                            "run_record": run_record,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 2
            print(
                json.dumps(
                    {
                        "tracker": summary,
                        "run_history_status": "already_present",
                        "run_record": run_record,
                        "run_history_error": "existing run ID",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            print(
                "WARNING: Tracker updates were applied, and a Run History "
                "record with this run ID already exists; not appending a "
                "duplicate.",
                file=sys.stderr,
            )
            return 1

        run_record = finalize_run_record(
            run_record,
            summary,
            len(opportunities_data),
            run_started,
        )
        run_counts = _run_history_counts(run_record)

        workflow_complete = _workflow_record_complete(run_record)
        if not workflow_complete:
            run_record["run_status"] = "Partial"
            run_record["google_sheets_status"] = "PARTIAL"
            note = (
                "Synchronization completed; workflow completeness was not "
                "explicitly recorded."
            )
            existing_errors = run_record.get("errors_and_limitations") or ""
            if not isinstance(existing_errors, str):
                existing_errors = json.dumps(
                    existing_errors,
                    ensure_ascii=False,
                )
            run_record["errors_and_limitations"] = "\n".join(
                filter(None, [existing_errors, note])
            )

        if args.dry_run:
            output: dict[str, Any] = {
                "dry_run": True,
                "tracker": summary,
                "run_record": run_record,
            }
            if tracker_variant == "v2":
                output["run_history_row"] = build_run_row_v2(
                    run_record,
                    counts=run_counts,
                    coverage_summary=(
                        f"appended={summary['appended']}, "
                        f"updated={summary['updated']}, "
                        f"ambiguous={len(summary['ambiguous'])}, "
                        f"errors={len(summary['errors'])}"
                    ),
                    google_sheets_status="PARTIAL"
                    if not run_is_clean(summary)
                    else "OK",
                    gmail_status="Disabled",
                )
            print(
                json.dumps(
                    output,
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0 if run_is_clean(summary) and workflow_complete else 2

        

        if tracker_variant == "v2":
            run_row = build_run_row_v2(
                run_record,
                counts=run_counts,
                coverage_summary=(
                    f"appended={summary['appended']}, "
                    f"updated={summary['updated']}, "
                    f"ambiguous={len(summary['ambiguous'])}, "
                    f"errors={len(summary['errors'])}"
                ),
                google_sheets_status="PARTIAL"
                if not run_is_clean(summary)
                else "OK",
                gmail_status="Disabled",
            )
            updates = append_run_history_v2(
                service,
                spreadsheet_id,
                run_sheet,
                run_record,
                counts=run_counts,
                coverage_summary=(
                    f"appended={summary['appended']}, "
                    f"updated={summary['updated']}, "
                    f"ambiguous={len(summary['ambiguous'])}, "
                    f"errors={len(summary['errors'])}"
                ),
                google_sheets_status="PARTIAL"
                if not run_is_clean(summary)
                else "OK",
                gmail_status="Disabled",
            )
        else:
            updates = append_run_history(
                service,
                spreadsheet_id,
                run_sheet,
                run_record,
            )
        history_appended = True

        print(
            json.dumps(
                {
                    "tracker": summary,
                    "run_history_updates": updates,
                    **(
                        {"run_history_row": run_row}
                        if tracker_variant == "v2"
                        else {}
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if run_is_clean(summary) and workflow_complete else 2

    except Exception as exc:
        if args.dry_run:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

        # Tracker work completed but the Run History append failed. The tracker
        # writes must not be retried. Report the successful tracker summary and
        # attempt one safe Partial record, guarded by the run ID to avoid a
        # duplicate if the first append actually succeeded.
        if tracker_work_completed and not history_appended:
            assert spreadsheet_id and tracker and run_sheet
            assert tracker_summary is not None

            try:
                service = get_service()
                partial_meta = require_header_rows(
                    service,
                    spreadsheet_id,
                    tracker,
                    run_sheet,
                )
                partial_variant = partial_meta["tracker_variant"]

                run_id = run_record.get("run_id")
                has_run_id = (
                    run_history_has_run_id_v2
                    if partial_variant == "v2"
                    else run_history_has_run_id
                )
                if has_run_id(
                    service,
                    spreadsheet_id,
                    run_sheet,
                    run_id,
                ):
                    print(
                        json.dumps(
                            {
                                "tracker": tracker_summary,
                                "run_history_status": "already_present",
                                "run_history_error": str(exc),
                            },
                            ensure_ascii=False,
                            indent=2,
                        )
                    )
                    print(
                        "WARNING: Tracker updates were applied, and a Run History "
                        "record with this run ID already exists; not appending a duplicate.",
                        file=sys.stderr,
                    )
                    return 1

                partial_record = finalize_run_record(
                    run_record,
                    tracker_summary,
                    len(opportunities_data),
                    run_started,
                )
                partial_record["run_status"] = "Partial"
                partial_record["google_sheets_status"] = "PARTIAL"

                existing_errors = (
                    partial_record.get("errors_and_limitations") or ""
                )
                if not isinstance(existing_errors, str):
                    existing_errors = json.dumps(
                        existing_errors,
                        ensure_ascii=False,
                    )

                partial_record["errors_and_limitations"] = "\n".join(
                    filter(
                        None,
                        [
                            existing_errors,
                            f"Run History could not be appended: {exc}",
                        ],
                    )
                )

                base_summary = (
                    partial_record.get("run_summary")
                    or "Tracker upsert completed."
                )
                partial_record["run_summary"] = (
                    f"{base_summary} Run History could not be appended: {exc}"
                )

                if partial_variant == "v2":
                    run_row = build_run_row_v2(
                        partial_record,
                        counts=_run_history_counts(partial_record),
                        coverage_summary=(
                            f"appended={tracker_summary['appended']}, "
                            f"updated={tracker_summary['updated']}, "
                            f"ambiguous={len(tracker_summary['ambiguous'])}, "
                            f"errors={len(tracker_summary['errors'])}"
                        ),
                        google_sheets_status="PARTIAL",
                        gmail_status="Disabled",
                    )
                    append_run_history_v2(
                        service,
                        spreadsheet_id,
                        run_sheet,
                        partial_record,
                        counts=_run_history_counts(partial_record),
                        coverage_summary=(
                            f"appended={tracker_summary['appended']}, "
                            f"updated={tracker_summary['updated']}, "
                            f"ambiguous={len(tracker_summary['ambiguous'])}, "
                            f"errors={len(tracker_summary['errors'])}"
                        ),
                        google_sheets_status="PARTIAL",
                        gmail_status="Disabled",
                    )
                else:
                    append_run_history(
                        service,
                        spreadsheet_id,
                        run_sheet,
                        partial_record,
                    )

                print(
                    json.dumps(
                        {
                            "tracker": tracker_summary,
                            "run_history_status": "partial_record_appended",
                            "run_history_error": str(exc),
                            "run_history_record": partial_record,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                print(
                    "WARNING: Tracker updates were applied, but the Run History "
                    "append failed; a Partial Run History record was appended.",
                    file=sys.stderr,
                )
                return 1

            except Exception as record_exc:
                print(
                    json.dumps(
                        {
                            "tracker": tracker_summary,
                            "run_history_status": "not_recorded",
                            "run_history_error": str(exc),
                            "partial_record_error": str(record_exc),
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                print(
                    "WARNING: Tracker updates were applied, but no Run History "
                    f"record could be written. Run History error: {exc}",
                    file=sys.stderr,
                )
                return 1

        if spreadsheet_id and tracker and run_sheet and not history_appended:
            try:
                service = get_service()
                final_meta = require_header_rows(
                    service,
                    spreadsheet_id,
                    tracker,
                    run_sheet,
                )
                final_variant = final_meta["tracker_variant"]
                failed_record = failed_sync_record(
                    run_record,
                    run_started,
                    exc,
                )
                if final_variant == "v2":
                    append_run_history_v2(
                        service,
                        spreadsheet_id,
                        run_sheet,
                        failed_record,
                        counts=_run_history_counts(failed_record),
                        coverage_summary="",
                        google_sheets_status="FAILED",
                        gmail_status="Disabled",
                    )
                else:
                    append_run_history(
                        service,
                        spreadsheet_id,
                        run_sheet,
                        failed_record,
                    )

                print(
                    f"Recorded failed Run History entry with start time {run_started}.",
                    file=sys.stderr,
                )

            except Exception as record_exc:
                print(f"ERROR: {exc}", file=sys.stderr)
                print(
                    "WARNING: could not append failed Run History record: "
                    f"{record_exc}",
                    file=sys.stderr,
                )

        else:
            print(f"ERROR: {exc}", file=sys.stderr)

            if not spreadsheet_id or not run_sheet:
                print(
                    "ERROR: no Run History record could be written because the "
                    "spreadsheet was not configured or was rejected. Normal runs "
                    "never create a replacement spreadsheet.",
                    file=sys.stderr,
                )

        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(
        dest="command",
        required=True,
    )

    def add_common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "--config",
            default=str(DEFAULT_SHEETS_CONFIG),
        )
        sp.add_argument("--spreadsheet-id")
        sp.add_argument("--tracker-sheet")
        sp.add_argument("--run-history-sheet")

    def add_override_guard(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "--allow-spreadsheet-override",
            action="store_true",
            help=(
                "allow a non-default --config and "
                "--spreadsheet-id/--tracker-sheet/--run-history-sheet overrides "
                "for an approved test or initialization operation; normal runs use "
                "config/local/sheets.json"
            ),
        )

    create = sub.add_parser(
        "create",
        help=(
            "create a new spreadsheet for an explicitly approved initialization/test "
            "operation (requires --confirm-create-new-spreadsheet)"
        ),
    )
    create.add_argument(
        "--title",
        required=True,
        help="name for the new spreadsheet",
    )
    create.add_argument(
        "--tracker-sheet",
        default="Tracker",
    )
    create.add_argument(
        "--run-history-sheet",
        default="Run History",
    )
    create.add_argument(
        "--tracker-variant",
        choices=("base", "v2"),
        default="base",
        help="Tracker header schema for a new workbook (default: base 22 columns)",
    )
    create.add_argument(
        "--run-variant",
        choices=("base", "v2"),
        default=None,
        help="Run History header schema; defaults to --tracker-variant",
    )
    create.add_argument(
        "--confirm-create-new-spreadsheet",
        action="store_true",
        help="required confirmation; this creates a new Google spreadsheet",
    )
    create.set_defaults(func=cmd_create)

    init = sub.add_parser(
        "init",
        help="write headers and apply usability settings to an existing spreadsheet",
    )
    add_common(init)
    init.add_argument(
        "--tracker-variant",
        choices=("base", "v2"),
        default="base",
        help="Tracker header schema for an empty worksheet (default: base 22 columns)",
    )
    init.add_argument(
        "--run-variant",
        choices=("base", "v2"),
        default=None,
        help="Run History header schema; defaults to --tracker-variant",
    )
    init.set_defaults(func=cmd_init)

    verify = sub.add_parser(
        "verify",
        help="read-only structure verification",
    )
    add_common(verify)
    add_override_guard(verify)
    verify.add_argument(
        "--expect-empty",
        action="store_true",
    )
    verify.set_defaults(func=cmd_verify)

    upsert = sub.add_parser(
        "upsert",
        help="append/update Tracker opportunities",
    )
    add_common(upsert)
    add_override_guard(upsert)
    upsert.add_argument("opportunities")
    upsert.add_argument(
        "--dry-run",
        action="store_true",
    )
    upsert.set_defaults(func=cmd_upsert)

    run_history = sub.add_parser(
        "run-history",
        help="append one Run History record",
    )
    add_common(run_history)
    add_override_guard(run_history)
    run_history.add_argument("run_record")
    run_history.set_defaults(func=cmd_run_history)

    sync = sub.add_parser(
        "sync",
        help="upsert opportunities and append a Run History record",
    )
    add_common(sync)
    add_override_guard(sync)
    sync.add_argument("opportunities")
    sync.add_argument("run_record")
    sync.add_argument(
        "--dry-run",
        action="store_true",
    )
    sync.set_defaults(func=cmd_sync)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    try:
        return int(args.func(args))
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
