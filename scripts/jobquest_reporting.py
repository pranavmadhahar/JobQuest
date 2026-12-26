"""Post-finalization reporting bridge for normal Hermes assessment runs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from . import jobquest_run
from .jobquest_db import close, commit
from .jobquest_sheets import RUN_HEADERS
from .reporting import RUN_V2_HEADERS, build_run_row_v2


def _failure(run_id: str, code: str, message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "run_id": run_id,
        "status": "FAILED",
        "error": {"code": code, "message": message[:500]},
    }


def _complete_checkpoint(
    checkpoint: Any,
    completion_ledger: Any,
    run_id: str,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if (
        not isinstance(checkpoint, Mapping)
        or checkpoint.get("status") != "Completed"
        or checkpoint.get("assessment_scope") is not True
        or checkpoint.get("completion_ledger") != run_id
        or getattr(completion_ledger, "status", None) != "COMPLETE"
    ):
        return None, _failure(
            run_id,
            "ASSESSMENT_NOT_FINALIZED",
            "Google Sheets synchronization requires a committed, completed PostgreSQL assessment scope.",
        )
    result = checkpoint.get("result")
    if not isinstance(result, Mapping) or result.get("status") != "Completed":
        return None, _failure(
            run_id,
            "ASSESSMENT_CHECKPOINT_INVALID",
            "The finalized PostgreSQL checkpoint is missing its completed pipeline result.",
        )
    return dict(checkpoint), None


def _metrics_for_counts(
    ledger: Any,
    reconciliation: Any,
) -> dict[str, Any]:
    ledger_metrics = getattr(ledger, "metrics", None)
    reconciliation_metrics = getattr(reconciliation, "metrics", None)
    if isinstance(reconciliation_metrics, Mapping) and reconciliation_metrics:
        return dict(reconciliation_metrics)
    if isinstance(ledger_metrics, Mapping) and ledger_metrics:
        return dict(ledger_metrics)
    raise ValueError("reconciliation metrics are missing")


def _authoritative_counts(
    ledger: Any,
    reconciliation: Any,
) -> dict[str, Any]:
    """Build Run History counts only from the committed ledger/reconciliation.

    The checkpoint run_row is a historical snapshot. For a finalized assessment
    scope, ledger counts and reconciliation outcome distributions are the
    authority; run_row[7]/run_row[8]/run_row[19] must not be used.
    """
    if ledger is None or reconciliation is None:
        raise ValueError("completion ledger and reconciliation are required")
    metrics = _metrics_for_counts(ledger, reconciliation)

    declared = int(
        getattr(ledger, "declared_unique_count", 0)
        or metrics.get("declared_unique_count")
        or 0
    )
    terminal = int(
        getattr(ledger, "terminal_assessed_count", 0)
        or metrics.get("terminal_assessed_count")
        or 0
    )
    detailed = int(
        getattr(ledger, "detailed_final_count", 0)
        or metrics.get("detailed_final_count")
        or 0
    )
    preserved = int(
        getattr(ledger, "preserved_count", 0)
        or metrics.get("preserved_count")
        or 0
    )
    newly = int(
        getattr(ledger, "newly_assessed_count", 0)
        or metrics.get("newly_assessed_count")
        or 0
    )

    if declared <= 0 or terminal <= 0 or detailed < 0:
        raise ValueError("authoritative counts are missing or invalid")
    if preserved + newly != terminal:
        raise ValueError(
            "ledger preserved/newly assessed counts do not sum to terminal assessments"
        )
    if declared != terminal:
        raise ValueError("ledger declared/terminal counts do not match")

    for key, expected in (
        ("terminal_assessed_count", terminal),
        ("detailed_final_count", detailed),
        ("preserved_count", preserved),
        ("newly_assessed_count", newly),
    ):
        value = metrics.get(key)
        if value is not None and int(value) != expected:
            raise ValueError(f"reconciliation {key} mismatch")

    outcomes = metrics.get("terminal_outcomes") or {}
    recommendations = metrics.get("recommendation_counts") or {}
    screening = metrics.get("screening_counts") or {}
    if not isinstance(outcomes, Mapping):
        raise ValueError("terminal_outcomes is not an object")
    if not isinstance(recommendations, Mapping):
        raise ValueError("recommendation_counts is not an object")
    if not isinstance(screening, Mapping):
        raise ValueError("screening_counts is not an object")

    terminal_sum = sum(int(value or 0) for value in outcomes.values())
    if terminal_sum != terminal:
        raise ValueError(
            "terminal outcome counts do not sum to terminal_assessed_count"
        )

    return {
        "jobs_discovered": declared,
        "jobs_evaluated": terminal,
        "good_potential": int(outcomes.get("SUITABLE", 0) or 0),
        "not_suitable": int(outcomes.get("NOT_SUITABLE", 0) or 0),
        "insufficient_information": int(
            outcomes.get("INSUFFICIENT_INFORMATION", 0) or 0
        ),
        "excluded_by_role_profile": int(screening.get("exclude", 0) or 0),
        "jobs_recommended": int(recommendations.get("recommended", 0) or 0),
        "detailed_final_count": detailed,
        "terminal_assessed_count": terminal,
        "preserved_count": preserved,
        "newly_assessed_count": newly,
        "metrics": metrics,
    }


def _build_run_summary(
    counts: Mapping[str, Any],
    tracker_summary: Mapping[str, Any],
    run_status: str,
) -> str:
    terminal = int(counts["terminal_assessed_count"])
    detailed = int(counts["detailed_final_count"])
    non_final = terminal - detailed
    appended = int(tracker_summary.get("appended") or 0)
    updated = int(tracker_summary.get("updated") or 0)
    non_final_text = (
        f" + {non_final} non-FINAL terminal" if non_final else ""
    )
    return (
        f"{int(counts['jobs_discovered'])} confirmed opportunities; "
        f"{terminal} terminal assessments ({detailed} detailed FINAL"
        f"{non_final_text}); "
        f"tracker: {appended} appended, {updated} updated; "
        f"status {run_status}"
    )


def _run_record(
    run_id: str,
    result: Mapping[str, Any],
    ledger: Any,
    reconciliation: Any,
    assessment_scope: bool,
) -> dict[str, Any]:
    counts = _authoritative_counts(ledger, reconciliation)
    row = list(result.get("run_row") or [])
    headers = RUN_V2_HEADERS if len(row) == len(RUN_V2_HEADERS) else RUN_HEADERS
    if len(row) != len(headers) or str(row[0]).strip() != run_id:
        raise ValueError("completed run checkpoint has no compatible Run History row")
    return {
        "run_id": run_id,
        "run_date": row[1],
        "run_status": "Completed",
        "candidate_profile_version": row[3],
        "sources_configured": row[4],
        "sources_successfully_searched": row[5],
        "sources_with_errors": row[6],
        "jobs_discovered": counts["jobs_discovered"],
        "jobs_evaluated": counts["jobs_evaluated"],
        "good_potential": counts["good_potential"],
        "not_suitable": counts["not_suitable"],
        "insufficient_information": counts["insufficient_information"],
        "excluded_by_role_profile": counts["excluded_by_role_profile"],
        "jobs_recommended": counts["jobs_recommended"],
        "run_summary": _build_run_summary(
            counts,
            {"appended": 0, "updated": 0},
            "Completed",
        ),
        "counts": {
            **counts["metrics"],
            "screening": counts["metrics"].get("screening_counts") or {},
            "recommendations": counts["metrics"].get("recommendation_counts") or {},
            "jobs_discovered": counts["jobs_discovered"],
            "jobs_evaluated": counts["jobs_evaluated"],
            "detailed_final_count": counts["detailed_final_count"],
            "terminal_assessed_count": counts["terminal_assessed_count"],
        },
        "detailed_final_count": counts["detailed_final_count"],
        "terminal_assessed_count": counts["terminal_assessed_count"],
        "preserved_count": counts["preserved_count"],
        "newly_assessed_count": counts["newly_assessed_count"],
        "assessment_scope": bool(assessment_scope),
        "assessment_complete": getattr(ledger, "status", None) == "COMPLETE",
        "workflow_complete": getattr(ledger, "status", None) == "COMPLETE",
        "workflow_status": "completed",
        "gmail_status": "Disabled",
        "errors_and_limitations": row[18] if len(row) > 18 else "",
    }


def _build_run_history_row(
    run_record: dict[str, Any],
    result: Mapping[str, Any],
    tracker_summary: Mapping[str, Any],
    history_variant: str,
    opportunity_count: int,
) -> list[Any]:
    run_record = dict(run_record)
    partial = bool(
        tracker_summary.get("ambiguous")
        or tracker_summary.get("errors")
        or tracker_summary.get("validation_errors")
    )
    if run_record.get("assessment_scope") and not run_record.get(
        "assessment_complete"
    ):
        run_status = "Partial"
    else:
        run_status = "Partial" if partial else "Completed"
    run_record["run_summary"] = _build_run_summary(
        dict(run_record.get("counts") or result.get("counts") or {}),
        tracker_summary,
        run_status,
    )
    counts = dict(run_record.get("counts") or result.get("counts") or {})
    finalized = jobquest_run.jobquest_sheets.finalize_run_record(
        run_record,
        dict(tracker_summary),
        opportunity_count,
        str(run_record.get("run_date") or ""),
        assessment_complete=bool(run_record.get("assessment_complete")),
    )
    if history_variant == "base":
        row = jobquest_run.jobquest_sheets.build_run_row(finalized)
        if len(row) != len(RUN_HEADERS):
            raise ValueError("base Run History row does not match the 20-column schema")
        return row
    if history_variant != "v2":
        raise ValueError("Run History worksheet has an unsupported schema")
    original_row = list(result.get("run_row") or [])
    coverage_summary = (
        str(original_row[22] or "")
        if len(original_row) == len(RUN_V2_HEADERS)
        else ""
    )
    return build_run_row_v2(
        finalized,
        counts=counts,
        coverage_summary=coverage_summary,
        google_sheets_status=str(
            finalized.get("google_sheets_status") or "OK"
        ),
        gmail_status="Disabled",
        errors_and_limitations=str(
            finalized.get("errors_and_limitations") or ""
        ),
        run_summary=str(finalized.get("run_summary") or ""),
    )


def _save_reporting_result(
    run_id: str,
    reporting: Mapping[str, Any],
) -> bool:
    connection = None
    try:
        connection, dependencies = jobquest_run.build_dependencies()
        repository = dependencies.run_checkpoint_repository
        assessment_repository = dependencies.assessment_repository
        if repository is None or assessment_repository is None:
            return False
        checkpoint = repository.get(run_id)
        ledger = assessment_repository.get_completion_ledger(run_id)
        reconciliation = assessment_repository.get_reconciliation(run_id)
        valid_checkpoint, failure = _complete_checkpoint(checkpoint, ledger, run_id)
        if failure or valid_checkpoint is None:
            return False
        stages = dict(valid_checkpoint.get("stages") or {})
        stages["reporting"] = "completed" if reporting.get("ok") else "pending"
        valid_checkpoint["stages"] = stages
        result = dict(valid_checkpoint.get("result") or {})
        result_stages = dict(result.get("stages") or {})
        result_stages["reporting"] = stages["reporting"]
        result["stages"] = result_stages
        valid_checkpoint["result"] = result
        valid_checkpoint["reporting"] = dict(reporting)
        metrics = getattr(reconciliation, "metrics", {})
        if not isinstance(metrics, Mapping):
            metrics = {}
        repository.put(
            run_id,
            valid_checkpoint,
            candidate_id=str(metrics.get("candidate_id") or "candidate"),
            policy_id=str(metrics.get("policy_id") or "policy"),
        )
        commit(connection)
        verified = repository.get(run_id)
        if not isinstance(verified, Mapping):
            return False
        saved = verified.get("reporting")
        return (
            isinstance(saved, Mapping)
            and saved.get("status") == reporting.get("status")
            and (verified.get("stages") or {}).get("reporting") == stages["reporting"]
        )
    except Exception:
        return False
    finally:
        if connection is not None:
            close(connection)


def sync_finalized_assessment(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Upsert Tracker rows and append Run History only after PG finalization."""

    run_id = str(payload.get("run_id") or "").strip()
    if not run_id or set(payload) != {"run_id"}:
        return _failure(
            run_id,
            "INVALID_REQUEST",
            "assessment.reporting_sync accepts run_id only.",
        )

    connection = None
    try:
        connection, dependencies = jobquest_run.build_dependencies()
        checkpoint_repository = dependencies.run_checkpoint_repository
        assessment_repository = dependencies.assessment_repository
        if checkpoint_repository is None or assessment_repository is None:
            return _failure(
                run_id,
                "PERSISTENCE_UNAVAILABLE",
                "PostgreSQL assessment/checkpoint repositories are unavailable.",
            )
        checkpoint = checkpoint_repository.get(run_id)
        ledger = assessment_repository.get_completion_ledger(run_id)
        checkpoint, failure = _complete_checkpoint(checkpoint, ledger, run_id)
        if failure is not None:
            return failure
        assert checkpoint is not None
        reconciliation = assessment_repository.get_reconciliation(run_id)
        if reconciliation is None or reconciliation.status != "COMPLETE":
            return _failure(
                run_id,
                "RECONCILIATION_NOT_COMPLETE",
                "Google Sheets synchronization requires a COMPLETE reconciliation record.",
            )
        saved_reporting = checkpoint.get("reporting")
        if (
            isinstance(saved_reporting, Mapping)
            and saved_reporting.get("ok") is True
            and saved_reporting.get("status") == "SYNCED"
            and (checkpoint.get("stages") or {}).get("reporting") == "completed"
        ):
            return {
                "ok": True,
                "run_id": run_id,
                "status": "ALREADY_SYNCED",
                "tracker": dict(saved_reporting.get("tracker") or {}),
                "run_history": "already_present",
            }
        result = checkpoint["result"]
        tracker_rows = result.get("tracker_rows")
        if not isinstance(tracker_rows, list):
            return _failure(
                run_id,
                "TRACKER_ROWS_MISSING",
                "Finalized checkpoint does not contain tracker rows for synchronization.",
            )
        try:
            run_record = _run_record(
                run_id,
                result,
                ledger,
                reconciliation,
                checkpoint.get("assessment_scope") is True,
            )
        except ValueError as exc:
            return _failure(
                run_id,
                "AUTHORITATIVE_COUNTS_UNAVAILABLE",
                str(exc),
            )
    except Exception as exc:
        return _failure(run_id, "PERSISTENCE_READ_FAILED", str(exc) or type(exc).__name__)
    finally:
        if connection is not None:
            close(connection)

    sync_result: dict[str, Any]
    try:
        tracker_writer, history_writer = jobquest_run._build_sheets_adapters(
            jobquest_run.jobquest_sheets.DEFAULT_SHEETS_CONFIG
        )
        existing = history_writer.get(run_id)
        if existing is not None:
            values = list(existing.get("values") or [])
            existing_status = str(values[2]).strip() if len(values) > 2 else ""
            headers = (
                RUN_V2_HEADERS
                if len(values) == len(RUN_V2_HEADERS)
                else RUN_HEADERS
            )
            sheets_index = headers.index("Google Sheets Status")
            if existing_status == "Completed" and len(values) > sheets_index and str(values[sheets_index]).strip() == "OK":
                sync_result = {
                    "ok": True,
                    "run_id": run_id,
                    "status": "SYNCED",
                    "tracker": {"already_present": True},
                    "run_history": "already_present",
                }
            else:
                sync_result = _failure(
                    run_id,
                    "RUN_HISTORY_CONFLICT",
                    "A non-success Run History row already exists for this run; append-only history was left unchanged.",
                )
        else:
            history_variant = history_writer._run_history_data()[1]
            tracker_status = tracker_writer.write(
                run_id,
                {"tracker_rows": tracker_rows},
            )
            tracker_summary = dict(getattr(tracker_writer, "last_summary", {}) or {})
            if tracker_status != "written" or tracker_summary.get("errors") or tracker_summary.get("ambiguous") or tracker_summary.get("validation_errors"):
                sync_result = _failure(
                    run_id,
                    "TRACKER_UPSERT_FAILED",
                    "Google Sheets Tracker upsert did not complete cleanly; Run History was not appended.",
                )
                if tracker_summary:
                    sync_result["tracker"] = tracker_summary
            else:
                run_row = _build_run_history_row(
                    run_record,
                    result,
                    tracker_summary,
                    history_variant,
                    len(tracker_rows),
                )
                history_status = history_writer.append(run_id, run_row)
                persisted_history = history_writer.get(run_id)
                values = list((persisted_history or {}).get("values") or [])
                history_ok = (
                    len(values) > RUN_HEADERS.index("Google Sheets Status")
                    and str(values[0]).strip() == run_id
                    and str(values[2]).strip() == "Completed"
                    and str(values[RUN_HEADERS.index("Google Sheets Status")]).strip() == "OK"
                )
                if not history_ok:
                    sync_result = _failure(
                        run_id,
                        "RUN_HISTORY_WRITE_FAILED",
                        "Tracker upsert completed, but Run History append/readback did not confirm a successful row.",
                    )
                    sync_result["tracker"] = tracker_summary
                else:
                    sync_result = {
                        "ok": True,
                        "run_id": run_id,
                        "status": "SYNCED",
                        "tracker": tracker_summary,
                        "run_history": "appended" if history_status == "appended" else "already_present",
                    }
    except Exception as exc:
        sync_result = _failure(
            run_id,
            "SHEETS_SYNC_FAILED",
            str(exc) or type(exc).__name__,
        )

    sync_result["completed_at"] = datetime.now(timezone.utc).isoformat()
    state_persisted = _save_reporting_result(run_id, sync_result)
    sync_result["reporting_state_persisted"] = state_persisted
    if not state_persisted:
        sync_result["reporting_state_error"] = (
            "Google Sheets outcome could not be recorded in the PostgreSQL checkpoint."
        )
    return sync_result


