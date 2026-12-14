"""LLM call ledger, uncertain-call handling, and budget guard.

The ledger persists intent before an external call and outcome after receipt.
Unknown cost is never represented as zero. The in-memory implementation is
used by offline tests; the same statuses are persisted by the PostgreSQL
pipeline/repository.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence


LLMCALL_STATUSES = {
    "INTENT_PERSISTED",
    "IN_FLIGHT",
    "SUCCEEDED",
    "FAILED_KNOWN",
    "INTERRUPTED/UNCERTAIN",
    "INVALID_OUTPUT",
    "REJECTED",
    "CACHED_REUSED",
}

UNCERTAIN_STATUSES = {"INTERRUPTED/UNCERTAIN", "IN_FLIGHT"}


class LLMCallError(ValueError):
    """Raised for invalid ledger transitions or budget exhaustion."""


class LLMCallUncertain(RuntimeError):
    """Raised when a ledger call is uncertain and must not be blindly retried."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class LLMCall:
    call_id: str
    stage: str
    scope: str
    purpose: str
    model: str = ""
    prompt_hash: str = ""
    input_hash: str = ""
    output_hash: str = ""
    status: str = "INTENT_PERSISTED"
    tokens_input: int | None = None
    tokens_output: int | None = None
    cost: float | None = None
    cost_known: bool = False
    error_category: str = ""
    error_message: str = ""
    idempotency_key: str = ""
    started_at: str = ""
    completed_at: str = ""
    request_snapshot: dict[str, Any] = field(default_factory=dict)
    response_snapshot: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in LLMCALL_STATUSES:
            raise LLMCallError(f"invalid LLM call status: {self.status}")
        if not self.call_id or not self.stage or not self.scope:
            raise LLMCallError("call_id, stage, and scope are required")
        if not self.prompt_hash or not self.input_hash:
            raise LLMCallError("prompt_hash and input_hash are required")
        if self.cost is not None and self.cost < 0:
            raise LLMCallError("cost cannot be negative")
        if not self.started_at:
            self.started_at = utc_now()

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "stage": self.stage,
            "scope": self.scope,
            "purpose": self.purpose,
            "model": self.model,
            "prompt_hash": self.prompt_hash,
            "input_hash": self.input_hash,
            "output_hash": self.output_hash,
            "status": self.status,
            "tokens_input": self.tokens_input,
            "tokens_output": self.tokens_output,
            "cost": self.cost,
            "cost_known": self.cost_known,
            "error_category": self.error_category,
            "error_message": self.error_message,
            "idempotency_key": self.idempotency_key,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "request_snapshot": dict(self.request_snapshot),
            "response_snapshot": dict(self.response_snapshot),
        }


