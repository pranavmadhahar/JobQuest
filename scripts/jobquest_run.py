#!/usr/bin/env python3
"""Thin operational bridge from Hermes discovery to the JobQuest pipeline.

This runner intentionally does not discover jobs. It consumes the raw listings
and discovery metadata produced by the Hermes/plugin discovery flow, loads the
approved candidate/preferences YAML files, builds one shared PostgreSQL
dependency set, and invokes the existing :func:`scripts.pipeline.run_pipeline`.

The process is fail-closed:

* PostgreSQL is the only persistence mode accepted by this operational runner.
* Missing PostgreSQL configuration or a connection failure is a configuration
  error; JSON/in-memory repositories are never substituted.
* Missing LLM/evaluation handlers are a configuration error unless the request
  selects both built-in `"hermes_proxy"` handlers (which start and stop the
  local Hermes Nous proxy for the run), or an explicit offline-fixture mode
  is requested by the library caller for tests.
* Reporting adapters are only built when the request explicitly provides a
  Sheets configuration or injects them. Gmail remains disabled unless the
  request enables it and an authorized sender/state is available.

The JSON contract is documented in docs/jobquest-v1-runner.md.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import yaml

try:
    from . import jobquest_sheets
    from .gmail import GmailPilotState, load_gmail_state, save_gmail_state
    from .jobquest_db import (
        acquire_run_lock,
        DatabaseError,
        close,
        commit,
        connect,
        load_database_settings,
        release_run_lock,
        rollback,
    )
    from .opportunity_repository import (
        JsonOpportunityRepository,
        PostgresOpportunityRepository,
    )
    from .pipeline import (
        LLMHandler,
        PipelineDependencies,
        PipelineResult,
        _default_evaluation_handler,
        _default_l2_handler,
        run_pipeline,
    )
    from .postgres_ledger import PostgresLLMCallLedger
    from .reporting import RUN_V2_HEADERS, TRACKER_V2_HEADERS
    from .run_checkpoint import PostgresRunCheckpointRepository
except ImportError:  # direct script execution: python scripts/jobquest_run.py
    from scripts import jobquest_sheets
    from scripts.gmail import GmailPilotState, load_gmail_state, save_gmail_state
    from scripts.jobquest_db import (
        acquire_run_lock,
        DatabaseError,
        close,
        commit,
        connect,
        load_database_settings,
        release_run_lock,
        rollback,
    )
    from scripts.opportunity_repository import (
        JsonOpportunityRepository,
        PostgresOpportunityRepository,
    )
    from scripts.pipeline import (
        LLMHandler,
        PipelineDependencies,
        PipelineResult,
        _default_evaluation_handler,
        _default_l2_handler,
        run_pipeline,
    )
    from scripts.postgres_ledger import PostgresLLMCallLedger
    from scripts.reporting import RUN_V2_HEADERS, TRACKER_V2_HEADERS
    from scripts.run_checkpoint import PostgresRunCheckpointRepository


PROJECT_ROOT = Path(__file__).resolve().parents[1]
_ORIGINAL_RUN_PIPELINE = run_pipeline
REQUEST_SCHEMA_VERSION = 1

EXIT_COMPLETED = 0
EXIT_PARTIAL = 3
EXIT_FAILED = 4
EXIT_INVALID_REQUEST = 2
EXIT_CONFIGURATION_ERROR = 5
EXIT_INTERNAL_ERROR = 6

_STATUS_EXIT_CODES = {
    "Completed": EXIT_COMPLETED,
    "Partial": EXIT_PARTIAL,
    "Failed": EXIT_FAILED,
    "DryRun": EXIT_COMPLETED,
}

_TOP_LEVEL_FIELDS = {
    "schema_version",
    "run_id",
    "request_id",
    "candidate_path",
    "preferences_path",
    "manifest",
    "raw_listings",
    "jobs",
    "discovery",
    "reporting",
    "handlers",
    "l1_rules",
    "discovery_id",
    "research",
    "research_adapter",
    "verification_attempts",
    "verification_adapter",
    "optional_verification_opportunities",
}

_DISCOVERY_FIELDS = {
    "job_count",
    "summary",
    "pending_tasks",
    "failed_tasks",
    "blocked_tasks",
    "observations",
    "jobs",
    "discovery_id",
}

_REPORTING_FIELDS = {
    "sheets_config",
    "sheets_enabled",
    "gmail_state_path",
    "gmail_run_number",
    "gmail_enabled",
    "gmail_dry_run",
}

_HANDLER_FIELDS = {"l2", "evaluation"}


class RunnerError(Exception):
    """Base class for runner errors with a stable machine-readable code."""

    code = "RUNNER_ERROR"
    exit_code = EXIT_INTERNAL_ERROR


class InvalidRequestError(RunnerError):
    code = "INVALID_REQUEST"
    exit_code = EXIT_INVALID_REQUEST


class ConfigurationError(RunnerError):
    code = "CONFIGURATION_ERROR"
    exit_code = EXIT_CONFIGURATION_ERROR


class MissingHandlerError(ConfigurationError):
    code = "MISSING_HANDLER"


def _error_output(
    *,
    code: str,
    message: str,
    exit_code: int,
    request_id: str | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": REQUEST_SCHEMA_VERSION,
        "ok": False,
        "error": {
            "code": code,
            "message": message,
            "exit_code": exit_code,
        },
        **({"request_id": request_id} if request_id else {}),
    }


def _reject_duplicate_keys(pairs: Sequence[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _parse_json(text: str) -> Any:
    try:
        return json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise InvalidRequestError(
            f"request is not valid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}"
        ) from exc


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise InvalidRequestError(f"{label} must be a JSON object")
    return value


def _require_list(value: Any, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise InvalidRequestError(f"{label} must be an array")
    return value


def _require_string(value: Any, label: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise InvalidRequestError(f"{label} must be a string")
    stripped = value.strip()
    if not stripped and not allow_empty:
        raise InvalidRequestError(f"{label} must not be empty")
    return stripped


def _require_int(
    value: Any,
    label: str,
    *,
    minimum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidRequestError(f"{label} must be an integer")
    if minimum is not None and value < minimum:
        raise InvalidRequestError(f"{label} must be >= {minimum}")
    return value


def _require_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise InvalidRequestError(f"{label} must be a boolean")
    return value


def _resolve_path(value: str, label: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    try:
        resolved = path.resolve()
    except OSError as exc:
        raise ConfigurationError(f"cannot resolve {label}: {exc}") from exc
    if not resolved.is_file():
        raise ConfigurationError(f"{label} does not exist or is not a file: {resolved}")
    return resolved


def _load_yaml_mapping(path: Path, label: str) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigurationError(f"cannot read {label} {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"invalid YAML in {label} {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigurationError(f"{label} must contain a YAML mapping: {path}")
    if data.get("schema_version") != 1:
        raise ConfigurationError(
            f"{label} must declare schema_version: 1 (got {data.get('schema_version')!r})"
        )
    return data


def _is_blocked_task(item: Any) -> bool:
    if not isinstance(item, Mapping):
        return False
    status = str(item.get("status") or "").strip().casefold()
    if status == "blocked":
        return True
    error = item.get("error")
    if isinstance(error, Mapping):
        return str(error.get("category") or "").strip().casefold() == "blocked"
    return False


def _task_key(item: Any) -> str:
    if isinstance(item, Mapping):
        task_id = item.get("task_id")
        if task_id not in (None, ""):
            return f"task:{task_id}"
    return json.dumps(item, sort_keys=True, default=str, separators=(",", ":"))


def _merge_blocked_tasks(
    failed_tasks: Sequence[Any],
    blocked_tasks: Sequence[Any],
) -> list[Any]:
    merged: list[Any] = list(blocked_tasks)
    seen = {_task_key(item) for item in merged}
    for item in failed_tasks:
        if not _is_blocked_task(item):
            continue
        key = _task_key(item)
        if key not in seen:
            merged.append(item)
            seen.add(key)
    return merged


def _raw_opportunity_ids(
    raw_listings: Sequence[Mapping[str, Any]],
) -> set[str]:
    ids: set[str] = set()
    for item in raw_listings:
        if not isinstance(item, Mapping):
            continue
        # Evidence is correlated by the opportunity ID that the pipeline will
        # actually use. A raw listing may carry a linked ID for an existing
        # opportunity (rerun/recovery); a bare opportunity_id on a new listing
        # is not authoritative because the pipeline generates its own ID.
        value = str(item.get("linked_opportunity_id") or "").strip()
        if value:
            ids.add(value)
    return ids


def _validate_attempt(
    item: Any,
    *,
    index: int,
) -> Mapping[str, Any]:
    label = f"verification_attempts[{index}]"
    if not isinstance(item, Mapping):
        raise InvalidRequestError(f"{label} must be an object")
    dimension = str(item.get("dimension") or "").strip()
    if not dimension:
        raise InvalidRequestError(f"{label}.dimension must not be empty")
    if "attempted" not in item or not isinstance(item.get("attempted"), bool):
        raise InvalidRequestError(f"{label}.attempted must be a boolean")
    outcome = str(item.get("outcome") or "").strip()
    if not outcome:
        raise InvalidRequestError(f"{label}.outcome must not be empty")
    if "http_status" in item and item.get("http_status") is not None:
        if isinstance(item.get("http_status"), bool) or not isinstance(
            item.get("http_status"), int
        ):
            raise InvalidRequestError(f"{label}.http_status must be an integer or null")
    for key in ("blocked_reason", "error_category"):
        if key in item and not isinstance(item[key], str):
            raise InvalidRequestError(f"{label}.{key} must be a string")
    if "evidence" in item and not isinstance(item.get("evidence"), Mapping):
        raise InvalidRequestError(f"{label}.evidence must be an object")
    return dict(item)


def _validate_evidence_inputs(
    request: Mapping[str, Any],
    raw_listings: Sequence[Mapping[str, Any]],
) -> tuple[
    Mapping[str, Mapping[str, Any]],
    Mapping[str, Sequence[Mapping[str, Any]]],
    set[str],
]:
    research = request.get("research") or {}
    verification = request.get("verification_attempts") or {}
    optional = request.get("optional_verification_opportunities")

    if not isinstance(research, Mapping):
        raise InvalidRequestError("research must be an object keyed by opportunity_id")
    if not isinstance(verification, Mapping):
        raise InvalidRequestError(
            "verification_attempts must be an object keyed by opportunity_id"
        )
    if optional is not None and not isinstance(optional, list):
        raise InvalidRequestError(
            "optional_verification_opportunities must be an array"
        )

    raw_ids = _raw_opportunity_ids(raw_listings)
    if not raw_ids and (research or verification or optional):
        raise InvalidRequestError(
            "research/verification evidence requires raw listings with "
            "linked_opportunity_id values for an existing opportunity"
        )

    validated_research: dict[str, Mapping[str, Any]] = {}
    for opportunity_id, record in research.items():
        if not isinstance(opportunity_id, str) or not opportunity_id.strip():
            raise InvalidRequestError("research keys must be non-empty opportunity_id strings")
        if opportunity_id not in raw_ids:
            raise InvalidRequestError(
                f"research references unknown opportunity_id: {opportunity_id}"
            )
        if not isinstance(record, Mapping):
            raise InvalidRequestError(
                f"research[{opportunity_id}] must be an object"
            )
        if not record:
            raise InvalidRequestError(
                f"research[{opportunity_id}] must not be empty"
            )
        validated_research[opportunity_id] = dict(record)

    validated_verification: dict[str, list[Mapping[str, Any]]] = {}
    for opportunity_id, attempts in verification.items():
        if not isinstance(opportunity_id, str) or not opportunity_id.strip():
            raise InvalidRequestError(
                "verification_attempts keys must be non-empty opportunity_id strings"
            )
        if opportunity_id not in raw_ids:
            raise InvalidRequestError(
                f"verification_attempts references unknown opportunity_id: {opportunity_id}"
            )
        if not isinstance(attempts, list):
            raise InvalidRequestError(
                f"verification_attempts[{opportunity_id}] must be an array"
            )
        validated_verification[opportunity_id] = [
            _validate_attempt(item, index=index)
            for index, item in enumerate(attempts)
        ]

    validated_optional: set[str] = set()
    if optional is not None:
        for index, opportunity_id in enumerate(optional):
            if not isinstance(opportunity_id, str) or not opportunity_id.strip():
                raise InvalidRequestError(
                    f"optional_verification_opportunities[{index}] must be a non-empty string"
                )
            if opportunity_id not in raw_ids:
                raise InvalidRequestError(
                    f"optional_verification_opportunities references unknown opportunity_id: {opportunity_id}"
                )
            validated_optional.add(opportunity_id)

    return validated_research, validated_verification, validated_optional


def _normalize_request(request: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize a runner request without executing anything."""

    unknown = set(request) - _TOP_LEVEL_FIELDS
    if unknown:
        raise InvalidRequestError(
            "unknown request field(s): " + ", ".join(sorted(unknown))
        )

    schema_version = request.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != REQUEST_SCHEMA_VERSION:
        raise InvalidRequestError(
            f"schema_version must be {REQUEST_SCHEMA_VERSION}"
        )

    request_id = request.get("request_id")
    if request_id is not None:
        request_id = _require_string(request_id, "request_id")
        if len(request_id) > 128:
            raise InvalidRequestError("request_id must be at most 128 characters")

    run_id = _require_string(request.get("run_id"), "run_id")
    if len(run_id) > 128:
        raise InvalidRequestError("run_id must be at most 128 characters")

    candidate_path_value = _require_string(
        request.get("candidate_path", "config/local/candidate.yaml"),
        "candidate_path",
    )
    preferences_path_value = _require_string(
        request.get("preferences_path", "config/local/preferences.yaml"),
        "preferences_path",
    )
    manifest_value = _require_string(
        request.get("manifest", "references/manifest.yaml"),
        "manifest",
    )

    raw_listings = request.get("raw_listings")
    jobs_alias = request.get("jobs")
    discovery = request.get("discovery")
    discovery_jobs: Any = None
    if discovery is not None:
        discovery = _require_mapping(discovery, "discovery")
        unknown_discovery = set(discovery) - _DISCOVERY_FIELDS
        if unknown_discovery:
            raise InvalidRequestError(
                "unknown discovery field(s): "
                + ", ".join(sorted(unknown_discovery))
            )
        discovery_jobs = discovery.get("jobs")

    if raw_listings is None and jobs_alias is None and discovery_jobs is None:
        raise InvalidRequestError("raw_listings (or jobs) is required")
    if raw_listings is None:
        raw_listings = jobs_alias if jobs_alias is not None else discovery_jobs
    if raw_listings is None:
        raw_listings = discovery_jobs

    raw_listings = _require_list(raw_listings, "raw_listings")
    if not raw_listings:
        raise InvalidRequestError("raw_listings must contain at least one listing")
    for index, raw in enumerate(raw_listings):
        _require_mapping(raw, f"raw_listings[{index}]")

    if jobs_alias is not None and raw_listings is not jobs_alias:
        # Both aliases were supplied. Require them to agree; this avoids
        # silently choosing one discovery payload over another.
        if json.dumps(jobs_alias, sort_keys=True) != json.dumps(
            raw_listings, sort_keys=True
        ):
            raise InvalidRequestError(
                "raw_listings and jobs must contain the same listings when both are supplied"
            )

    if discovery is not None and discovery_jobs is not None:
        if json.dumps(discovery_jobs, sort_keys=True) != json.dumps(
            raw_listings, sort_keys=True
        ):
            raise InvalidRequestError(
                "discovery.jobs must contain the same listings as raw_listings when both are supplied"
            )

    metadata: dict[str, Any] = {
        key: value
        for key, value in dict(discovery or {}).items()
        if key != "jobs"
    }
    metadata.setdefault("summary", {})
    if not isinstance(metadata["summary"], Mapping):
        raise InvalidRequestError("discovery.summary must be an object")
    for key in ("pending_tasks", "failed_tasks", "blocked_tasks", "observations"):
        if key not in metadata:
            metadata[key] = []
        elif not isinstance(metadata[key], list):
            raise InvalidRequestError(f"discovery.{key} must be an array")

    actual_count = len(raw_listings)
    summary_job_count = metadata["summary"].get("job_count")
    if summary_job_count is not None:
        summary_job_count = _require_int(
            summary_job_count,
            "discovery.summary.job_count",
            minimum=0,
        )
        if summary_job_count != actual_count:
            raise InvalidRequestError(
                "discovery.summary.job_count does not match the number of raw listings"
            )
    job_count = metadata.get("job_count", actual_count)
    job_count = _require_int(job_count, "discovery.job_count", minimum=0)
    if job_count != actual_count:
        raise InvalidRequestError(
            "discovery.job_count does not match the number of raw listings"
        )
    metadata["job_count"] = actual_count

    metadata["blocked_tasks"] = _merge_blocked_tasks(
        metadata["failed_tasks"],
        metadata["blocked_tasks"],
    )

    top_discovery_id = request.get("discovery_id")
    if top_discovery_id is not None:
        top_discovery_id = _require_string(
            top_discovery_id,
            "discovery_id",
        )
        if len(top_discovery_id) > 128:
            raise InvalidRequestError("discovery_id must be at most 128 characters")
    metadata_discovery_id = metadata.get("discovery_id")
    if metadata_discovery_id is not None:
        metadata_discovery_id = _require_string(
            metadata_discovery_id,
            "discovery.discovery_id",
        )
        if len(metadata_discovery_id) > 128:
            raise InvalidRequestError(
                "discovery.discovery_id must be at most 128 characters"
            )
    if (
        top_discovery_id is not None
        and metadata_discovery_id is not None
        and top_discovery_id != metadata_discovery_id
    ):
        raise InvalidRequestError(
            "discovery_id and discovery.discovery_id must be identical"
        )
    effective_discovery_id = top_discovery_id or metadata_discovery_id
    if effective_discovery_id is not None and effective_discovery_id != run_id:
        raise InvalidRequestError(
            "discovery_id must equal run_id; provide one explicit correlation identifier"
        )
    metadata["discovery_id"] = effective_discovery_id
    metadata["run_id"] = run_id
    metadata["correlation"] = "discovery_id" if effective_discovery_id else "run_id"

    reporting = request.get("reporting") or {}
    reporting = _require_mapping(reporting, "reporting")
    unknown_reporting = set(reporting) - _REPORTING_FIELDS
    if unknown_reporting:
        raise InvalidRequestError(
            "unknown reporting field(s): " + ", ".join(sorted(unknown_reporting))
        )
    for key in ("sheets_config", "gmail_state_path"):
        if key in reporting and not isinstance(reporting[key], str):
            raise InvalidRequestError(f"reporting.{key} must be a string")
    if "sheets_enabled" in reporting:
        reporting["sheets_enabled"] = _require_bool(
            reporting["sheets_enabled"], "reporting.sheets_enabled"
        )
    if "gmail_enabled" in reporting:
        reporting["gmail_enabled"] = _require_bool(
            reporting["gmail_enabled"], "reporting.gmail_enabled"
        )
    if "gmail_dry_run" in reporting:
        reporting["gmail_dry_run"] = _require_bool(
            reporting["gmail_dry_run"], "reporting.gmail_dry_run"
        )
    if "gmail_run_number" in reporting:
        reporting["gmail_run_number"] = _require_int(
            reporting["gmail_run_number"],
            "reporting.gmail_run_number",
            minimum=1,
        )
    if reporting.get("gmail_enabled") and not reporting.get("gmail_state_path"):
        raise InvalidRequestError(
            "reporting.gmail_enabled requires reporting.gmail_state_path"
        )

    handlers = request.get("handlers") or {}
    handlers = _require_mapping(handlers, "handlers")
    unknown_handlers = set(handlers) - _HANDLER_FIELDS
    if unknown_handlers:
        raise InvalidRequestError(
            "unknown handlers field(s): " + ", ".join(sorted(unknown_handlers))
        )
    for key, value in handlers.items():
        if not isinstance(value, str):
            raise InvalidRequestError(f"handlers.{key} must be a string")
    if handlers and not {"l2", "evaluation"}.issubset(handlers):
        raise InvalidRequestError("handlers.l2 and handlers.evaluation are required together")

    l1_rules = request.get("l1_rules")
    if l1_rules is not None:
        l1_rules = _require_list(l1_rules, "l1_rules")
        for index, rule in enumerate(l1_rules):
            _require_mapping(rule, f"l1_rules[{index}]")

    candidate_path = _resolve_path(candidate_path_value, "candidate_path")
    preferences_path = _resolve_path(preferences_path_value, "preferences_path")
    manifest = _resolve_path(manifest_value, "manifest")
    candidate_profile = _load_yaml_mapping(candidate_path, "candidate profile")
    preferences = _load_yaml_mapping(preferences_path, "preferences")
    research, verification_attempts, optional_verification = (
        _validate_evidence_inputs(request, raw_listings)
    )

    return {
        "run_id": run_id,
        "request_id": request_id,
        "candidate_path": candidate_path,
        "preferences_path": preferences_path,
        "manifest": manifest,
        "candidate": candidate_profile,
        "preferences": preferences,
        "raw_listings": raw_listings,
        "discovery": metadata,
        "discovery_id": metadata["discovery_id"],
        "research": research,
        "research_adapter": request.get("research_adapter"),
        "verification_attempts": verification_attempts,
        "verification_adapter": request.get("verification_adapter"),
        "optional_verification_opportunities": optional_verification,
        "reporting": dict(reporting),
        "handlers": dict(handlers),
        "l1_rules": l1_rules,
    }


