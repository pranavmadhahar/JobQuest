"""Gmail pilot policy and send-state tracking for the frozen V1 design.

This module is deliberately offline and disabled by default. It contains no
credentials, no mail transport, and no live Gmail call. A real transport must
be injected only under separate live-pilot authorization. Approval 5 approves
the pilot design and policy only; implementation does not configure or enable
sending. Live sends also require the explicit JOBQUEST_GMAIL_ENABLED feature
setting, which defaults to false and is separate from persisted pilot
authorization.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence
from email.utils import parseaddr
from urllib.parse import urlparse

from scripts.gmail_artifact import (
    ArtifactBinding,
    ArtifactValidationError,
    load_artifact_report,
)
from scripts.gmail_ledger import (
    GmailLedger,
    GmailLedgerBusy,
    GmailLedgerError,
    gmail_ledger_path,
)
from scripts.gmail_workbook import XLSX_MIME_TYPE, build_gmail_attachment


MAX_REPORTS = 3
MAX_PILOT_ATTEMPTS = 3
MAX_PILOT_RUNS = MAX_PILOT_ATTEMPTS

SEND_DISABLED = "Disabled"
SEND_INTENT = "IntentPersisted"
SEND_SENT = "Sent"
SEND_UNCERTAIN = "Uncertain"
SEND_DENIED = "Denied"
SEND_RECONCILED = "Reconciled"
SEND_NOT_REQUIRED = "NotRequired"
SEND_MISCONFIGURED = "Misconfigured"
SEND_DRY_RUN = "DryRun"

DISABLED_AFTER_THIRD = "Disabled after third pilot report"
DISABLED_AFTER_PILOT_RUNS = "Disabled after third pilot attempt"
BLOCKED_NO_CONFIG = "Blocked: Gmail not configured or enabled"
BLOCKED_RECIPIENT = "Blocked: recipient is not the single approved recipient"
BLOCKED_RECIPIENT_CONFIG = "Blocked: Gmail approved recipient is not configured or valid"
BLOCKED_FAILED_RUN = "Blocked: run status is Failed"
BLOCKED_CHECKLIST = "Blocked: checklist or mandatory validation failed"
BLOCKED_CONTENT = "Blocked: report content failed policy validation"
BLOCKED_AUTH_LIMIT = "Blocked: authorization limit of 3 reports reached"
BLOCKED_PILOT_LIMIT = "Blocked: run is outside the first 3 live runs"
BLOCKED_DUPLICATE = "Blocked: a report for this run was already sent"
BLOCKED_UNCERTAIN = "Blocked: send is uncertain and requires reconciliation"
BLOCKED_MISSING_URL = "Blocked: a recommendation has no usable direct job URL"


class GmailError(Exception):
    """Base error for Gmail policy/state failures."""


class GmailNotConfigured(GmailError):
    """Raised when sending is attempted without an enabled transport."""


class GmailValidationError(GmailError):
    """Raised when a report or pilot state fails validation."""


class GmailSender(Protocol):
    def send(self, message: Mapping[str, Any]) -> Any:
        """Return a provider response or an explicit uncertainty marker."""


class DisabledGmailSender:
    """Default sender that refuses every send."""

    def send(self, message: Mapping[str, Any]) -> Mapping[str, Any]:
        raise GmailNotConfigured("Gmail is disabled by default")


def _clean_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


ENV_APPROVED_RECIPIENT = "JOBQUEST_GMAIL_APPROVED_RECIPIENT"
ENV_GMAIL_ENABLED = "JOBQUEST_GMAIL_ENABLED"
_GMAIL_ENABLED_TRUTHY = frozenset({"1", "true", "yes", "on"})
_RECIPIENT_EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def gmail_enabled_setting(environ: Mapping[str, str] | None = None) -> bool:
    """Return the explicit Gmail feature-activation setting.

    The setting is deliberately independent of pilot authorization.  It is
    disabled by default and must be explicitly truthy to permit policy
    evaluation; pilot authorization and every other send check remain
    mandatory separately.
    """

    source = os.environ if environ is None else environ
    return str(source.get(ENV_GMAIL_ENABLED, "")).strip().lower() in _GMAIL_ENABLED_TRUTHY


def _disabled_feature_result() -> GmailSendResult:
    return GmailSendResult(
        allowed=False,
        status=SEND_DENIED,
        message="Blocked: Gmail is not enabled",
        state=default_gmail_state(),
        reasons=[BLOCKED_NO_CONFIG],
        ledger_count=0,
        live_run_count=0,
    )


def _not_authorized_result(state_path: str | Path) -> GmailSendResult:
    """Build a fail-closed result for a live send lacking per-run authorization."""

    try:
        state = load_gmail_state(state_path)
        ledger = GmailLedger(gmail_ledger_path(state_path))
        entries = ledger.read()
        return GmailSendResult(
            allowed=False,
            status=SEND_DENIED,
            message="Blocked: per-run Gmail authorization is required",
            state=state,
            reasons=["Gmail per-run authorization is required"],
            ledger_count=ledger.confirmed_count(entries),
            live_run_count=ledger.live_run_count(entries),
        )
    except Exception as exc:  # noqa: BLE001 - missing/invalid config must not send
        return GmailSendResult(
            allowed=False,
            status=SEND_MISCONFIGURED,
            message=(
                "Blocked: per-run Gmail authorization is required; "
                f"configuration or ledger unavailable: {exc}"
            ),
            state=default_gmail_state(),
            reasons=["Gmail per-run authorization is required"],
            ledger_count=0,
            live_run_count=0,
        )


def _validate_recipient_address(value: Any) -> str:
    """Return a single valid email address, or reject anything else.

    The pilot deliberately does not accept display names, groups, aliases,
    comma/semicolon lists, or ``mailto:`` prefixes.  The configured recipient
    is the allowlist; the state recipient must equal it before a send.
    """

    text = _clean_text(value)
    if not text:
        return ""
    if "," in text or ";" in text or text.lower().startswith("mailto:"):
        raise GmailValidationError("Gmail recipient must be a single email address")
    display_name, address = parseaddr(text)
    if display_name or address != text or not _RECIPIENT_EMAIL_RE.fullmatch(text):
        raise GmailValidationError("Gmail recipient is not a valid single email address")
    return text


def get_configured_recipient(environ: Mapping[str, str] | None = None) -> str:
    """Read and validate the configured approved recipient.

    Returns an empty string when the setting is absent so callers can fail
    closed.  Invalid values raise ``GmailValidationError``.
    """

    source = os.environ if environ is None else environ
    return _validate_recipient_address(source.get(ENV_APPROVED_RECIPIENT, ""))


def require_configured_recipient(environ: Mapping[str, str] | None = None) -> str:
    """Return the configured approved recipient or raise when it is missing."""

    recipient = get_configured_recipient(environ)
    if not recipient:
        raise GmailValidationError(
            f"Gmail approved recipient is required; set {ENV_APPROVED_RECIPIENT}"
        )
    return recipient


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def report_digest(report: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(report).encode("utf-8")).hexdigest()


@dataclass
class GmailPilotState:
    enabled: bool = False
    authorization_count: int = 0
    pilot_run_count: int = 0
    max_reports: int = MAX_REPORTS
    max_pilot_runs: int = MAX_PILOT_RUNS
    recipient: str = ""
    last_run_id: str = ""
    last_report_hash: str = ""
    last_send_status: str = SEND_DISABLED
    disabled_reason: str = ""
    last_denial: str = ""
    uncertain_run_id: str = ""
    uncertain_report_hash: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "GmailPilotState":
        allowed = {
            "enabled",
            "authorization_count",
            "pilot_run_count",
            "max_reports",
            "max_pilot_runs",
            "recipient",
            "last_run_id",
            "last_report_hash",
            "last_send_status",
            "disabled_reason",
            "last_denial",
            "uncertain_run_id",
            "uncertain_report_hash",
            "history",
        }
        payload = {key: value for key, value in data.items() if key in allowed}
        state = cls(**payload)  # type: ignore[arg-type]
        if state.authorization_count < 0 or state.pilot_run_count < 0:
            raise GmailValidationError("Gmail counts cannot be negative")
        # Caps are immutable. Editable state values may not raise or reset them.
        state.max_reports = MAX_REPORTS
        state.max_pilot_runs = MAX_PILOT_RUNS
        if not isinstance(state.recipient, str):
            raise GmailValidationError("Gmail recipient must be a string")
        if state.recipient:
            _validate_recipient_address(state.recipient)
        return state


def default_gmail_state() -> GmailPilotState:
    return GmailPilotState()


def load_gmail_state(path: str | Path) -> GmailPilotState:
    file_path = Path(path)
    if not file_path.exists():
        return default_gmail_state()
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GmailValidationError(f"cannot read Gmail state: {exc}") from exc
    if not isinstance(data, Mapping):
        raise GmailValidationError("Gmail state must be a JSON object")
    return GmailPilotState.from_dict(data)


def save_gmail_state(path: str | Path, state: GmailPilotState) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state.to_dict(), indent=2, sort_keys=True) + "\n"
    fd, temporary_name = tempfile.mkstemp(
        prefix=".gmail-state-", dir=str(file_path.parent), text=True
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, file_path)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


ALLOWED_REPORT_KEYS = {
    "run_id",
    "run_status",
    "run_number",
    "generated_at",
    "recommendations",
    "tracker_rows",
    "session_finding_count",
    "artifact",
}
ALLOWED_RECOMMENDATION_KEYS = {
    "job_title",
    "company",
    "location",
    "job_url",
    "url_verification_status",
    "overall_suitability",
    "recommendation",
    "employer_attribution",
    "evaluation_status",
}
ALLOWED_URL_STATUSES = {
    "verified",
    "available_but_not_verified",
    "not_checked",
    "not_provided",
    "unavailable",
    "blocked_or_challenged",
    "inaccessible",
    "unavailable_or_expired",
    "unreachable_or_blocked",
}


def _is_http_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _content_summary(report: Mapping[str, Any]) -> dict[str, Any]:
    recommendations = report.get("recommendations")
    count = len(recommendations) if isinstance(recommendations, list) else 0
    urls = [
        _clean_text(item.get("job_url"))
        for item in recommendations
        if isinstance(item, Mapping) and _clean_text(item.get("job_url"))
    ] if isinstance(recommendations, list) else []
    return {
        "run_id": _clean_text(report.get("run_id")),
        "run_status": _clean_text(report.get("run_status")),
        "recommendation_count": count,
        "job_url_count": len(urls),
        "job_urls": urls,
        "artifact": _artifact_summary(report.get("artifact")),
    }


def _artifact_summary(artifact: Any) -> dict[str, Any] | None:
    if not isinstance(artifact, Mapping):
        return None
    return {
        "path": _clean_text(artifact.get("path")),
        "filename": _clean_text(artifact.get("filename")),
        "sha256": _clean_text(artifact.get("sha256")).lower(),
        "size": artifact.get("size"),
        "run_id": _clean_text(artifact.get("run_id")),
    }


def validate_report_content(report: Mapping[str, Any]) -> list[str]:
    """Allowlist curated report fields; reject raw/internal/unknown content."""

    if not isinstance(report, Mapping):
        return ["report is not an object"]

    reasons: list[str] = []
    unknown = set(report) - ALLOWED_REPORT_KEYS
    if unknown:
        reasons.append("report contains non-allowlisted fields: " + ", ".join(sorted(map(str, unknown))))

    if "artifact" in report:
        artifact = report["artifact"]
        if not isinstance(artifact, Mapping):
            reasons.append("artifact must be an object")
        else:
            unknown_artifact = set(artifact) - {
                "path",
                "filename",
                "sha256",
                "size",
                "run_id",
            }
            if unknown_artifact:
                reasons.append(
                    "artifact contains non-allowlisted fields: "
                    + ", ".join(sorted(map(str, unknown_artifact)))
                )
            for key in ("filename", "sha256", "size", "run_id"):
                if key not in artifact or artifact[key] in (None, ""):
                    reasons.append(f"artifact.{key} is required")
            if "path" in artifact and not isinstance(artifact["path"], str):
                reasons.append("artifact.path must be a string")
            artifact_sha = _clean_text(artifact.get("sha256")).lower()
            if not _SHA256_RE.fullmatch(artifact_sha):
                reasons.append(
                    "artifact.sha256 must be a 64-character hexadecimal SHA256"
                )
            artifact_size = artifact.get("size")
            if (
                isinstance(artifact_size, bool)
                or not isinstance(artifact_size, int)
                or artifact_size <= 0
            ):
                reasons.append("artifact.size must be a positive integer")
            artifact_filename = _clean_text(artifact.get("filename"))
            if not artifact_filename.lower().endswith(".xlsx"):
                reasons.append("artifact.filename must end in .xlsx")
            if _clean_text(artifact.get("run_id")) != _clean_text(
                report.get("run_id")
            ):
                reasons.append("artifact.run_id does not match report run_id")

    recommendations = report.get("recommendations")
    if not isinstance(recommendations, list) or not recommendations:
        reasons.append("recommendations must be a non-empty list")
        recommendations = []

    for index, recommendation in enumerate(recommendations):
        if not isinstance(recommendation, Mapping):
            reasons.append(f"recommendation {index} is not an object")
            continue
        unknown_rec = set(recommendation) - ALLOWED_RECOMMENDATION_KEYS
        if unknown_rec:
            reasons.append(
                f"recommendation {index} contains non-allowlisted fields: "
                + ", ".join(sorted(map(str, unknown_rec)))
            )
        job_url = _clean_text(recommendation.get("job_url"))
        if not job_url:
            reasons.append(f"recommendation {index} has no job_url")
        elif not _is_http_url(job_url):
            reasons.append(f"recommendation {index} job_url is not HTTP(S)")
        elif "search" in job_url.lower():
            reasons.append(f"recommendation {index} links to a search results page")
        status = _clean_text(
            recommendation.get("url_verification_status")
        ).lower()
        if status not in ALLOWED_URL_STATUSES:
            reasons.append(
                f"recommendation {index} has invalid URL verification status"
            )

    generated_at = _clean_text(report.get("generated_at"))
    if not generated_at:
        reasons.append("generated_at must be a non-empty timestamp")

    tracker_rows = report.get("tracker_rows")
    if not isinstance(tracker_rows, list):
        reasons.append("tracker_rows must be a list")
        tracker_rows = []
    if len(tracker_rows) != len(recommendations):
        reasons.append("tracker_rows must contain one row per recommendation")
    for index, recommendation in enumerate(recommendations):
        status = _clean_text(
            recommendation.get("url_verification_status")
        ).lower()
        if status != "verified":
            reasons.append(
                f"recommendation {index} is not URL-verified"
            )
        if index >= len(tracker_rows):
            continue
        row = tracker_rows[index]
        if (
            not isinstance(row, Sequence)
            or isinstance(row, str)
            or len(row) != 22
        ):
            reasons.append(
                f"tracker row {index} must be a 22-column base Tracker row"
            )
            continue
        if str(row[11] or "") != "verified":
            reasons.append(f"tracker row {index} is not URL-verified")
        if not str(row[10] or "").strip():
            reasons.append(f"tracker row {index} has no job URL")
        if _clean_text(recommendation.get("job_url")) != _clean_text(row[10]):
            reasons.append(
                f"recommendation {index} job_url does not match its tracker row"
            )
        for field, row_index in (
            ("job_title", 1),
            ("company", 2),
            ("location", 3),
        ):
            if _clean_text(recommendation.get(field)) != _clean_text(row[row_index]):
                reasons.append(
                    f"recommendation {index} {field} does not match its tracker row"
                )
        if str(recommendation.get("recommendation") or "") != "Recommended":
            reasons.append(
                f"recommendation {index} is not Recommended"
            )
        if str(recommendation.get("evaluation_status") or "") not in {
            "Final",
            "Not Evaluated",
        }:
            reasons.append(
                f"recommendation {index} has no final evaluation status"
            )

    finding_count = report.get("session_finding_count")
    if isinstance(finding_count, bool) or finding_count != len(recommendations):
        reasons.append("session_finding_count must equal recommendation count")

    return reasons


def validate_gmail_report(
    report: Mapping[str, Any],
    *,
    state: GmailPilotState,
    run_id: str,
    run_number: int,
    checklist_failures: Sequence[str] = (),
    ledger_entries: Sequence[Mapping[str, Any]] | None = None,
    configured_recipient: str | None = None,
) -> list[str]:
    """Return policy violations; an empty list means the report is sendable."""

    if not isinstance(report, Mapping):
        return ["report is not an object"]

    reasons: list[str] = []
    reasons.extend(validate_report_content(report))

    if configured_recipient is None:
        try:
            configured_recipient = get_configured_recipient()
        except GmailValidationError as exc:
            return [BLOCKED_RECIPIENT_CONFIG + f": {exc}"]
    else:
        try:
            configured_recipient = _validate_recipient_address(configured_recipient)
        except GmailValidationError as exc:
            return [BLOCKED_RECIPIENT_CONFIG + f": {exc}"]
    if not configured_recipient:
        reasons.append(BLOCKED_RECIPIENT_CONFIG)
    elif state.recipient != configured_recipient:
        reasons.append(BLOCKED_RECIPIENT)
    if _clean_text(report.get("run_id")) != run_id:
        reasons.append("report run_id does not match the current run")
    if str(report.get("run_status", "")).lower() == "failed":
        reasons.append(BLOCKED_FAILED_RUN)
    if checklist_failures:
        reasons.append(BLOCKED_CHECKLIST)
    if not state.enabled:
        reasons.append(BLOCKED_NO_CONFIG)

    if ledger_entries is None:
        # Backward-compatible policy-only path. Production/send paths pass the
        # immutable ledger so editable state counts cannot raise or reset caps.
        if state.authorization_count >= state.max_reports:
            reasons.append(BLOCKED_AUTH_LIMIT)
        if run_number > state.max_pilot_runs:
            reasons.append(BLOCKED_PILOT_LIMIT)
        if state.last_run_id == run_id:
            reasons.append(BLOCKED_DUPLICATE)
        if state.uncertain_run_id == run_id:
            reasons.append(BLOCKED_UNCERTAIN)
    else:
        confirmed = sum(
            1
            for entry in ledger_entries
            if entry.get("event") in {"sent", "reconciled"}
            and str(entry.get("status")) in {"Sent", "Reconciled"}
        )
        live_runs = {
            str(entry.get("run_id"))
            for entry in ledger_entries
            if entry.get("run_id")
            and entry.get("event")
            in {
                "intent",
                "sent",
                "uncertain",
                "reconciled",
                "denied",
                "not_required",
            }
        }
        if confirmed >= MAX_REPORTS:
            reasons.append(BLOCKED_AUTH_LIMIT)
        if len(live_runs) >= MAX_PILOT_RUNS:
            reasons.append(BLOCKED_PILOT_LIMIT)
        if any(str(entry.get("run_id")) == run_id for entry in ledger_entries):
            reasons.append(BLOCKED_DUPLICATE)
        latest = next(
            (
                entry
                for entry in reversed(ledger_entries)
                if str(entry.get("run_id")) == run_id
            ),
            None,
        )
        if latest is not None and latest.get("event") == "uncertain" and latest.get("status") == SEND_UNCERTAIN:
            reasons.append(BLOCKED_UNCERTAIN)

    if state.disabled_reason:
        reasons.append(f"Gmail disabled: {state.disabled_reason}")

    return reasons


def build_gmail_report(
    result: Any,
    *,
    run_number: int,
) -> dict[str, Any]:
    """Build a curated report from a completed pipeline result.

    Only final Retain/Recommended rows with a direct posting URL and verified
    URL status are included. The pipeline's internal rows are 32-column v2 rows
    carrying Recommendation/Evaluation Status, but the production Tracker is
    the existing 22-column base schema. The report therefore projects each
    selected row to its first 22 columns and keeps the v2 assessment metadata
    in the recommendation. A base 22 input lacks Recommendation/Evaluation
    Status and fails closed instead of producing an empty report.
    """

    if hasattr(result, "to_dict"):
        result = result.to_dict()
    rows = result.get("tracker_rows") or []
    typed_rows = [
        row
        for row in rows
        if isinstance(row, Sequence) and not isinstance(row, str)
    ]
    if any(len(row) != 32 for row in typed_rows):
        raise GmailValidationError(
            "Gmail requires pipeline v2 32-column tracker rows; base 22 rows "
            "lack Recommendation/Evaluation Status"
        )

    recommendations: list[dict[str, Any]] = []
    workbook_rows: list[list[Any]] = []
    for row in typed_rows:
        # Pipeline v2 columns: 10 job URL, 11 URL verification, 29 recommendation,
        # 30 employer attribution, 31 evaluation status (0-based 9, 10, 28, 29, 30).
        # The production Tracker base has 22 columns; the report workbook uses
        # the first 22, preserving the exact production header order.
        recommendation = str(row[29] or "")
        status = str(row[31] or "")
        if recommendation != "Recommended":
            continue
        if status not in {"Final", "Not Evaluated"}:
            continue
        job_url = _clean_text(row[10])
        verification = _clean_text(row[11])
        if not job_url:
            raise GmailValidationError(
                "a final Recommended tracker row has no job URL"
            )
        if verification != "verified":
            raise GmailValidationError(
                "a final Recommended tracker row is not URL-verified"
            )
        workbook_rows.append(list(row[:22]))
        recommendations.append(
            {
                "job_title": row[1],
                "company": row[2],
                "location": row[3],
                "job_url": job_url,
                "url_verification_status": verification,
                "overall_suitability": row[27],
                "recommendation": recommendation,
                "employer_attribution": row[30],
                "evaluation_status": status,
            }
        )

    return {
        "run_id": result.get("run_id", ""),
        "run_status": result.get("status", ""),
        "run_number": run_number,
        "generated_at": result.get("generated_at") or "",
        "recommendations": recommendations,
        "tracker_rows": workbook_rows,
        "session_finding_count": len(recommendations),
    }


@dataclass
class GmailSendResult:
    allowed: bool
    status: str
    message: str
    state: GmailPilotState
    send_id: str = ""
    message_id: str = ""
    reasons: list[str] = field(default_factory=list)
    content_summary: dict[str, Any] | None = None
    ledger_count: int = 0
    live_run_count: int = 0
    dry_run: bool = False


@dataclass
class GmailDryRunResult:
    allowed: bool
    status: str
    message: str
    recipient: str
    run_id: str
    content_summary: dict[str, Any]
    pilot: dict[str, Any]
    reasons: list[str]
    would_send: bool


def _ledger_counts(entries: Sequence[Mapping[str, Any]]) -> tuple[int, int]:
    confirmed = sum(
        1
        for entry in entries
        if entry.get("event") in {"sent", "reconciled"}
        and entry.get("status") in {SEND_SENT, SEND_RECONCILED}
    )
    live_runs = {
        str(entry.get("run_id"))
        for entry in entries
        if entry.get("run_id")
        and entry.get("event")
        in {
            "intent",
            "sent",
            "uncertain",
            "reconciled",
            "denied",
            "not_required",
        }
    }
    return confirmed, len(live_runs)


def _pilot_summary(
    state: GmailPilotState,
    ledger: GmailLedger,
    entries: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    confirmed, live_runs = _ledger_counts(entries)
    return {
        "enabled": state.enabled,
        "confirmed_reports": confirmed,
        "live_runs": live_runs,
        "max_reports": MAX_REPORTS,
        "max_pilot_runs": MAX_PILOT_RUNS,
        "last_denial": state.last_denial,
        "disabled_reason": state.disabled_reason,
        "uncertain_run_id": state.uncertain_run_id,
    }


def _sync_limits(
    ledger: GmailLedger,
    state_path: str | Path,
    state: GmailPilotState,
    entries: Sequence[Mapping[str, Any]],
) -> None:
    """Persist ledger-derived counts and enforce the hard pilot limits."""

    confirmed = ledger.confirmed_count(entries)
    attempts = ledger.live_run_count(entries)
    state.authorization_count = confirmed
    state.pilot_run_count = attempts
    if confirmed >= MAX_REPORTS:
        state.enabled = False
        state.disabled_reason = DISABLED_AFTER_THIRD
    elif attempts >= MAX_PILOT_ATTEMPTS:
        state.enabled = False
        state.disabled_reason = DISABLED_AFTER_PILOT_RUNS
    save_gmail_state(state_path, state)


def _append_live_entry(ledger: GmailLedger, entry: Mapping[str, Any]) -> None:
    """Append a new live ledger entry with per-run authorization audit markers."""

    payload = dict(entry)
    payload["authorization_source"] = "per_run"
    payload["authorized"] = True
    ledger.append_unlocked(payload)


def _artifact_ledger_fields(binding: ArtifactBinding) -> dict[str, Any]:
    artifact = binding.envelope.get("artifact")
    if not isinstance(artifact, Mapping):
        artifact = {
            "path": binding.path.name,
            "filename": binding.filename,
            "sha256": binding.sha256,
            "size": binding.size,
            "run_id": binding.run_id,
        }
    return {
        "artifact": dict(artifact),
        "attachment": {
            "filename": binding.filename,
            "content_type": XLSX_MIME_TYPE,
            "byte_length": binding.size,
            "sha256": binding.sha256,
        },
    }


def _entry_artifact_fields(entry: Mapping[str, Any]) -> dict[str, Any]:
    artifact = entry.get("artifact")
    attachment = entry.get("attachment")
    if isinstance(artifact, Mapping) and isinstance(attachment, Mapping):
        return {"artifact": dict(artifact), "attachment": dict(attachment)}
    return {}


def _append_artifact_entry(
    ledger: GmailLedger,
    entry: Mapping[str, Any],
    binding: ArtifactBinding,
) -> None:
    payload = dict(entry)
    payload.update(_artifact_ledger_fields(binding))
    _append_live_entry(ledger, payload)


def _append_live_entry_for_binding(
    ledger: GmailLedger,
    entry: Mapping[str, Any],
    binding: ArtifactBinding | None,
) -> None:
    if binding is not None:
        _append_artifact_entry(ledger, entry, binding)
    else:
        _append_live_entry(ledger, entry)


def _block_pilot_exhausted(
    ledger: GmailLedger,
    state_path: str | Path,
    state: GmailPilotState,
    entries: Sequence[Mapping[str, Any]],
    *,
    run_id: str,
    run_number: int,
    report_hash: str,
    reasons: Sequence[str],
    binding: ArtifactBinding | None = None,
) -> GmailSendResult:
    """Reject a new attempt after the third without consuming a fourth."""

    reason_text = "; ".join(list(reasons)[:3]) or "pilot attempt limit reached"
    entry = {
        "event": "blocked",
        "status": SEND_DENIED,
        "run_id": run_id,
        "run_number": run_number,
        "report_hash": report_hash,
        "send_id": "",
        "message_id": "",
        "reason": reason_text,
        "account": "",
        "authorization_count": ledger.confirmed_count(entries),
        "pilot_run_count": ledger.live_run_count(entries),
    }
    if binding is not None:
        _append_artifact_entry(ledger, entry, binding)
    else:
        _append_live_entry(ledger, entry)
    entries = ledger.read_unlocked()
    state.last_denial = reason_text
    state.last_send_status = SEND_DENIED
    _sync_limits(ledger, state_path, state, entries)
    return GmailSendResult(
        allowed=False,
        status=SEND_DENIED,
        message=reason_text,
        state=state,
        reasons=list(reasons),
        ledger_count=ledger.confirmed_count(entries),
        live_run_count=ledger.live_run_count(entries),
    )


def _preflight_live_sender(sender: Any) -> None:
    """Require the production sender to verify its account before intent."""

    verify = getattr(sender, "assert_sender_ready", None)
    if callable(verify):
        verify()


def _call_read_back(
    read_back: Callable[[Any], Mapping[str, Any] | None],
    entry: Mapping[str, Any],
) -> Mapping[str, Any] | None:
    context = {
        "run_id": _clean_text(entry.get("run_id")),
        "send_id": _clean_text(entry.get("send_id")),
        "report_hash": _clean_text(entry.get("report_hash")),
        "message_id": _clean_text(entry.get("message_id")),
    }
    try:
        result = read_back(context)
    except TypeError:
        result = None
    except Exception:
        return None
    if result is not None:
        return result
    try:
        return read_back(str(context["run_id"]))
    except Exception:
        return None


def _matches_reconciliation(
    existing: Mapping[str, Any] | None,
    entry: Mapping[str, Any],
) -> bool:
    if not isinstance(existing, Mapping):
        return False
    status = _clean_text(
        existing.get("status") or existing.get("send_status") or ""
    ).lower()
    if status not in {"sent", "accepted", "ok", "reconciled"}:
        return False
    if not existing.get("message_id"):
        return False
    # Every correlation field is mandatory: a bare message ID is not proof.
    for field in ("send_id", "run_id", "report_hash"):
        expected = str(entry.get(field) or "")
        actual = str(existing.get(field) or "")
        if not expected or not actual or expected != actual:
            return False
    entry_message_id = str(entry.get("message_id") or "")
    if entry_message_id and str(existing.get("message_id") or "") != entry_message_id:
        return False
    entry_artifact = entry.get("artifact")
    if isinstance(entry_artifact, Mapping):
        expected_attachment = entry.get("attachment")
        actual_attachment = existing.get("attachment")
        if not isinstance(expected_attachment, Mapping):
            return False
        if not isinstance(actual_attachment, Mapping):
            return False
        for field in ("filename", "content_type", "byte_length", "sha256"):
            if (
                str(expected_attachment.get(field) or "").lower()
                != str(actual_attachment.get(field) or "").lower()
            ):
                return False
        if str(expected_attachment.get("sha256") or "").lower() != str(
            entry_artifact.get("sha256") or ""
        ).lower():
            return False
        existing_artifact = existing.get("artifact")
        if isinstance(existing_artifact, Mapping):
            for field in ("path", "filename", "sha256", "size", "run_id"):
                if (
                    str(existing_artifact.get(field) or "").lower()
                    != str(entry_artifact.get(field) or "").lower()
                ):
                    return False
    elif isinstance(existing.get("artifact"), Mapping):
        return False
    return True


def _reconcile_ledger_send(
    ledger: GmailLedger,
    state_path: str | Path,
    state: GmailPilotState,
    entry: Mapping[str, Any],
    existing: Mapping[str, Any],
) -> GmailSendResult:
    message_id = str(existing.get("message_id") or "")
    entries = ledger.read_unlocked()
    confirmed_before = ledger.confirmed_count(entries)
    entry_payload = {
        "event": "reconciled",
        "status": SEND_RECONCILED,
        "run_id": entry.get("run_id"),
        "run_number": int(entry.get("run_number") or 0),
        "report_hash": entry.get("report_hash"),
        "send_id": entry.get("send_id"),
        "message_id": message_id,
        "reason": "read-back reconciled",
        "account": entry.get("account"),
        "authorization_count": confirmed_before + 1,
        "pilot_run_count": ledger.live_run_count(entries),
    }
    entry_payload.update(_entry_artifact_fields(entry))
    _append_live_entry(ledger, entry_payload)
    entries = ledger.read_unlocked()
    state.last_send_status = SEND_RECONCILED
    state.uncertain_run_id = ""
    state.uncertain_report_hash = ""
    state.last_denial = ""
    _sync_limits(ledger, state_path, state, entries)
    confirmed = ledger.confirmed_count(entries)
    return GmailSendResult(
        allowed=True,
        status=SEND_RECONCILED,
        message="send reconciled from read-back",
        state=state,
        send_id=str(entry.get("send_id") or ""),
        message_id=message_id,
        ledger_count=confirmed,
        live_run_count=ledger.live_run_count(entries),
    )


def _misconfigured(
    state: GmailPilotState,
    message: str,
) -> GmailSendResult:
    return GmailSendResult(
        allowed=False,
        status=SEND_MISCONFIGURED,
        message=message,
        state=state,
        reasons=[message],
    )


def _deny(
    ledger: GmailLedger,
    state_path: str | Path,
    state: GmailPilotState,
    *,
    run_id: str,
    run_number: int,
    report_hash: str,
    reasons: Sequence[str],
    send_id: str = "",
    message_id: str = "",
    disable: bool = False,
    disable_reason: str = "",
    binding: ArtifactBinding | None = None,
) -> GmailSendResult:
    reason_text = "; ".join(list(reasons)[:3]) or "Gmail report denied"
    entries = ledger.read_unlocked()
    entry = {
        "event": "denied",
        "status": SEND_DENIED,
        "run_id": run_id,
        "run_number": run_number,
        "report_hash": report_hash,
        "send_id": send_id,
        "message_id": message_id,
        "reason": reason_text,
        "account": "",
        "authorization_count": ledger.confirmed_count(entries),
        "pilot_run_count": ledger.live_run_count(entries),
    }
    if binding is not None:
        _append_artifact_entry(ledger, entry, binding)
    else:
        _append_live_entry(ledger, entry)
    entries = ledger.read_unlocked()
    state.last_denial = reason_text
    state.last_send_status = SEND_DENIED
    if disable:
        state.enabled = False
        state.disabled_reason = disable_reason
    save_gmail_state(state_path, state)
    return GmailSendResult(
        allowed=False,
        status=SEND_DENIED,
        message=reason_text,
        state=state,
        send_id=send_id,
        message_id=message_id,
        reasons=list(reasons),
        ledger_count=ledger.confirmed_count(entries),
        live_run_count=ledger.live_run_count(entries),
    )


def send_gmail_report(
    report: Mapping[str, Any] | None,
    *,
    state_path: str | Path,
    run_id: str,
    run_number: int,
    sender: GmailSender | None = None,
    checklist_failures: Sequence[str] = (),
    read_back: Callable[[Any], Mapping[str, Any] | None] | None = None,
    send_authorized: bool = False,
    dry_run: bool = False,
    artifact: Mapping[str, Any] | None = None,
) -> GmailSendResult:
    """Validate, serialize, persist intent, send, and persist the result.

    The local ledger is the single-writer record for live runs, counts, and
    send IDs. A transport error or explicit uncertain response leaves the run
    Uncertain; only a read-back by send ID/report hash can reconcile it. The
    third confirmed send auto-disables Gmail.

    Live sends require the explicit JOBQUEST_GMAIL_ENABLED feature setting in
    addition to persisted pilot authorization and the caller's per-run
    ``send_authorized`` flag. The global setting defaults to false and is
    never implied by the pilot state; disabling it blocks sends even when the
    state file is authorized and credentials are available. Dry runs are
    non-mutating previews and do not consume or require per-run authorization.

    Pass either a curated report or an explicitly approved ``artifact`` mapping
    with ``path``, ``sha256`` and ``run_id``. An artifact is validated in the
    trusted reports directory, its exact bytes are hashed and attached without
    regeneration, and its identity/SHA256 are bound to the report envelope and
    ledger. The two alternatives are mutually exclusive.
    """

    if not dry_run and not gmail_enabled_setting():
        return _disabled_feature_result()
    if not dry_run and not send_authorized:
        return _not_authorized_result(state_path)
    if dry_run and not gmail_enabled_setting():
        return GmailSendResult(
            allowed=False,
            status=SEND_DENIED,
            message="Blocked: Gmail is not enabled",
            state=default_gmail_state(),
            reasons=[BLOCKED_NO_CONFIG],
            ledger_count=0,
            live_run_count=0,
            dry_run=True,
        )
    if report is None and artifact is None:
        return _misconfigured(
            default_gmail_state(),
            "Gmail send requires either a report or an approved artifact",
        )
    if report is not None and artifact is not None:
        return GmailSendResult(
            allowed=False,
            status=SEND_DENIED,
            message="Blocked: report and artifact are mutually exclusive",
            state=default_gmail_state(),
            reasons=["report and artifact are mutually exclusive"],
            ledger_count=0,
            live_run_count=0,
        )

    binding: ArtifactBinding | None = None
    attachment: Mapping[str, Any] | None = None
    if artifact is not None:
        try:
            binding = load_artifact_report(artifact, run_number=run_number)
        except ArtifactValidationError as exc:
            return GmailSendResult(
                allowed=False,
                status=SEND_DENIED,
                message=str(exc),
                state=default_gmail_state(),
                reasons=[str(exc)],
                ledger_count=0,
                live_run_count=0,
            )
        report = binding.envelope
        attachment = binding.attachment

    assert report is not None
    ledger = GmailLedger(gmail_ledger_path(state_path))
    try:
        with ledger.transaction(exclusive=not dry_run, timeout=5.0):
            entries = ledger.read_unlocked()
            state = load_gmail_state(state_path)
            if not ledger.path.exists() and state.authorization_count > 0:
                return _misconfigured(
                    state,
                    "Gmail ledger is missing but state records prior sends; refusing to guess",
                )
            configured_recipient: str | None = None
            if state.enabled:
                try:
                    configured_recipient = require_configured_recipient()
                except GmailValidationError as exc:
                    return _misconfigured(
                        state,
                        f"Gmail approved recipient is not configured or valid: {exc}",
                    )
            if run_number <= 0:
                return _misconfigured(
                    state,
                    "Gmail run number must be a positive integer",
                )
            if sender is None or isinstance(sender, DisabledGmailSender):
                return _misconfigured(
                    state,
                    "Gmail is enabled but no authorized sender is configured",
                )
            if read_back is None:
                read_back = getattr(sender, "read_back", None)

            digest = report_digest(report)

            if dry_run:
                if not report.get("recommendations"):
                    return GmailSendResult(
                        allowed=True,
                        status=SEND_NOT_REQUIRED,
                        message="no recommendations; no report required",
                        state=state,
                        content_summary=_content_summary(report),
                        ledger_count=ledger.confirmed_count(entries),
                        live_run_count=ledger.live_run_count(entries),
                        dry_run=True,
                    )
                reasons = validate_gmail_report(
                    report,
                    state=state,
                    run_id=run_id,
                    run_number=run_number,
                    checklist_failures=checklist_failures,
                    ledger_entries=entries,
                    configured_recipient=configured_recipient,
                )
                would_send = state.enabled and not reasons
                return GmailSendResult(
                    allowed=would_send,
                    status=SEND_DRY_RUN if would_send else SEND_DENIED,
                    message=(
                        "dry run: validated without sending"
                        if would_send
                        else "dry run blocked"
                    ),
                    state=state,
                    reasons=reasons,
                    content_summary=_content_summary(report),
                    ledger_count=ledger.confirmed_count(entries),
                    live_run_count=ledger.live_run_count(entries),
                    dry_run=True,
                )

            latest = ledger.latest_for_run(run_id, entries)
            if latest is not None and latest.get("event") in {"intent", "uncertain"}:
                if read_back is None:
                    return GmailSendResult(
                        allowed=False,
                        status=SEND_UNCERTAIN,
                        message="prior send intent/uncertain requires read-back reconciliation",
                        state=state,
                        send_id=str(latest.get("send_id") or ""),
                        message_id=str(latest.get("message_id") or ""),
                        reasons=[BLOCKED_UNCERTAIN],
                        ledger_count=ledger.confirmed_count(entries),
                        live_run_count=ledger.live_run_count(entries),
                    )
                existing = _call_read_back(read_back, latest)
                if _matches_reconciliation(existing, latest):
                    return _reconcile_ledger_send(
                        ledger, state_path, state, latest, existing  # type: ignore[arg-type]
                    )
                return GmailSendResult(
                    allowed=False,
                    status=SEND_UNCERTAIN,
                    message="prior send intent/uncertain requires manual reconciliation",
                    state=state,
                    send_id=str(latest.get("send_id") or ""),
                    message_id=str(latest.get("message_id") or ""),
                    reasons=[BLOCKED_UNCERTAIN],
                    ledger_count=ledger.confirmed_count(entries),
                    live_run_count=ledger.live_run_count(entries),
                )

            if ledger.has_run(run_id, entries):
                _sync_limits(ledger, state_path, state, entries)
                latest = ledger.latest_for_run(run_id, entries)
                if (
                    latest is not None
                    and latest.get("event") in {"sent", "reconciled"}
                    and str(latest.get("report_hash") or "") == digest
                ):
                    return GmailSendResult(
                        allowed=True,
                        status=SEND_RECONCILED,
                        message="send already reconciled for this run/report",
                        state=state,
                        send_id=str(latest.get("send_id") or ""),
                        message_id=str(latest.get("message_id") or ""),
                        ledger_count=ledger.confirmed_count(entries),
                        live_run_count=ledger.live_run_count(entries),
                    )
                reason = _clean_text(
                    latest.get("reason") if latest is not None else ""
                ) or "a report for this run was already used with different content"
                return GmailSendResult(
                    allowed=False,
                    status=SEND_DENIED,
                    message=reason,
                    state=state,
                    send_id=str(latest.get("send_id") or "") if latest else "",
                    message_id=str(latest.get("message_id") or "") if latest else "",
                    reasons=[reason],
                    ledger_count=ledger.confirmed_count(entries),
                    live_run_count=ledger.live_run_count(entries),
                )

            if not ledger.has_run(run_id, entries):
                attempts = ledger.live_run_count(entries)
                confirmed = ledger.confirmed_count(entries)
                if attempts >= MAX_PILOT_ATTEMPTS:
                    return _block_pilot_exhausted(
                        ledger,
                        state_path,
                        state,
                        entries,
                        run_id=run_id,
                        run_number=run_number,
                        report_hash=digest,
                        reasons=[BLOCKED_PILOT_LIMIT],
                        binding=binding,
                    )
                if confirmed >= MAX_REPORTS:
                    return _block_pilot_exhausted(
                        ledger,
                        state_path,
                        state,
                        entries,
                        run_id=run_id,
                        run_number=run_number,
                        report_hash=digest,
                        reasons=[BLOCKED_AUTH_LIMIT],
                        binding=binding,
                    )
                if not callable(read_back):
                    return GmailSendResult(
                        allowed=False,
                        status=SEND_MISCONFIGURED,
                        message="read-back is required before a live Gmail send",
                        state=state,
                        reasons=["read-back is required before a live Gmail send"],
                        ledger_count=confirmed,
                        live_run_count=attempts,
                    )
                try:
                    _preflight_live_sender(sender)
                except Exception as exc:
                    return GmailSendResult(
                        allowed=False,
                        status=SEND_MISCONFIGURED,
                        message=f"Gmail sender identity is not verified: {exc}",
                        state=state,
                        reasons=["sender identity is not verified"],
                        ledger_count=confirmed,
                        live_run_count=attempts,
                    )

            confirmed, live_runs = _ledger_counts(entries)

            if not report.get("recommendations"):
                entry = {
                    "event": "not_required",
                    "status": SEND_NOT_REQUIRED,
                    "run_id": run_id,
                    "run_number": run_number,
                    "report_hash": digest,
                    "send_id": "",
                    "message_id": "",
                    "reason": "No recommendations; no report required",
                    "account": "",
                    "authorization_count": confirmed,
                    "pilot_run_count": live_runs + 1,
                }
                if binding is not None:
                    _append_artifact_entry(ledger, entry, binding)
                else:
                    _append_live_entry(ledger, entry)
                entries = ledger.read_unlocked()
                state.last_send_status = SEND_NOT_REQUIRED
                state.last_run_id = run_id
                state.last_report_hash = digest
                state.last_denial = ""
                _sync_limits(ledger, state_path, state, entries)
                return GmailSendResult(
                    allowed=True,
                    status=SEND_NOT_REQUIRED,
                    message="no recommendations; no report required",
                    state=state,
                    ledger_count=ledger.confirmed_count(entries),
                    live_run_count=ledger.live_run_count(entries),
                )

            reasons = validate_gmail_report(
                report,
                state=state,
                run_id=run_id,
                run_number=run_number,
                checklist_failures=checklist_failures,
                ledger_entries=entries,
                configured_recipient=configured_recipient,
            )
            if reasons:
                reason_text = "; ".join(list(reasons)[:3])
                entry = {
                    "event": "denied",
                    "status": SEND_DENIED,
                    "run_id": run_id,
                    "run_number": run_number,
                    "report_hash": digest,
                    "send_id": "",
                    "message_id": "",
                    "reason": reason_text,
                    "account": "",
                    "authorization_count": confirmed,
                    "pilot_run_count": live_runs + 1,
                }
                if binding is not None:
                    _append_artifact_entry(ledger, entry, binding)
                else:
                    _append_live_entry(ledger, entry)
                entries = ledger.read_unlocked()
                state.last_denial = reason_text
                state.last_send_status = SEND_DENIED
                _sync_limits(ledger, state_path, state, entries)
                return GmailSendResult(
                    allowed=False,
                    status=SEND_DENIED,
                    message=reason_text,
                    state=state,
                    reasons=reasons,
                    ledger_count=ledger.confirmed_count(entries),
                    live_run_count=ledger.live_run_count(entries),
                )

            try:
                if attachment is None:
                    attachment = build_gmail_attachment(
                        report, run_id=run_id
                    )
            except Exception as exc:
                return _deny(
                    ledger,
                    state_path,
                    state,
                    run_id=run_id,
                    run_number=run_number,
                    report_hash=digest,
                    reasons=[f"Excel attachment generation failed: {exc}"],
                    binding=binding,
                )

            if not configured_recipient:
                return _misconfigured(
                    state,
                    "Gmail approved recipient is not configured or valid",
                )

            assert attachment is not None
            send_id = f"gmail-{ledger.next_seq_unlocked():03d}"
            entry = {
                "event": "intent",
                "status": SEND_INTENT,
                "run_id": run_id,
                "run_number": run_number,
                "report_hash": digest,
                "send_id": send_id,
                "message_id": "",
                "reason": "",
                "account": "",
                "authorization_count": confirmed,
                "pilot_run_count": live_runs + 1,
            }
            _append_live_entry_for_binding(ledger, entry, binding)
            entries = ledger.read_unlocked()
            state.last_run_id = run_id
            state.last_report_hash = digest
            state.last_send_status = SEND_INTENT
            state.uncertain_run_id = ""
            state.uncertain_report_hash = ""
            state.last_denial = ""
            save_gmail_state(state_path, state)

            try:
                response = sender.send(
                    {
                        "to": configured_recipient,
                        "run_id": run_id,
                        "report_hash": digest,
                        "send_id": send_id,
                        "report": report,
                        "attachment": attachment,
                    }
                )
            except GmailNotConfigured as exc:
                reason = str(exc)
                entry = {
                    "event": "denied",
                    "status": SEND_DENIED,
                    "run_id": run_id,
                    "run_number": run_number,
                    "report_hash": digest,
                    "send_id": send_id,
                    "message_id": "",
                    "reason": reason,
                    "account": "",
                    "authorization_count": confirmed,
                    "pilot_run_count": live_runs + 1,
                }
                _append_live_entry_for_binding(ledger, entry, binding)
                entries = ledger.read_unlocked()
                state.last_denial = reason
                state.last_send_status = SEND_DENIED
                _sync_limits(ledger, state_path, state, entries)
                return GmailSendResult(
                    allowed=False,
                    status=SEND_DENIED,
                    message=reason,
                    state=state,
                    send_id=send_id,
                    reasons=[reason],
                    ledger_count=ledger.confirmed_count(entries),
                    live_run_count=ledger.live_run_count(entries),
                )
            except Exception as exc:  # noqa: BLE001 - uncertainty must not be success
                reason = f"send uncertain: {exc}"
                entry = {
                    "event": "uncertain",
                    "status": SEND_UNCERTAIN,
                    "run_id": run_id,
                    "run_number": run_number,
                    "report_hash": digest,
                    "send_id": send_id,
                    "message_id": "",
                    "reason": reason,
                    "account": "",
                    "authorization_count": confirmed,
                    "pilot_run_count": live_runs + 1,
                }
                _append_live_entry_for_binding(ledger, entry, binding)
                entries = ledger.read_unlocked()
                state.last_send_status = SEND_UNCERTAIN
                state.uncertain_run_id = run_id
                state.uncertain_report_hash = digest
                save_gmail_state(state_path, state)
                _sync_limits(ledger, state_path, state, entries)
                if read_back is not None:
                    latest2 = ledger.latest_for_run(run_id, entries)
                    if latest2 is not None:
                        existing = _call_read_back(read_back, latest2)
                        if _matches_reconciliation(existing, latest2):
                            return _reconcile_ledger_send(
                                ledger, state_path, state, latest2, existing  # type: ignore[arg-type]
                            )
                return GmailSendResult(
                    allowed=False,
                    status=SEND_UNCERTAIN,
                    message=reason,
                    state=state,
                    send_id=send_id,
                    reasons=[reason],
                    ledger_count=ledger.confirmed_count(entries),
                    live_run_count=ledger.live_run_count(entries),
                )

            response_status = _clean_text(response.get("status")).lower()
            message_id = _clean_text(response.get("message_id"))

            if response_status in {"sent", "accepted", "ok"}:
                if read_back is None:
                    reason = "read-back is required for a confirmed Gmail send"
                    entry = {
                        "event": "uncertain",
                        "status": SEND_UNCERTAIN,
                        "run_id": run_id,
                        "run_number": run_number,
                        "report_hash": digest,
                        "send_id": send_id,
                        "message_id": message_id,
                        "reason": reason,
                        "account": "",
                        "authorization_count": confirmed,
                        "pilot_run_count": live_runs + 1,
                    }
                    _append_live_entry_for_binding(ledger, entry, binding)
                    entries = ledger.read_unlocked()
                    state.last_send_status = SEND_UNCERTAIN
                    state.uncertain_run_id = run_id
                    state.uncertain_report_hash = digest
                    save_gmail_state(state_path, state)
                    return GmailSendResult(
                        allowed=False,
                        status=SEND_UNCERTAIN,
                        message=reason,
                        state=state,
                        send_id=send_id,
                        message_id=message_id,
                        reasons=[reason],
                        ledger_count=ledger.confirmed_count(entries),
                        live_run_count=ledger.live_run_count(entries),
                    )

                latest = ledger.latest_for_run(run_id, entries)
                readback_context = dict(latest or {})
                if message_id:
                    readback_context["message_id"] = message_id
                existing = (
                    _call_read_back(read_back, readback_context) if latest else None
                )
                if not _matches_reconciliation(existing, latest or {}):
                    reason = "read-back did not confirm the send"
                    entry = {
                        "event": "uncertain",
                        "status": SEND_UNCERTAIN,
                        "run_id": run_id,
                        "run_number": run_number,
                        "report_hash": digest,
                        "send_id": send_id,
                        "message_id": message_id,
                        "reason": reason,
                        "account": "",
                        "authorization_count": confirmed,
                        "pilot_run_count": live_runs + 1,
                    }
                    _append_live_entry_for_binding(ledger, entry, binding)
                    entries = ledger.read_unlocked()
                    state.last_send_status = SEND_UNCERTAIN
                    state.uncertain_run_id = run_id
                    state.uncertain_report_hash = digest
                    save_gmail_state(state_path, state)
                    _sync_limits(ledger, state_path, state, entries)
                    return GmailSendResult(
                        allowed=False,
                        status=SEND_UNCERTAIN,
                        message=reason,
                        state=state,
                        send_id=send_id,
                        message_id=message_id,
                        reasons=[reason],
                        ledger_count=ledger.confirmed_count(entries),
                        live_run_count=ledger.live_run_count(entries),
                    )
                message_id = str(existing.get("message_id") or message_id)  # type: ignore[union-attr]

                entry = {
                    "event": "sent",
                    "status": SEND_SENT,
                    "run_id": run_id,
                    "run_number": run_number,
                    "report_hash": digest,
                    "send_id": send_id,
                    "message_id": message_id,
                    "reason": "",
                    "account": "",
                    "authorization_count": confirmed + 1,
                    "pilot_run_count": live_runs + 1,
                }
                _append_live_entry_for_binding(ledger, entry, binding)
                entries = ledger.read_unlocked()
                state.authorization_count = confirmed + 1
                state.pilot_run_count = ledger.live_run_count(entries)
                state.last_send_status = SEND_SENT
                state.uncertain_run_id = ""
                state.uncertain_report_hash = ""
                state.last_denial = ""
                _sync_limits(ledger, state_path, state, entries)
                return GmailSendResult(
                    allowed=True,
                    status=SEND_SENT,
                    message="report sent",
                    state=state,
                    send_id=send_id,
                    message_id=message_id,
                    ledger_count=confirmed + 1,
                    live_run_count=ledger.live_run_count(entries),
                )

            if response_status in {"denied", "rejected", "error"}:
                reason = _clean_text(response.get("reason")) or "provider denied the send"
                entry = {
                    "event": "denied",
                    "status": SEND_DENIED,
                    "run_id": run_id,
                    "run_number": run_number,
                    "report_hash": digest,
                    "send_id": send_id,
                    "message_id": message_id,
                    "reason": reason,
                    "account": "",
                    "authorization_count": confirmed,
                    "pilot_run_count": live_runs + 1,
                }
                _append_live_entry_for_binding(ledger, entry, binding)
                entries = ledger.read_unlocked()
                state.last_denial = reason
                state.last_send_status = SEND_DENIED
                _sync_limits(ledger, state_path, state, entries)
                return GmailSendResult(
                    allowed=False,
                    status=SEND_DENIED,
                    message=reason,
                    state=state,
                    send_id=send_id,
                    message_id=message_id,
                    reasons=[reason],
                    ledger_count=ledger.confirmed_count(entries),
                    live_run_count=ledger.live_run_count(entries),
                )

            reason = "provider response could not be confirmed"
            entry = {
                "event": "uncertain",
                "status": SEND_UNCERTAIN,
                "run_id": run_id,
                "run_number": run_number,
                "report_hash": digest,
                "send_id": send_id,
                "message_id": message_id,
                "reason": reason,
                "account": "",
                "authorization_count": confirmed,
                "pilot_run_count": live_runs + 1,
            }
            _append_live_entry_for_binding(ledger, entry, binding)
            entries = ledger.read_unlocked()
            state.last_send_status = SEND_UNCERTAIN
            state.uncertain_run_id = run_id
            state.uncertain_report_hash = digest
            save_gmail_state(state_path, state)
            _sync_limits(ledger, state_path, state, entries)
            if read_back is not None:
                latest2 = ledger.latest_for_run(run_id, entries)
                if latest2 is not None:
                    existing = _call_read_back(read_back, latest2)
                    if _matches_reconciliation(existing, latest2):
                        return _reconcile_ledger_send(
                            ledger, state_path, state, latest2, existing  # type: ignore[arg-type]
                        )
            return GmailSendResult(
                allowed=False,
                status=SEND_UNCERTAIN,
                message=reason,
                state=state,
                send_id=send_id,
                message_id=message_id,
                reasons=[reason],
                ledger_count=ledger.confirmed_count(entries),
                live_run_count=ledger.live_run_count(entries),
            )
    except GmailLedgerBusy as exc:
        return _misconfigured(load_gmail_state(state_path), str(exc))
    except GmailLedgerError as exc:
        return _misconfigured(load_gmail_state(state_path), str(exc))


def dry_run_gmail_report(
    report: Mapping[str, Any] | None,
    *,
    state_path: str | Path,
    run_id: str,
    run_number: int,
    checklist_failures: Sequence[str] = (),
    artifact: Mapping[str, Any] | None = None,
) -> GmailDryRunResult:
    """Build and validate a report or approved artifact without sending."""

    if report is None and artifact is None:
        return GmailDryRunResult(
            allowed=False,
            status=SEND_MISCONFIGURED,
            message="Gmail dry run requires either a report or an approved artifact",
            recipient="",
            run_id=run_id,
            content_summary={},
            pilot={},
            reasons=["Gmail dry run requires either a report or an approved artifact"],
            would_send=False,
        )
    if report is not None and artifact is not None:
        return GmailDryRunResult(
            allowed=False,
            status=SEND_DENIED,
            message="Blocked: report and artifact are mutually exclusive",
            recipient="",
            run_id=run_id,
            content_summary=_content_summary(report),
            pilot={},
            reasons=["report and artifact are mutually exclusive"],
            would_send=False,
        )
    if artifact is not None:
        try:
            binding = load_artifact_report(artifact, run_number=run_number)
        except ArtifactValidationError as exc:
            return GmailDryRunResult(
                allowed=False,
                status=SEND_DENIED,
                message=str(exc),
                recipient="",
                run_id=run_id,
                content_summary=_content_summary(
                    {"run_id": run_id, "artifact": artifact}
                ),
                pilot={},
                reasons=[str(exc)],
                would_send=False,
            )
        report = binding.envelope

    assert report is not None
    if not gmail_enabled_setting():
        return GmailDryRunResult(
            allowed=False,
            status=SEND_DENIED,
            message="Blocked: Gmail is not enabled",
            recipient="",
            run_id=run_id,
            content_summary=_content_summary(report),
            pilot={},
            reasons=[BLOCKED_NO_CONFIG],
            would_send=False,
        )

    ledger = GmailLedger(gmail_ledger_path(state_path))
    try:
        entries = ledger.read()
    except GmailLedgerError as exc:
        return GmailDryRunResult(
            allowed=False,
            status=SEND_MISCONFIGURED,
            message=str(exc),
            recipient="",
            run_id=run_id,
            content_summary=_content_summary(report),
            pilot={},
            reasons=[str(exc)],
            would_send=False,
        )

    state = load_gmail_state(state_path)
    configured_recipient: str | None = None
    if state.enabled:
        try:
            configured_recipient = require_configured_recipient()
        except GmailValidationError as exc:
            return GmailDryRunResult(
                allowed=False,
                status=SEND_MISCONFIGURED,
                message=f"Gmail approved recipient is not configured or valid: {exc}",
                recipient="",
                run_id=run_id,
                content_summary=_content_summary(report),
                pilot={},
                reasons=[str(exc)],
                would_send=False,
            )
    if not report.get("recommendations"):
        return GmailDryRunResult(
            allowed=False,
            status=SEND_NOT_REQUIRED,
            message="no recommendations; no report required",
            recipient=state.recipient,
            run_id=run_id,
            content_summary=_content_summary(report),
            pilot=_pilot_summary(state, ledger, entries),
            reasons=["No recommendations; no report required"],
            would_send=False,
        )
    reasons = validate_gmail_report(
        report,
        state=state,
        run_id=run_id,
        run_number=run_number,
        checklist_failures=checklist_failures,
        ledger_entries=entries,
        configured_recipient=configured_recipient,
    )
    pilot = _pilot_summary(state, ledger, entries)
    would_send = state.enabled and not reasons and bool(report.get("recommendations"))
    if would_send:
        status = SEND_DRY_RUN
        message = "dry run: validated without sending"
    else:
        status = SEND_DENIED
        message = "dry run blocked"
    return GmailDryRunResult(
        allowed=would_send,
        status=status,
        message=message,
        recipient=configured_recipient or state.recipient,
        run_id=run_id,
        content_summary=_content_summary(report),
        pilot=pilot,
        reasons=reasons,
        would_send=would_send,
    )
