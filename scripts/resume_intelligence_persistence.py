"""PostgreSQL persistence for validated Resume Intelligence results.

The table stores the complete validated result payload plus the source, request,
completion and audit hashes needed for deterministic readback. It is append-only
by application contract: a repeated submission of the same successful result is
idempotent, while a conflicting or duplicate submission raises
:class:`ConflictingResult` and never updates an existing row.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, cast

import psycopg
from psycopg.rows import dict_row

from scripts import jobquest_db
from scripts import resume_intelligence_audit as audit
from scripts import resume_intelligence_core as core

TABLE = "resume_intelligence_results"
SCHEMA_VERSION = "0010"
EXECUTION_SCHEMA_VERSION = "jobquest.resume_intelligence.execution.v1"
RESULT_SCHEMA_VERSION = "jobquest.resume_intelligence.submit.v1"
CORE_RESULT_KEYS = (
    "schema_version",
    "level",
    "candidate_id",
    "resume_reference",
    "evidence",
    "recommendations",
    "warnings",
    "ats_assessment",
    "opportunity_ids",
)
_HEX_64 = re.compile(r"^[0-9a-f]{64}$")


class PersistenceError(RuntimeError):
    """The persisted result cannot satisfy its integrity or state contract."""


class ResultNotFound(PersistenceError):
    """No persisted result exists for the requested execution."""


class ConflictingResult(PersistenceError):
    """A different result or completion hash already occupies the key."""


@dataclass(frozen=True)
class PersistedResumeResult:
    run_id: str
    execution_id: str
    schema_version: str
    result: Mapping[str, Any]
    result_sha256: str
    completion_hash: str
    completion_canonicalization: str
    request_manifest_sha256: str
    prompt_sha256: str
    evidence_fingerprint: str
    opportunity_ids: tuple[str, ...]
    candidate_id: str
    resume_reference: str
    supersedes_execution: Mapping[str, Any] | None
    execution_sha256: str
    ledger_sha256: str

    def verify(self) -> dict[str, Any]:
        """Verify the row's payload and metadata against their stored hashes.

        Raises :class:`PersistenceError` on any mismatch. Returns a whitelisted
        summary without credentials or connection details.
        """

        payload = self.result
        execution = payload.get("execution")
        if not isinstance(execution, Mapping):
            raise PersistenceError("persisted result payload has no execution object")
        execution_map = dict(execution)
        if _result_sha256(payload) != self.result_sha256:
            raise PersistenceError("persisted result payload hash mismatch")
        if execution_map.get("completion_hash") != self.completion_hash:
            raise PersistenceError("persisted completion hash mismatch")
        if execution_map.get("completion_canonicalization") != self.completion_canonicalization:
            raise PersistenceError("persisted completion canonicalization mismatch")
        binding = execution_map.get("request_binding")
        if not isinstance(binding, Mapping):
            raise PersistenceError("persisted result has no request binding")
        binding_map = dict(binding)
        if self.request_manifest_sha256 != binding_map.get("request_manifest_sha256"):
            raise PersistenceError("persisted request manifest hash mismatch")
        if self.prompt_sha256 != binding_map.get("prompt_sha256"):
            raise PersistenceError("persisted prompt hash mismatch")
        if self.evidence_fingerprint != binding_map.get("evidence_fingerprint"):
            raise PersistenceError("persisted evidence fingerprint mismatch")
        if list(self.opportunity_ids) != payload.get("opportunity_ids"):
            raise PersistenceError("persisted opportunity IDs mismatch")
        if self.candidate_id != payload.get("candidate_id"):
            raise PersistenceError("persisted candidate ID mismatch")
        if self.resume_reference != payload.get("resume_reference"):
            raise PersistenceError("persisted resume reference mismatch")
        if self.supersedes_execution != execution_map.get("supersedes_execution"):
            raise PersistenceError("persisted supersedes provenance mismatch")
        if not isinstance(payload.get("evidence"), list):
            raise PersistenceError("persisted result evidence is not an array")
        if not isinstance(payload.get("recommendations"), list):
            raise PersistenceError("persisted result recommendations are not an array")
        if not isinstance(payload.get("opportunity_ids"), list):
            raise PersistenceError("persisted result opportunity IDs are not an array")
        return {
            "ok": True,
            "readback": "verified",
            "run_id": self.run_id,
            "execution_id": self.execution_id,
            "schema_version": self.schema_version,
            "result_sha256": self.result_sha256,
            "completion_hash": self.completion_hash,
            "completion_canonicalization": self.completion_canonicalization,
            "request_manifest_sha256": self.request_manifest_sha256,
            "prompt_sha256": self.prompt_sha256,
            "evidence_fingerprint": self.evidence_fingerprint,
            "opportunity_ids": list(self.opportunity_ids),
            "candidate_id": self.candidate_id,
            "resume_reference": self.resume_reference,
            "has_supersedes_execution": self.supersedes_execution is not None,
            "execution_sha256": self.execution_sha256,
            "ledger_sha256": self.ledger_sha256,
        }

    def to_dict(self) -> dict[str, Any]:
        return self.verify()

    def analysis(self) -> core.AnalysisResult:
        """Reconstruct the validated core result for downstream consumption."""

        payload = self.result
        missing = [key for key in CORE_RESULT_KEYS if key not in payload]
        if missing:
            raise PersistenceError(
                "persisted result is missing core keys: " + ", ".join(missing)
            )
        ats = payload["ats_assessment"]
        recommendations = [
            _recommendation_record(item) for item in payload["recommendations"]
        ]
        ats_assessment = None
        if ats is not None:
            ats_map = dict(ats)
            findings = ats_map.get("findings")
            if isinstance(findings, list):
                ats_map["findings"] = [_finding_record(finding) for finding in findings]
            ats_assessment = core.AtsAssessment(**ats_map)
        return core.AnalysisResult(
            schema_version=str(payload["schema_version"]),
            level=str(payload["level"]),
            candidate_id=str(payload["candidate_id"]),
            resume_reference=str(payload["resume_reference"]),
            evidence=[core.EvidenceRecord(**item) for item in payload["evidence"]],
            recommendations=recommendations,
            warnings=list(payload["warnings"]),
            ats_assessment=ats_assessment,
            opportunity_ids=list(payload["opportunity_ids"]),
        )


def _claim_record(item: Mapping[str, Any]) -> core.ClaimRecord:
    return core.ClaimRecord(**item)


def _finding_record(item: Mapping[str, Any]) -> core.AtsFinding:
    data = dict(item)
    claims = data.get("claims")
    if isinstance(claims, list):
        data["claims"] = [_claim_record(claim) for claim in claims]
    return core.AtsFinding(**data)


def _recommendation_record(item: Mapping[str, Any]) -> core.RecommendationRecord:
    data = dict(item)
    claims = data.get("claims")
    if isinstance(claims, list):
        data["claims"] = [_claim_record(claim) for claim in claims]
    return core.RecommendationRecord(**data)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _result_sha256(payload: Mapping[str, Any]) -> str:
    # result.json is canonical JSON plus one trailing newline; this reproduces
    # the source file hash exactly from the JSONB payload.
    return _sha256_bytes(audit.canonical_json_bytes(payload) + b"\n")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PersistenceError(f"{label} must be a non-empty string")
    return value


def _require_hex(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _HEX_64.fullmatch(value):
        raise PersistenceError(f"{label} must be a lowercase SHA-256 hex digest")
    return value


def _json_text(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _parse_json_object(path: Path) -> dict[str, Any]:
    try:
        data = audit.strict_json_loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PersistenceError(f"missing Resume Intelligence state file: {path}") from exc
    except (audit.CompletionCanonicalizationError, OSError, json.JSONDecodeError) as exc:
        raise PersistenceError(f"invalid Resume Intelligence state JSON: {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise PersistenceError(f"Resume Intelligence state must be an object: {path}")
    return cast(dict[str, Any], data)


def _select(
    connection: Any,
    run_id: str,
    execution_id: str,
) -> dict[str, Any] | None:
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            f"""
            SELECT
                run_id, execution_id, schema_version, result_payload,
                result_sha256, completion_hash, completion_canonicalization,
                request_manifest_sha256, prompt_sha256, evidence_fingerprint,
                opportunity_ids, candidate_id, resume_reference,
                supersedes_execution, execution_sha256, ledger_sha256
            FROM {TABLE}
            WHERE run_id = %s AND execution_id = %s
            """,
            (run_id, execution_id),
        )
        row = cursor.fetchone()
    return cast(dict[str, Any] | None, row)


def _select_by_completion_hash(
    connection: Any,
    run_id: str,
    completion_hash: str,
) -> dict[str, Any] | None:
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            f"""
            SELECT
                run_id, execution_id, schema_version, result_payload,
                result_sha256, completion_hash, completion_canonicalization,
                request_manifest_sha256, prompt_sha256, evidence_fingerprint,
                opportunity_ids, candidate_id, resume_reference,
                supersedes_execution, execution_sha256, ledger_sha256
            FROM {TABLE}
            WHERE run_id = %s AND completion_hash = %s
            """,
            (run_id, completion_hash),
        )
        row = cursor.fetchone()
    return cast(dict[str, Any] | None, row)


def _row_to_persisted(row: Mapping[str, Any]) -> PersistedResumeResult:
    opportunity_ids = row["opportunity_ids"]
    if not isinstance(opportunity_ids, list):
        raise PersistenceError("persisted opportunity IDs are not an array")
    return PersistedResumeResult(
        run_id=str(row["run_id"]),
        execution_id=str(row["execution_id"]),
        schema_version=str(row["schema_version"]),
        result=row["result_payload"],
        result_sha256=str(row["result_sha256"]),
        completion_hash=str(row["completion_hash"]),
        completion_canonicalization=str(row["completion_canonicalization"]),
        request_manifest_sha256=str(row["request_manifest_sha256"]),
        prompt_sha256=str(row["prompt_sha256"]),
        evidence_fingerprint=str(row["evidence_fingerprint"]),
        opportunity_ids=tuple(str(item) for item in opportunity_ids),
        candidate_id=str(row["candidate_id"]),
        resume_reference=str(row["resume_reference"]),
        supersedes_execution=row["supersedes_execution"],
        execution_sha256=str(row["execution_sha256"]),
        ledger_sha256=str(row["ledger_sha256"]),
    )


def _verify_existing(
    row: Mapping[str, Any],
    *,
    expected_result: Mapping[str, Any],
    expected_result_sha256: str,
    expected_completion_hash: str,
) -> PersistedResumeResult:
    persisted = _row_to_persisted(row)
    if persisted.result != expected_result:
        raise ConflictingResult(
            "persisted result payload differs from the submitted result"
        )
    if persisted.result_sha256 != expected_result_sha256:
        raise ConflictingResult(
            "persisted result hash differs from the submitted result hash"
        )
    if persisted.completion_hash != expected_completion_hash:
        raise ConflictingResult(
            "persisted completion hash differs from the submitted completion hash"
        )
    persisted.verify()
    return persisted


def _existing_or_conflict(
    connection: Any,
    *,
    run_id: str,
    execution_id: str,
    expected_result: Mapping[str, Any],
    expected_result_sha256: str,
    expected_completion_hash: str,
) -> PersistedResumeResult | None:
    by_execution = _select(connection, run_id, execution_id)
    by_hash = _select_by_completion_hash(connection, run_id, expected_completion_hash)
    if by_execution is None and by_hash is None:
        return None
    row = by_execution if by_execution is not None else by_hash
    assert row is not None
    if by_execution is not None and by_hash is not None:
        if by_execution["execution_id"] != by_hash["execution_id"]:
            raise ConflictingResult(
                "completion hash is already persisted by a different execution"
            )
    return _verify_existing(
        row,
        expected_result=expected_result,
        expected_result_sha256=expected_result_sha256,
        expected_completion_hash=expected_completion_hash,
    )


def _insert(
    connection: Any,
    *,
    run_id: str,
    execution_id: str,
    schema_version: str,
    result_payload: Mapping[str, Any],
    result_sha256: str,
    completion_hash: str,
    completion_canonicalization: str,
    request_binding: Mapping[str, Any],
    supersedes_execution: Mapping[str, Any] | None,
    execution_sha256: str,
    ledger_sha256: str,
) -> dict[str, Any]:
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            f"""
            INSERT INTO {TABLE} (
                run_id, execution_id, schema_version, result_payload,
                result_sha256, completion_hash, completion_canonicalization,
                request_manifest_sha256, prompt_sha256, evidence_fingerprint,
                opportunity_ids, candidate_id, resume_reference,
                supersedes_execution, execution_sha256, ledger_sha256,
                created_at
            )
            VALUES (
                %s, %s, %s, %s::jsonb, %s, %s, %s,
                %s, %s, %s, %s::jsonb, %s, %s,
                %s::jsonb, %s, %s, now()
            )
            RETURNING
                run_id, execution_id, schema_version, result_payload,
                result_sha256, completion_hash, completion_canonicalization,
                request_manifest_sha256, prompt_sha256, evidence_fingerprint,
                opportunity_ids, candidate_id, resume_reference,
                supersedes_execution, execution_sha256, ledger_sha256
            """,
            (
                run_id,
                execution_id,
                schema_version,
                _json_text(result_payload),
                result_sha256,
                completion_hash,
                completion_canonicalization,
                str(request_binding["request_manifest_sha256"]),
                str(request_binding["prompt_sha256"]),
                str(request_binding["evidence_fingerprint"]),
                _json_text(request_binding["opportunity_ids"]),
                str(result_payload["candidate_id"]),
                str(result_payload["resume_reference"]),
                _json_text(supersedes_execution) if supersedes_execution is not None else None,
                execution_sha256,
                ledger_sha256,
            ),
        )
        row = cursor.fetchone()
    if row is None:
        raise PersistenceError("database did not return the inserted Resume Intelligence result")
    return cast(dict[str, Any], row)


def persist_result(
    connection: Any,
    *,
    run_id: str,
    execution_id: str,
    result_payload: Mapping[str, Any],
    result_sha256: str,
    completion_hash: str,
    completion_canonicalization: str,
    request_binding: Mapping[str, Any],
    supersedes_execution: Mapping[str, Any] | None,
    execution_sha256: str,
    ledger_sha256: str,
    schema_version: str = EXECUTION_SCHEMA_VERSION,
) -> PersistedResumeResult:
    """Persist one validated result or return the existing identical row.

    Repeated submissions with the same result/completion hashes are idempotent.
    A different payload, result hash, completion hash, or execution identity for
    the same run raises :class:`ConflictingResult`; the existing row is never
    updated.
    """

    run_id = _require_text(run_id, "run_id")
    execution_id = _require_text(execution_id, "execution_id")
    schema_version = _require_text(schema_version, "schema_version")
    if not isinstance(result_payload, Mapping):
        raise PersistenceError("result payload must be an object")
    if not isinstance(request_binding, Mapping):
        raise PersistenceError("request binding must be an object")
    if supersedes_execution is not None and not isinstance(supersedes_execution, Mapping):
        raise PersistenceError("supersedes execution must be an object or null")
    result = dict(result_payload)
    execution = result.get("execution")
    if not isinstance(execution, Mapping):
        raise PersistenceError("result payload must contain an execution object")
    execution_map = dict(execution)
    binding = execution_map.get("request_binding")
    if not isinstance(binding, Mapping):
        raise PersistenceError("result execution must contain a request binding")
    binding_map = dict(binding)
    if str(binding_map.get("request_manifest_sha256")) != str(
        request_binding.get("request_manifest_sha256")
    ):
        raise PersistenceError("request binding request_manifest_sha256 mismatch")
    if str(binding_map.get("prompt_sha256")) != str(
        request_binding.get("prompt_sha256")
    ):
        raise PersistenceError("request binding prompt_sha256 mismatch")
    if list(binding_map.get("opportunity_ids") or []) != list(
        request_binding.get("opportunity_ids") or []
    ):
        raise PersistenceError("request binding opportunity_ids mismatch")
    if str(binding_map.get("evidence_fingerprint")) != str(
        request_binding.get("evidence_fingerprint")
    ):
        raise PersistenceError("request binding evidence_fingerprint mismatch")
    if execution_map.get("supersedes_execution") != supersedes_execution:
        raise PersistenceError("supersedes execution provenance mismatch")
    for key in ("candidate_id", "resume_reference"):
        value = result.get(key)
        if not isinstance(value, str) or not value.strip():
            raise PersistenceError(f"result {key} must be a non-empty string")
    if not isinstance(result.get("opportunity_ids"), list):
        raise PersistenceError("result opportunity_ids must be an array")
    if list(result["opportunity_ids"]) != list(binding_map.get("opportunity_ids") or []):
        raise PersistenceError("result opportunity_ids do not match the request binding")
    computed_result_sha256 = _result_sha256(result)
    if computed_result_sha256 != result_sha256:
        raise PersistenceError("result_sha256 does not match the result payload")
    if execution_map.get("completion_hash") != completion_hash:
        raise PersistenceError("completion_hash does not match the result execution")
    if execution_map.get("completion_canonicalization") != completion_canonicalization:
        raise PersistenceError(
            "completion_canonicalization does not match the result execution"
        )
    result_sha256 = _require_hex(result_sha256, "result_sha256")
    completion_hash = _require_hex(completion_hash, "completion_hash")
    execution_sha256 = _require_hex(execution_sha256, "execution_sha256")
    ledger_sha256 = _require_hex(ledger_sha256, "ledger_sha256")

    jobquest_db.assert_schema_version(connection, expected=SCHEMA_VERSION)
    with jobquest_db.transaction(connection):
        existing = _existing_or_conflict(
            connection,
            run_id=run_id,
            execution_id=execution_id,
            expected_result=result,
            expected_result_sha256=result_sha256,
            expected_completion_hash=completion_hash,
        )
        if existing is not None:
            return existing
        try:
            row = _insert(
                connection,
                run_id=run_id,
                execution_id=execution_id,
                schema_version=schema_version,
                result_payload=result,
                result_sha256=result_sha256,
                completion_hash=completion_hash,
                completion_canonicalization=completion_canonicalization,
                request_binding=binding_map,
                supersedes_execution=supersedes_execution,
                execution_sha256=execution_sha256,
                ledger_sha256=ledger_sha256,
            )
        except psycopg.errors.UniqueViolation:
            connection.rollback()
            existing = _existing_or_conflict(
                connection,
                run_id=run_id,
                execution_id=execution_id,
                expected_result=result,
                expected_result_sha256=result_sha256,
                expected_completion_hash=completion_hash,
            )
            if existing is None:
                raise PersistenceError(
                    "conflicting Resume Intelligence result insertion"
                ) from None
            return existing
        return _verify_existing(
            row,
            expected_result=result,
            expected_result_sha256=result_sha256,
            expected_completion_hash=completion_hash,
        )


def persist_result_from_state(
    connection: Any,
    *,
    state_dir: Path,
    run_id: str,
    execution_id: str,
) -> PersistedResumeResult:
    """Persist a completed execution from its JSON state directory.

    The source files are read-only inputs here. The function verifies the
    result/execution/ledger hashes and metadata before inserting, so a partial
    or tampered state cannot be persisted as a valid result.
    """

    state_dir = Path(state_dir)
    result_path = state_dir / "result.json"
    execution_path = state_dir / "execution.json"
    ledger_path = state_dir / "ledger.json"
    result = _parse_json_object(result_path)
    execution = _parse_json_object(execution_path)
    ledger = _parse_json_object(ledger_path)

    if execution.get("run_id") != run_id or execution.get("execution_id") != execution_id:
        raise PersistenceError("execution provenance does not match requested run/execution")
    result_execution = result.get("execution")
    if not isinstance(result_execution, Mapping):
        raise PersistenceError("result payload has no execution object")
    result_execution_map = dict(result_execution)
    if result_execution_map.get("execution_id") != execution_id:
        raise PersistenceError("result execution_id does not match requested execution")
    if execution.get("status") != "SUCCEEDED":
        raise PersistenceError("execution metadata is not SUCCEEDED")

    computed_result_sha256 = _result_sha256(result)
    if execution.get("result_sha256") != computed_result_sha256:
        raise PersistenceError("execution result hash does not match result.json")
    completion_hash = str(execution.get("completion_hash") or "")
    completion_canonicalization = str(
        execution.get("completion_canonicalization")
        or result_execution_map.get("completion_canonicalization")
        or ""
    )
    if execution.get("completion_hash") != completion_hash:
        raise PersistenceError("execution completion hash mismatch")
    if result_execution_map.get("completion_hash") != completion_hash:
        raise PersistenceError("result completion hash does not match execution metadata")
    if result_execution_map.get("completion_canonicalization") != completion_canonicalization:
        raise PersistenceError(
            "result completion canonicalization does not match execution metadata"
        )

    binding = result_execution_map.get("request_binding")
    if not isinstance(binding, Mapping):
        raise PersistenceError("result execution has no request binding")
    binding_map = dict(binding)
    if execution.get("request_manifest_sha256") != binding_map.get(
        "request_manifest_sha256"
    ):
        raise PersistenceError("execution request manifest hash mismatch")
    if execution.get("prompt_sha256") != binding_map.get("prompt_sha256"):
        raise PersistenceError("execution prompt hash mismatch")
    if list(execution.get("opportunity_ids") or []) != list(
        binding_map.get("opportunity_ids") or []
    ):
        raise PersistenceError("execution opportunity IDs mismatch")
    if execution.get("supersedes_execution") != result_execution_map.get(
        "supersedes_execution"
    ):
        raise PersistenceError("execution supersedes provenance mismatch")

    attempts = ledger.get("attempts")
    if not isinstance(attempts, list):
        raise PersistenceError("ledger attempts must be an array")
    successes = [
        attempt
        for attempt in attempts
        if isinstance(attempt, Mapping) and attempt.get("status") == "SUCCEEDED"
    ]
    if not successes:
        raise PersistenceError("ledger has no successful attempt")
    if str(successes[-1].get("completion_hash") or "") != completion_hash:
        raise PersistenceError("ledger successful completion hash mismatch")

    return persist_result(
        connection,
        run_id=run_id,
        execution_id=execution_id,
        result_payload=result,
        result_sha256=computed_result_sha256,
        completion_hash=completion_hash,
        completion_canonicalization=completion_canonicalization,
        request_binding=binding_map,
        supersedes_execution=result_execution_map.get("supersedes_execution"),
        execution_sha256=_sha256_file(execution_path),
        ledger_sha256=_sha256_file(ledger_path),
        schema_version=str(execution.get("schema_version") or EXECUTION_SCHEMA_VERSION),
    )


def read_result(
    connection: Any,
    *,
    run_id: str,
    execution_id: str,
) -> PersistedResumeResult:
    """Read and verify one persisted result."""

    run_id = _require_text(run_id, "run_id")
    execution_id = _require_text(execution_id, "execution_id")
    jobquest_db.assert_schema_version(connection, expected=SCHEMA_VERSION)
    row = _select(connection, run_id, execution_id)
    if row is None:
        raise ResultNotFound(
            f"Resume Intelligence result not found for run/execution: "
            f"{run_id}/{execution_id}"
        )
    persisted = _row_to_persisted(row)
    persisted.verify()
    return persisted