def build_proxy_handler_context(
    *,
    config: Any,
    manifest: str | Path,
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
) -> Any:
    """Build the Hermes proxy handler context with shared resume evidence.

    The shared loader is called once per run. If resume access fails, the
    context carries an explicit UNAVAILABLE status so the evaluation prompt can
    distinguish that from profile-only evidence.
    """

    from scripts.llm_adapters import HermesProxyHandlerContext
    from scripts.resume_access import discovery_resume_context

    return HermesProxyHandlerContext(
        config=config,
        manifest=manifest,
        candidate=candidate,
        preferences=preferences,
        resume_evidence=discovery_resume_context(candidate),
    )


def build_dependencies(
    *,
    settings: Any | None = None,
    connection_factory: Callable[[Any], Any] | None = None,
    sheets_writer: Any | None = None,
    run_history_writer: Any | None = None,
    gmail_state_path: str | Path | None = None,
    gmail_sender: Any | None = None,
    gmail_read_back: Callable[[str], Mapping[str, Any] | None] | None = None,
    gmail_run_number: int = 0,
    gmail_dry_run: bool = False,
) -> tuple[Any, PipelineDependencies]:
    """Build one PostgreSQL connection and its shared repositories/ledger."""

    settings = settings or load_database_settings()
    factory = connection_factory or connect
    connection = factory(settings)
    if connection is None:
        raise ConfigurationError("PostgreSQL connection factory returned no connection")
    try:
        dependencies = PipelineDependencies(
            opportunity_repository=PostgresOpportunityRepository(connection),
            run_checkpoint_repository=PostgresRunCheckpointRepository(connection),
            ledger=PostgresLLMCallLedger(connection),
            connection=connection,
            owns_connection=True,
            sheets_writer=sheets_writer,
            run_history_writer=run_history_writer,
            gmail_state_path=str(gmail_state_path) if gmail_state_path else None,
            gmail_sender=gmail_sender,
            gmail_read_back=gmail_read_back,
            gmail_run_number=gmail_run_number,
            gmail_dry_run=gmail_dry_run,
        )
        return connection, dependencies
    except Exception:
        close(connection)
        raise