def _sheet_int(value: Any) -> int:
    try:
        return int(str(value).replace(",", "").strip() or 0)
    except (TypeError, ValueError):
        return 0


def repair_completed_run_history(run_id: str) -> dict[str, Any]:
    """Correct one completed Run History row in place without appending.

    This is a reporting-only repair. It reads the committed ledger/reconciliation
    and the existing Run History row, rebuilds the row from authoritative counts,
    updates that exact row, and reads it back. It does not write PostgreSQL or
    the Tracker and never appends a second Run History row.
    """
    connection = None
    try:
        connection, dependencies = jobquest_run.build_dependencies()
        checkpoint_repository = dependencies.run_checkpoint_repository
        assessment_repository = dependencies.assessment_repository
        if checkpoint_repository is None or assessment_repository is None:
            return _failure(
                run_id,
                "PERSISTENCE_UNAVAILABLE",
                "PostgreSQL assessment/checkpoint repositories are unavailable.",
            )
        checkpoint = checkpoint_repository.get(run_id)
        ledger = assessment_repository.get_completion_ledger(run_id)
        reconciliation = assessment_repository.get_reconciliation(run_id)
        checkpoint, failure = _complete_checkpoint(checkpoint, ledger, run_id)
        if failure is not None:
            return failure
        assert checkpoint is not None
        if reconciliation is None or reconciliation.status != "COMPLETE":
            return _failure(
                run_id,
                "RECONCILIATION_NOT_COMPLETE",
                "Run History repair requires a COMPLETE reconciliation record.",
            )
        result = checkpoint["result"]
        try:
            run_record = _run_record(
                run_id,
                result,
                ledger,
                reconciliation,
                checkpoint.get("assessment_scope") is True,
            )
        except ValueError as exc:
            return _failure(
                run_id,
                "AUTHORITATIVE_COUNTS_UNAVAILABLE",
                str(exc),
            )
    except Exception as exc:
        return _failure(run_id, "PERSISTENCE_READ_FAILED", str(exc) or type(exc).__name__)
    finally:
        if connection is not None:
            close(connection)

    try:
        _, history_writer = jobquest_run._build_sheets_adapters(
            jobquest_run.jobquest_sheets.DEFAULT_SHEETS_CONFIG
        )
        rows, variant = history_writer._run_history_data()
        headers = RUN_V2_HEADERS if variant == "v2" else RUN_HEADERS
        matches = [
            row_item
            for row_item in rows
            if str((row_item.get("values") or [""])[0]).strip() == run_id
        ]
        if len(matches) != 1:
            return _failure(
                run_id,
                "RUN_HISTORY_NOT_UNIQUE",
                f"expected exactly one Run History row, found {len(matches)}",
            )
        existing = matches[0]
        existing_values = list(existing.get("values") or [])
        if len(existing_values) < len(headers):
            return _failure(
                run_id,
                "RUN_HISTORY_ROW_MALFORMED",
                "existing Run History row is shorter than its header",
            )
        tracker_summary = {
            "appended": _sheet_int(existing_values[headers.index("New Opportunities")]),
            "updated": _sheet_int(
                existing_values[headers.index("Previously Known Opportunities")]
            ),
            "ambiguous": [],
            "errors": [],
            "validation_errors": [],
            "url_changes": [],
            "duplicates_in_run": 0,
        }
        if len(existing_values) > 1:
            run_record["run_date"] = existing_values[1]
        if len(existing_values) > 18:
            # Keep the existing limitation note rather than silently replacing
            # it with a regenerated value that may omit a real caveat.
            run_record["errors_and_limitations"] = existing_values[18]
        run_row = _build_run_history_row(
            run_record,
            result,
            tracker_summary,
            variant,
            len(existing_values),
        )
        # Sheets API reads/writes formatted values as strings for numeric
        # columns. Keep the repaired row text-identical to the existing row
        # so the write and readback use the same representation.
        run_row = [
            str(value) if isinstance(value, int) and not isinstance(value, bool) else value
            for value in run_row
        ]
        update_status = history_writer.update(run_id, run_row)
        if update_status not in {"updated", "already_present"}:
            return _failure(
                run_id,
                "RUN_HISTORY_UPDATE_FAILED",
                f"could not update the existing Run History row: {update_status}",
            )
        persisted = history_writer.get(run_id)
        persisted_values = list((persisted or {}).get("values") or [])
        if persisted_values != list(run_row):
            return _failure(
                run_id,
                "RUN_HISTORY_READBACK_MISMATCH",
                "updated Run History row does not read back exactly",
            )
        return {
            "ok": True,
            "run_id": run_id,
            "status": "SYNCED",
            "run_history": "updated",
            "tracker": {"already_present": True},
            "run_row": run_row,
            "run_history_values": persisted_values,
            "checkpoint_untouched": True,
        }
    except Exception as exc:
        return _failure(
            run_id,
            "SHEETS_SYNC_FAILED",
            str(exc) or type(exc).__name__,
        )
