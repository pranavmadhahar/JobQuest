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
from pathlib import Path
from typing import Any, Mapping, Sequence

from scripts import resume_intelligence_core as core
from scripts import resume_intelligence_integration as integration

REQUEST_SCHEMA = "jobquest.resume_intelligence.prepare.v1"
RESULT_SCHEMA = "jobquest.resume_intelligence.submit.v1"
CORRECTION_BOUND = 1


class ResumeWorkflowError(ValueError):
    """Invalid or state-conflicting Resume Intelligence submission."""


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
    return integration.explicit_text_result(resume_text)


def _state_dir(data_dir: Path | None, run_id: str) -> Path:
    root = (data_dir or Path(".jobquest")).expanduser()
    if not root.is_absolute():
        root = (Path.cwd() / root).resolve()
    return root / "resume_intelligence" / run_id


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ResumeWorkflowError(f"missing Resume Intelligence state: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ResumeWorkflowError(f"invalid Resume Intelligence state JSON: {path}") from exc
    if not isinstance(data, dict):
        raise ResumeWorkflowError(f"Resume Intelligence state must be an object: {path}")
    return data


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _completion_hash(completion: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(completion, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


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
        request = core.build_resume_request(
            candidate=candidate,
            resume_text=resume_evidence.text,
            opportunities=opportunities,
            target_roles=payload.get("target_roles"),
            adjacent_specialisations=payload.get("adjacent_specialisations"),
            input_format=resume_evidence.input_format,
            document_structure=resume_evidence.structure.to_dict(),
            level=level,
        )
        context = {
            "schema_version": "jobquest.resume_intelligence.context.v1",
            "run_id": run_id,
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
        state_dir = _state_dir(
            Path(payload["data_dir"]) if payload.get("data_dir") else None,
            run_id,
        )
        _write_json(state_dir / "request.json", request)
        _write_json(state_dir / "context.json", context)
        _write_json(state_dir / "ledger.json", {"run_id": run_id, "attempts": []})
        return {
            "ok": True,
            "operation": "resume.prepare",
            "run_id": run_id,
            "correction_bound": CORRECTION_BOUND,
            "request": {
                "schema_version": REQUEST_SCHEMA,
                "level": level,
                "candidate_id": request["candidate_id"],
                "resume_reference": request["resume_reference"],
                "input_format": request["input_format"],
                "allowed_targets": request["allowed_targets"],
                "prompt": request["prompt"],
                "evidence": request["evidence"],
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

    state_dir = _state_dir(
        Path(payload["data_dir"]) if payload.get("data_dir") else None,
        run_id,
    )
    try:
        request = _read_json(state_dir / "request.json")
        ledger = _ledger(state_dir)
        attempts = list(ledger.get("attempts", []))
        latest = attempts[-1] if attempts else None
        digest = _completion_hash(completion_map)

        if latest is not None and latest.get("status") == "SUCCEEDED":
            if latest.get("completion_hash") == digest and correction_attempt == 0:
                return {
                    "ok": True,
                    "operation": "resume.submit",
                    "run_id": run_id,
                    "reused": True,
                    "result": _read_json(state_dir / "result.json"),
                }
            if correction_attempt:
                raise ResumeWorkflowError(
                    "a correction was already used for this run"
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

        try:
            result = core.submit_resume_result(request, completion_map)
        except Exception as exc:
            _append_attempt(
                state_dir,
                ledger,
                {
                    "attempt": attempt_number,
                    "status": "INVALID_OUTPUT",
                    "completion_hash": digest,
                    "error": str(exc),
                },
            )
            return {
                "ok": False,
                "operation": "resume.submit",
                "run_id": run_id,
                "status": "NeedsCorrection",
                "error": {
                    "code": "INVALID_OUTPUT",
                    "message": str(exc),
                    "correction_required": True,
                    "correction_bound": CORRECTION_BOUND,
                },
            }

        result_payload = result.to_dict()
        _write_json(state_dir / "result.json", result_payload)
        _append_attempt(
            state_dir,
            ledger,
            {
                "attempt": attempt_number,
                "status": "SUCCEEDED",
                "completion_hash": digest,
            },
        )
        return {
            "ok": True,
            "operation": "resume.submit",
            "run_id": run_id,
            "result": result_payload,
        }
    except ResumeWorkflowError as exc:
        return {
            "ok": False,
            "operation": "resume.submit",
            "run_id": run_id,
            "status": "Failed",
            "error": {
                    "code": _correction_state_code(str(exc)),
                "message": str(exc),
                "correction_required": False,
            },
        }