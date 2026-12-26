"""Hermes-supplied Resume Intelligence prepare/submit workflow.

The Hermes Agent owns all reasoning and model execution. This module builds a
deterministic prompt/evidence contract, validates a Hermes-generated result
against it, enforces the one-correction bound, and persists the result. JobQuest
never calls a model, proxy, broker or provider adapter.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from scripts import resume_intelligence_audit as audit
from scripts import resume_intelligence_core as core
from scripts import resume_intelligence_integration as integration
from scripts import resume_intelligence_persistence as persistence
from scripts import jobquest_db

REQUEST_SCHEMA = "jobquest.resume_intelligence.prepare.v1"
RESULT_SCHEMA = "jobquest.resume_intelligence.submit.v1"
CORRECTION_BOUND = 1


class ResumeWorkflowError(ValueError):
    """Invalid or state-conflicting Resume Intelligence submission."""


class PersistenceUnavailable(RuntimeError):
    """PostgreSQL persistence was requested but the environment cannot provide it."""


class PersistenceConflict(RuntimeError):
    """A different persisted result or completion hash already exists."""


class PersistenceFailure(RuntimeError):
    """PostgreSQL persistence or readback failed."""


def _mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ResumeWorkflowError(f"{label} must be an object")
    return dict(value)


def _string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ResumeWorkflowError(f"{label} must be a non-empty string")
    return value.strip()


def _integer(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ResumeWorkflowError(f"{label} must be an integer")
    return value


def _resolve_path(value: Any, label: str) -> Path:
    if not isinstance(value, (str, os.PathLike)):
        raise ResumeWorkflowError(f"{label} must be a path")
    return Path(value).expanduser()


def _load_mapping_or_yaml(value: Any, label: str) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return integration._load_yaml_mapping(_resolve_path(value, label), label)


def _load_opportunities(
    *,
    opportunities: Any,
    opportunities_json: Any,
    run_id: str,
    data_dir: Path | None,
    postgres: bool,
) -> tuple[dict[str, Any], ...]:
    if opportunities is not None:
        if isinstance(opportunities, (str, bytes, Mapping)):
            raise ResumeWorkflowError("opportunities must be an array")
        try:
            items = list(opportunities)
        except TypeError as exc:
            raise ResumeWorkflowError("opportunities must be an array") from exc
        if not items:
            raise ResumeWorkflowError("opportunities must not be empty")
        return tuple(integration._normalise_opportunities(items, "opportunities"))
    if opportunities_json is not None:
        return integration.load_opportunities_json(
            _resolve_path(opportunities_json, "opportunities_json")
        )
    if run_id:
        return integration.load_evaluated_opportunities(
            run_id=run_id,
            data_dir=data_dir,
            postgres=postgres,
        )
    raise ResumeWorkflowError("opportunities, opportunities_json or run_id is required")


def _resume_evidence(
    *,
    candidate: Mapping[str, Any],
    resume_text: str | None,
    resume_path: Any,
    resume_reference: str | None,
    resume_evidence: Any,
) -> Any:
    if resume_evidence is not None:
        return resume_evidence
    if resume_text is None:
        return integration.load_resume_for_integration(
            candidate,
            resume_path=resume_path,
            resume_reference=resume_reference,
        )
    return integration.explicit_text_result(
        resume_text,
        reference=str(resume_reference or "explicit resume text"),
    )


def _state_dir(
    data_dir: Path | None,
    run_id: str,
    execution_id: str | None = None,
) -> Path:
    root = (data_dir or Path(".jobquest")).expanduser()
    if not root.is_absolute():
        root = (Path.cwd() / root).resolve()
    base = root / "resume_intelligence" / run_id
    if execution_id is None:
        return base
    if (
        not isinstance(execution_id, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", execution_id)
    ):
        raise ResumeWorkflowError(
            "execution_id must be 1-80 safe ASCII letters, digits, dots, underscores, or hyphens"
        )
    return base / "executions" / execution_id


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _supersession_provenance(
    *,
    execution_id: str | None,
    supersedes_execution: Any,
    data_dir: Path | None,
) -> dict[str, Any] | None:
    if execution_id is None:
        if supersedes_execution is not None:
            raise ResumeWorkflowError(
                "supersedes_execution requires a distinct execution_id"
            )
        return None
    if not isinstance(supersedes_execution, Mapping):
        raise ResumeWorkflowError(
            "a fresh execution_id requires explicit supersedes_execution provenance"
        )
    parent_run_id = _string(supersedes_execution.get("run_id"), "supersedes_execution.run_id")
    parent_execution_id = supersedes_execution.get("execution_id")
    if parent_execution_id is not None:
        parent_execution_id = _string(
            parent_execution_id,
            "supersedes_execution.execution_id",
        )
    parent_dir = _state_dir(data_dir, parent_run_id, parent_execution_id)
    parent_execution_path = parent_dir / "execution.json"
    parent_execution_metadata = None
    if parent_execution_id is not None:
        if not parent_execution_path.is_file():
            raise ResumeWorkflowError(
                "superseded isolated execution is missing its execution provenance"
            )
        parent_execution_metadata = _read_json(parent_execution_path)
        if (
            parent_execution_metadata.get("run_id") != parent_run_id
            or parent_execution_metadata.get("execution_id") != parent_execution_id
            or parent_execution_metadata.get("status") != "CORRECTION_EXHAUSTED"
        ):
            raise ResumeWorkflowError(
                "superseded execution metadata does not prove correction exhaustion"
            )
    ledger_path = parent_dir / "ledger.json"
    if not ledger_path.is_file() or not (parent_dir / "request.json").is_file():
        raise ResumeWorkflowError(
            "superseded execution must have an existing request and validation ledger"
        )
    ledger_bytes = ledger_path.read_bytes()
    ledger = _read_json(ledger_path)
    if ledger.get("run_id") != parent_run_id:
        raise ResumeWorkflowError("superseded ledger run_id does not match provenance")
    attempts = ledger.get("attempts")
    if not isinstance(attempts, list) or len(attempts) != CORRECTION_BOUND + 1:
        raise ResumeWorkflowError(
            "superseded execution is not proven correction-bound exhausted"
        )
    for expected_number, attempt in enumerate(attempts, 1):
        if (
            not isinstance(attempt, Mapping)
            or attempt.get("status") != "INVALID_OUTPUT"
            or attempt.get("attempt") != expected_number
        ):
            raise ResumeWorkflowError(
                "superseded execution is not proven correction-bound exhausted"
            )
    if (parent_dir / "result.json").exists():
        raise ResumeWorkflowError(
            "cannot supersede an execution that already has a result artifact"
        )

    audit_artifacts = supersedes_execution.get("audit_artifacts")
    if not isinstance(audit_artifacts, list) or len(audit_artifacts) < 2:
        raise ResumeWorkflowError(
            "supersedes_execution must reference the preserved rejected completion artifacts"
        )
    root = (data_dir or Path(".jobquest")).expanduser().resolve()
    verified_artifacts: list[dict[str, Any]] = []
    ledger_attempts = {
        int(item.get("attempt", 0)): item for item in attempts if isinstance(item, Mapping)
    }
    for index, item in enumerate(audit_artifacts, 1):
        if not isinstance(item, Mapping):
            raise ResumeWorkflowError(f"audit_artifacts[{index - 1}] must be an object")
        relative_path = _string(item.get("path"), f"audit_artifacts[{index - 1}].path")
        expected_hash = _string(item.get("sha256"), f"audit_artifacts[{index - 1}].sha256")
        artifact_path = (root / relative_path).resolve()
        if not artifact_path.is_relative_to(root) or not artifact_path.is_file():
            raise ResumeWorkflowError(
                f"audit artifact is missing or outside data_dir: {relative_path}"
            )
        actual_hash = _file_sha256(artifact_path)
        if actual_hash != expected_hash:
            raise ResumeWorkflowError(
                f"audit artifact hash mismatch: {relative_path}"
            )
        artifact_record: dict[str, Any] = {
            "path": relative_path,
            "sha256": actual_hash,
        }
        ledger_attempt = item.get("ledger_attempt")
        if ledger_attempt is not None:
            try:
                attempt_number = int(ledger_attempt)
            except (TypeError, ValueError) as exc:
                raise ResumeWorkflowError(
                    f"audit_artifacts[{index - 1}].ledger_attempt must be an integer"
                ) from exc
            ledger_record = ledger_attempts.get(attempt_number)
            if ledger_record is None:
                raise ResumeWorkflowError(
                    f"audit artifact references unknown ledger attempt {attempt_number}"
                )
            completion = _read_json(artifact_path)
            if not audit.completion_digest_matches(
                completion,
                ledger_record.get("completion_hash", ""),
                canonicalization=ledger_record.get("canonicalization"),
            ):
                raise ResumeWorkflowError(
                    f"audit completion does not match ledger attempt {attempt_number}"
                )
            artifact_record["ledger_attempt"] = attempt_number
            artifact_record["ledger_status"] = ledger_record.get("status")
            artifact_record["ledger_error"] = ledger_record.get("error")
        else:
            disposition = _string(
                item.get("disposition"),
                f"audit_artifacts[{index - 1}].disposition",
            )
            artifact_record["disposition"] = disposition
        verified_artifacts.append(artifact_record)

    provenance = {
        "run_id": parent_run_id,
        "execution_id": parent_execution_id,
        "state_path": str(parent_dir),
        "ledger_sha256": hashlib.sha256(ledger_bytes).hexdigest(),
        "attempts": [dict(item) for item in attempts],
        "audit_artifacts": verified_artifacts,
    }
    if parent_execution_metadata is not None:
        provenance["execution_sha256"] = _file_sha256(parent_execution_path)
        provenance["transitive_supersedes_execution"] = parent_execution_metadata.get(
            "supersedes_execution"
        )
    return provenance


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = audit.strict_json_loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ResumeWorkflowError(f"missing Resume Intelligence state: {path}") from exc
    except audit.CompletionCanonicalizationError as exc:
        raise ResumeWorkflowError(f"invalid Resume Intelligence state JSON: {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ResumeWorkflowError(f"Resume Intelligence state must be an object: {path}")
    return data


def _json_default(value: Any) -> str:
    """Serialize database date/time values without losing their timezone."""

    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(
                audit.canonical_json_dumps(
                    payload,
                    default=_json_default,
                    strict=False,
                )
            )
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _completion_hash(completion: Mapping[str, Any]) -> str:
    return audit.completion_sha256(completion)


def _normalize_submission_completion(
    completion: Mapping[str, Any],
) -> tuple[dict[str, Any], str | None]:
    """Canonicalize content for the validator, returning a precise error.

    Native objects and serialized JSON objects are equivalent.  Malformed JSON,
    duplicate keys, and non-object JSON payloads are returned as precheck
    errors so they consume the correction bound instead of bypassing it.
    """

    normalized = dict(completion)
    content = normalized.get("content")
    if not isinstance(content, (str, Mapping)):
        return normalized, "completion.content must be a JSON string or JSON object"
    if isinstance(content, Mapping):
        try:
            normalized["content"] = audit.canonical_json_dumps(content, strict=True)
        except audit.CompletionCanonicalizationError as exc:
            return normalized, str(exc)
        return normalized, None
    try:
        parsed = audit.strict_json_loads(content)
    except audit.CompletionCanonicalizationError as exc:
        return normalized, str(exc)
    if isinstance(parsed, Mapping):
        normalized["content"] = audit.canonical_json_dumps(parsed, strict=True)
    return normalized, None


def _ledger(state_dir: Path) -> dict[str, Any]:
    path = state_dir / "ledger.json"
    if not path.exists():
        return {"run_id": "", "attempts": []}
    ledger = _read_json(path)
    if not isinstance(ledger.get("attempts"), list):
        raise ResumeWorkflowError("Resume Intelligence ledger attempts must be an array")
    return ledger


def _append_attempt(state_dir: Path, ledger: Mapping[str, Any], attempt: Mapping[str, Any]) -> None:
    updated = dict(ledger)
    attempts = list(updated.get("attempts", []))
    attempts.append(dict(attempt))
    updated["attempts"] = attempts
    _write_json(state_dir / "ledger.json", updated)


REQUEST_MANIFEST_SCHEMA = "jobquest.resume_intelligence.request-manifest.v1"
PREPARE_META_SCHEMA = "jobquest.resume_intelligence.prepare-meta.v1"


def _dedupe_strings(values: Any) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        if not isinstance(value, str):
            continue
        cleaned = " ".join(value.strip().split())
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _employer_intelligence_contract(opportunity: Mapping[str, Any]) -> dict[str, Any]:
    employer = opportunity.get("employer_intelligence")
    employer = employer if isinstance(employer, Mapping) else {}
    links = employer.get("links")
    links = links if isinstance(links, list) else []
    source_urls: list[str] = []
    attributions: list[str] = []
    uncertainties: list[str] = []
    limitations: list[str] = []
    for link in links:
        if not isinstance(link, Mapping):
            continue
        source_urls.extend(link.get("source_urls") or [])
        source_urls.extend(link.get("website") and [link["website"]] or [])
        evidence = link.get("employer_evidence")
        evidence = evidence if isinstance(evidence, Mapping) else {}
        source_urls.extend(evidence.get("source_urls") or [])
        if evidence.get("attribution"):
            attributions.append(str(evidence.get("attribution")))
        if link.get("uncertainty"):
            uncertainties.append(str(link.get("uncertainty")))
        elif evidence.get("uncertainty"):
            uncertainties.append(str(evidence.get("uncertainty")))
        limitations.extend(link.get("limitations") or [])
        limitations.extend(evidence.get("limitations") or [])
    return {
        "available": bool(employer.get("available") or links),
        "source_urls": _dedupe_strings(source_urls),
        "attribution": _dedupe_strings(attributions) or ["Unknown"],
        "uncertainty": _dedupe_strings(uncertainties) or ["Not supplied"],
        "limitations": _dedupe_strings(limitations),
        "links": [dict(link) for link in links if isinstance(link, Mapping)],
        "primary": dict(employer.get("primary") or {})
        if isinstance(employer.get("primary"), Mapping)
        else employer.get("primary"),
    }


def _opportunity_model_context(
    request: Mapping[str, Any], opportunities: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    by_id = {
        str(item.get("opportunity_id")): item
        for item in opportunities
        if isinstance(item, Mapping) and item.get("opportunity_id")
    }
    records: list[dict[str, Any]] = []
    for opportunity_id in request.get("opportunity_ids") or []:
        opportunity = by_id.get(str(opportunity_id), {})
        job_context = {
            key: opportunity.get(key)
            for key in (
                "job_title",
                "company",
                "source_type",
                "source_url",
                "canonical_url",
                "description",
                "requirements",
                "employment_type",
                "experience_required",
                "location",
                "work_mode",
            )
            if key in opportunity
        }
        if not job_context.get("description") and opportunity.get("requirements"):
            job_context["description"] = "\n".join(
                str(value) for value in opportunity["requirements"]
            )
        records.append(
            {
                "opportunity_id": str(opportunity_id),
                "job_context": job_context,
                "job_evidence_ids": _opportunity_evidence_ids(request, str(opportunity_id)),
                "employer_intelligence": opportunity.get("employer_intelligence") or {},
            }
        )
    return {
        "schema_version": "jobquest.resume_intelligence.model-opportunity-context.v1",
        "notice": (
            "Employer Intelligence is external employer research. It is not candidate "
            "evidence and does not establish job requirements. Preserve source attribution, "
            "uncertainty and limitations; do not infer missing source metadata or access times."
        ),
        "opportunities": records,
    }


MODEL_CONTEXT_MARKER = "Opportunity Context and External Source Provenance (JSON)\n"


def _serialize_model_context(context: Mapping[str, Any]) -> str:
    return json.dumps(
        context, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )


def _attach_opportunity_model_context(
    request: dict[str, Any], opportunities: Sequence[Mapping[str, Any]]
) -> None:
    context = _opportunity_model_context(request, opportunities)
    request["prompt"] = (
        str(request.get("prompt") or "")
        + "\n\n"
        + MODEL_CONTEXT_MARKER
        + _serialize_model_context(context)
        + "\n"
    )


def _opportunity_contract(opportunity: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "opportunity_id": str(opportunity.get("opportunity_id") or ""),
        "job_title": str(opportunity.get("job_title") or ""),
        "company": str(opportunity.get("company") or ""),
        "source_url": opportunity.get("source_url"),
        "source_type": opportunity.get("source_type"),
        "canonical_url": opportunity.get("canonical_url"),
        "description_sha256": hashlib.sha256(
            str(opportunity.get("description") or "").encode("utf-8")
        ).hexdigest(),
        "employer_intelligence": _employer_intelligence_contract(opportunity),
    }


def _evidence_summary(evidence: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    by_source: dict[str, int] = {}
    by_context: dict[str, int] = {}
    by_classification: dict[str, int] = {}
    for record in evidence:
        source = str(record.get("source_type") or "UNKNOWN")
        context = str(record.get("experience_context") or "UNKNOWN")
        classification = str(record.get("classification") or "UNKNOWN")
        by_source[source] = by_source.get(source, 0) + 1
        by_context[context] = by_context.get(context, 0) + 1
        by_classification[classification] = by_classification.get(classification, 0) + 1
    return {
        "total": len(evidence),
        "by_source_type": dict(sorted(by_source.items())),
        "by_experience_context": dict(sorted(by_context.items())),
        "by_classification": dict(sorted(by_classification.items())),
        "candidate_evidence": sum(
            1
            for record in evidence
            if record.get("source_type") in core.CANDIDATE_EVIDENCE_SOURCES
        ),
        "job_market_evidence": sum(
            1
            for record in evidence
            if record.get("source_type") in core.MARKET_EVIDENCE_SOURCES
        ),
    }


def _opportunity_evidence_ids(
    request: Mapping[str, Any], opportunity_id: str
) -> list[str]:
    prefix = f"opportunity_id={opportunity_id};"
    return [
        str(record.get("evidence_id"))
        for record in request.get("evidence") or []
        if isinstance(record, Mapping)
        and str(record.get("source_location") or "").startswith(prefix)
    ]


def _build_request_manifest(
    *,
    run_id: str,
    execution_id: str | None,
    request: Mapping[str, Any],
    opportunities: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    prompt = str(request.get("prompt") or "")
    opportunity_ids = [str(item) for item in (request.get("opportunity_ids") or [])]
    by_id = {
        str(item.get("opportunity_id")): item
        for item in opportunities
        if isinstance(item, Mapping) and item.get("opportunity_id")
    }
    entries: list[dict[str, Any]] = []
    for opportunity_id in opportunity_ids:
        opportunity = by_id.get(opportunity_id)
        if opportunity is None:
            entries.append(
                {
                    "opportunity_id": opportunity_id,
                    "present": False,
                    "job_title": "",
                    "company": "",
                    "source_url": None,
                    "job_evidence_ids": [],
                    "employer_intelligence": {
                        "available": False,
                        "source_urls": [],
                        "attribution": ["Unknown"],
                        "uncertainty": ["No opportunity context was supplied."],
                        "limitations": [],
                        "research_status": ["unknown"],
                        "primary": False,
                    },
                }
            )
            continue
        entry = _opportunity_contract(opportunity)
        entry["present"] = True
        entry["job_evidence_ids"] = _opportunity_evidence_ids(request, opportunity_id)
        entries.append(entry)
    evidence = list(request.get("evidence") or [])
    model_context = _opportunity_model_context(request, opportunities)
    context_serialized = _serialize_model_context(model_context)
    return {
        "schema_version": REQUEST_MANIFEST_SCHEMA,
        "run_id": run_id,
        "execution_id": execution_id,
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "model_context_sha256": hashlib.sha256(
            context_serialized.encode("utf-8")
        ).hexdigest(),
        "model_context": model_context,
        "opportunity_ids": opportunity_ids,
        "opportunities": entries,
        "evidence_fingerprint": audit.canonical_sha256(evidence),
        "evidence_summary": _evidence_summary(evidence),
        "employer_intelligence_in_prompt": (
            "External Employer Intelligence Context" in prompt
            and ("http://" in prompt or "https://" in prompt)
        ),
        "opportunity_ids_in_prompt": {
            opportunity_id: prompt.count(opportunity_id)
            for opportunity_id in opportunity_ids
        },
    }


def _validate_request_manifest(
    manifest: Mapping[str, Any], request: Mapping[str, Any]
) -> None:
    errors: list[str] = []
    if manifest.get("schema_version") != REQUEST_MANIFEST_SCHEMA:
        errors.append("unsupported request manifest schema_version")

    raw_opportunity_ids = request.get("opportunity_ids")
    opportunity_ids = (
        [item for item in raw_opportunity_ids if isinstance(item, str)]
        if isinstance(raw_opportunity_ids, list)
        else []
    )
    if (
        len(opportunity_ids) != 4
        or len(set(opportunity_ids)) != 4
        or any(not item.strip() for item in opportunity_ids)
    ):
        errors.append("request must contain exactly four unique non-empty opportunity IDs")
    if manifest.get("opportunity_ids") != opportunity_ids:
        errors.append("manifest opportunity IDs do not match the request")

    prompt = str(request.get("prompt") or "")
    if manifest.get("prompt_sha256") != hashlib.sha256(
        prompt.encode("utf-8")
    ).hexdigest():
        errors.append("manifest prompt hash does not match the request prompt")

    evidence = list(request.get("evidence") or [])
    if manifest.get("evidence_fingerprint") != audit.canonical_sha256(evidence):
        errors.append("manifest evidence fingerprint does not match the request evidence")
    if manifest.get("evidence_summary") != _evidence_summary(evidence):
        errors.append("manifest evidence summary does not match the request evidence")

    entries = manifest.get("opportunities")
    if not isinstance(entries, list) or len(entries) != 4:
        errors.append("manifest must contain four opportunity contract entries")
        entries = []
    entry_ids = [
        entry.get("opportunity_id")
        for entry in entries
        if isinstance(entry, Mapping)
    ]
    if entry_ids != opportunity_ids:
        errors.append("manifest opportunity entries are missing, duplicated, altered, or misordered")
    for entry in entries:
        if not isinstance(entry, Mapping):
            errors.append("manifest opportunity entry is not an object")
            continue
        opportunity_id = str(entry.get("opportunity_id") or "")
        if opportunity_id not in opportunity_ids:
            errors.append(f"manifest references unknown opportunity ID {opportunity_id!r}")
            continue
        if prompt.count(opportunity_id) < 1:
            errors.append(f"opportunity ID {opportunity_id!r} is absent from the model prompt")
        if not entry.get("present"):
            errors.append(f"opportunity {opportunity_id!r} has no prepared context")
        if not entry.get("job_evidence_ids"):
            errors.append(
                f"opportunity {opportunity_id!r} has no associated job-description evidence"
            )
        intelligence = entry.get("employer_intelligence")
        if not isinstance(intelligence, Mapping) or not intelligence.get("source_urls"):
            errors.append(
                f"opportunity {opportunity_id!r} has no employer source URLs/provenance"
            )
        else:
            for url in intelligence.get("source_urls") or []:
                if not isinstance(url, str) or url not in prompt:
                    errors.append(
                        f"employer source URL is absent from model prompt for {opportunity_id!r}"
                    )

    model_context = manifest.get("model_context")
    if not isinstance(model_context, Mapping):
        errors.append("manifest model opportunity context is missing")
    else:
        expected_context = _serialize_model_context(model_context)
        if manifest.get("model_context_sha256") != hashlib.sha256(
            expected_context.encode("utf-8")
        ).hexdigest():
            errors.append("manifest model context hash does not match its content")
        _, marker, actual_context = prompt.partition(MODEL_CONTEXT_MARKER)
        if not marker or actual_context.rstrip("\n") != expected_context:
            errors.append("exact manifest opportunity context is absent from the model prompt")
        if "Employer Intelligence is external employer research" not in str(
            model_context.get("notice") or ""
        ):
            errors.append(
                "model context does not distinguish employer research from candidate evidence"
            )
        model_opportunities = model_context.get("opportunities")
        model_opportunity_ids = (
            [entry.get("opportunity_id") for entry in model_opportunities]
            if isinstance(model_opportunities, list)
            and all(isinstance(entry, Mapping) for entry in model_opportunities)
            else []
        )
        if model_opportunity_ids != opportunity_ids:
            errors.append("model opportunity contexts are missing, duplicated, or out of order")
        if isinstance(model_opportunities, list):
            for record, entry in zip(model_opportunities, entries, strict=False):
                if not isinstance(record, Mapping) or not isinstance(entry, Mapping):
                    continue
                if record.get("opportunity_id") != entry.get("opportunity_id"):
                    errors.append("model opportunity context is incorrectly associated")
                    continue
                if record.get("job_evidence_ids") != entry.get("job_evidence_ids"):
                    errors.append(
                        f"opportunity {entry.get('opportunity_id')!r} job evidence association mismatch"
                    )
                job_context = record.get("job_context")
                if not isinstance(job_context, Mapping) or not job_context.get("description"):
                    errors.append(
                        f"opportunity {entry.get('opportunity_id')!r} has no job description context"
                    )
                if not isinstance(record.get("employer_intelligence"), Mapping):
                    errors.append(
                        f"opportunity {entry.get('opportunity_id')!r} lacks external employer context"
                    )

    if not manifest.get("employer_intelligence_in_prompt"):
        errors.append("employer Intelligence context is absent from the model prompt")
    if errors:
        raise ResumeWorkflowError(
            "Resume Intelligence request contract invalid: " + "; ".join(errors)
        )


def prepare_resume_intelligence(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Build and persist the Resume Intelligence prompt/evidence contract."""

    if not isinstance(payload, Mapping):
        raise ResumeWorkflowError("prepare payload must be an object")
    required = ("run_id", "candidate", "preferences")
    missing = [key for key in required if key not in payload]
    if missing:
        return {
            "ok": False,
            "error": {
                "code": "INVALID_REQUEST",
                "message": "missing Resume Intelligence prepare fields: "
                + ", ".join(missing),
            },
        }

    run_id = _string(payload["run_id"], "run_id")
    candidate = _mapping(payload["candidate"], "candidate")
    preferences = _mapping(payload["preferences"], "preferences")
    execution_id_value = payload.get("execution_id")
    execution_id = (
        _string(execution_id_value, "execution_id")
        if execution_id_value is not None
        else None
    )
    level_value = payload.get("level", 1)
    if isinstance(level_value, bool) or not isinstance(level_value, int):
        return {
            "ok": False,
            "error": {"code": "INVALID_REQUEST", "message": "level must be 1 or 2"},
        }
    level = core.LEVEL_2 if level_value == 2 else core.LEVEL
    if level_value not in {1, 2}:
        return {
            "ok": False,
            "error": {"code": "INVALID_REQUEST", "message": "level must be 1 or 2"},
        }

    try:
        data_root = (
            Path(payload["data_dir"]).expanduser()
            if payload.get("data_dir")
            else None
        )
        supersession = _supersession_provenance(
            execution_id=execution_id,
            supersedes_execution=payload.get("supersedes_execution"),
            data_dir=data_root,
        )
        state_dir = _state_dir(data_root, run_id, execution_id)
        if state_dir.exists():
            raise ResumeWorkflowError(
                "refusing to overwrite an existing Resume Intelligence execution; "
                "use a new execution_id with explicit supersedes_execution provenance"
            )
        resume_evidence = _resume_evidence(
            candidate=candidate,
            resume_text=payload.get("resume_text"),
            resume_path=payload.get("resume_path"),
            resume_reference=payload.get("resume_reference"),
            resume_evidence=payload.get("resume_evidence"),
        )
        if resume_evidence.status != "EXTRACTED":
            raise ResumeWorkflowError(
                "resume extraction did not produce extractable text: "
                f"{resume_evidence.status} "
                f"({', '.join(resume_evidence.errors) or 'no error detail'})"
            )
        opportunities = _load_opportunities(
            opportunities=payload.get("opportunities"),
            opportunities_json=payload.get("opportunities_json"),
            run_id=run_id,
            data_dir=payload.get("data_dir"),
            postgres=bool(payload.get("postgres", False)),
        )
        allowed_domains = integration._research_allowed_domains(candidate, preferences)
        brief = integration._coerce_research_brief(
            payload.get("research_brief"),
            allowed_domains=allowed_domains,
        )
        if level == core.LEVEL_2 and brief is None:
            raise ResumeWorkflowError(
                "Level 2 Resume Intelligence requires a validated research brief"
            )
        if level == core.LEVEL and brief is not None:
            raise ResumeWorkflowError(
                "a research brief is only valid with Level 2 analysis"
            )
        resume_reference = str(
            resume_evidence.identity.file_id
            or resume_evidence.identity.name
            or "resume.txt"
        )
        candidate_for_core = integration._candidate_for_core(
            candidate,
            resume_reference,
        )
        request = core.build_resume_request(
            candidate=candidate_for_core,
            resume_text=resume_evidence.text,
            opportunities=opportunities,
            target_roles=payload.get("target_roles"),
            adjacent_specialisations=payload.get("adjacent_specialisations"),
            input_format=resume_evidence.input_format,
            document_structure=resume_evidence.structure.to_dict(),
            level=level,
        )
        _attach_opportunity_model_context(request, opportunities)
        context = {
            "schema_version": "jobquest.resume_intelligence.context.v1",
            "run_id": run_id,
            "execution_id": execution_id,
            "supersedes_execution": supersession,
            "level": level,
            "candidate_id": request["candidate_id"],
            "resume_reference": request["resume_reference"],
            "input_format": request["input_format"],
            "opportunities": [dict(item) for item in opportunities],
            "research_brief": (
                integration.research_brief_to_dict(brief)
                if brief is not None
                else None
            ),
        }
        _write_json(state_dir / "request.json", request)
        _write_json(state_dir / "context.json", context)
        manifest = _build_request_manifest(
            run_id=run_id,
            execution_id=execution_id,
            request=request,
            opportunities=opportunities,
        )
        manifest_path = state_dir / "request_manifest.json"
        _write_json(manifest_path, manifest)
        manifest_sha256 = _file_sha256(manifest_path)
        _write_json(
            state_dir / "prepare_meta.json",
            {
                "schema_version": PREPARE_META_SCHEMA,
                "run_id": run_id,
                "execution_id": execution_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "request_manifest_sha256": manifest_sha256,
                "prompt_sha256": manifest["prompt_sha256"],
                "opportunity_ids": manifest["opportunity_ids"],
                "evidence_fingerprint": manifest["evidence_fingerprint"],
            },
        )
        initial_ledger = {
            "run_id": run_id,
            "execution_id": execution_id,
            "attempts": [],
        }
        _write_json(state_dir / "ledger.json", initial_ledger)
        if execution_id is not None:
            execution_metadata = {
                "schema_version": "jobquest.resume_intelligence.execution.v1",
                "run_id": run_id,
                "execution_id": execution_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "status": "PREPARED",
                "supersedes_execution": supersession,
                "request_manifest_sha256": manifest_sha256,
                "prompt_sha256": manifest["prompt_sha256"],
                "opportunity_ids": manifest["opportunity_ids"],
            }
            _write_json(state_dir / "execution.json", execution_metadata)
        return {
            "ok": True,
            "operation": "resume.prepare",
            "run_id": run_id,
            "execution_id": execution_id,
            "supersedes_execution": supersession,
            "correction_bound": CORRECTION_BOUND,
            "request": {
                "schema_version": REQUEST_SCHEMA,
                "level": level,
                "candidate_id": request["candidate_id"],
                "resume_reference": request["resume_reference"],
                "input_format": request["input_format"],
                "allowed_targets": request["allowed_targets"],
                "opportunity_ids": manifest["opportunity_ids"],
                "opportunities": manifest["opportunities"],
                "prompt": request["prompt"],
                "prompt_sha256": manifest["prompt_sha256"],
                "request_manifest_sha256": manifest_sha256,
                "evidence": request["evidence"],
                "evidence_count": len(request["evidence"]),
                "evidence_summary": manifest["evidence_summary"],
                "experience_contexts": sorted(
                    manifest["evidence_summary"]["by_experience_context"]
                ),
            },
        }
    except ResumeWorkflowError as exc:
        return {
            "ok": False,
            "error": {
                "code": "INVALID_REQUEST",
                "message": str(exc),
                "correction_required": False,
            },
        }


