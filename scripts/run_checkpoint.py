"""Run-level checkpoint persistence for the offline pipeline.

The checkpoint stores the pieces needed to resume a Partial run without
repeating completed L1/L2/preliminary work or duplicating tracker rows and
decision records. The in-memory implementation is the offline/test path; the
PostgreSQL implementation uses the existing ``runs.checkpoint`` JSONB column
and ``run_stages`` rows from ``migrations/0001_init.sql``.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Mapping, Sequence


class RunCheckpointError(RuntimeError):
    """Raised when a checkpoint cannot be read or written safely."""


def checkpoint_payload(
    *,
    run_id: str,
    status: str,
    stages: Mapping[str, str],
    evaluations: Sequence[Mapping[str, Any]],
    decisions: Sequence[Mapping[str, Any]],
    tracker_rows: Sequence[Sequence[Any]],
    opportunity_states: Mapping[str, Mapping[str, Any]],
    result: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "status": status,
        "stages": dict(stages),
        "evaluations": [dict(item) for item in evaluations],
        "decisions": [dict(item) for item in decisions],
        "tracker_rows": [list(row) for row in tracker_rows],
        "opportunity_states": {
            key: dict(value) for key, value in opportunity_states.items()
        },
        "result": copy.deepcopy(dict(result)) if result is not None else None,
    }


class InMemoryRunCheckpointRepository:
    """Deterministic in-memory checkpoint store for tests and development."""

    def __init__(self) -> None:
        self.checkpoints: dict[str, dict[str, Any]] = {}

    def get(self, run_id: str) -> dict[str, Any] | None:
        checkpoint = self.checkpoints.get(run_id)
        if checkpoint is None:
            return None
        return copy.deepcopy(checkpoint)

    def put(self, run_id: str, payload: Mapping[str, Any], **kwargs: Any) -> None:
        self.checkpoints[run_id] = copy.deepcopy(dict(payload))


class PostgresRunCheckpointRepository:
    """PostgreSQL checkpoint store using runs.checkpoint and run_stages.

    The connection must already have the approved schema applied. This class
    never creates schema objects and never opens a connection by itself.
    """

    def __init__(self, connection: Any) -> None:
        self.connection = connection

    def _require_connection(self) -> Any:
        if self.connection is None:
            raise RunCheckpointError("PostgreSQL checkpoint repository requires a connection")
        return self.connection

    def _fetch_one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        connection = self._require_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(sql, params)
            row = cursor.fetchone()
            if row is None:
                return None
            if hasattr(row, "keys"):
                return dict(row)
            description = getattr(cursor, "description", None) or []
            names = [getattr(item, "name", item[0]) for item in description]
            return dict(zip(names, row))
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()

    def _execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        connection = self._require_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(sql, params)
            return int(getattr(cursor, "rowcount", 0) or 0)
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()

    def get(self, run_id: str) -> dict[str, Any] | None:
        row = self._fetch_one(
            "SELECT status, checkpoint FROM runs WHERE run_id = %s",
            (run_id,),
        )
        if row is None:
            return None
        checkpoint = row.get("checkpoint")
        if checkpoint is None:
            checkpoint = {}
        if not isinstance(checkpoint, Mapping):
            raise RunCheckpointError(
                f"run checkpoint for {run_id!r} is not a JSON object"
            )
        result = dict(checkpoint)
        result["status"] = row.get("status") or checkpoint.get("status") or "Partial"
        return result

    def put(
        self,
        run_id: str,
        payload: Mapping[str, Any],
        *,
        candidate_id: str = "candidate",
        policy_id: str = "policy",
    ) -> None:
        status = str(payload.get("status") or "Partial")
        if status == "Completed":
            scoped = self._fetch_one(
                "SELECT run_id FROM run_reconciliations WHERE run_id = %s",
                (run_id,),
            )
            if scoped is not None:
                result = payload.get("result")
                ledger = self._fetch_one(
                    "SELECT status, declared_unique_count, preserved_count, "
                    "newly_assessed_count, terminal_assessed_count, "
                    "pending_count, failed_count, blocked_count, "
                    "unresolved_identity_count "
                    "FROM run_completion_ledgers WHERE run_id = %s",
                    (run_id,),
                )
                if (
                    payload.get("assessment_scope") is not True
                    or payload.get("completion_ledger") != run_id
                    or not isinstance(result, Mapping)
                    or result.get("completion_ledger") != run_id
                    or result.get("status") != "Completed"
                    or ledger is None
                    or ledger.get("status") != "COMPLETE"
                    or int(ledger.get("declared_unique_count") or 0)
                    != int(ledger.get("terminal_assessed_count") or 0)
                    or int(ledger.get("preserved_count") or 0)
                    + int(ledger.get("newly_assessed_count") or 0)
                    != int(ledger.get("terminal_assessed_count") or 0)
                    or int(ledger.get("pending_count") or 0) != 0
                    or int(ledger.get("failed_count") or 0) != 0
                    or int(ledger.get("blocked_count") or 0) != 0
                    or int(ledger.get("unresolved_identity_count") or 0) != 0
                ):
                    raise RunCheckpointError(
                        "assessment-scoped runs can be marked Completed only "
                        "by a verified completion-ledger finalize"
                    )
        stages = payload.get("stages") or {}
        current_stage = ""
        for name, stage_status in stages.items():
            if stage_status == "running":
                current_stage = name
                break
        if not current_stage:
            current_stage = str(payload.get("current_stage") or "final")

        self._execute(
            """
            INSERT INTO runs (
                run_id, candidate_id, policy_id, status, current_stage,
                checkpoint, finished_at
            )
            VALUES (%s, %s, %s, %s, %s, %s::jsonb,
                    CASE WHEN %s = 'Completed' THEN now() ELSE NULL END)
            ON CONFLICT (run_id) DO UPDATE SET
                status = EXCLUDED.status,
                current_stage = EXCLUDED.current_stage,
                checkpoint = EXCLUDED.checkpoint,
                finished_at = EXCLUDED.finished_at
            """,
            (
                run_id,
                candidate_id,
                policy_id,
                status,
                current_stage,
                json.dumps(dict(payload), default=str),
                status,
            ),
        )

        for stage, stage_status in stages.items():
            self._execute(
                """
                INSERT INTO run_stages (
                    run_id, stage, attempt, status, checkpoint
                )
                VALUES (%s, %s, 1, %s, %s::jsonb)
                ON CONFLICT (run_id, stage, attempt) DO UPDATE SET
                    status = EXCLUDED.status,
                    checkpoint = EXCLUDED.checkpoint
                """,
                (run_id, stage, stage_status, json.dumps({"stage": stage}, default=str)),
            )

class JsonRunCheckpointRepository:
    """Durable JSON checkpoint store for one or more runs.

    The file is replaced atomically. A corrupt or unreadable checkpoint fails
    closed instead of silently discarding recovery state.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._checkpoints: dict[str, dict[str, Any]] = {}
        if self.path.exists():
            self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RunCheckpointError(
                f"unable to read run checkpoint {self.path}: {exc}"
            ) from exc
        if isinstance(data, dict) and "run_id" in data:
            self._checkpoints[str(data["run_id"])] = data
            return
        if not isinstance(data, dict):
            raise RunCheckpointError(
                f"run checkpoint {self.path} must contain a JSON object"
            )
        self._checkpoints = {
            str(key): dict(value)
            for key, value in data.items()
            if isinstance(value, dict)
        }

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(self._checkpoints, indent=2, default=str),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def get(self, run_id: str) -> dict[str, Any] | None:
        checkpoint = self._checkpoints.get(run_id)
        return copy.deepcopy(checkpoint) if checkpoint is not None else None

    def put(
        self,
        run_id: str,
        payload: Mapping[str, Any],
        **kwargs: Any,
    ) -> None:
        current = self._checkpoints.get(run_id, {})
        status = str(payload.get("status") or "Partial")
        assessment_store: Mapping[str, Any] = {}
        if status == "Completed":
            try:
                loaded_store = json.loads(
                    (self.path.parent / "assessments.json").read_text(
                        encoding="utf-8"
                    )
                )
                if isinstance(loaded_store, Mapping):
                    assessment_store = loaded_store
            except (OSError, json.JSONDecodeError):
                assessment_store = {}
        reconciliations = assessment_store.get("reconciliations", [])
        persisted_scope = any(
            isinstance(item, Mapping) and item.get("run_id") == run_id
            for item in reconciliations
        )
        scoped = bool(
            payload.get("assessment_scope")
            or current.get("assessment_scope")
            or persisted_scope
        )
        if status == "Completed" and scoped:
            result = payload.get("result")
            ledgers = assessment_store.get("completion_ledgers", [])
            ledger = next(
                (
                    item for item in ledgers
                    if isinstance(item, Mapping) and item.get("run_id") == run_id
                ),
                None,
            )
            if (
                payload.get("completion_ledger") != run_id
                or not isinstance(result, Mapping)
                or result.get("status") != "Completed"
                or result.get("completion_ledger") != run_id
                or not isinstance(ledger, Mapping)
                or ledger.get("status") != "COMPLETE"
                or int(ledger.get("declared_unique_count") or 0)
                != int(ledger.get("terminal_assessed_count") or 0)
                or int(ledger.get("preserved_count") or 0)
                + int(ledger.get("newly_assessed_count") or 0)
                != int(ledger.get("terminal_assessed_count") or 0)
                or any(
                    int(ledger.get(name) or 0) != 0
                    for name in (
                        "pending_count",
                        "failed_count",
                        "blocked_count",
                        "unresolved_identity_count",
                        "duplicate_nonjob_invalid_count",
                    )
                )
            ):
                raise RunCheckpointError(
                    "assessment-scoped runs can be marked Completed only "
                    "by a verified completion-ledger finalize"
                )
        self._checkpoints[run_id] = copy.deepcopy(dict(payload))
        self._save()