def load_hermes_proxy_config():
    """Load proxy settings lazily so importing the runner stays light."""
    from scripts.llm_hermes import load_hermes_proxy_config as _load

    return _load()


def managed_hermes_proxy(base_url: str):
    """Manage the local proxy lazily so importing the runner stays light."""
    from scripts.llm_hermes import managed_hermes_proxy as _managed

    return _managed(base_url)


def _header_variant(
    service,
    spreadsheet_id: str,
    sheet: str,
    *,
    base_headers: list[str],
    v2_headers: list[str],
    data_range: str,
) -> str:
    """Return "base" or "v2" for an existing sheet header row."""
    values = jobquest_sheets.read_values(
        service,
        spreadsheet_id,
        sheet,
        data_range,
    )
    if not values:
        raise RuntimeError(f"sheet {sheet!r} is empty; expected a header row")
    actual = [str(value) if value is not None else "" for value in values[0]]
    while actual and actual[-1] == "":
        actual.pop()
    if actual == v2_headers:
        return "v2"
    if actual == base_headers:
        return "base"
    raise RuntimeError(
        f"header mismatch in {sheet!r}; expected base "
        f"{len(base_headers)} columns or v2 {len(v2_headers)} columns"
    )


class _SheetsTrackerWriter:
    """Adapter from PipelineResult tracker rows to the existing Sheets upsert."""

    def __init__(self, service: Any, spreadsheet_id: str, tracker_sheet: str) -> None:
        self._service = service
        self._spreadsheet_id = spreadsheet_id
        self._tracker_sheet = tracker_sheet

    @staticmethod
    def _row_to_opportunity(row: Any) -> dict[str, Any] | None:
        if isinstance(row, Mapping):
            return dict(row)
        values = list(row)
        if len(values) == len(TRACKER_V2_HEADERS):
            return {
                "opportunity_id": values[0],
                "job_id": values[0],
                "job_title": values[1],
                "company": values[2],
                "location": values[3],
                "work_mode": values[4],
                "employment_type": values[5],
                "experience_required": values[6],
                "key_skills": values[7],
                "salary": values[8],
                "job_sources": values[9],
                "canonical_url": values[10],
                "job_url": values[10],
                "url_verification_status": values[11],
                "first_seen_at": values[12],
                "date_discovered": values[12],
                "suitability": values[13],
                "confidence": values[14],
                "experience_assessment": values[15],
                "match_explanation": values[16],
                "key_gaps": values[17],
                "company_research": values[18],
                "research_sources": values[19],
                "screening_outcome": values[23],
                "screening_note": values[24],
                "technical_alignment": values[25],
                "experience_eligibility": values[26],
                "overall_suitability": values[27],
                "experience_flexibility": values[28],
                "recommendation": values[29],
                "employer_attribution": values[30],
                "evaluation_status": values[31],
            }
        if len(values) == len(jobquest_sheets.TRACKER_HEADERS):
            return {
                "opportunity_id": values[0],
                "job_id": values[0],
                "job_title": values[1],
                "company": values[2],
                "location": values[3],
                "work_mode": values[4],
                "employment_type": values[5],
                "experience_required": values[6],
                "key_skills": values[7],
                "salary": values[8],
                "job_sources": values[9],
                "canonical_url": values[10],
                "job_url": values[10],
                "url_verification_status": values[11],
                "first_seen_at": values[12],
                "date_discovered": values[12],
                "suitability": values[13],
                "confidence": values[14],
                "experience_assessment": values[15],
                "match_explanation": values[16],
                "key_gaps": values[17],
                "company_research": values[18],
                "research_sources": values[19],
                "application_status": values[20],
                "notes": values[21],
            }
        return None

    def _tracker_variant(self) -> str:
        return _header_variant(
            self._service,
            self._spreadsheet_id,
            self._tracker_sheet,
            base_headers=jobquest_sheets.TRACKER_HEADERS,
            v2_headers=TRACKER_V2_HEADERS,
            data_range="A1:AF",
        )

    def write(self, run_id: str, result: Mapping[str, Any]) -> str:
        rows = result.get("tracker_rows") or []
        opportunities: list[dict[str, Any]] = []
        for row in rows:
            opportunity = self._row_to_opportunity(row)
            if opportunity is None:
                return "uncertain"
            opportunities.append(opportunity)

        try:
            variant = self._tracker_variant()
        except Exception:
            return "uncertain"

        try:
            if variant == "v2":
                summary = jobquest_sheets.upsert_opportunities_v2(
                    self._service,
                    self._spreadsheet_id,
                    self._tracker_sheet,
                    opportunities,
                )
            else:
                summary = jobquest_sheets.upsert_opportunities(
                    self._service,
                    self._spreadsheet_id,
                    self._tracker_sheet,
                    opportunities,
                )
        except Exception:
            return "uncertain"
        if (
            summary.get("errors")
            or summary.get("ambiguous")
            or summary.get("validation_errors")
        ):
            return "uncertain"
        return "written"