class LLMCallLedger:
    def __init__(self) -> None:
        self.calls: dict[str, LLMCall] = {}

    def _get(self, call_id: str) -> LLMCall:
        try:
            return self.calls[call_id]
        except KeyError as exc:
            raise LLMCallError(f"unknown LLM call: {call_id}") from exc

    def get(self, call_id: str) -> LLMCall | None:
        return self.calls.get(call_id)

    def get_by_idempotency(self, idempotency_key: str) -> LLMCall | None:
        return next(
            (
                call
                for call in self.calls.values()
                if call.idempotency_key == idempotency_key
            ),
            None,
        )

    def to_dict(self) -> list[dict[str, Any]]:
        return [call.to_dict() for call in self.calls.values()]

    @classmethod
    def from_dict(cls, data: Sequence[Mapping[str, Any]]) -> "LLMCallLedger":
        ledger = cls()
        for item in data:
            call = LLMCall(**dict(item))
            ledger.calls[call.call_id] = call
        return ledger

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
        idempotency_key: str = "",
        request_snapshot: Mapping[str, Any] | None = None,
    ) -> LLMCall:
        if call_id in self.calls:
            raise LLMCallError(f"duplicate LLM call_id: {call_id}")
        call = LLMCall(
            call_id=call_id,
            stage=stage,
            scope=scope,
            purpose=purpose,
            model=model,
            prompt_hash=prompt_hash,
            input_hash=input_hash,
            idempotency_key=idempotency_key,
            request_snapshot=dict(request_snapshot or {}),
        )
        self.calls[call_id] = call
        return call

    def mark_in_flight(self, call_id: str) -> LLMCall:
        call = self._get(call_id)
        if call.status not in {"INTENT_PERSISTED", "IN_FLIGHT"}:
            raise LLMCallError(f"cannot mark IN_FLIGHT from {call.status}")
        call.status = "IN_FLIGHT"
        return call

    def mark_succeeded(
        self,
        call_id: str,
        *,
        output_hash: str,
        tokens_input: int | None = None,
        tokens_output: int | None = None,
        cost: float | None = None,
        cost_known: bool = False,
        response_snapshot: Mapping[str, Any] | None = None,
    ) -> LLMCall:
        call = self._get(call_id)
        if call.status not in {"IN_FLIGHT", "INTENT_PERSISTED"}:
            raise LLMCallError(f"cannot mark SUCCEEDED from {call.status}")
        call.status = "SUCCEEDED"
        call.output_hash = output_hash
        call.tokens_input = tokens_input
        call.tokens_output = tokens_output
        call.cost = cost
        call.cost_known = bool(cost_known and cost is not None)
        call.completed_at = utc_now()
        if response_snapshot is not None:
            call.response_snapshot = dict(response_snapshot)
        return call

    def mark_failed(
        self,
        call_id: str,
        *,
        error_category: str,
        error_message: str = "",
    ) -> LLMCall:
        call = self._get(call_id)
        if call.status in {"SUCCEEDED", "CACHED_REUSED"}:
            raise LLMCallError(f"cannot mark FAILED from {call.status}")
        call.status = "FAILED_KNOWN"
        call.error_category = error_category
        call.error_message = error_message
        call.completed_at = utc_now()
        return call

    def mark_interrupted(
        self,
        call_id: str,
        *,
        reason: str = "",
    ) -> LLMCall:
        call = self._get(call_id)
        if call.status in {"SUCCEEDED", "CACHED_REUSED"}:
            raise LLMCallError(f"cannot interrupt {call.status}")
        call.status = "INTERRUPTED/UNCERTAIN"
        call.error_message = reason
        call.completed_at = utc_now()
        return call

    def mark_invalid_output(self, call_id: str, reason: str = "") -> LLMCall:
        call = self._get(call_id)
        if call.status == "SUCCEEDED":
            call.status = "INVALID_OUTPUT"
        else:
            raise LLMCallError(f"cannot mark INVALID_OUTPUT from {call.status}")
        call.error_message = reason
        call.completed_at = utc_now()
        return call

    def mark_correction_succeeded(
        self,
        call_id: str,
        *,
        output_hash: str,
        cost: float | None = None,
        cost_known: bool = False,
        response_snapshot: Mapping[str, Any] | None = None,
    ) -> LLMCall:
        """Record a focused correction for a call whose first output was invalid."""

        call = self._get(call_id)
        if call.status != "INVALID_OUTPUT":
            raise LLMCallError(
                f"cannot settle correction from {call.status}"
            )
        call.status = "SUCCEEDED"
        call.output_hash = output_hash
        call.cost = cost
        call.cost_known = bool(cost_known and cost is not None)
        call.error_message = ""
        call.completed_at = utc_now()
        if response_snapshot is not None:
            call.response_snapshot = dict(response_snapshot)
        return call

    def mark_rejected(self, call_id: str, reason: str = "") -> LLMCall:
        call = self._get(call_id)
        if call.status == "SUCCEEDED":
            call.status = "REJECTED"
        else:
            raise LLMCallError(f"cannot mark REJECTED from {call.status}")
        call.error_message = reason
        call.completed_at = utc_now()
        return call

    def mark_cached_reused(
        self,
        call_id: str,
        *,
        output_hash: str,
        cost_known: bool = False,
        cost: float | None = None,
    ) -> LLMCall:
        call = self._get(call_id)
        if call.status != "INTENT_PERSISTED":
            raise LLMCallError(
                f"cache reuse requires INTENT_PERSISTED, got {call.status}"
            )
        call.status = "CACHED_REUSED"
        call.output_hash = output_hash
        call.cost = cost
        call.cost_known = bool(cost_known and cost is not None)
        call.completed_at = utc_now()
        return call

    def reconcile(self, *, run_id: str) -> list[LLMCall]:
        """Mark uncertain/in-flight calls for a run as interrupted.

        This does not invent a provider result. The caller must reconcile or
        require explicit approval before retrying.
        """

        uncertain = [
            call
            for call in self.calls.values()
            if call.scope == run_id and call.status in UNCERTAIN_STATUSES
        ]
        for call in uncertain:
            call.status = "INTERRUPTED/UNCERTAIN"
            call.completed_at = utc_now()
        return uncertain

    def unknown_cost_calls(self) -> list[LLMCall]:
        return [
            call
            for call in self.calls.values()
            if call.cost_known is False
            and call.status in {"SUCCEEDED", "INTERRUPTED/UNCERTAIN", "IN_FLIGHT"}
        ]