def _correction_state_code(message: str) -> str:
    if "no further correction is permitted" in message or "already used" in message:
        return "CORRECTION_EXHAUSTED"
    if "correction is required" in message:
        return "CORRECTION_ALREADY_USED"
    return "INVALID_STATE"


def _bind_request_manifest(
    request: Mapping[str, Any],
    state_dir: Path,
) -> dict[str, Any] | None:
    manifest_path = state_dir / "request_manifest.json"
    meta_path = state_dir / "prepare_meta.json"
    if not manifest_path.exists() and not meta_path.exists():
        return None
    if not (manifest_path.exists() and meta_path.exists()):
        raise ResumeWorkflowError(
            "Resume Intelligence request binding is incomplete; refusing to submit"
        )
    manifest = _read_json(manifest_path)
    meta = _read_json(meta_path)
    if _file_sha256(manifest_path) != meta.get("request_manifest_sha256"):
        raise ResumeWorkflowError(
            "Resume Intelligence request manifest hash mismatch; refusing to submit"
        )
    _validate_request_manifest(manifest, request)
    return {
        "request_manifest_sha256": meta["request_manifest_sha256"],
        "prompt_sha256": meta["prompt_sha256"],
        "opportunity_ids": list(manifest["opportunity_ids"]),
        "evidence_fingerprint": meta["evidence_fingerprint"],
    }


