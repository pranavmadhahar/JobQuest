"""PostgreSQL-backed LLM call ledger.

The ledger uses the existing ``llm_calls`` table from V1 schema version 1. It
persists intent before an external call, outcome after receipt, and keeps
unknown costs as NULL with ``cost_known = false`` so a restart can never
mistake an unknown charge for zero.

Deduplication is by ``call_id`` and by the unique ``idempotency_key``. A
restart constructs a new ledger from the same connection and loads existing
calls; callers must reconcile ``IN_FLIGHT``/``INTERRUPTED/UNCERTAIN`` rows
before retrying.
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from .llm_calls import (
    LLMCall,
    LLMCallError,
    LLMCallLedger,
    UNCERTAIN_STATUSES,
)


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _json_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise LLMCallError(f"invalid JSON snapshot in llm_calls: {exc}") from exc
        return dict(parsed) if isinstance(parsed, Mapping) else {}
    return {}


def _json_text(value: Mapping[str, Any] | None) -> str:
    return json.dumps(
        dict(value or {}),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _number(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


class PostgresLLMCallLedger(LLMCallLedger):
    """Durable ledger backed by ``llm_calls``."""

    def __init__(self, connection: Any) -> None:
        super().__init__()
        self.connection = connection
        self._load()

    def _require_connection(self) -> Any:
        if self.connection is None:
            raise LLMCallError("PostgreSQL LLM ledger requires an open connection")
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

    def _fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        connection = self._require_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(sql, params)
            rows = cursor.fetchall() or []
            converted: list[dict[str, Any]] = []
            for row in rows:
                if hasattr(row, "keys"):
                    converted.append(dict(row))
                else:
                    description = getattr(cursor, "description", None) or []
                    names = [getattr(item, "name", item[0]) for item in description]
                    converted.append(dict(zip(names, row)))
            return converted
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

    def _row_to_call(self, row: Mapping[str, Any]) -> LLMCall:
        return LLMCall(
            call_id=_text(row.get("call_id")),
            stage=_text(row.get("stage")),
            scope=_text(row.get("scope")),
            purpose=_text(row.get("purpose")),
            model=_text(row.get("model")),
            provider=_text(row.get("provider")),
            logical_call_id=_text(row.get("logical_call_id")) or _text(row.get("call_id")),
            attempt=int(row.get("attempt") or 1),
            prompt_hash=_text(row.get("prompt_hash")),
            input_hash=_text(row.get("input_hash")),
            output_hash=_text(row.get("output_hash")),
            status=_text(row.get("status")),
            tokens_input=(
                int(row["tokens_input"]) if row.get("tokens_input") is not None else None
            ),
            tokens_output=(
                int(row["tokens_output"]) if row.get("tokens_output") is not None else None
            ),
            cost=_number(row.get("cost")),
            cost_known=bool(row.get("cost_known")),
            error_category=_text(row.get("error_category")),
            error_message=_text(row.get("error_message")),
            error_details=_json_mapping(row.get("error_details")),
            retry_after_seconds=_number(row.get("retry_after_seconds")),
            next_eligible_at=_text(row.get("next_eligible_at")),
            idempotency_key=_text(row.get("idempotency_key")),
            started_at=_text(row.get("started_at")),
            completed_at=_text(row.get("completed_at")),
            request_snapshot=_json_mapping(row.get("request_snapshot")),
            response_snapshot=_json_mapping(row.get("response_snapshot")),
        )

    def _load(self) -> None:
        rows = self._fetch_all(
            """
            SELECT call_id, stage, scope, purpose, model, provider, logical_call_id,
                   attempt, prompt_hash, input_hash, output_hash, status,
                   tokens_input, tokens_output, cost, cost_known, error_category,
                   error_message, error_details, retry_after_seconds,
                   next_eligible_at, idempotency_key, started_at, completed_at,
                   request_snapshot, response_snapshot
            FROM llm_calls
            """
        )
        for row in rows:
            call = self._row_to_call(row)
            self.calls[call.call_id] = call

    def _call_id_by_idempotency(self, idempotency_key: str) -> str | None:
        if not idempotency_key:
            return None
        for call in self.calls.values():
            if call.idempotency_key == idempotency_key:
                return call.call_id
        return None

    def record_intent(
        self,
        *,
        call_id: str,
        stage: str,
        scope: str,
        purpose: str,
        prompt_hash: str,
        input_hash: str,
        model: str = "",
        provider: str = "",
        logical_call_id: str | None = None,
        attempt: int = 1,
        idempotency_key: str = "",
        request_snapshot: Mapping[str, Any] | None = None,
    ) -> LLMCall:
        if call_id in self.calls:
            raise LLMCallError(f"duplicate LLM call_id: {call_id}")
        existing_idempotency = self._call_id_by_idempotency(idempotency_key)
        if existing_idempotency is not None and existing_idempotency != call_id:
            raise LLMCallError(
                f"duplicate LLM idempotency_key: {idempotency_key}"
            )

        cursor = self._require_connection().cursor()
        try:
            cursor.execute(
                """
                INSERT INTO llm_calls (
                    call_id, stage, scope, purpose, model, provider,
                    logical_call_id, attempt, prompt_hash, input_hash, status,
                    cost_known, idempotency_key, request_snapshot
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    'INTENT_PERSISTED', false, %s, %s::jsonb
                )
                ON CONFLICT (call_id) DO NOTHING
                RETURNING call_id
                """,
                (
                    call_id,
                    stage,
                    scope,
                    purpose,
                    model,
                    provider,
                    logical_call_id or call_id,
                    attempt,
                    prompt_hash,
                    input_hash,
                    # An empty idempotency key is not a usable key. Store NULL
                    # so multiple keyless calls remain distinct, matching the
                    # in-memory ledger; PostgreSQL treats NULLs as distinct.
                    idempotency_key or None,
                    _json_text(request_snapshot),
                ),
            )
            row = cursor.fetchone()
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()

        if row is None:
            existing = self._fetch_one(
                "SELECT call_id FROM llm_calls WHERE call_id = %s",
                (call_id,),
            )
            if existing is not None:
                raise LLMCallError(f"duplicate LLM call_id: {call_id}")
            raise LLMCallError(f"unable to persist LLM call intent: {call_id}")

        call = LLMCall(
            call_id=call_id,
            stage=stage,
            scope=scope,
            purpose=purpose,
            model=model,
            provider=provider,
            logical_call_id=logical_call_id or call_id,
            attempt=attempt,
            prompt_hash=prompt_hash,
            input_hash=input_hash,
            idempotency_key=idempotency_key,
            request_snapshot=dict(request_snapshot or {}),
        )
        self.calls[call_id] = call
        return call

    def _transition(
        self,
        call_id: str,
        assignments: str,
        params: Sequence[Any],
        where: str = "1 = 1",
    ) -> LLMCall:
        updated = self._execute(
            f"UPDATE llm_calls SET {assignments} WHERE call_id = %s AND ({where})",
            (*params, call_id),
        )
        if updated != 1:
            raise LLMCallError(f"unknown or stale LLM call: {call_id}")
        row = self._fetch_one(
            "SELECT * FROM llm_calls WHERE call_id = %s",
            (call_id,),
        )
        if row is None:
            raise LLMCallError(f"unknown LLM call: {call_id}")
        call = self._row_to_call(row)
        self.calls[call_id] = call
        return call

    def mark_in_flight(self, call_id: str) -> LLMCall:
        return self._transition(
            call_id,
            "status = 'IN_FLIGHT'",
            (),
            where="status IN ('INTENT_PERSISTED', 'IN_FLIGHT')",
        )

    def mark_succeeded(
        self,
        call_id: str,
        *,
        output_hash: str,
        tokens_input: int | None = None,
        tokens_output: int | None = None,
        cost: float | None = None,
        cost_known: bool = False,
        model: str | None = None,
        provider: str | None = None,
        response_snapshot: Mapping[str, Any] | None = None,
    ) -> LLMCall:
        existing = self.calls.get(call_id)
        effective_model = model if model is not None else (existing.model if existing else "")
        effective_provider = provider if provider is not None else (existing.provider if existing else "")
        return self._transition(
            call_id,
            """
            status = 'SUCCEEDED',
            output_hash = %s,
            tokens_input = %s,
            tokens_output = %s,
            cost = %s,
            cost_known = %s,
            model = %s,
            provider = %s,
            error_category = NULL,
            error_message = NULL,
            error_details = '{}'::jsonb,
            retry_after_seconds = NULL,
            next_eligible_at = NULL,
            completed_at = now(),
            response_snapshot = %s::jsonb
            """,
            (
                output_hash,
                tokens_input,
                tokens_output,
                cost,
                bool(cost_known and cost is not None),
                effective_model,
                effective_provider,
                _json_text(response_snapshot),
            ),
            where="status IN ('IN_FLIGHT', 'INTENT_PERSISTED')",
        )

    def mark_failed(
        self,
        call_id: str,
        *,
        error_category: str,
        error_message: str = "",
        error_details: Mapping[str, Any] | None = None,
    ) -> LLMCall:
        return self._transition(
            call_id,
            """
            status = 'FAILED_KNOWN',
            error_category = %s,
            error_message = %s,
            error_details = %s::jsonb,
            retry_after_seconds = NULL,
            next_eligible_at = NULL,
            completed_at = now()
            """,
            (error_category, error_message, _json_text(error_details)),
            where="status NOT IN ('SUCCEEDED', 'CACHED_REUSED')",
        )

    def mark_deferred(
        self,
        call_id: str,
        *,
        error_message: str,
        error_details: Mapping[str, Any],
        retry_after_seconds: float,
        next_eligible_at: str,
    ) -> LLMCall:
        return self._transition(
            call_id,
            """
            status = 'DEFERRED',
            error_category = 'HTTP_429_RATE_LIMITED',
            error_message = %s,
            error_details = %s::jsonb,
            retry_after_seconds = %s,
            next_eligible_at = %s,
            completed_at = now()
            """,
            (
                error_message,
                _json_text(error_details),
                retry_after_seconds,
                next_eligible_at,
            ),
            where="status IN ('IN_FLIGHT', 'INTENT_PERSISTED')",
        )

    def mark_interrupted(
        self,
        call_id: str,
        *,
        reason: str = "",
        error_details: Mapping[str, Any] | None = None,
    ) -> LLMCall:
        return self._transition(
            call_id,
            """
            status = 'INTERRUPTED/UNCERTAIN',
            error_message = %s,
            error_details = %s::jsonb,
            completed_at = now()
            """,
            (reason, _json_text(error_details)),
            where="status NOT IN ('SUCCEEDED', 'CACHED_REUSED')",
        )

    def mark_invalid_output(self, call_id: str, reason: str = "") -> LLMCall:
        return self._transition(
            call_id,
            """
            status = 'INVALID_OUTPUT',
            error_message = %s,
            completed_at = now()
            """,
            (reason,),
            where="status IN ('INTENT_PERSISTED', 'IN_FLIGHT', 'SUCCEEDED')",
        )

    def mark_correction_succeeded(
        self,
        call_id: str,
        *,
        output_hash: str,
        cost: float | None = None,
        cost_known: bool = False,
        response_snapshot: Mapping[str, Any] | None = None,
    ) -> LLMCall:
        return self._transition(
            call_id,
            """
            status = 'SUCCEEDED',
            output_hash = %s,
            cost = %s,
            cost_known = %s,
            error_message = NULL,
            completed_at = now(),
            response_snapshot = %s::jsonb
            """,
            (
                output_hash,
                cost,
                bool(cost_known and cost is not None),
                _json_text(response_snapshot),
            ),
            where="status = 'INVALID_OUTPUT'",
        )

    def mark_rejected(self, call_id: str, reason: str = "") -> LLMCall:
        return self._transition(
            call_id,
            """
            status = 'REJECTED',
            error_message = %s,
            completed_at = now()
            """,
            (reason,),
            where="status = 'SUCCEEDED'",
        )

    def mark_cached_reused(
        self,
        call_id: str,
        *,
        output_hash: str,
        cost_known: bool = False,
        cost: float | None = None,
    ) -> LLMCall:
        return self._transition(
            call_id,
            """
            status = 'CACHED_REUSED',
            output_hash = %s,
            cost = %s,
            cost_known = %s,
            completed_at = now()
            """,
            (
                output_hash,
                cost,
                bool(cost_known and cost is not None),
            ),
            where="status = 'INTENT_PERSISTED'",
        )

    def reconcile(self, *, run_id: str) -> list[LLMCall]:
        updated = self._execute(
            """
            UPDATE llm_calls
            SET status = 'INTERRUPTED/UNCERTAIN',
                completed_at = now()
            WHERE scope = %s
              AND status IN ('IN_FLIGHT', 'INTERRUPTED/UNCERTAIN')
            """,
            (run_id,),
        )
        if updated:
            self._load()
        return [
            call
            for call in self.calls.values()
            if call.scope == run_id
            and call.status in UNCERTAIN_STATUSES
        ]

    def unknown_cost_calls(self) -> list[LLMCall]:
        return [
            call
            for call in self.calls.values()
            if not call.cost_known
            and call.status
            in {"SUCCEEDED", "INTERRUPTED/UNCERTAIN", "IN_FLIGHT"}
        ]