class JsonLLMCallLedger(LLMCallLedger):
    """A durable, atomic JSON ledger so a restart sees the same call intents."""

    def __init__(self, path: str | Path) -> None:
        super().__init__()
        self.path = Path(path)
        if self.path.exists():
            self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise LLMCallError(
                f"unable to read LLM ledger {self.path}: {exc}"
            ) from exc
        if not isinstance(data, list):
            raise LLMCallError(
                f"LLM ledger {self.path} must contain a JSON array"
            )
        self.calls.update(LLMCallLedger.from_dict(data).calls)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps([call.to_dict() for call in self.calls.values()], indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def record_intent(self, *args: Any, **kwargs: Any) -> LLMCall:
        call = super().record_intent(*args, **kwargs)
        self._save()
        return call

    def mark_in_flight(self, *args: Any, **kwargs: Any) -> LLMCall:
        call = super().mark_in_flight(*args, **kwargs)
        self._save()
        return call

    def mark_succeeded(self, *args: Any, **kwargs: Any) -> LLMCall:
        call = super().mark_succeeded(*args, **kwargs)
        self._save()
        return call

    def mark_failed(self, *args: Any, **kwargs: Any) -> LLMCall:
        call = super().mark_failed(*args, **kwargs)
        self._save()
        return call

    def mark_interrupted(self, *args: Any, **kwargs: Any) -> LLMCall:
        call = super().mark_interrupted(*args, **kwargs)
        self._save()
        return call

    def mark_invalid_output(self, *args: Any, **kwargs: Any) -> LLMCall:
        call = super().mark_invalid_output(*args, **kwargs)
        self._save()
        return call

    def mark_correction_succeeded(self, *args: Any, **kwargs: Any) -> LLMCall:
        call = super().mark_correction_succeeded(*args, **kwargs)
        self._save()
        return call

    def mark_rejected(self, *args: Any, **kwargs: Any) -> LLMCall:
        call = super().mark_rejected(*args, **kwargs)
        self._save()
        return call

    def mark_cached_reused(self, *args: Any, **kwargs: Any) -> LLMCall:
        call = super().mark_cached_reused(*args, **kwargs)
        self._save()
        return call

    def reconcile(self, *, run_id: str) -> list[LLMCall]:
        calls = super().reconcile(run_id=run_id)
        self._save()
        return calls


class BudgetGuard:
    def __init__(
        self,
        *,
        daily_limit: int,
        used: int = 0,
    ) -> None:
        if (
            not isinstance(daily_limit, int)
            or isinstance(daily_limit, bool)
            or daily_limit < 1
        ):
            raise ValueError("daily_limit must be a positive integer")
        if used < 0:
            raise ValueError("used cannot be negative")
        self.daily_limit = daily_limit
        self.used = used

    def remaining(self) -> int:
        return max(0, self.daily_limit - self.used)

    def reserve(self) -> None:
        if self.remaining() <= 0:
            raise LLMCallError("LLM budget exhausted")
        self.used += 1

    def release(self) -> None:
        if self.used > 0:
            self.used -= 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "daily_limit": self.daily_limit,
            "used": self.used,
            "remaining": self.remaining(),
        }