def _persistence_mode(payload: Mapping[str, Any]) -> str:
    """Return json, postgres, or postgres-unavailable for a submit payload."""

    explicit = payload.get("postgres")
    configured = os.environ.get("JOBQUEST_PERSISTENCE", "postgres")
    if not isinstance(configured, str) or not configured.strip():
        return "postgres-unavailable"
    persistence_mode = configured.strip().lower()
    if persistence_mode == "json":
        return "json"
    if persistence_mode != "postgres":
        return "postgres-unavailable"
    if explicit is False:
        return "json"
    if explicit is True:
        return (
            "postgres"
            if os.environ.get("JOBQUEST_DATABASE_URL")
            else "postgres-unavailable"
        )
    return "postgres" if os.environ.get("JOBQUEST_DATABASE_URL") else "json"


def _persistence_error_response(
    exc: BaseException,
    *,
    run_id: str,
    execution_id: str | None,
) -> dict[str, Any]:
    if isinstance(exc, PersistenceConflict):
        code = "CONFLICTING_RESUME_INTELLIGENCE_RESULT"
    elif isinstance(exc, PersistenceUnavailable):
        code = "DATABASE_PERSISTENCE_UNAVAILABLE"
    else:
        code = "DATABASE_PERSISTENCE_FAILED"
    return {
        "ok": False,
        "operation": "resume.submit",
        "run_id": run_id,
        "execution_id": execution_id,
        "status": "Failed",
        "error": {
            "code": code,
            "message": str(exc),
            "correction_required": False,
        },
        "persistence": {"mode": "postgres", "stored": False},
    }