class _SheetsRunHistoryWriter:
    """Adapter for the append-only Run History worksheet."""

    def __init__(self, service: Any, spreadsheet_id: str, run_sheet: str) -> None:
        self._service = service
        self._spreadsheet_id = spreadsheet_id
        self._run_sheet = run_sheet

    def _run_history_data(self) -> tuple[list[dict[str, Any]], str]:
        variant = _header_variant(
            self._service,
            self._spreadsheet_id,
            self._run_sheet,
            base_headers=jobquest_sheets.RUN_HEADERS,
            v2_headers=RUN_V2_HEADERS,
            data_range="A1:X",
        )
        headers = (
            jobquest_sheets.RUN_HEADERS
            if variant == "base"
            else RUN_V2_HEADERS
        )
        range_name = "A1:T" if variant == "base" else "A1:X"
        rows = jobquest_sheets.read_sheet_rows(
            self._service,
            self._spreadsheet_id,
            self._run_sheet,
            headers,
            range_name,
        )
        return rows, variant

    def get(self, run_id: str) -> Any | None:
        rows, _ = self._run_history_data()
        for row in rows:
            values = row.get("values") or []
            if values and str(values[0]).strip() == run_id:
                return row
        return None

    def append(self, run_id: str, run_row: Sequence[Any]) -> str:
        try:
            rows, variant = self._run_history_data()
        except Exception:
            return "uncertain"

        for row in rows:
            values = row.get("values") or []
            if values and str(values[0]).strip() == run_id:
                return "existing"

        if variant == "base":
            expected = len(jobquest_sheets.RUN_HEADERS)
            row = list(run_row)
            if len(row) < expected:
                return "uncertain"
            row = row[:expected]
            range_name = "A1:T"
        else:
            expected = len(RUN_V2_HEADERS)
            row = list(run_row)
            if len(row) < expected:
                return "uncertain"
            row = row[:expected]
            range_name = "A1:X"

        try:
            jobquest_sheets.append_values(
                self._service,
                self._spreadsheet_id,
                self._run_sheet,
                range_name,
                [row],
            )
        except Exception:
            return "uncertain"
        return "appended"


