"""Validate and bind explicitly approved JobQuest report artifacts.

An artifact is a previously generated, unmodified Excel report. This module
never regenerates or rewrites it: the bytes are read once, hashed, parsed for
validation only, and attached to the Gmail message verbatim. Access is limited
to the trusted JobQuest reports directory.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from typing import Any, Mapping, Sequence

from openpyxl import load_workbook

from scripts.gmail_workbook import XLSX_MIME_TYPE
from scripts.reporting import TRACKER_V2_HEADERS

DEFAULT_REPORTS_ROOT = Path(__file__).resolve().parent.parent / "reports"
REPO_ROOT = Path(__file__).resolve().parent.parent
MAX_GMAIL_ARTIFACT_BYTES = 25 * 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.xlsx$")
_TRACKER_COLUMN_COUNT = len(TRACKER_V2_HEADERS)
_FINAL_RECOMMENDATION_EVALUATION_STATUSES = {"Final", "Not Evaluated"}


class ArtifactValidationError(ValueError):
    """The supplied artifact is not an approved, exact, verified report."""


@dataclass(frozen=True)
class ArtifactBinding:
    """A validated artifact plus the report envelope and exact attachment."""

    path: Path
    filename: str
    sha256: str
    size: int
    run_id: str
    envelope: Mapping[str, Any]
    attachment: Mapping[str, Any]


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _blank(value: Any) -> bool:
    return value is None or _text(value) == ""


def _metadata_text(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return _text(value)


def _resolve_artifact_path(raw_path: str | os.PathLike[str], root: Path) -> Path:
    raw = Path(os.fspath(raw_path)).expanduser()
    if any(part == ".." for part in raw.parts):
        raise ArtifactValidationError("artifact path must not contain '..'")
    if raw.is_absolute():
        try:
            raw.relative_to(root)
        except ValueError as exc:
            raise ArtifactValidationError(
                "artifact path is outside the trusted reports directory"
            ) from exc
        candidates = [raw]
    else:
        # Accept both "name.xlsx" relative to the trusted reports directory and
        # the repository-relative "reports/name.xlsx" form. The trusted root
        # check below still applies to whichever candidate exists.
        candidates = [root / raw, REPO_ROOT / raw]
    chosen: Path | None = None
    for candidate in candidates:
        try:
            candidate.relative_to(root)
        except ValueError:
            continue
        if candidate.exists():
            chosen = candidate
            break
    if chosen is None:
        raise ArtifactValidationError("artifact path does not exist")
    raw = chosen
    if raw.is_symlink():
        raise ArtifactValidationError("artifact path must not be a symlink")
    try:
        resolved = raw.resolve(strict=True)
    except OSError as exc:
        raise ArtifactValidationError("artifact path does not exist") from exc
    if not resolved.is_relative_to(root):
        raise ArtifactValidationError(
            "artifact path resolves outside the trusted reports directory"
        )
    current = root
    try:
        relative = raw.relative_to(root)
    except ValueError as exc:
        raise ArtifactValidationError(
            "artifact path is outside the trusted reports directory"
        ) from exc
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ArtifactValidationError(
                "artifact path must not contain symlinks"
            )
    if not resolved.is_file():
        raise ArtifactValidationError("artifact must be a regular file")
    if resolved.is_symlink():
        raise ArtifactValidationError("artifact path must not be a symlink")
    filename = resolved.name
    if not _FILENAME_RE.fullmatch(filename):
        raise ArtifactValidationError(
            "artifact filename must be a non-hidden .xlsx filename using "
            "letters, digits, dots, underscores and hyphens"
        )
    return resolved


def _read_workbook(data: bytes) -> tuple[Any, Any, Any]:
    if not data.startswith(b"PK\x03\x04"):
        raise ArtifactValidationError("artifact is not a valid xlsx package")
    try:
        workbook = load_workbook(BytesIO(data), data_only=True, read_only=True)
    except Exception as exc:  # openpyxl raises several parser-specific errors
        raise ArtifactValidationError(
            f"artifact is not a readable xlsx workbook: {exc}"
        ) from exc
    try:
        if "Tracker" not in workbook.sheetnames:
            raise ArtifactValidationError("artifact is missing the Tracker sheet")
        if "Run Summary" not in workbook.sheetnames:
            raise ArtifactValidationError("artifact is missing the Run Summary sheet")
    except Exception:
        workbook.close()
        raise
    return workbook, workbook["Tracker"], workbook["Run Summary"]


def _parse_run_summary(worksheet: Any) -> dict[str, str]:
    rows = list(worksheet.iter_rows(values_only=True))
    if not rows:
        raise ArtifactValidationError("Run Summary sheet is empty")
    header = ["" if value is None else str(value).strip() for value in rows[0]]
    if len(header) < 2 or header[0] != "Field" or header[1] != "Value":
        raise ArtifactValidationError(
            "Run Summary sheet must use Field/Value columns"
        )
    metadata: dict[str, str] = {}
    for row in rows[1:]:
        if len(row) < 2:
            continue
        key = _metadata_text(row[0])
        if key:
            metadata[key] = _metadata_text(row[1])
    return metadata


def _load_tracker_rows(worksheet: Any) -> list[tuple[Any, ...]]:
    rows = list(worksheet.iter_rows(values_only=True))
    if not rows:
        raise ArtifactValidationError("Tracker sheet is empty")
    header = ["" if value is None else str(value).strip() for value in rows[0]]
    if header != list(TRACKER_V2_HEADERS):
        raise ArtifactValidationError(
            "Tracker headers must exactly match the 32-column JobQuest v2 "
            "schema; base 22-column rows lack Recommendation/Evaluation Status"
        )
    data_rows: list[tuple[Any, ...]] = []
    for row in rows[1:]:
        if all(_blank(value) for value in row):
            continue
        if len(row) != _TRACKER_COLUMN_COUNT:
            raise ArtifactValidationError(
                f"Tracker row has {len(row)} columns; expected "
                f"{_TRACKER_COLUMN_COUNT}"
            )
        data_rows.append(tuple(row))
    if not data_rows:
        raise ArtifactValidationError("Tracker sheet has no data rows")
    return data_rows


def _validate_final_recommendations(
    data_rows: Sequence[tuple[Any, ...]],
) -> None:
    for offset, row in enumerate(data_rows, start=2):
        recommendation = _text(row[29])
        evaluation_status = _text(row[31])
        verification = _text(row[11])
        if recommendation != "Recommended":
            continue
        if evaluation_status not in _FINAL_RECOMMENDATION_EVALUATION_STATUSES:
            raise ArtifactValidationError(
                f"Tracker row {offset} is Recommended but has non-final "
                f"Evaluation Status {evaluation_status!r}"
            )
        if verification != "verified":
            raise ArtifactValidationError(
                f"Tracker row {offset} is a final Recommended opportunity but "
                f"URL Verification Status is {verification!r}, not 'verified'"
            )


def _generated_at(metadata: Mapping[str, str]) -> str:
    for key in ("Generated At", "Run Date", "Generated At (UTC)", "Run Generated At"):
        value = metadata.get(key, "")
        if value:
            return value
    raise ArtifactValidationError(
        "artifact report metadata is missing a generation timestamp "
        "(Generated At or Run Date)"
    )


def load_artifact_report(
    artifact: Mapping[str, Any],
    *,
    reports_root: str | os.PathLike[str] | None = None,
    run_number: int = 0,
) -> ArtifactBinding:
    """Validate an approved artifact and bind its exact bytes to a report envelope.

    The artifact mapping must contain exactly ``path``, ``sha256`` and
    ``run_id``. The path is resolved relative to the trusted reports root
    (default: the repository's ``reports/`` directory). Symlinks, non-regular
    files, outside-root paths, oversized files and invalid filenames are
    rejected before the workbook is opened.
    """

    if not isinstance(artifact, Mapping):
        raise ArtifactValidationError("artifact must be an object")
    unknown = set(artifact) - {"path", "sha256", "run_id"}
    if unknown:
        raise ArtifactValidationError(
            "artifact contains non-allowlisted fields: "
            + ", ".join(sorted(map(str, unknown)))
        )
    raw_path = artifact.get("path")
    if not isinstance(raw_path, (str, os.PathLike)):
        raise ArtifactValidationError("artifact.path must be a string")
    run_id = _text(artifact.get("run_id"))
    if not run_id:
        raise ArtifactValidationError("artifact.run_id must not be empty")
    sha256 = _text(artifact.get("sha256")).lower()
    if not _SHA256_RE.fullmatch(sha256):
        raise ArtifactValidationError(
            "artifact.sha256 must be a 64-character hexadecimal SHA256"
        )

    root = Path(reports_root or DEFAULT_REPORTS_ROOT).expanduser().resolve()
    if not root.is_dir():
        raise ArtifactValidationError("trusted reports directory is unavailable")
    path = _resolve_artifact_path(raw_path, root)
    try:
        stat = path.stat()
    except OSError as exc:
        raise ArtifactValidationError("artifact path is not accessible") from exc
    if stat.st_size == 0:
        raise ArtifactValidationError("artifact must not be empty")
    if stat.st_size > MAX_GMAIL_ARTIFACT_BYTES:
        raise ArtifactValidationError(
            f"artifact is too large: {stat.st_size} bytes exceeds the "
            f"{MAX_GMAIL_ARTIFACT_BYTES}-byte limit"
        )
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ArtifactValidationError("artifact could not be read") from exc
    actual_sha256 = hashlib.sha256(data).hexdigest()
    if actual_sha256 != sha256:
        raise ArtifactValidationError(
            "artifact SHA256 does not match the approved hash"
        )

    workbook, tracker_sheet, summary_sheet = _read_workbook(data)
    try:
        metadata = _parse_run_summary(summary_sheet)
        data_rows = _load_tracker_rows(tracker_sheet)
        metadata_run_id = metadata.get("Run ID", "")
        if metadata_run_id != run_id:
            raise ArtifactValidationError(
                "artifact Run Summary Run ID does not match the approved run_id"
            )
        # URL verification is checked before the optional generation metadata so
        # an unapproved recommendation cannot be masked by a metadata gap.
        _validate_final_recommendations(data_rows)
        generated_at = _generated_at(metadata)
        if not generated_at:
            raise ArtifactValidationError(
                "artifact report metadata is missing a generation timestamp"
            )

        # Lazy import avoids a package-level import cycle: gmail.py imports this
        # module, while this module reuses the standard report builder here.
        from scripts.gmail import build_gmail_report

        result = {
            "run_id": run_id,
            "status": "Completed",
            "generated_at": generated_at,
            "tracker_rows": data_rows,
        }
        try:
            envelope = build_gmail_report(result, run_number=run_number)
        except Exception as exc:
            raise ArtifactValidationError(
                f"artifact failed standard report-builder validation: {exc}"
            ) from exc
        if not envelope.get("recommendations"):
            raise ArtifactValidationError(
                "artifact has no final Recommended opportunity to attach"
            )
        envelope["artifact"] = {
            "path": path.relative_to(root).as_posix(),
            "filename": path.name,
            "sha256": sha256,
            "size": stat.st_size,
            "run_id": run_id,
        }
        envelope["run_id"] = run_id
        envelope["run_status"] = "Completed"
        envelope["run_number"] = run_number
        envelope["generated_at"] = generated_at
        envelope["session_finding_count"] = len(envelope["recommendations"])
        attachment = {
            "filename": path.name,
            "content_type": XLSX_MIME_TYPE,
            "data": data,
        }
        return ArtifactBinding(
            path=path,
            filename=path.name,
            sha256=sha256,
            size=stat.st_size,
            run_id=run_id,
            envelope=envelope,
            attachment=attachment,
        )
    finally:
        workbook.close()