def _persist_state(
    payload: Mapping[str, Any],
    *,
    state_dir: Path,
    run_id: str,
    execution_id: str | None,
) -> dict[str, Any]:
    """Persist completed JSON state to PostgreSQL when the mode requires it."""

    mode = _persistence_mode(payload)
    if mode == "json":
        return {"mode": "json", "stored": False}
    if mode == "postgres-unavailable":
        raise PersistenceUnavailable(
            "Resume Intelligence PostgreSQL persistence is unavailable: "
            "JOBQUEST_DATABASE_URL is not set"
        )
    if execution_id is None:
        raise PersistenceUnavailable(
            "Resume Intelligence PostgreSQL persistence requires an execution_id"
        )
    connection: Any = None
    try:
        connection = jobquest_db.connect()
        jobquest_db.assert_schema_version(connection)
        persisted = persistence.persist_result_from_state(
            connection,
            state_dir=state_dir,
            run_id=run_id,
            execution_id=execution_id,
        )
        return {
            "mode": "postgres",
            "stored": True,
            "readback_verified": True,
            **persisted.to_dict(),
        }
    except persistence.ConflictingResult as exc:
        raise PersistenceConflict(str(exc)) from exc
    except Exception as exc:
        raise PersistenceFailure(str(exc)) from exc
    finally:
        if connection is not None:
            jobquest_db.close(connection)