def _build_sheets_adapters(
    sheets_config: str | Path,
    *,
    service: Any | None = None,
) -> tuple[_SheetsTrackerWriter, _SheetsRunHistoryWriter]:
    try:
        spreadsheet_id, tracker_sheet, run_sheet = jobquest_sheets.load_config(
            sheets_config
        )
    except Exception as exc:
        raise ConfigurationError(f"Google Sheets configuration is unavailable: {exc}") from exc

    if service is None:
        try:
            service = jobquest_sheets.get_service()
        except Exception as exc:
            raise ConfigurationError(
                f"Google Sheets service is unavailable: {exc}"
            ) from exc
    return (
        _SheetsTrackerWriter(service, spreadsheet_id, tracker_sheet),
        _SheetsRunHistoryWriter(service, spreadsheet_id, run_sheet),
    )


def _resolve_handler(
    spec: str | None,
    label: str,
    *,
    allow_offline: bool,
) -> LLMHandler | None:
    if spec is None:
        return None
    if spec == "default":
        if not allow_offline:
            raise MissingHandlerError(
                f"handlers.{label}=default requires explicit offline-handler allowance"
            )
        return (
            _default_l2_handler
            if label == "l2"
            else _default_evaluation_handler
        )  # type: ignore[return-value]
    if ":" not in spec:
        raise InvalidRequestError(
            f"handlers.{label} must be a 'module:attribute' spec or 'default'"
        )
    module_name, attribute = spec.split(":", 1)
    try:
        module = importlib.import_module(module_name)
        handler = getattr(module, attribute)
    except Exception as exc:
        raise ConfigurationError(
            f"cannot resolve handlers.{label} from {spec!r}: {exc}"
        ) from exc
    if not callable(handler):
        raise ConfigurationError(f"handlers.{label} is not callable: {spec!r}")
    return handler


def _resolve_adapter(
    spec: str,
    label: str,
) -> Callable[..., Any]:
    if not isinstance(spec, str) or ":" not in spec:
        raise InvalidRequestError(
            f"{label} must be a 'module:attribute' spec"
        )
    module_name, attribute = spec.split(":", 1)
    try:
        module = importlib.import_module(module_name)
        adapter = getattr(module, attribute)
    except Exception as exc:
        raise ConfigurationError(
            f"cannot resolve {label} from {spec!r}: {exc}"
        ) from exc
    if not callable(adapter):
        raise ConfigurationError(f"{label} is not callable: {spec!r}")
    return adapter


def _build_project_gmail_adapters() -> tuple[Any, Callable[..., Mapping[str, Any] | None]]:
    """Build the project-owned Gmail sender/read-back pair, or fail closed."""

    from scripts.gmail_api import build_gmail_sender, load_gmail_config

    config = load_gmail_config()
    sender = build_gmail_sender(config)
    return sender, sender.read_back