def submit_resume_intelligence(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and persist a Hermes-generated Resume Intelligence result."""

    if not isinstance(payload, Mapping):
        raise ResumeWorkflowError("submit payload must be an object")
    required = ("run_id", "completion")
    missing = [key for key in required if key not in payload]
    if missing:
        return {
            "ok": False,
            "error": {
                "code": "INVALID_REQUEST",
                "message": "missing Resume Intelligence submit fields: "
                + ", ".join(missing),
            },
        }

    run_id = _string(payload["run_id"], "run_id")
    execution_id_value = payload.get("execution_id")
    execution_id = (
        _string(execution_id_value, "execution_id")
        if execution_id_value is not None
        else None
    )
    correction_attempt = _integer(
        payload.get("correction_attempt", 0),
        "correction_attempt",
    )
    if correction_attempt not in {0, 1}:
        return {
            "ok": False,
            "error": {
                "code": "INVALID_REQUEST",
                "message": "correction_attempt must be 0 or 1",
            },
        }

    completion = payload.get("completion")
    if isinstance(completion, Mapping):
        completion_map = dict(completion)
    elif isinstance(completion, str):
        completion_map = {"content": completion}
    else:
        return {
            "ok": False,
            "error": {
                "code": "INVALID_REQUEST",
                "message": "completion must be an object or JSON string",
            },
        }
    completion_map, precheck_error = _normalize_submission_completion(completion_map)

    state_dir = _state_dir(
        Path(payload["data_dir"]) if payload.get("data_dir") else None,
        run_id,
        execution_id,
    )
    try:
        request = _read_json(state_dir / "request.json")
        request_binding = _bind_request_manifest(request, state_dir)
        execution_metadata = None
        if execution_id is not None:
            execution_metadata = _read_json(state_dir / "execution.json")
            if (
                execution_metadata.get("run_id") != run_id
                or execution_metadata.get("execution_id") != execution_id
            ):
                raise ResumeWorkflowError(
                    "execution provenance does not match requested run_id/execution_id"
                )
        ledger = _ledger(state_dir)
        attempts = list(ledger.get("attempts", []))
        latest = attempts[-1] if attempts else None
        try:
            digest = (
                audit.invalid_completion_sha256(completion_map)
                if precheck_error is not None
                else _completion_hash(completion_map)
            )
        except audit.CompletionCanonicalizationError as exc:
            return {
                "ok": False,
                "operation": "resume.submit",
                "run_id": run_id,
                "execution_id": execution_id,
                "status": "Failed",
                "error": {
                    "code": "INVALID_REQUEST",
                    "message": str(exc),
                    "correction_required": False,
                },
            }

        if latest is not None and latest.get("status") == "SUCCEEDED":
            if audit.completion_digest_matches(
                completion_map,
                latest.get("completion_hash", ""),
                canonicalization=latest.get("canonicalization"),
            ) and correction_attempt == 0:
                result = _read_json(state_dir / "result.json")
                if execution_id is not None:
                    result_execution = result.get("execution")
                    if not isinstance(result_execution, Mapping) or not audit.completion_digest_matches(
                        completion_map,
                        result_execution.get("completion_hash", ""),
                        canonicalization=result_execution.get("completion_canonicalization"),
                    ):
                        raise ResumeWorkflowError(
                            "persisted result completion hash does not match the resubmitted content"
                        )
                try:
                    persistence_info = _persist_state(
                        payload,
                        state_dir=state_dir,
                        run_id=run_id,
                        execution_id=execution_id,
                    )
                except (PersistenceConflict, PersistenceUnavailable, PersistenceFailure) as exc:
                    return _persistence_error_response(
                        exc,
                        run_id=run_id,
                        execution_id=execution_id,
                    )
                return {
                    "ok": True,
                    "operation": "resume.submit",
                    "run_id": run_id,
                    "execution_id": execution_id,
                    "reused": True,
                    "result": result,
                    "persistence": persistence_info,
                }
            raise ResumeWorkflowError(
                "a successful result already exists for this execution; "
                "submit a new execution_id with explicit supersedes_execution provenance"
            )

        if latest is not None and latest.get("status") == "INVALID_OUTPUT":
            if correction_attempt != 1:
                raise ResumeWorkflowError(
                    "a correction is required before resubmitting"
                )
            if any(int(item.get("attempt", 0)) >= 2 for item in attempts):
                raise ResumeWorkflowError(
                    "the corrected submission is also invalid; "
                    "no further correction is permitted"
                )
            attempt_number = 2
        elif correction_attempt == 1:
            raise ResumeWorkflowError(
                "a correction was attempted without a prior invalid output"
            )
        else:
            attempt_number = 1

        if precheck_error is not None:
            validation_error: Exception | str | None = precheck_error
            result = None
        else:
            try:
                result = core.submit_resume_result(request, completion_map)
            except Exception as exc:
                validation_error = exc
                result = None
            else:
                validation_error = None

        if validation_error is not None:
            message = str(validation_error)
            _append_attempt(
                state_dir,
                ledger,
                {
                    "attempt": attempt_number,
                    "status": "INVALID_OUTPUT",
                    "completion_hash": digest,
                    "canonicalization": (
                        audit.INVALID_OUTPUT_CANONICALIZATION_VERSION
                        if precheck_error is not None
                        else audit.CANONICALIZATION_VERSION
                    ),
                    "error": message,
                    "request_binding": request_binding,
                },
            )
            exhausted = attempt_number >= CORRECTION_BOUND + 1
            if execution_metadata is not None:
                execution_metadata["status"] = (
                    "CORRECTION_EXHAUSTED" if exhausted else "NEEDS_CORRECTION"
                )
                execution_metadata["last_validation_error"] = message
                execution_metadata["last_attempt"] = attempt_number
                _write_json(state_dir / "execution.json", execution_metadata)
            return {
                "ok": False,
                "operation": "resume.submit",
                "run_id": run_id,
                "execution_id": execution_id,
                "status": "Failed" if exhausted else "NeedsCorrection",
                "error": {
                    "code": "CORRECTION_EXHAUSTED" if exhausted else "INVALID_OUTPUT",
                    "message": message,
                    "correction_required": not exhausted,
                    "correction_bound": CORRECTION_BOUND,
                },
            }

        assert result is not None
        result_payload = result.to_dict()
        if execution_metadata is not None:
            result_payload["execution"] = {
                "execution_id": execution_id,
                "completion_hash": digest,
                "completion_canonicalization": audit.CANONICALIZATION_VERSION,
                "supersedes_execution": execution_metadata.get("supersedes_execution"),
                "request_binding": request_binding,
            }
        _write_json(state_dir / "result.json", result_payload)
        _append_attempt(
            state_dir,
            ledger,
            {
                "attempt": attempt_number,
                "status": "SUCCEEDED",
                "completion_hash": digest,
                "canonicalization": audit.CANONICALIZATION_VERSION,
                "request_binding": request_binding,
            },
        )
        if execution_metadata is not None:
            execution_metadata["status"] = "SUCCEEDED"
            execution_metadata["result_sha256"] = _file_sha256(state_dir / "result.json")
            execution_metadata["completion_hash"] = digest
            execution_metadata["completion_canonicalization"] = audit.CANONICALIZATION_VERSION
            if request_binding is not None:
                execution_metadata["request_manifest_sha256"] = request_binding[
                    "request_manifest_sha256"
                ]
                execution_metadata["prompt_sha256"] = request_binding["prompt_sha256"]
                execution_metadata["opportunity_ids"] = request_binding["opportunity_ids"]
            _write_json(state_dir / "execution.json", execution_metadata)
        try:
            persistence_info = _persist_state(
                payload,
                state_dir=state_dir,
                run_id=run_id,
                execution_id=execution_id,
            )
        except (PersistenceConflict, PersistenceUnavailable, PersistenceFailure) as exc:
            return _persistence_error_response(
                exc,
                run_id=run_id,
                execution_id=execution_id,
            )
        return {
            "ok": True,
            "operation": "resume.submit",
            "run_id": run_id,
            "execution_id": execution_id,
            "result": result_payload,
            "persistence": persistence_info,
        }
    except ResumeWorkflowError as exc:
        state_code = _correction_state_code(str(exc))
        if execution_id is not None and (state_dir / "execution.json").is_file():
            failed_metadata = _read_json(state_dir / "execution.json")
            failed_metadata["status"] = state_code
            failed_metadata["last_state_error"] = str(exc)
            _write_json(state_dir / "execution.json", failed_metadata)
        return {
            "ok": False,
            "operation": "resume.submit",
            "run_id": run_id,
            "execution_id": execution_id,
            "status": "Failed",
            "error": {
                "code": state_code,
                "message": str(exc),
                "correction_required": False,
            },
        }


def read_resume_intelligence(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Read and verify one persisted Resume Intelligence result from PostgreSQL."""

    if not isinstance(payload, Mapping):
        return {
            "ok": False,
            "operation": "resume.readback",
            "error": {
                "code": "INVALID_REQUEST",
                "message": "readback payload must be an object",
                "correction_required": False,
            },
        }
    required = ("run_id", "execution_id")
    missing = [key for key in required if key not in payload]
    if missing:
        return {
            "ok": False,
            "operation": "resume.readback",
            "error": {
                "code": "INVALID_REQUEST",
                "message": "missing Resume Intelligence readback fields: "
                + ", ".join(missing),
                "correction_required": False,
            },
        }
    run_id = _string(payload["run_id"], "run_id")
    execution_id = _string(payload["execution_id"], "execution_id")
    if not os.environ.get("JOBQUEST_DATABASE_URL"):
        return {
            "ok": False,
            "operation": "resume.readback",
            "run_id": run_id,
            "execution_id": execution_id,
            "error": {
                "code": "DATABASE_UNAVAILABLE",
                "message": (
                    "Resume Intelligence readback requires an explicit "
                    "JOBQUEST_DATABASE_URL; refusing to fall back to JSON state"
                ),
                "correction_required": False,
            },
            "persistence": {"mode": "postgres", "stored": False},
        }
    connection: Any = None
    try:
        connection = jobquest_db.connect()
        jobquest_db.assert_schema_version(connection)
        persisted = persistence.read_result(
            connection,
            run_id=run_id,
            execution_id=execution_id,
        )
        return {
            "ok": True,
            "operation": "resume.readback",
            "run_id": run_id,
            "execution_id": execution_id,
            "result_sha256": persisted.result_sha256,
            "completion_hash": persisted.completion_hash,
            "persistence": {
                "mode": "postgres",
                "stored": True,
                "readback_verified": True,
                **persisted.to_dict(),
            },
            "result": persisted.result,
            "analysis": persisted.analysis().to_dict(),
        }
    except persistence.ResultNotFound as exc:
        return {
            "ok": False,
            "operation": "resume.readback",
            "run_id": run_id,
            "execution_id": execution_id,
            "error": {
                "code": "RESUME_RESULT_NOT_FOUND",
                "message": str(exc),
                "correction_required": False,
            },
            "persistence": {"mode": "postgres", "stored": False},
        }
    except persistence.ConflictingResult as exc:
        return {
            "ok": False,
            "operation": "resume.readback",
            "run_id": run_id,
            "execution_id": execution_id,
            "error": {
                "code": "CONFLICTING_RESUME_INTELLIGENCE_RESULT",
                "message": str(exc),
                "correction_required": False,
            },
            "persistence": {"mode": "postgres", "stored": False},
        }
    except Exception as exc:
        return {
            "ok": False,
            "operation": "resume.readback",
            "run_id": run_id,
            "execution_id": execution_id,
            "error": {
                "code": "RESUME_READBACK_FAILED",
                "message": str(exc),
                "correction_required": False,
            },
            "persistence": {"mode": "postgres", "stored": False},
        }
    finally:
        if connection is not None:
            jobquest_db.close(connection)