def _build_reporting(
    normalized: Mapping[str, Any],
    *,
    sheets_writer: Any | None,
    run_history_writer: Any | None,
    gmail_sender: Any | None,
    gmail_read_back: Callable[[str], Mapping[str, Any] | None] | None,
    gmail_state_path: str | Path | None = None,
    gmail_run_number: int = 0,
    gmail_dry_run: bool = False,
) -> tuple[Any | None, Any | None, str | Path | None, Any | None, Callable | None, int]:
    reporting = dict(normalized["reporting"])

    if sheets_writer is not None and run_history_writer is not None:
        sheets_adapter = sheets_writer
        history_adapter = run_history_writer
    else:
        sheets_adapter = None
        history_adapter = None
        sheets_enabled = reporting.get("sheets_enabled")
        if sheets_enabled is None:
            sheets_enabled = "sheets_config" in reporting
        if sheets_enabled:
            config_value = reporting.get("sheets_config")
            if not config_value:
                raise ConfigurationError(
                    "reporting.sheets_config is required when Sheets reporting is enabled"
                )
            sheets_adapter, history_adapter = _build_sheets_adapters(config_value)

    if gmail_dry_run:
        state_path = reporting.get("gmail_state_path") or gmail_state_path
        run_number = int(
            reporting.get("gmail_run_number") or gmail_run_number or 0
        )
        if not state_path:
            raise ConfigurationError(
                "Gmail dry run requires reporting.gmail_state_path"
            )
        if run_number <= 0:
            raise ConfigurationError(
                "Gmail dry run requires a positive gmail_run_number"
            )
        if not Path(state_path).exists():
            raise ConfigurationError(
                f"Gmail state is unavailable at {state_path}; refusing to "
                "dry-run Gmail without a state file"
            )
        # Dry-run must not require a sender or read-back adapter and must not
        # activate sending. The pipeline builds/validates the report only.
        return (
            sheets_adapter,
            history_adapter,
            state_path,
            None,
            None,
            run_number,
        )

    gmail_keys = {
        "gmail_enabled",
        "gmail_state_path",
        "gmail_run_number",
    }
    if gmail_keys & reporting.keys():
        # The request is the source of truth for Gmail enablement. A path alone
        # does not activate Gmail; it must be explicitly enabled and authorized.
        gmail_enabled = bool(reporting.get("gmail_enabled", False))
        state_path = reporting.get("gmail_state_path") if gmail_enabled else None
        run_number = int(reporting.get("gmail_run_number", 0) or 0) if gmail_enabled else 0
    else:
        # Library callers may inject an authorized Gmail path explicitly, but a
        # path alone is not enablement and a missing sender is a configuration
        # error.  The reporting request remains the source of truth when it
        # contains any Gmail key.
        if gmail_state_path is not None and gmail_sender is None:
            raise ConfigurationError(
                "Gmail requires an authorized sender when a state path is supplied"
            )
        gmail_enabled = bool(gmail_state_path)
        state_path = gmail_state_path if gmail_enabled else None
        run_number = gmail_run_number if gmail_enabled else 0

    if gmail_enabled:
        if not state_path:
            raise ConfigurationError(
                "reporting.gmail_enabled requires reporting.gmail_state_path"
            )
        if run_number <= 0:
            raise ConfigurationError(
                "reporting.gmail_enabled requires a positive gmail_run_number"
            )
        state_file = Path(state_path)
        if not state_file.exists():
            raise ConfigurationError(
                f"Gmail state is unavailable at {state_file}; refusing to "
                "enable Gmail without a state file"
            )
        try:
            state = load_gmail_state(state_path)
        except Exception as exc:
            raise ConfigurationError(f"Gmail state is unavailable: {exc}") from exc
        if state.enabled and (gmail_sender is None or gmail_read_back is None):
            # Wire the project-owned sender and its mandatory read-back adapter
            # from the separate Gmail client/token files.  No global or Sheets
            # credential fallback is used; missing config fails closed.
            try:
                configured_sender, configured_read_back = (
                    _build_project_gmail_adapters()
                )
            except Exception as exc:
                raise ConfigurationError(
                    "Gmail sender/read-back configuration is unavailable: "
                    f"{exc}"
                ) from exc
            gmail_sender = gmail_sender or configured_sender
            gmail_read_back = gmail_read_back or configured_read_back
        if state.enabled and gmail_sender is None:
            raise ConfigurationError(
                "Gmail is enabled but no authorized Gmail sender is configured"
            )
        if state.enabled and gmail_read_back is None:
            raise ConfigurationError(
                "Gmail is enabled but no Gmail read-back adapter is configured; "
                "uncertain sends cannot be reconciled"
            )
        return (
            sheets_adapter,
            history_adapter,
            state_path,
            gmail_sender,
            gmail_read_back,
            run_number,
        )

    # Preserve the approved disabled-by-default behaviour: an existing enabled
    # state is not activated merely because a path was supplied.
    return (
        sheets_adapter,
        history_adapter,
        None,
        None,
        gmail_read_back,
        0,
    )


class RunnerCleanupError(RuntimeError):
    """Raised when managed proxy cleanup fails during a runner request."""

    def __init__(
        self,
        original: BaseException | None,
        cleanup: BaseException,
        request_id: str | None = None,
    ) -> None:
        self.original = original
        self.cleanup = cleanup
        self.request_id = request_id
        super().__init__(f"Hermes proxy cleanup failed: {cleanup}")


def run_request(
    request: Mapping[str, Any],
    *,
    dependencies: PipelineDependencies | None = None,
    connection: Any | None = None,
    l2_handler: LLMHandler | None = None,
    evaluation_handler: LLMHandler | None = None,
    l2_correction_handler: LLMHandler | None = None,
    sheets_writer: Any | None = None,
    run_history_writer: Any | None = None,
    gmail_state_path: str | Path | None = None,
    gmail_sender: Any | None = None,
    gmail_read_back: Callable[[str], Mapping[str, Any] | None] | None = None,
    gmail_run_number: int = 0,
    gmail_dry_run: bool = False,
    pipeline_runner: Callable[..., PipelineResult | Mapping[str, Any]] | None = None,
    allow_offline_handlers: bool = False,
) -> tuple[dict[str, Any], int]:
    """Run a JobQuest request, surfacing proxy-cleanup failures.

    The implementation owns the managed proxy lifecycle. If cleanup fails
    after a pipeline failure, the original pipeline exception is preserved as
    ``RunnerCleanupError.original`` and both failures are reported.
    """

    try:
        return _run_request_body(
            request,
            dependencies=dependencies,
            connection=connection,
            l2_handler=l2_handler,
            evaluation_handler=evaluation_handler,
            l2_correction_handler=l2_correction_handler,
            sheets_writer=sheets_writer,
            run_history_writer=run_history_writer,
            gmail_state_path=gmail_state_path,
            gmail_sender=gmail_sender,
            gmail_read_back=gmail_read_back,
            gmail_run_number=gmail_run_number,
            gmail_dry_run=gmail_dry_run,
            pipeline_runner=pipeline_runner,
            allow_offline_handlers=allow_offline_handlers,
        )
    except RunnerCleanupError as exc:
        original = exc.original
        from scripts.llm_hermes import HermesProxyError

        if isinstance(original, RunnerError):
            message = f"{original}; Hermes proxy cleanup failed: {exc.cleanup}"
            code = original.code
            exit_code = original.exit_code
        elif isinstance(original, HermesProxyError):
            message = f"{original}; Hermes proxy cleanup failed: {exc.cleanup}"
            code = "CONFIGURATION_ERROR"
            exit_code = EXIT_CONFIGURATION_ERROR
        elif original is None:
            message = f"Hermes proxy cleanup failed: {exc.cleanup}"
            code = "INTERNAL_ERROR"
            exit_code = EXIT_INTERNAL_ERROR
        else:
            message = (
                f"pipeline failed: {original}; "
                f"Hermes proxy cleanup failed: {exc.cleanup}"
            )
            code = "INTERNAL_ERROR"
            exit_code = EXIT_INTERNAL_ERROR
        request_id = exc.request_id
        return (
            _error_output(
                code=code,
                message=message,
                exit_code=exit_code,
                request_id=request_id,
            ),
            exit_code,
        )


def _run_request_body(
    request: Mapping[str, Any],
    *,
    dependencies: PipelineDependencies | None = None,
    connection: Any | None = None,
    l2_handler: LLMHandler | None = None,
    evaluation_handler: LLMHandler | None = None,
    l2_correction_handler: LLMHandler | None = None,
    sheets_writer: Any | None = None,
    run_history_writer: Any | None = None,
    gmail_state_path: str | Path | None = None,
    gmail_sender: Any | None = None,
    gmail_read_back: Callable[[str], Mapping[str, Any] | None] | None = None,
    gmail_run_number: int = 0,
    gmail_dry_run: bool = False,
    pipeline_runner: Callable[..., PipelineResult | Mapping[str, Any]] | None = None,
    allow_offline_handlers: bool = False,
) -> tuple[dict[str, Any], int]:
    """Validate a request and execute one pipeline run offline-safe.

    Returns the JSON-serializable output and the documented process exit code.
    """

    # Proxy imports are intentionally local: importing the runner must not load
    # proxy lifecycle code, so the native plugin can use the runner without
    # retaining a JobQuest-owned proxy/provider path.
    from scripts.llm_adapters import (
        build_hermes_proxy_evaluation_handler,
        build_hermes_proxy_l2_handler,
    )
    from scripts.llm_hermes import (
        HermesProxyConfig,
        HermesProxyError,
    )

    runner = pipeline_runner or run_pipeline
    request_id: str | None = None
    owns_connection = False
    active_connection: Any | None = None
    active_dependencies = dependencies
    proxy_context: Any | None = None
    hermes_config: HermesProxyConfig | None = None
    pipeline_error: BaseException | None = None
    connection_committed = False
    run_lock_held = False

    try:
        normalized = _normalize_request(request)
        request_id = normalized["request_id"]
        gmail_dry_run = bool(
            normalized.get("reporting", {}).get("gmail_dry_run", gmail_dry_run)
        )
        owns_connection = False
        active_connection: Any | None = None
        active_dependencies = dependencies

        if active_dependencies is None:
            active_connection, active_dependencies = build_dependencies(
                sheets_writer=sheets_writer,
                run_history_writer=run_history_writer,
                gmail_state_path=gmail_state_path,
                gmail_sender=gmail_sender,
                gmail_read_back=gmail_read_back,
                gmail_run_number=gmail_run_number,
                gmail_dry_run=gmail_dry_run,
            )
            owns_connection = bool(active_dependencies.owns_connection)
        else:
            active_connection = getattr(active_dependencies, "connection", None)
            owns_connection = bool(getattr(active_dependencies, "owns_connection", False))
            if active_connection is None and connection is not None:
                active_connection = connection
                active_dependencies = replace(
                    active_dependencies,
                    connection=connection,
                    owns_connection=True,
                )
                owns_connection = True

        active_dependencies = replace(active_dependencies, gmail_dry_run=gmail_dry_run)
        if l2_correction_handler is not None:
            active_dependencies = replace(
                active_dependencies,
                l2_correction_handler=l2_correction_handler,
            )

        evidence_updates: dict[str, Any] = {}
        if "research" in request:
            evidence_updates["research"] = normalized["research"]
        if "verification_attempts" in request:
            evidence_updates["verification_attempts"] = normalized[
                "verification_attempts"
            ]
        if "optional_verification_opportunities" in request:
            evidence_updates["optional_verification_opportunities"] = set(
                normalized["optional_verification_opportunities"]
            )
        if evidence_updates:
            active_dependencies = replace(active_dependencies, **evidence_updates)

        adapter_updates: dict[str, Any] = {}
        for field in ("research_adapter", "verification_adapter"):
            if field in request:
                spec = normalized[field]
                if spec is not None:
                    adapter_updates[field] = _resolve_adapter(spec, field)
        if adapter_updates:
            active_dependencies = replace(active_dependencies, **adapter_updates)

        resolved_l2 = l2_handler
        resolved_evaluation = evaluation_handler
        handler_specs = normalized["handlers"]
        if "nous" in handler_specs.values():
            raise InvalidRequestError(
                "the direct provider adapter is removed; use the built-in "
                "hermes_proxy handlers",
                "handlers.l2/evaluation='hermes_proxy' or explicit handlers"
            )
        if "hermes_proxy" in handler_specs.values() and (
            resolved_l2 is not None or resolved_evaluation is not None
        ):
            raise InvalidRequestError(
                "do not mix explicit handler objects with the built-in "
                "hermes_proxy handler; use one or the other",
                "handlers.l2/evaluation='hermes_proxy' or explicit handlers"
            )
        using_proxy = (
            set(handler_specs) == {"l2", "evaluation"}
            and all(value == "hermes_proxy" for value in handler_specs.values())
        )
        if using_proxy:
            try:
                hermes_config = load_hermes_proxy_config()
                proxy_context = managed_hermes_proxy(hermes_config.base_url)
                assert proxy_context is not None
                endpoint = proxy_context.__enter__()
                if endpoint != hermes_config.base_url:
                    hermes_config = replace(hermes_config, base_url=endpoint)
            except Exception:
                if proxy_context is not None:
                    try:
                        proxy_context.__exit__(None, None, None)
                    except Exception:
                        pass
                proxy_context = None
                raise
            if set(handler_specs) != {"l2", "evaluation"}:
                raise InvalidRequestError(
                    "handlers.l2 and handlers.evaluation are required together"
                )
            if handler_specs != {
                "l2": "hermes_proxy",
                "evaluation": "hermes_proxy",
            }:
                raise InvalidRequestError(
                    "the built-in Hermes proxy adapter requires both "
                    "handlers.l2 and handlers.evaluation to be 'hermes_proxy'"
                )
            context = build_proxy_handler_context(
                config=hermes_config,
                manifest=normalized["manifest"],
                candidate=normalized["candidate"],
                preferences=normalized["preferences"],
            )
            if resolved_l2 is None:
                resolved_l2 = build_hermes_proxy_l2_handler(context)
            if resolved_evaluation is None:
                resolved_evaluation = build_hermes_proxy_evaluation_handler(context)
        else:
            if resolved_l2 is None:
                resolved_l2 = _resolve_handler(
                    handler_specs.get("l2"),
                    "l2",
                    allow_offline=allow_offline_handlers,
                )
            if resolved_evaluation is None:
                resolved_evaluation = _resolve_handler(
                    handler_specs.get("evaluation"),
                    "evaluation",
                    allow_offline=allow_offline_handlers,
                )

        if allow_offline_handlers:
            resolved_l2 = resolved_l2 or _default_l2_handler
            resolved_evaluation = resolved_evaluation or _default_evaluation_handler
        else:
            if (
                resolved_l2 is None
                or resolved_l2 is _default_l2_handler
            ):
                raise MissingHandlerError(
                    "operational runs require an approved l2_handler; "
                    "offline default handlers require allow_offline_handlers=True"
                )
            if (
                resolved_evaluation is None
                or resolved_evaluation is _default_evaluation_handler
            ):
                raise MissingHandlerError(
                    "operational runs require an approved evaluation_handler; "
                    "offline default handlers require allow_offline_handlers=True"
                )

        (
            sheets_adapter,
            history_adapter,
            effective_gmail_state_path,
            effective_gmail_sender,
            effective_gmail_read_back,
            effective_gmail_run_number,
        ) = _build_reporting(
            normalized,
            sheets_writer=sheets_writer,
            run_history_writer=run_history_writer,
            gmail_sender=gmail_sender,
            gmail_read_back=gmail_read_back,
            gmail_state_path=gmail_state_path,
            gmail_run_number=gmail_run_number,
            gmail_dry_run=gmail_dry_run,
        )

        if effective_gmail_state_path is not None:
            active_dependencies.gmail_state_path = str(effective_gmail_state_path)
        active_dependencies.gmail_sender = effective_gmail_sender
        active_dependencies.gmail_read_back = effective_gmail_read_back
        active_dependencies.gmail_run_number = effective_gmail_run_number
        if sheets_adapter is not None:
            active_dependencies.sheets_writer = sheets_adapter
        if history_adapter is not None:
            active_dependencies.run_history_writer = history_adapter

        run_lock_held = False
        if (
            owns_connection
            and active_connection is not None
            and isinstance(active_dependencies.opportunity_repository, PostgresOpportunityRepository)
        ):
            if not acquire_run_lock(active_connection, normalized["run_id"]):
                return (
                    _error_output(
                        code="CONFIGURATION_ERROR",
                        message=(
                            f"another run is active for run_id "
                            f"{normalized['run_id']!r}"
                        ),
                        exit_code=EXIT_CONFIGURATION_ERROR,
                        request_id=request_id,
                    ),
                    EXIT_CONFIGURATION_ERROR,
                )
            run_lock_held = True

        pipeline_dependencies = replace(active_dependencies, owns_connection=False)
        pipeline_kwargs: dict[str, Any] = {
            "run_id": normalized["run_id"],
            "raw_listings": normalized["raw_listings"],
            "candidate": normalized["candidate"],
            "preferences": normalized["preferences"],
            "manifest": normalized["manifest"],
            "dependencies": pipeline_dependencies,
            "l2_handler": resolved_l2,
            "evaluation_handler": resolved_evaluation,
            "allow_offline_handlers": allow_offline_handlers,
        }
        if normalized["l1_rules"]:
            pipeline_kwargs["l1_rules"] = normalized["l1_rules"]

        result = runner(**pipeline_kwargs)
        if isinstance(result, PipelineResult):
            result_dict = result.to_dict()
        elif isinstance(result, Mapping):
            result_dict = dict(result)
        else:
            raise TypeError("pipeline_runner must return PipelineResult or a mapping")

        status = str(result_dict.get("status") or "")
        exit_code = _STATUS_EXIT_CODES.get(status, EXIT_CONFIGURATION_ERROR)
        repository = active_dependencies.opportunity_repository
        if isinstance(repository, JsonOpportunityRepository):
            persistence_mode = "json"
        elif repository.__class__.__name__ == "InMemoryOpportunityRepository":
            persistence_mode = "memory"
        else:
            persistence_mode = "postgres"
        output = {
            "schema_version": REQUEST_SCHEMA_VERSION,
            "ok": True,
            "run_id": normalized["run_id"],
            "discovery_id": normalized["discovery_id"],
            "status": status,
            "exit_code": exit_code,
            "result": result_dict,
            "discovery": normalized["discovery"],
            "persistence": {
                "mode": persistence_mode,
                "connection_managed": owns_connection,
            },
            "gmail_status": result_dict.get("gmail_status", "Disabled"),
        }
        if normalized["request_id"]:
            output["request_id"] = normalized["request_id"]
        if owns_connection and active_connection is not None:
            commit(active_connection)
            connection_committed = True
        return output, exit_code

    except RunnerError as exc:
        pipeline_error = exc
        return (
            _error_output(
                code=exc.code,
                message=str(exc),
                exit_code=exc.exit_code,
                request_id=request_id,
            ),
            exc.exit_code,
        )
    except HermesProxyError as exc:
        pipeline_error = exc
        return (
            _error_output(
                code="CONFIGURATION_ERROR",
                message=f"Hermes proxy is unavailable: {exc}",
                exit_code=EXIT_CONFIGURATION_ERROR,
                request_id=request_id,
            ),
            EXIT_CONFIGURATION_ERROR,
        )
    except DatabaseError as exc:
        pipeline_error = exc
        return (
            _error_output(
                code="CONFIGURATION_ERROR",
                message=str(exc),
                exit_code=EXIT_CONFIGURATION_ERROR,
                request_id=request_id,
            ),
            EXIT_CONFIGURATION_ERROR,
        )
    except Exception as exc:  # noqa: BLE001 - boundary must not leak a traceback
        pipeline_error = exc
        return (
            _error_output(
                code="INTERNAL_ERROR",
                message=f"unexpected runner failure: {type(exc).__name__}",
                exit_code=EXIT_INTERNAL_ERROR,
                request_id=request_id,
            ),
            EXIT_INTERNAL_ERROR,
        )
    finally:
        if run_lock_held and active_connection is not None:
            # The runner may own and close the connection first. A closed
            # connection already released its advisory lock; releasing again
            # must not mask the original runner outcome.
            if not getattr(active_connection, "closed", False):
                release_run_lock(active_connection, normalized["run_id"])
        if proxy_context is not None:
            original = pipeline_error
            try:
                proxy_context.__exit__(None, None, None)
            except BaseException as exc:
                raise RunnerCleanupError(original, exc, request_id) from exc
        if owns_connection and active_connection is not None:
            if not getattr(active_connection, "closed", False):
                try:
                    if not connection_committed:
                        rollback(active_connection)
                finally:
                    close(active_connection)


def _read_request_text(path: str | None) -> str:
    if path:
        try:
            return Path(path).read_text(encoding="utf-8")
        except OSError as exc:
            raise InvalidRequestError(f"cannot read request file {path}: {exc}") from exc
    try:
        return sys.stdin.read()
    except OSError as exc:
        raise InvalidRequestError(f"cannot read request from stdin: {exc}") from exc


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Execute one JobQuest evaluation/reporting pipeline from a JSON "
            "request containing Hermes discovery output. This runner does not "
            "perform discovery."
        )
    )
    parser.add_argument(
        "--request-json",
        default=None,
        help="path to a versioned JSON request; reads stdin when omitted",
    )
    args = parser.parse_args(argv)

    try:
        text = _read_request_text(args.request_json)
        request = _parse_json(text)
        if not isinstance(request, dict):
            raise InvalidRequestError("request must be a JSON object")
        output, exit_code = run_request(request)
    except RunnerError as exc:
        output = _error_output(
            code=exc.code,
            message=str(exc),
            exit_code=exc.exit_code,
        )
        exit_code = exc.exit_code
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        output = _error_output(
            code="INTERNAL_ERROR",
            message=f"unexpected runner failure: {type(exc).__name__}",
            exit_code=EXIT_INTERNAL_ERROR,
        )
        exit_code = EXIT_INTERNAL_ERROR

    print(json.dumps(output, indent=2, ensure_ascii=False, default=str))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
