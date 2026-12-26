"""JobQuest pipeline controller for the frozen V1 design.

This module performs discovery-to-ranking orchestration using persistent
repositories and injected deterministic handlers. It makes no network, database,
Sheets, Gmail, provider, or LLM calls. The default operational persistence mode
is PostgreSQL; JSON is the explicit offline/test mode selected by
``JOBQUEST_PERSISTENCE=json``. Missing PostgreSQL configuration raises instead
of falling back to JSON or in-memory storage. Real adapters can be supplied
behind the same narrow interfaces.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from .assessment_repository import (
    AssessmentRepository,
    InMemoryAssessmentRepository,
    JsonAssessmentRepository,
    PostgresAssessmentRepository,
)
from .evaluation import (
    EvaluationError,
    build_evaluation_record,
    compute_rankings,
    derive_recommendation,
    matrix_lookup,
)
from .gmail import (
    GmailValidationError,
    build_gmail_report,
    dry_run_gmail_report,
    load_gmail_state,
    send_gmail_report,
    validate_gmail_report,
)
from .jobquest_db import (
    DatabaseError,
    close,
    commit,
    connect,
    load_database_settings,
    rollback,
)
from .llm_calls import (
    JsonLLMCallLedger,
    LLMCallDeferred,
    LLMCallError,
    LLMCallLedger,
    LLMCallProviderError,
    LLMCallRateLimited,
    LLMCallUncertain,
    UNCERTAIN_STATUSES,
    utc_now,
)
from .llm_retry import retry_delay_seconds
from .normalization import content_hash, normalize_raw_listing
from .opportunity_repository import (
    InMemoryOpportunityRepository,
    JsonOpportunityRepository,
    PostgresOpportunityRepository,
)
from .reporting import (
    ChecklistInputs,
    build_run_row_v2,
    build_tracker_row_v2,
    derive_counts,
    derive_run_status,
    run_checklist,
)
from .run_checkpoint import (
    JsonRunCheckpointRepository,
    PostgresRunCheckpointRepository,
    checkpoint_payload,
)
from .postgres_ledger import PostgresLLMCallLedger
from .screening import (
    InMemoryScreeningRepository,
    L1Result,
    L2Result,
    ScreeningError,
    derive_final_decision,
    evaluate_l1,
    load_l1_rules,
    validate_l2_payload,
)
from .verification import (
    URLAttempt,
    URLVerification,
    build_url_verification,
    research_triggers,
    verification_required,
)


LLMHandler = Callable[..., Mapping[str, Any]]
PROJECT_ROOT = Path(__file__).resolve().parents[1]
MAX_LLM_ATTEMPTS_PER_TASK = 4
MAX_LLM_TOTAL_WAIT_SECONDS = 3600.0
LLM_RETRY_BASE_SECONDS = 5.0
LLM_RETRY_DELAY_CAP_SECONDS = 60.0


class HandlerConfigurationError(ValueError):
    """Raised when an operational run lacks approved evaluation handlers."""


class AssessmentSubmissionError(ValueError):
    """Raised when a Hermes-submitted assessment cannot be accepted."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "INVALID_SUBMISSION",
        correction_required: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.correction_required = correction_required


@dataclass
class PipelineDependencies:
    l2_handler: LLMHandler | None = None
    l2_correction_handler: Callable[..., Mapping[str, Any]] | None = None
    allow_l2_correction: bool = True
    evaluation_handler: LLMHandler | None = None
    verification_attempts: Mapping[str, Sequence[URLAttempt | Mapping[str, Any]]] = field(
        default_factory=dict
    )
    default_verification_attempts: Sequence[URLAttempt | Mapping[str, Any]] = field(
        default_factory=tuple
    )
    research: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    default_research: Mapping[str, Any] | None = None
    optional_verification_opportunities: set[str] = field(default_factory=set)
    research_adapter: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None
    verification_adapter: Callable[
        [Mapping[str, Any]],
        Sequence[URLAttempt | Mapping[str, Any]],
    ] | None = None
    ledger: LLMCallLedger | None = None
    assessment_repository: AssessmentRepository | None = None
    gmail_state_path: str | None = None
    gmail_sender: Any | None = None
    gmail_run_number: int = 0
    gmail_dry_run: bool = False
    gmail_send_authorized: bool = False
    gmail_artifact: Mapping[str, Any] | None = None
    opportunity_repository: Any | None = None
    run_repository: Any | None = None
    run_checkpoint_repository: Any | None = None
    sheets_writer: Any | None = None
    run_history_writer: Any | None = None
    gmail_read_back: Any | None = None
    connection: Any | None = None
    owns_connection: bool = False


@dataclass
class PipelineResult:
    run_id: str
    status: str
    stages: dict[str, str]
    coverage: dict[str, Any]
    screening_counts: dict[str, int]
    recommendation_counts: dict[str, int]
    counts: dict[str, Any]
    evaluations: list[dict[str, Any]]
    decisions: list[dict[str, Any]]
    ranking: list[dict[str, Any]]
    tracker_rows: list[list[Any]]
    run_row: list[Any]
    checklist: list[dict[str, Any]]
    checklist_failures: list[str]
    gmail_status: str = "Disabled"
    errors: list[str] = field(default_factory=list)
    generated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "stages": self.stages,
            "coverage": self.coverage,
            "screening_counts": self.screening_counts,
            "recommendation_counts": self.recommendation_counts,
            "counts": self.counts,
            "evaluations": self.evaluations,
            "decisions": self.decisions,
            "ranking": self.ranking,
            "tracker_rows": self.tracker_rows,
            "run_row": self.run_row,
            "checklist": self.checklist,
            "checklist_failures": self.checklist_failures,
            "gmail_status": self.gmail_status,
            "errors": self.errors,
            "generated_at": self.generated_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PipelineResult":
        """Reconstruct a result from a persisted checkpoint payload."""

        return cls(
            run_id=str(data["run_id"]),
            status=str(data["status"]),
            stages=dict(data.get("stages") or {}),
            coverage=dict(data.get("coverage") or {}),
            screening_counts=dict(data.get("screening_counts") or {}),
            recommendation_counts=dict(data.get("recommendation_counts") or {}),
            counts=dict(data.get("counts") or {}),
            evaluations=[dict(item) for item in data.get("evaluations") or []],
            decisions=[dict(item) for item in data.get("decisions") or []],
            ranking=[dict(item) for item in data.get("ranking") or []],
            tracker_rows=[list(row) for row in data.get("tracker_rows") or []],
            run_row=list(data.get("run_row") or []),
            checklist=[dict(item) for item in data.get("checklist") or []],
            checklist_failures=list(data.get("checklist_failures") or []),
            gmail_status=str(data.get("gmail_status") or "Disabled"),
            errors=list(data.get("errors") or []),
            generated_at=str(data.get("generated_at") or ""),
        )


class InMemoryRunRepository:
    """Minimal run-level idempotency store for offline pipeline use."""

    def __init__(self) -> None:
        self.runs: dict[str, PipelineResult] = {}

    def get(self, run_id: str) -> PipelineResult | None:
        return self.runs.get(run_id)

    def put(self, result: PipelineResult) -> None:
        self.runs[result.run_id] = result


def _default_l2_handler(
    opportunity: Mapping[str, Any],
    l1: L1Result,
) -> Mapping[str, Any]:
    if opportunity.get("l2_outcome"):
        return {
            "outcome": str(opportunity["l2_outcome"]),
            "exclusion_rule_id": opportunity.get("l2_exclusion_rule_id", ""),
            "exclusion_reason_codes": opportunity.get("l2_reason_codes", []),
            "evidence": opportunity.get("l2_evidence") or {"basis": "offline_fixture"},
            "processing_reason": opportunity.get("l2_processing_reason", ""),
            "missing_information": opportunity.get("l2_missing_information", []),
            "retryable": bool(opportunity.get("l2_retryable", False)),
            "review_required": bool(
                opportunity.get("l2_review_required", False)
            ),
        }
    return {
        "outcome": "RETAIN",
        "evidence": {"basis": "offline_default_retain"},
    }


def _default_evaluation_handler(
    opportunity: Mapping[str, Any],
    *,
    stage: str,
    prior: Mapping[str, Any] | None = None,
) -> Mapping[str, Any]:
    embedded = opportunity.get("evaluation")
    if isinstance(embedded, Mapping):
        return dict(embedded)

    technical = str(opportunity.get("technical_alignment") or "Insufficient Evidence")
    experience = str(
        opportunity.get("experience_eligibility")
        or "Insufficient Evidence"
    )
    overall = matrix_lookup(technical, experience)
    if stage == "PRELIMINARY":
        recommendation = "Not Established"
    else:
        recommendation = derive_recommendation(overall)

    limitations = []
    if technical == "Insufficient Evidence":
        limitations.append(
            "The supplied opportunity record does not establish technical alignment."
        )
    if experience == "Insufficient Evidence":
        limitations.append(
            "The supplied opportunity record does not establish experience eligibility."
        )
    evidence = {
        "basis": "offline_fixture",
        "stage": stage,
        "prior_version": (prior or {}).get("version"),
    }
    if limitations:
        evidence["limitations"] = limitations

    return {
        "technical_alignment": technical,
        "experience_eligibility": experience,
        "overall_suitability": overall,
        "recommendation": recommendation,
        "confidence": str(opportunity.get("confidence") or "Medium"),
        "experience_flexibility": str(
            opportunity.get("experience_flexibility") or "Not Established"
        ),
        "employer_attribution": str(
            opportunity.get("employer_attribution") or "Unknown"
        ),
        "mandatory_barrier": bool(opportunity.get("mandatory_barrier", False)),
        "barrier_evidence": opportunity.get("barrier_evidence") or {},
        "barrier_confidence": str(opportunity.get("barrier_confidence") or ""),
        "reason_codes": opportunity.get("reason_codes", []),
        "evidence": evidence,
        "experience_assessment": opportunity.get("experience_assessment", ""),
        "match_explanation": opportunity.get("match_explanation", ""),
        "key_gaps": opportunity.get("key_gaps", ""),
    }


def _require_operational_handlers(
    dependencies: PipelineDependencies,
) -> None:
    """Reject omitted or offline-default handlers in operational mode."""

    missing = []
    if dependencies.l2_handler is None or dependencies.l2_handler is _default_l2_handler:
        missing.append("l2_handler")
    if (
        dependencies.evaluation_handler is None
        or dependencies.evaluation_handler is _default_evaluation_handler
    ):
        missing.append("evaluation_handler")
    if missing:
        raise HandlerConfigurationError(
            "operational pipeline execution requires approved l2_handler and "
            "evaluation_handler; offline default handlers require "
            "allow_offline_handlers=True"
        )


def _stable_hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def _ledger_attempt(
    ledger: Any,
    scope: str,
    logical_call_id: str,
    attempt: int = 1,
) -> Any | None:
    """Return the persisted attempt for a logical call in a run scope."""

    if ledger is None:
        return None
    attempts = ledger.attempts_for(scope, logical_call_id)
    for candidate in attempts:
        if candidate.attempt == attempt:
            return candidate
    return attempts[-1] if attempts else None


def _resolve_attempt_call_id(
    ledger: Any,
    logical_call_id: str,
    scope: str,
    attempt: int,
) -> str:
    """Return a ledger-unique attempt ID for a logical call.

    The ledger key is the attempt call ID. A new run that repeats a logical
    call must not silently collide with the previous run's attempt; the logical
    ID stays stable for reuse, while the persisted attempt ID is scoped when
    the same logical ID already exists in another run.
    """

    if ledger is None or not hasattr(ledger, "get"):
        return logical_call_id if attempt == 1 else f"{logical_call_id}:attempt:{attempt}"
    existing = ledger.get(logical_call_id)
    if attempt == 1:
        if existing is None or getattr(existing, "scope", None) == scope:
            return logical_call_id
        if getattr(existing, "logical_call_id", None) == logical_call_id:
            return f"{logical_call_id}:run:{scope}"
        return logical_call_id
    # Every later attempt is scoped by run so a logical call resumed in a
    # different run cannot collide with an attempt recorded elsewhere.
    return f"{logical_call_id}:attempt:{attempt}:{scope}"


def _ledger_invoke(
    ledger: LLMCallLedger | None,
    budget: Any | None,
    *,
    call_id: str,
    stage: str,
    scope: str,
    purpose: str,
    input_value: Mapping[str, Any],
    invoke: Callable[[], Mapping[str, Any]],
    connection: Any | None = None,
    checkpoint: Callable[[], None] | None = None,
    now: datetime | None = None,
) -> Mapping[str, Any]:
    """Invoke one logical LLM task with durable, reset-aware attempts.

    Hermes owns each provider request, its internal retry policy, and fallback
    routing. JobQuest never sleeps/retries a 429 in the active run: it records a
    DEFERRED attempt and returns Partial until the provider's eligible time.
    """

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    else:
        current = current.astimezone(timezone.utc)

    attempts = ledger.attempts_for(scope, call_id) if ledger is not None else []
    successful = next(
        (
            attempt
            for attempt in reversed(attempts)
            if attempt.status in {"SUCCEEDED", "CACHED_REUSED"}
        ),
        None,
    )
    if successful is not None:
        if not successful.response_snapshot:
            raise LLMCallError(
                f"LLM call {successful.call_id} succeeded without a response snapshot"
            )
        return dict(successful.response_snapshot)

    latest = attempts[-1] if attempts else None
    if latest is not None and latest.status in UNCERTAIN_STATUSES | {"INTENT_PERSISTED"}:
        raise LLMCallUncertain(
            f"LLM call {call_id} is uncertain; reconcile before retry",
            provider_error=latest.error_details,
        )

    attempt_number = 1
    if latest is not None:
        if latest.status == "DEFERRED":
            attempt_call_id = _resolve_attempt_call_id(
                ledger, call_id, scope, latest.attempt
            )
            due_text = latest.next_eligible_at
            total_wait = sum(
                float(item.retry_after_seconds or 0.0)
                for item in attempts
                if item.status == "DEFERRED"
            )
            if total_wait >= MAX_LLM_TOTAL_WAIT_SECONDS:
                raise LLMCallDeferred(
                    f"LLM call {call_id} exhausted its total retry-wait budget",
                    logical_call_id=call_id,
                    next_eligible_at=due_text,
                    retry_after_seconds=float(latest.retry_after_seconds or 0.0),
                    attempt=latest.attempt,
                    error_details=latest.error_details,
                    retry_exhausted=True,
                    attempt_call_id=attempt_call_id,
                )
            try:
                due = datetime.fromisoformat(due_text.replace("Z", "+00:00"))
                if due.tzinfo is None:
                    due = due.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                raise LLMCallDeferred(
                    f"LLM call {call_id} has invalid deferred eligibility metadata",
                    logical_call_id=call_id,
                    next_eligible_at=due_text,
                    retry_after_seconds=float(latest.retry_after_seconds or 0.0),
                    attempt=latest.attempt,
                    error_details=latest.error_details,
                    retry_exhausted=True,
                    attempt_call_id=attempt_call_id,
                )
            if latest.error_details.get("retry_exhausted") or latest.attempt >= MAX_LLM_ATTEMPTS_PER_TASK:
                raise LLMCallDeferred(
                    f"LLM call {call_id} exhausted its bounded retry attempts",
                    logical_call_id=call_id,
                    next_eligible_at=due_text,
                    retry_after_seconds=float(latest.retry_after_seconds or 0.0),
                    attempt=latest.attempt,
                    error_details=latest.error_details,
                    retry_exhausted=True,
                    attempt_call_id=attempt_call_id,
                )
            if current < due.astimezone(timezone.utc):
                raise LLMCallDeferred(
                    f"LLM call {call_id} is deferred until {due_text}",
                    logical_call_id=call_id,
                    next_eligible_at=due_text,
                    retry_after_seconds=float(latest.retry_after_seconds or 0.0),
                    attempt=latest.attempt,
                    error_details=latest.error_details,
                    attempt_call_id=attempt_call_id,
                )
            attempt_number = latest.attempt + 1
        elif latest.status == "FAILED_KNOWN":
            raise LLMCallError(
                f"LLM call {call_id} has a known non-retryable failure: "
                f"{latest.error_category or latest.error_message}"
            )
        else:
            raise LLMCallError(
                f"LLM call {call_id} cannot resume from status {latest.status}"
            )

    attempt_call_id = _resolve_attempt_call_id(
        ledger, call_id, scope, attempt_number
    )
    active_connection = connection
    if active_connection is None and ledger is not None:
        active_connection = getattr(ledger, "connection", None)

    def persist_checkpoint() -> None:
        if checkpoint is not None:
            checkpoint()
        if active_connection is not None:
            commit(active_connection)

    def persist_ledger_outcome() -> None:
        if active_connection is not None:
            commit(active_connection)
        if checkpoint is not None:
            checkpoint()
            if active_connection is not None:
                commit(active_connection)

    if budget is not None:
        budget.reserve()

    try:
        if ledger is not None:
            ledger.record_intent(
                call_id=attempt_call_id,
                stage=stage,
                scope=scope,
                purpose=purpose,
                prompt_hash=_stable_hash({"stage": stage, "scope": scope}),
                input_hash=_stable_hash(input_value),
                logical_call_id=call_id,
                attempt=attempt_number,
                idempotency_key=attempt_call_id,
                request_snapshot={
                    "logical_call_id": call_id,
                    "attempt": attempt_number,
                    "input": dict(input_value),
                },
            )
            ledger.mark_in_flight(attempt_call_id)
            persist_checkpoint()

        payload = invoke()
    except LLMCallRateLimited as exc:
        provider_delay = retry_delay_seconds(exc.headers, exc.body, now=current)
        if provider_delay is None or provider_delay <= 0:
            base = min(
                LLM_RETRY_BASE_SECONDS * (2 ** max(0, attempt_number - 1)),
                LLM_RETRY_DELAY_CAP_SECONDS,
            )
            scheduled_delay = max(0.5, min(LLM_RETRY_DELAY_CAP_SECONDS, base * random.uniform(0.75, 1.25)))
        else:
            scheduled_delay = provider_delay
        next_eligible = (current + timedelta(seconds=scheduled_delay)).isoformat()
        details = exc.to_dict()
        details["provider_retry_after_seconds"] = provider_delay
        details["scheduled_retry_after_seconds"] = scheduled_delay
        exhausted = attempt_number >= MAX_LLM_ATTEMPTS_PER_TASK
        details["retry_exhausted"] = exhausted
        if ledger is not None:
            try:
                ledger.mark_deferred(
                    attempt_call_id,
                    error_message=str(exc),
                    error_details=details,
                    retry_after_seconds=scheduled_delay,
                    next_eligible_at=next_eligible,
                )
                persist_ledger_outcome()
            except Exception as ledger_exc:
                raise ledger_exc from exc
        if budget is not None:
            budget.release()
        raise LLMCallDeferred(
            f"LLM call {call_id} was rate limited; deferred until {next_eligible}",
            logical_call_id=call_id,
            next_eligible_at=next_eligible,
            retry_after_seconds=scheduled_delay,
            attempt=attempt_number,
            error_details=details,
            retry_exhausted=exhausted,
            attempt_call_id=attempt_call_id,
        ) from exc
    except LLMCallUncertain as exc:
        if ledger is not None:
            try:
                ledger.mark_interrupted(
                    attempt_call_id,
                    reason=str(exc),
                    error_details=exc.provider_error,
                )
                persist_ledger_outcome()
            except Exception as ledger_exc:
                raise ledger_exc from exc
        if budget is not None:
            budget.release()
        raise
    except Exception as exc:
        if ledger is not None:
            try:
                details = exc.to_dict() if isinstance(exc, LLMCallProviderError) else {}
                category = (
                    f"HTTP_{exc.http_status}"
                    if isinstance(exc, LLMCallProviderError) and exc.http_status is not None
                    else type(exc).__name__
                )
                ledger.mark_failed(
                    attempt_call_id,
                    error_category=category,
                    error_message=str(exc),
                    error_details=details,
                )
                persist_ledger_outcome()
            except Exception as ledger_exc:
                raise ledger_exc from exc
        if budget is not None:
            budget.release()
        raise

    if ledger is not None:
        cost = payload.get("cost") if isinstance(payload, Mapping) else None
        cost_known = bool(payload.get("cost_known")) if isinstance(payload, Mapping) else False
        model = payload.get("model") if isinstance(payload, Mapping) else None
        provider = payload.get("provider") if isinstance(payload, Mapping) else None
        ledger.mark_succeeded(
            attempt_call_id,
            output_hash=_stable_hash(payload),
            cost=cost,
            cost_known=cost_known,
            model=str(model) if model else None,
            provider=str(provider) if provider else None,
            response_snapshot=payload,
        )
        persist_ledger_outcome()
    return payload


def _merge_raw_listing_result(
    normalized: Mapping[str, Any],
    saved: Mapping[str, Any],
) -> dict[str, Any]:
    """Return the full normalized listing plus identity columns from a repository.

    Some PostgreSQL implementations return only the identity columns from an
    upsert. The pipeline must not rebuild an opportunity from that partial row;
    it needs the original title/company/description/timestamps and the returned
    identity linkage.
    """

    merged = dict(normalized)
    for key in ("raw_listing_id", "identity_status", "linked_opportunity_id"):
        if key in saved:
            merged[key] = saved[key]
    for key, value in saved.items():
        if key not in merged:
            merged[key] = value
    return merged


def _opportunity_key(raw: Mapping[str, Any]) -> str:
    """Stable identity key shared by opportunity creation and resolution."""

    if raw.get("canonical_url"):
        return "url:" + str(raw.get("canonical_url") or "").casefold()
    if raw.get("source_posting_id"):
        return "posting:" + str(raw.get("source_posting_id") or "").casefold()
    return "content:" + str(raw.get("content_hash") or "")


def _opportunity_key_for_record(record: Mapping[str, Any]) -> str:
    """Derive a pipeline identity key from a stored opportunity record.

    Pipeline runs are resumed and resubmitted; without consulting already
    persisted opportunities, a content-keyed raw listing can create a second
    provisional opportunity on every run. That duplicate then produces a second
    unresolved identity work item and hides the true remaining-assessment ID
    from ``assessment_status``. The key mirrors ``_opportunity_key`` so an
    existing opportunity is reused rather than duplicated.
    """

    canonical_url = str(record.get("canonical_url") or "").strip()
    if canonical_url:
        return "url:" + canonical_url.casefold()
    for alias in record.get("aliases") or []:
        if (
            str(alias.get("alias_type") or "") == "source_posting_id"
            and str(alias.get("alias_value") or "").strip()
        ):
            return "posting:" + str(alias.get("alias_value")).casefold()
    content = {
        "job_title": record.get("job_title", ""),
        "company": record.get("company", ""),
        "location": record.get("location", ""),
        "job_url": canonical_url,
        "description": record.get("description", ""),
        "work_mode": record.get("work_mode", ""),
        "employment_type": record.get("employment_type", ""),
        "experience_required": record.get("experience_required", ""),
        "key_skills": record.get("key_skills", []),
    }
    return "content:" + content_hash(content)


def _ensure_opportunity(
    repository: Any,
    raw: Mapping[str, Any],
) -> str | None:
    """Create/link a confirmed opportunity from a linked raw listing."""

    linked_id = str(raw.get("linked_opportunity_id") or "")
    if linked_id:
        existing = repository.get_opportunity(linked_id)
        if existing is not None:
            return linked_id

    opportunity = {
        "opportunity_id": raw.get("opportunity_id") or "",
        "job_title": raw.get("job_title", ""),
        "company": raw.get("company", ""),
        "location": raw.get("location", ""),
        "canonical_url": raw.get("canonical_url", ""),
        "description": raw.get("description", ""),
        "work_mode": raw.get("work_mode", ""),
        "employment_type": raw.get("employment_type", ""),
        "experience_required": raw.get("experience_required", ""),
        "key_skills": raw.get("key_skills", []),
        "salary": raw.get("salary", ""),
        "first_seen_at": raw.get("first_seen_at", ""),
        "last_seen_at": raw.get("last_seen_at", ""),
    }
    saved = repository.upsert_opportunity(opportunity)
    if raw.get("canonical_url"):
        repository.add_alias(
            saved["opportunity_id"],
            "canonical_url",
            str(saved["canonical_url"]),
            is_current=True,
        )
    if raw.get("source_posting_id"):
        repository.add_alias(
            saved["opportunity_id"],
            "source_posting_id",
            str(raw["source_posting_id"]),
            is_current=True,
        )
    return saved["opportunity_id"]


def _research_for(
    opportunity_id: str,
    research: Mapping[str, Mapping[str, Any]],
) -> Mapping[str, Any] | None:
    return research.get(opportunity_id)


def _verification_for(
    opportunity_id: str,
    verification_attempts: Mapping[str, Sequence[URLAttempt | Mapping[str, Any]]],
) -> list[URLAttempt | Mapping[str, Any]]:
    return list(verification_attempts.get(opportunity_id, []))


def _attempt_gmail(
    result: Mapping[str, Any],
    dependencies: PipelineDependencies,
    run_id: str,
    run_number: int,
    checklist_failures: Sequence[str],
) -> str:
    """Send a curated report only when explicitly enabled with a sender.

    A configured state that is not enabled returns ``Disabled``.  An enabled
    state without a sender, a missing run number, or a base-row report raises
    ``Misconfigured`` so the run is Partial and the caller can fail closed.

    When ``gmail_dry_run`` is true, the report is built and validated without
    sending or writing the state; ``DryRun`` is returned when a send would be
    allowed, ``NotRequired`` when no report is required, and ``Denied`` or
    ``Misconfigured`` otherwise. A live run without the per-run authorization
    flag returns ``Disabled`` before reading state, building a report, or
    invoking a sender; it cannot consume a ledger intent or pilot attempt.
    """

    if not dependencies.gmail_dry_run and not dependencies.gmail_send_authorized:
        return "Disabled"

    artifact = dependencies.gmail_artifact

    if dependencies.gmail_dry_run:
        if not dependencies.gmail_state_path or run_number <= 0:
            return "Misconfigured"
        if not Path(dependencies.gmail_state_path).exists():
            return "Misconfigured"
        if artifact is None:
            try:
                report = build_gmail_report(result, run_number=run_number)
            except GmailValidationError:
                return "Denied"
            except Exception:
                return "Misconfigured"
        else:
            report = None
        dry = dry_run_gmail_report(
            report,
            state_path=dependencies.gmail_state_path,
            run_id=run_id,
            run_number=run_number,
            checklist_failures=checklist_failures,
            artifact=artifact,
        )
        if dry.status == "NotRequired":
            return "NotRequired"
        if dry.would_send:
            return "DryRun"
        if dry.status == "Misconfigured":
            return "Misconfigured"
        return "Denied"

    if not dependencies.gmail_state_path:
        return "Disabled"
    if run_number <= 0:
        return "Misconfigured"
    if not Path(dependencies.gmail_state_path).exists():
        return "Misconfigured"

    state = load_gmail_state(dependencies.gmail_state_path)
    if not state.enabled:
        return "Disabled"
    if dependencies.gmail_sender is None:
        return "Misconfigured"

    if artifact is None:
        try:
            report = build_gmail_report(result, run_number=run_number)
        except GmailValidationError:
            return "Denied"
        except Exception:
            return "Misconfigured"
    else:
        report = None

    send = send_gmail_report(
        report,
        state_path=dependencies.gmail_state_path,
        run_id=run_id,
        run_number=run_number,
        sender=dependencies.gmail_sender,
        checklist_failures=checklist_failures,
        read_back=dependencies.gmail_read_back,
        send_authorized=True,
        artifact=artifact,
    )
    if send.status in {"Sent", "Reconciled"}:
        return "Sent"
    if send.status == "NotRequired":
        return "NotRequired"
    if send.status == "Uncertain":
        return "Uncertain"
    if send.status == "Misconfigured":
        return "Misconfigured"
    return "Denied"


def _sheets_recovery_status(
    writer: Any | None,
    run_id: str,
    result: Mapping[str, Any],
) -> str:
    if writer is None:
        return "Skipped"
    try:
        reader = getattr(writer, "read", None)
        if callable(reader) and reader(run_id) is not None:
            return "existing"
        writer_method = getattr(writer, "write", None)
        if not callable(writer_method):
            return "Skipped"
        outcome = str(writer_method(run_id, result)).lower()
        if outcome in {"written", "success", "ok"}:
            return "written"
        if outcome in {"duplicate", "existing", "reconciled"}:
            return "existing"
        return "uncertain"
    except Exception:
        return "uncertain"


def _run_history_recovery_status(
    writer: Any | None,
    run_id: str,
    run_row: Sequence[Any],
) -> str:
    if writer is None:
        return "Skipped"
    try:
        reader = getattr(writer, "get", None)
        if callable(reader) and reader(run_id) is not None:
            return "existing"
        appender = getattr(writer, "append", None)
        if not callable(appender):
            return "Skipped"
        outcome = str(appender(run_id, list(run_row))).lower()
        if outcome in {"appended", "written", "success", "ok"}:
            return "appended"
        if outcome in {"duplicate", "existing", "reconciled"}:
            return "existing"
        return "uncertain"
    except Exception:
        return "uncertain"


class PersistenceConfigurationError(DatabaseError):
    """Raised when the requested persistence mode cannot be honored safely."""


def _persistence_mode() -> str:
    mode = os.environ.get("JOBQUEST_PERSISTENCE", "postgres").strip().lower()
    if mode not in {"postgres", "json"}:
        raise PersistenceConfigurationError(
            "JOBQUEST_PERSISTENCE must be 'postgres' or 'json'; "
            "an operational run must not silently choose another backend"
        )
    return mode


def _offline_data_dir() -> Path:
    """Return the stable offline JSON directory.

    ``$JOBQUEST_DATA_DIR`` overrides the default project-local ``.jobquest``
    directory. Relative values are resolved against the project root, not the
    caller's current working directory.
    """

    configured = os.environ.get("JOBQUEST_DATA_DIR")
    if not configured:
        return PROJECT_ROOT / ".jobquest"
    path = Path(configured).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def _default_pipeline_dependencies() -> PipelineDependencies:
    """Build the persistent dependencies for normal execution.

    The default operational mode is PostgreSQL. JSON is selected only by the
    explicit ``JOBQUEST_PERSISTENCE=json`` setting, which is the offline/test
    mode. Missing PostgreSQL configuration raises rather than falling back to
    JSON or an in-memory repository.
    """

    mode = _persistence_mode()
    if mode == "json":
        data_dir = _offline_data_dir()
        return PipelineDependencies(
            opportunity_repository=JsonOpportunityRepository(
                data_dir / "opportunities.json"
            ),
            run_checkpoint_repository=JsonRunCheckpointRepository(
                data_dir / "checkpoint.json"
            ),
            ledger=JsonLLMCallLedger(data_dir / "ledger.json"),
            assessment_repository=JsonAssessmentRepository(
                data_dir / "assessments.json"
            ),
        )

    settings = load_database_settings()
    connection = connect(settings)
    try:
        return PipelineDependencies(
            opportunity_repository=PostgresOpportunityRepository(connection),
            run_checkpoint_repository=PostgresRunCheckpointRepository(connection),
            ledger=PostgresLLMCallLedger(connection),
            assessment_repository=PostgresAssessmentRepository(connection),
            connection=connection,
            owns_connection=True,
        )
    except Exception:
        close(connection)
        raise


def _validate_operational_dependencies(dependencies: PipelineDependencies) -> None:
    """Reject explicit JSON/in-memory dependencies in PostgreSQL mode.

    This is a guard at the execution boundary, not a runtime substitution. A
    caller that wants JSON must set ``JOBQUEST_PERSISTENCE=json`` explicitly.
    """

    if _persistence_mode() != "postgres":
        return
    if not isinstance(
        dependencies.opportunity_repository, PostgresOpportunityRepository
    ):
        raise PersistenceConfigurationError(
            "JOBQUEST_PERSISTENCE=postgres requires a PostgresOpportunityRepository; "
            "refusing to silently use JSON or in-memory persistence"
        )
    if not isinstance(
        dependencies.run_checkpoint_repository, PostgresRunCheckpointRepository
    ):
        raise PersistenceConfigurationError(
            "JOBQUEST_PERSISTENCE=postgres requires a "
            "PostgresRunCheckpointRepository; refusing to silently use JSON "
            "or in-memory checkpoints"
        )
    if not isinstance(dependencies.ledger, PostgresLLMCallLedger):
        raise PersistenceConfigurationError(
            "JOBQUEST_PERSISTENCE=postgres requires a PostgresLLMCallLedger; "
            "refusing to silently use JSON or in-memory ledger persistence"
        )
    if not isinstance(
        dependencies.assessment_repository, PostgresAssessmentRepository
    ):
        raise PersistenceConfigurationError(
            "JOBQUEST_PERSISTENCE=postgres requires a "
            "PostgresAssessmentRepository; refusing to use non-normalized "
            "assessment persistence"
        )


def _deferred_entry(exc: LLMCallDeferred) -> dict[str, Any]:
    call_id = (
        exc.attempt_call_id
        or (
            exc.logical_call_id
            if exc.attempt == 1
            else f"{exc.logical_call_id}:attempt:{exc.attempt}"
        )
    )
    opportunity_id = None
    stage = None
    parts = exc.logical_call_id.split(":")
    if parts and parts[0] == "l2" and len(parts) >= 3:
        opportunity_id = parts[1]
        stage = "L2"
    elif parts and parts[0] == "eval" and len(parts) >= 4:
        opportunity_id = parts[2]
        stage = f"eval:{parts[1]}"
    return {
        "logical_call_id": exc.logical_call_id,
        "call_id": call_id,
        "opportunity_id": opportunity_id,
        "stage": stage,
        "attempt": exc.attempt,
        "next_eligible_at": exc.next_eligible_at,
        "retry_after_seconds": exc.retry_after_seconds,
        "retry_exhausted": exc.retry_exhausted,
        "error_details": dict(exc.error_details),
        "error_message": str(exc),
        "recorded_at": utc_now(),
    }


def _deferred_partial_result(
    dependencies: PipelineDependencies,
    run_id: str,
    exc: LLMCallDeferred,
    *,
    candidate_id: str,
    policy_id: str,
) -> PipelineResult:
    """Build and persist a Partial result carrying deferred ledger work."""

    repository = getattr(dependencies, "run_checkpoint_repository", None)
    checkpoint = (
        repository.get(run_id)
        if repository is not None and hasattr(repository, "get")
        else None
    )
    checkpoint = dict(checkpoint or {})
    coverage = dict(checkpoint.get("coverage") or {})
    deferred = list(coverage.get("deferred_llm_calls") or [])
    entry = _deferred_entry(exc)
    if not any(
        str(item.get("logical_call_id")) == entry["logical_call_id"]
        and int(item.get("attempt", 0)) == entry["attempt"]
        for item in deferred
    ):
        deferred.append(entry)
    coverage["deferred_llm_calls"] = deferred

    existing = checkpoint.get("result")
    if isinstance(existing, Mapping) and existing.get("status"):
        result = PipelineResult.from_dict(dict(existing))
    else:
        result = PipelineResult(
            run_id=run_id,
            status="Partial",
            stages=dict(checkpoint.get("stages") or {}),
            coverage=coverage,
            screening_counts=dict(checkpoint.get("screening_counts") or {}),
            recommendation_counts=dict(checkpoint.get("recommendation_counts") or {}),
            counts=dict(checkpoint.get("counts") or {}),
            evaluations=[dict(item) for item in checkpoint.get("evaluations") or []],
            decisions=[dict(item) for item in checkpoint.get("decisions") or []],
            ranking=[],
            tracker_rows=[list(item) for item in checkpoint.get("tracker_rows") or []],
            run_row=list(checkpoint.get("run_row") or []),
            checklist=[dict(item) for item in checkpoint.get("checklist") or []],
            checklist_failures=list(checkpoint.get("checklist_failures") or []),
            gmail_status=str(checkpoint.get("gmail_status") or "Disabled"),
            errors=[f"LLM call deferred until {entry['next_eligible_at']}"],
            generated_at=utc_now(),
        )

    result.status = "Partial"
    result.coverage["deferred_llm_calls"] = deferred
    message = f"LLM call deferred until {entry['next_eligible_at']}"
    if message not in result.errors:
        result.errors.append(message)
    result.generated_at = utc_now()

    payload = dict(checkpoint)
    payload["status"] = "Partial"
    payload["result"] = result.to_dict()
    payload["coverage"] = coverage
    for key in ("evaluations", "decisions", "tracker_rows", "opportunity_states"):
        if key not in payload:
            value = getattr(result, key, None)
            if value is not None:
                payload[key] = value
    if repository is not None and hasattr(repository, "put"):
        repository.put(
            run_id,
            payload,
            candidate_id=candidate_id,
            policy_id=policy_id,
        )
    return result


def run_pipeline(
    *,
    run_id: str,
    raw_listings: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
    manifest: str | Path,
    l1_rules: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None = None,
    dependencies: PipelineDependencies | None = None,
    l2_handler: LLMHandler | None = None,
    evaluation_handler: LLMHandler | None = None,
    candidate_id: str = "candidate",
    policy_id: str = "policy",
    allow_offline_handlers: bool = False,
    allow_missing_assessments: bool = False,
    assessment_submissions: Sequence[Mapping[str, Any]] | None = None,
    scope_to_input_raw_listings: bool = False,
) -> PipelineResult:
    """Run the operational pipeline with validated persistence dependencies.

    Operational mode requires approved L2 and evaluation handlers unless
    ``allow_missing_assessments=True`` or Hermes-submitted ``assessment_submissions``
    are provided.  The latter is the native Hermes-supplied-assessment path:
    JobQuest validates/persists the submissions and never invokes a model.
    """

    active = dependencies or _default_pipeline_dependencies()
    _validate_operational_dependencies(active)
    owns_connection = bool(getattr(active, "owns_connection", False))
    try:
        try:
            result = _run_pipeline_impl(
                run_id=run_id,
                raw_listings=raw_listings,
                candidate=candidate,
                preferences=preferences,
                manifest=manifest,
                l1_rules=l1_rules,
                dependencies=active,
                l2_handler=l2_handler,
                evaluation_handler=evaluation_handler,
                candidate_id=candidate_id,
                policy_id=policy_id,
                allow_offline_handlers=allow_offline_handlers,
                allow_missing_assessments=allow_missing_assessments,
                assessment_submissions=assessment_submissions,
                scope_to_input_raw_listings=scope_to_input_raw_listings,
            )
        except LLMCallDeferred as exc:
            result = _deferred_partial_result(
                active,
                run_id,
                exc,
                candidate_id=candidate_id,
                policy_id=policy_id,
            )
            if owns_connection:
                commit(active.connection)
            return result
        if owns_connection:
            commit(active.connection)
        return result
    except BaseException:
        if owns_connection:
            rollback(active.connection)
        raise
    finally:
        if owns_connection:
            close(active.connection)


def _run_pipeline_impl(
    *,
    run_id: str,
    raw_listings: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
    manifest: str | Path,
    l1_rules: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None = None,
    dependencies: PipelineDependencies,
    l2_handler: LLMHandler | None = None,
    evaluation_handler: LLMHandler | None = None,
    candidate_id: str = "candidate",
    policy_id: str = "policy",
    allow_offline_handlers: bool = False,
    allow_missing_assessments: bool = False,
    assessment_submissions: Sequence[Mapping[str, Any]] | None = None,
    scope_to_input_raw_listings: bool = False,
) -> PipelineResult:
    """Run the frozen pipeline and return counts/status/checklist."""

    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id is required")

    if l2_handler is not None:
        dependencies.l2_handler = l2_handler
    if evaluation_handler is not None:
        dependencies.evaluation_handler = evaluation_handler
    submission_mode = assessment_submissions is not None
    if not allow_offline_handlers and not (
        allow_missing_assessments or submission_mode
    ):
        _require_operational_handlers(dependencies)

    submission_index: dict[tuple[str, str], Mapping[str, Any]] = {}
    submission_metadata: dict[tuple[str, str], Mapping[str, Any]] = {}
    for item in assessment_submissions or []:
        if not isinstance(item, Mapping):
            raise ValueError("each assessment submission must be an object")
        opportunity_id = str(item.get("opportunity_id") or "").strip()
        if not opportunity_id:
            raise ValueError("assessment submission is missing opportunity_id")
        for key, stage in (
            ("l2", "L2"),
            ("preliminary", "PRELIMINARY"),
            ("final", "FINAL"),
        ):
            value = item.get(key)
            if value is not None:
                submission_index[(opportunity_id, stage)] = value
                submission_metadata[(opportunity_id, stage)] = item
    scoped_assessment_run = (
        scope_to_input_raw_listings or assessment_submissions is not None
    )
    checkpoint_repository = getattr(dependencies, "run_checkpoint_repository", None)
    checkpoint = (
        checkpoint_repository.get(run_id)
        if checkpoint_repository is not None
        and getattr(checkpoint_repository, "get", None) is not None
        else None
    )
    if checkpoint is not None and checkpoint.get("assessment_scope") is True:
        scoped_assessment_run = True
    assessment_repository = getattr(dependencies, "assessment_repository", None)
    reconciliation_reader = getattr(assessment_repository, "get_reconciliation", None)
    if callable(reconciliation_reader) and reconciliation_reader(run_id) is not None:
        scoped_assessment_run = True
    scope_to_input_raw_listings = scoped_assessment_run
    completion_ledger = None
    if scoped_assessment_run:
        ledger_repository = getattr(dependencies, "assessment_repository", None)
        ledger_getter = getattr(ledger_repository, "get_completion_ledger", None)
        if callable(ledger_getter):
            completion_ledger = ledger_getter(run_id)
    scoped_completion_is_authorized = (
        scoped_assessment_run
        and completion_ledger is not None
        and getattr(completion_ledger, "status", None) == "COMPLETE"
        and getattr(completion_ledger, "run_id", None) == run_id
        and checkpoint is not None
        and checkpoint.get("status") == "Completed"
        and checkpoint.get("completion_ledger") == run_id
        and isinstance(checkpoint.get("result"), Mapping)
        and checkpoint["result"].get("status") == "Completed"
    )
    if (
        scoped_assessment_run
        and checkpoint is not None
        and checkpoint.get("status") == "Completed"
        and not scoped_completion_is_authorized
    ):
        # An assessment run must never be resumed from a pre-authority
        # Completed checkpoint. A completion ledger plus a finalize-written
        # marker is the only scoped path that may return the completed result.
        # Partial checkpoints remain resumable so completed preliminary work
        # is not discarded when a final submission follows a preliminary one.
        existing = None
        checkpoint = None
    elif (
        dependencies.run_repository is not None
        and getattr(dependencies.run_repository, "get", None) is not None
    ):
        existing = dependencies.run_repository.get(run_id)
        if existing is not None and getattr(existing, "status", None) == "Completed":
            return existing

    if checkpoint is not None and checkpoint.get("status") == "Completed":
        result = PipelineResult.from_dict(checkpoint["result"])
        if (
            dependencies.run_repository is not None
            and hasattr(dependencies.run_repository, "put")
        ):
            dependencies.run_repository.put(result)
        return result

    repository = dependencies.opportunity_repository or InMemoryOpportunityRepository()
    screening = dependencies.assessment_repository or InMemoryAssessmentRepository()
    ledger = dependencies.ledger or LLMCallLedger()

    if not raw_listings:
        raise ValueError("raw_listings must contain at least one listing")

    rules = load_l1_rules(
        {"l1_rules": list(l1_rules)} if l1_rules is not None else None
    )

    stages = {
        "discovery": "pending",
        "identity": "pending",
        "l1": "pending",
        "l2": "pending",
        "preliminary": "pending",
        "research_verification": "pending",
        "final": "pending",
        "ranking": "pending",
        "reporting": "pending",
    }
    errors: list[str] = []

    saved_raw: list[dict[str, Any]] = []
    invalid_raw_listings: list[str] = []
    for index, raw in enumerate(raw_listings):
        if not isinstance(raw, Mapping):
            errors.append(f"raw listing {index} is not an object")
            invalid_raw_listings.append(f"raw_listing_{index}")
            continue
        normalized = normalize_raw_listing(
            raw,
            source_id=raw.get("source_id") or raw.get("source"),
            source_job_id=raw.get("source_job_id") or raw.get("source_posting_id"),
            retrieved_at=raw.get("retrieved_at") or raw.get("first_seen_at"),
        )
        saved = repository.upsert_raw_listing(normalized)
        saved_raw.append(_merge_raw_listing_result(normalized, saved))

    # Create one conservative opportunity per raw identity key before resolving
    # the batch. Canonical URL and source posting ID are reliable; content hash
    # is the fallback only when neither is available. This prevents speculative
    # merges of same title/company/location listings with different content.
    # Reuse opportunities already persisted by an earlier prepare/resume so a
    # resubmitted raw does not create a speculative duplicate. This is the
    # content-keyed fallback path where the pipeline has no URL/posting ID.
    opportunity_by_key: dict[str, str] = {}
    for existing in repository.list_opportunities():
        key = _opportunity_key_for_record(existing)
        if key:
            opportunity_by_key.setdefault(key, str(existing.get("opportunity_id") or ""))
    for raw in saved_raw:
        key = _opportunity_key(raw)
        linked_id = str(raw.get("linked_opportunity_id") or "")
        if linked_id:
            # A retry of an already-persisted raw listing must reuse the
            # existing opportunity instead of creating a speculative duplicate.
            opportunity_by_key[key] = linked_id
            continue
        if key in opportunity_by_key:
            # Reuse the persisted opportunity and keep the raw linked to it so
            # the subsequent identity resolution sees the same provisional
            # identity on prepare and submit. Without this, a resubmitted
            # content-keyed raw can resolve ambiguously against a different
            # first candidate and create a second identity work item.
            raw["linked_opportunity_id"] = opportunity_by_key[key]
            continue
        opportunity = {
            "opportunity_id": "",
            "job_title": raw.get("job_title", ""),
            "company": raw.get("company", ""),
            "location": raw.get("location", ""),
            "canonical_url": raw.get("canonical_url", ""),
            "description": raw.get("description", ""),
            "work_mode": raw.get("work_mode", ""),
            "employment_type": raw.get("employment_type", ""),
            "experience_required": raw.get("experience_required", ""),
            "key_skills": raw.get("key_skills", []),
            "salary": raw.get("salary", ""),
            "technical_alignment": raw.get("technical_alignment", ""),
            "experience_eligibility": raw.get("experience_eligibility", ""),
            "experience_flexibility": raw.get("experience_flexibility", ""),
            "employer_attribution": raw.get("employer_attribution", ""),
            "confidence": raw.get("confidence", ""),
            "l2_outcome": raw.get("l2_outcome", ""),
            "l2_exclusion_rule_id": raw.get("l2_exclusion_rule_id", ""),
            "l2_reason_codes": raw.get("l2_reason_codes", []),
            "l2_evidence": raw.get("l2_evidence"),
            "l2_processing_reason": raw.get("l2_processing_reason", ""),
            "l2_missing_information": raw.get("l2_missing_information", []),
            "l2_retryable": bool(raw.get("l2_retryable", False)),
            "l2_review_required": bool(
                raw.get("l2_review_required", False)
            ),
            "first_seen_at": raw.get("first_seen_at", ""),
            "last_seen_at": raw.get("last_seen_at", ""),
        }
        saved_opportunity = repository.upsert_opportunity(opportunity)
        opportunity_by_key[key] = saved_opportunity["opportunity_id"]
        raw["linked_opportunity_id"] = saved_opportunity["opportunity_id"]
        raw["identity_status"] = "linked"
        if raw.get("canonical_url"):
            repository.add_alias(
                saved_opportunity["opportunity_id"],
                "canonical_url",
                str(saved_opportunity["canonical_url"]),
                is_current=True,
            )
        if raw.get("source_posting_id"):
            repository.add_alias(
                saved_opportunity["opportunity_id"],
                "source_posting_id",
                str(raw["source_posting_id"]),
                is_current=True,
            )

    stages["discovery"] = "completed"

    identity_candidates_by_raw: dict[str, list[str]] = {}
    for raw in saved_raw:
        decision = repository.resolve_raw_listing(raw["raw_listing_id"])
        raw["identity_status"] = decision.status
        identity_candidates_by_raw[raw["raw_listing_id"]] = list(
            decision.candidates
        )
        if decision.status == "linked":
            linked_id = str(decision.opportunity_id or "")
            if linked_id and repository.get_opportunity(linked_id) is None:
                # A resolver candidate that is not persisted (for example a
                # provisional content match) must not produce a second
                # opportunity for an identity the resolver already linked.
                key = _opportunity_key(raw)
                fallback_id = opportunity_by_key.get(key)
                if fallback_id:
                    linked_id = str(fallback_id)
            if linked_id:
                raw["linked_opportunity_id"] = linked_id
            opportunity_id = _ensure_opportunity(repository, raw)
            if opportunity_id:
                raw["linked_opportunity_id"] = opportunity_id
                raw["identity_status"] = "linked"
    stages["identity"] = "completed"

    raw_listing_provenance = [
        {
            "raw_listing_id": str(raw.get("raw_listing_id") or ""),
            "opportunity_id": str(raw.get("linked_opportunity_id") or ""),
            "identity_status": str(raw.get("identity_status") or "unidentified"),
            "source_id": str(raw.get("source_id") or ""),
            "source_posting_id": str(raw.get("source_posting_id") or ""),
            "canonical_url": str(raw.get("canonical_url") or ""),
            "candidate_opportunity_ids": identity_candidates_by_raw.get(
                str(raw.get("raw_listing_id") or ""), []
            ),
        }
        for raw in saved_raw
    ]
    scoped_opportunity_ids = sorted(
        {
            item["opportunity_id"]
            for item in raw_listing_provenance
            if item["identity_status"] == "linked" and item["opportunity_id"]
        }
    )
    all_opportunities = repository.list_opportunities()
    if scope_to_input_raw_listings:
        scope_ids = set(scoped_opportunity_ids)
        opportunities = [
            item
            for item in all_opportunities
            if str(item.get("opportunity_id") or "") in scope_ids
        ]
    else:
        opportunities = all_opportunities
    evaluations: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    tracker_rows: list[list[Any]] = []
    missing_l1: list[str] = []
    missing_l2: list[str] = []
    missing_decisions: list[str] = []
    retain_missing_final: list[str] = []
    preliminary_pending: list[str] = []
    l1_not_evaluated_count = 0
    l1_review_required_count = 0
    l2_pending_count = 0
    mandatory_pending = False
    mandatory_failed = False
    opportunity_states: dict[str, dict[str, Any]] = {}
    deferred_llm_calls: list[dict[str, Any]] = []
    coverage: dict[str, Any] = {"deferred_llm_calls": deferred_llm_calls}

    if checkpoint is not None and checkpoint.get("status") == "Partial":
        stages.update(checkpoint.get("stages") or {})
        evaluations.extend(checkpoint.get("evaluations") or [])
        decisions.extend(checkpoint.get("decisions") or [])
        tracker_rows.extend(checkpoint.get("tracker_rows") or [])
        opportunity_states = {
            key: dict(value)
            for key, value in (checkpoint.get("opportunity_states") or {}).items()
        }
        restored_coverage = dict(checkpoint.get("coverage") or {})
        preliminary_pending = list(
            dict.fromkeys(
                restored_coverage.get("preliminary_missing_evaluation") or []
            )
        )
        invalid_raw_listings = list(
            dict.fromkeys(
                [
                    *invalid_raw_listings,
                    *list(restored_coverage.get("invalid_raw_listings") or []),
                ]
            )
        )
        missing_l1 = list(restored_coverage.get("missing_l1") or [])
        missing_l2 = list(restored_coverage.get("missing_l2_for_passed") or [])
        missing_decisions = list(restored_coverage.get("missing_decisions") or [])
        retain_missing_final = list(
            restored_coverage.get("retain_missing_final_evaluation") or []
        )
        l1_not_evaluated_count = int(
            restored_coverage.get("l1_not_evaluated_count") or 0
        )
        l1_review_required_count = int(
            restored_coverage.get("l1_review_required_count") or 0
        )
        l2_pending_count = int(
            restored_coverage.get("l2_pending_count") or 0
        )
        mandatory_pending = bool(
            restored_coverage.get("mandatory_work_pending")
        )
        mandatory_failed = bool(restored_coverage.get("mandatory_work_failed"))

    def save_checkpoint(
        status: str,
        result: Mapping[str, Any] | None = None,
        *,
        commit_after: bool = True,
    ) -> None:
        if checkpoint_repository is None:
            return
        payload = checkpoint_payload(
            run_id=run_id,
            status=status,
            stages=stages,
            evaluations=evaluations,
            decisions=decisions,
            tracker_rows=tracker_rows,
            opportunity_states=opportunity_states,
            result=result,
        )
        payload["coverage"] = coverage
        if scope_to_input_raw_listings:
            payload["assessment_scope"] = True
            checkpoint_result = payload.get("result")
            if isinstance(checkpoint_result, dict):
                checkpoint_result["assessment_scope"] = True
        if hasattr(checkpoint_repository, "put"):
            checkpoint_repository.put(
                run_id,
                payload,
                candidate_id=candidate_id,
                policy_id=policy_id,
            )
        if commit_after and isinstance(
            checkpoint_repository, PostgresRunCheckpointRepository
        ):
            commit(dependencies.connection)

    def _persist_submission_attempt() -> None:
        save_checkpoint("Partial", commit_after=False)
        if dependencies.connection is not None:
            commit(dependencies.connection)

    def _record_submission_attempt(
        logical_call_id: str,
        payload: Mapping[str, Any],
        *,
        correction_attempt: int,
        stage: str,
        purpose: str,
        invalid_reason: str | None = None,
    ) -> str:
        attempts = ledger.attempts_for(run_id, logical_call_id) if ledger else []
        latest = attempts[-1] if attempts else None
        if invalid_reason is not None:
            if latest is None:
                attempt_number = 1
            elif latest.status == "INVALID_OUTPUT":
                if correction_attempt == 1:
                    raise AssessmentSubmissionError(
                        "the corrected submission is also invalid; "
                        "no further correction is permitted",
                        code="CORRECTION_EXHAUSTED",
                    )
                raise AssessmentSubmissionError(
                    "correction already attempted and was invalid",
                    code="CORRECTION_ALREADY_USED",
                )
            elif latest.status == "SUCCEEDED":
                raise AssessmentSubmissionError(
                    "a valid submission already exists for this logical call",
                    code="DUPLICATE_SUBMISSION",
                )
            else:
                raise AssessmentSubmissionError(
                    f"cannot submit from ledger state {latest.status}",
                    code="ATTEMPT_STATE",
                )
        else:
            if latest is None:
                attempt_number = 1
            elif latest.status == "SUCCEEDED":
                if correction_attempt:
                    raise AssessmentSubmissionError(
                        "correction already used for this logical call",
                        code="CORRECTION_ALREADY_USED",
                    )
                return "reused"
            elif latest.status == "INVALID_OUTPUT":
                if correction_attempt != 1:
                    raise AssessmentSubmissionError(
                        "correction already attempted and was invalid",
                        code="CORRECTION_ALREADY_USED",
                    )
                attempt_number = 2
            else:
                raise AssessmentSubmissionError(
                    f"cannot submit from ledger state {latest.status}",
                    code="ATTEMPT_STATE",
                )

        attempt_call_id = _resolve_attempt_call_id(
            ledger, logical_call_id, run_id, attempt_number
        )
        if ledger is None:
            raise AssessmentSubmissionError(
                "an LLM call ledger is required for submission attempt scoping"
            )
        ledger.record_intent(
            call_id=attempt_call_id,
            stage=("L2_CORRECTION" if correction_attempt else stage),
            scope=run_id,
            purpose=purpose,
            prompt_hash=_stable_hash({"logical": logical_call_id}),
            input_hash=_stable_hash(payload),
            logical_call_id=logical_call_id,
            attempt=attempt_number,
            idempotency_key=attempt_call_id,
            request_snapshot={
                "logical_call_id": logical_call_id,
                "attempt": attempt_number,
                "payload": dict(payload),
            },
        )
        ledger.mark_in_flight(attempt_call_id)
        if invalid_reason is not None:
            ledger.mark_invalid_output(attempt_call_id, reason=invalid_reason)
        else:
            ledger.mark_succeeded(
                attempt_call_id,
                output_hash=_stable_hash(payload),
                response_snapshot=dict(payload),
            )
        _persist_submission_attempt()
        return "correction_accepted" if correction_attempt else "accepted"

    def _l1_is_validation_passed(l1: L1Result | None) -> bool:
        return (
            l1 is not None
            and l1.result == "PASSED"
            and not l1.review_required
        )


    def _l2_is_terminal_exclude(l2: L2Result | None) -> bool:
        return (
            l2 is not None
            and l2.outcome == "EXCLUDE"
            and not l2.review_required
            and not l2.retryable
            and bool(l2.exclusion_rule_id)
            and bool(l2.exclusion_reason_codes)
            and bool(l2.evidence)
        )


    def _l2_is_terminal_defer(l2: L2Result | None) -> bool:
        return (
            l2 is not None
            and l2.outcome == "DEFER"
            and not l2.review_required
            and not l2.retryable
            and bool(l2.processing_reason)
            and bool(l2.evidence)
            and bool(l2.missing_information)
        )


    for opportunity in opportunities:
        opportunity_id = opportunity["opportunity_id"]

        prior_state = opportunity_states.get(opportunity_id) or {}
        if prior_state.get("finalized") is True:
            # A finalized opportunity is immutable. Validate any submitted
            # final against the ledger before skipping so a second correction
            # cannot bypass the one-correction bound.
            final_key = (opportunity_id, "FINAL")
            if final_key in submission_index:
                payload = submission_index[final_key]
                metadata = submission_metadata[final_key]
                correction_attempt = int(metadata.get("correction_attempt") or 0)
                _record_submission_attempt(
                    f"eval:{opportunity_id}:FINAL:{policy_id}",
                    payload,
                    correction_attempt=correction_attempt,
                    stage="FINAL",
                    purpose="final_evaluation",
                )
            continue

        prior_decision = prior_state.get("decision")
        if prior_decision == "EXCLUDE":
            current_l1 = screening.current_l1(
                opportunity_id, candidate_id, policy_id
            )
            current_l2 = screening.current_l2(
                opportunity_id, candidate_id, policy_id
            )
            if _l1_is_validation_passed(
                current_l1
            ) and _l2_is_terminal_exclude(current_l2):
                continue
        elif prior_decision == "DEFER":
            current_l1 = screening.current_l1(
                opportunity_id, candidate_id, policy_id
            )
            current_l2 = screening.current_l2(
                opportunity_id, candidate_id, policy_id
            )
            if _l1_is_validation_passed(
                current_l1
            ) and _l2_is_terminal_defer(current_l2):
                continue

        l1 = evaluate_l1(
            opportunity,
            rules,
            candidate_id=candidate_id,
            policy_id=policy_id,
        )
        l1 = screening.record_l1(l1)
        if l1.result == "NOT_EVALUATED":
            missing_l1.append(opportunity_id)
            l1_not_evaluated_count += 1
        elif l1.result == "HARD_EXCLUDED":
            # Legacy L1 hard exclusion is review-only, never a terminal
            # decision and never a reason to skip L2 on a new run.
            missing_l1.append(opportunity_id)
            l1_review_required_count += 1

        l2: L2Result | None = None
        if l1.result == "PASSED":
            l2_call_id = f"l2:{opportunity_id}:{policy_id}"
            correction_call_id = f"{l2_call_id}:correction:1"

            def run_l2_correction(reason: str) -> L2Result:
                if (
                    not dependencies.allow_l2_correction
                    or dependencies.l2_correction_handler is None
                ):
                    raise ScreeningError(
                        "L2 correction is not permitted for this call"
                    )
                existing_correction = _ledger_attempt(
                    ledger, run_id, correction_call_id, 1
                )
                if (
                    existing_correction is not None
                    and existing_correction.status == "INVALID_OUTPUT"
                ):
                    raise ScreeningError(
                        "L2 correction already attempted and was invalid"
                    )

                def invoke_correction() -> Mapping[str, Any]:
                    assert dependencies.l2_correction_handler is not None
                    return dependencies.l2_correction_handler(
                        opportunity, l1, reason
                    )

                try:
                    payload = _ledger_invoke(
                        ledger,
                        None,
                        call_id=correction_call_id,
                        stage="L2_CORRECTION",
                        scope=run_id,
                        purpose="contextual_screening_correction",
                        input_value={
                            "opportunity": opportunity,
                            "l1": l1.to_dict(),
                            "correction_reason": reason,
                        },
                        invoke=invoke_correction,
                        connection=dependencies.connection,
                        checkpoint=lambda: save_checkpoint(
                            "Partial", commit_after=False
                        ),
                    )
                    return validate_l2_payload(payload, l1)
                except (ScreeningError, EvaluationError) as correction_exc:
                    if ledger is not None:
                        correction_call = _ledger_attempt(ledger, run_id, correction_call_id, 1)
                        if (
                            correction_call is not None
                            and correction_call.status == "SUCCEEDED"
                        ):
                            ledger.mark_invalid_output(
                                correction_call.call_id,
                                reason=str(correction_exc),
                            )
                    raise

            if submission_mode and (opportunity_id, "L2") in submission_index:
                payload = submission_index[(opportunity_id, "L2")]
                metadata = submission_metadata[(opportunity_id, "L2")]
                correction_attempt = int(metadata.get("correction_attempt") or 0)
                if str(payload.get("opportunity_id") or opportunity_id) != opportunity_id:
                    raise AssessmentSubmissionError(
                        f"L2 submission is for a different opportunity",
                        code="OPPORTUNITY_MISMATCH",
                    )
                try:
                    l2 = validate_l2_payload(payload, l1)
                except (ScreeningError, EvaluationError) as exc:
                    _record_submission_attempt(
                        l2_call_id,
                        payload,
                        correction_attempt=correction_attempt,
                        stage="L2",
                        purpose="contextual_screening",
                        invalid_reason=str(exc),
                    )
                    raise AssessmentSubmissionError(
                        f"L2 submission rejected: {exc}",
                        code="INVALID_OUTPUT",
                        correction_required=True,
                    ) from exc
                _record_submission_attempt(
                    l2_call_id,
                    payload,
                    correction_attempt=correction_attempt,
                    stage="L2",
                    purpose="contextual_screening",
                )
                screening.record_l2(l2)
            elif submission_mode:
                current_l2 = screening.current_l2(
                    opportunity_id, candidate_id, policy_id
                )
                if current_l2 is not None:
                    l2 = current_l2
                elif allow_missing_assessments:
                    l2 = None
                else:
                    raise AssessmentSubmissionError(
                        "L2 is required before a later submission",
                        code="MISSING_PREREQUISITE",
                        correction_required=False,
                    )
            elif allow_missing_assessments:
                l2 = None
            else:
                try:
                    existing_l2 = _ledger_attempt(ledger, run_id, l2_call_id, 1)
                    if (
                        existing_l2 is not None
                        and existing_l2.status == "INVALID_OUTPUT"
                    ):
                        l2 = run_l2_correction(
                            existing_l2.error_message
                            or "invalid L2 output"
                        )
                        l2 = screening.record_l2(l2)
                    else:
                        def invoke_l2() -> Mapping[str, Any]:
                            if dependencies.l2_handler is not None:
                                return dependencies.l2_handler(opportunity, l1)
                            if allow_offline_handlers:
                                return _default_l2_handler(opportunity, l1)
                            raise HandlerConfigurationError(
                                "operational pipeline execution requires an L2 handler"
                            )

                        payload = _ledger_invoke(
                            ledger,
                            None,
                            call_id=l2_call_id,
                            stage="L2",
                            scope=run_id,
                            purpose="contextual_screening",
                            input_value={
                                "opportunity": opportunity,
                                "l1": l1.to_dict(),
                            },
                            invoke=invoke_l2,
                            connection=dependencies.connection,
                            checkpoint=lambda: save_checkpoint(
                                "Partial", commit_after=False
                            ),
                        )
                        l2 = validate_l2_payload(payload, l1)
                        l2 = screening.record_l2(l2)
                except (ScreeningError, EvaluationError) as exc:
                    # Invalid/failed L2 is Not Evaluated, never a completed
                    # Defer/Retain and never a silent success.
                    l2 = None
                    if ledger is not None:
                        l2_call = _ledger_attempt(ledger, run_id, l2_call_id, 1)
                        if l2_call is not None and l2_call.status == "SUCCEEDED":
                            ledger.mark_invalid_output(
                                l2_call.call_id, reason=str(exc)
                            )
                    try:
                        l2 = run_l2_correction(str(exc))
                        l2 = screening.record_l2(l2)
                    except (ScreeningError, EvaluationError):
                        l2 = None
                    if l2 is None:
                        l1 = screening.record_l1(
                            L1Result(
                                opportunity_id=opportunity_id,
                                candidate_id=candidate_id,
                                policy_id=policy_id,
                                result="NOT_EVALUATED",
                                processing_reason=f"L2_INVALID_OR_FAILED: {exc}",
                                evidence={"basis": "l2_error"},
                            )
                        )
                        missing_l1.append(opportunity_id)
                        l1_not_evaluated_count += 1
                except LLMCallUncertain as exc:
                    errors.append(f"{opportunity_id} L2 uncertain: {exc}")
                    l2 = None
                    l1 = screening.record_l1(
                        L1Result(
                            opportunity_id=opportunity_id,
                            candidate_id=candidate_id,
                            policy_id=policy_id,
                            result="NOT_EVALUATED",
                            processing_reason=f"L2_UNCERTAIN: {exc}",
                            evidence={"basis": "llm_uncertain"},
                        )
                    )
                    missing_l1.append(opportunity_id)
                    l1_not_evaluated_count += 1
                    mandatory_pending = True

        if l1.result == "PASSED":
            l2_pending = (
                l2 is None
                or l2.outcome == "NOT_EVALUATED"
                or (
                    l2.outcome in {"EXCLUDE", "DEFER"}
                    and (l2.review_required or l2.retryable)
                )
            )
            if l2_pending:
                if opportunity_id not in missing_l2:
                    missing_l2.append(opportunity_id)
                if l2 is not None:
                    l2_pending_count += 1

        decision = derive_final_decision(
            l1,
            l2,
            l1_id=getattr(l1, "id", None) or f"l1_{opportunity_id}",
            l2_id=str(getattr(l2, "id", "") or "") if l2 is not None else "",
        )
        decision = screening.record_decision(decision)
        if not any(
            item.get("opportunity_id") == opportunity_id for item in decisions
        ):
            decisions.append(decision.to_dict())

        if decision.final_outcome != "RETAIN":
            # No detailed evaluation for Exclude/Defer/Not Evaluated.
            pass

        preliminary: dict[str, Any] | None = None
        final: dict[str, Any] | None = None

        if decision.final_outcome == "RETAIN":
            prior_preliminary = None
            if prior_state.get("preliminary") is True:
                prior_preliminary = next(
                    (
                        item
                        for item in reversed(evaluations)
                        if item.get("opportunity_id") == opportunity_id
                        and item.get("stage") == "PRELIMINARY"
                    ),
                    None,
                )
            if prior_preliminary is not None:
                preliminary = prior_preliminary
            else:
                if submission_mode and (opportunity_id, "PRELIMINARY") in submission_index:
                    payload = submission_index[(opportunity_id, "PRELIMINARY")]
                    metadata = submission_metadata[(opportunity_id, "PRELIMINARY")]
                    correction_attempt = int(metadata.get("correction_attempt") or 0)
                    logical_call_id = (
                        f"eval:{opportunity_id}:PRELIMINARY:{policy_id}"
                    )
                    try:
                        preliminary_record = build_evaluation_record(
                            payload,
                            opportunity_id=opportunity_id,
                            candidate_id=candidate_id,
                            policy_id=policy_id,
                            version=1,
                            stage="PRELIMINARY",
                            finalization_status="NOT_REQUIRED",
                        )
                    except (EvaluationError, ScreeningError) as exc:
                        _record_submission_attempt(
                            logical_call_id,
                            payload,
                            correction_attempt=correction_attempt,
                            stage="PRELIMINARY",
                            purpose="preliminary_evaluation",
                            invalid_reason=str(exc),
                        )
                        raise AssessmentSubmissionError(
                            f"preliminary submission rejected: {exc}",
                            code="INVALID_OUTPUT",
                            correction_required=True,
                        ) from exc
                    _record_submission_attempt(
                        logical_call_id,
                        payload,
                        correction_attempt=correction_attempt,
                        stage="PRELIMINARY",
                        purpose="preliminary_evaluation",
                    )
                    preliminary = screening.record_evaluation(
                        preliminary_record
                    ).to_dict()
                    evaluations.append(preliminary)
                elif allow_missing_assessments:
                    preliminary = None
                else:
                    try:
                        def invoke_preliminary() -> Mapping[str, Any]:
                            if dependencies.evaluation_handler is not None:
                                return dependencies.evaluation_handler(
                                    opportunity,
                                    stage="PRELIMINARY",
                                    prior=None,
                                )
                            if allow_offline_handlers:
                                return _default_evaluation_handler(
                                    opportunity, stage="PRELIMINARY"
                                )
                            raise HandlerConfigurationError(
                                "operational pipeline execution requires an evaluation handler"
                            )

                        preliminary_payload = _ledger_invoke(
                            ledger,
                            None,
                            call_id=f"eval:{opportunity_id}:PRELIMINARY:{policy_id}",
                            stage="PRELIMINARY",
                            scope=run_id,
                            purpose="preliminary_evaluation",
                            input_value={"opportunity": opportunity},
                            invoke=invoke_preliminary,
                            connection=dependencies.connection,
                            checkpoint=lambda: save_checkpoint(
                                "Partial", commit_after=False
                            ),
                        )
                        preliminary_record = build_evaluation_record(
                            preliminary_payload,
                            opportunity_id=opportunity_id,
                            candidate_id=candidate_id,
                            policy_id=policy_id,
                            version=1,
                            stage="PRELIMINARY",
                            finalization_status="NOT_REQUIRED",
                        )
                        preliminary = screening.record_evaluation(
                            preliminary_record
                        ).to_dict()
                        evaluations.append(preliminary)
                    except (EvaluationError, ScreeningError) as exc:
                        errors.append(f"{opportunity_id} preliminary evaluation failed: {exc}")
                        mandatory_pending = True
                        if opportunity_id not in preliminary_pending:
                            preliminary_pending.append(opportunity_id)
                    except LLMCallUncertain as exc:
                        errors.append(f"{opportunity_id} preliminary uncertain: {exc}")
                        mandatory_pending = True
                        if opportunity_id not in preliminary_pending:
                            preliminary_pending.append(opportunity_id)

            triggers = research_triggers(
                opportunity,
                preliminary or {},
            )
            research_record = dependencies.research.get(
                opportunity_id, dependencies.default_research
            )
            if research_record is None and dependencies.research_adapter is not None:
                try:
                    candidate = dependencies.research_adapter(opportunity)
                    if not isinstance(candidate, Mapping) or not candidate:
                        raise ValueError(
                            "employer research adapter returned no evidence"
                        )
                    research_record = dict(candidate)
                except Exception as exc:
                    errors.append(
                        f"{opportunity_id} employer research adapter failed: {exc}"
                    )
                    research_record = None
            if research_record is None or (
                isinstance(research_record, Mapping) and not research_record
            ):
                research_pending = bool(triggers)
            else:
                research_pending = False
            if research_pending:
                mandatory_pending = True

            attempts = list(
                dependencies.verification_attempts.get(
                    opportunity_id,
                    dependencies.default_verification_attempts,
                )
            )
            verification_optional = opportunity_id in dependencies.optional_verification_opportunities
            verification_pending = False
            if (
                verification_required(opportunity)
                and not attempts
                and dependencies.verification_adapter is not None
            ):
                try:
                    adapter_attempts = list(
                        dependencies.verification_adapter(opportunity)
                    )
                    if adapter_attempts:
                        # Validate the adapter result before using it so a
                        # malformed source cannot silently become evidence.
                        build_url_verification(opportunity, adapter_attempts)
                        attempts = adapter_attempts
                    elif verification_optional:
                        errors.append(
                            f"{opportunity_id} optional URL verification "
                            "adapter returned no attempts; omission recorded"
                        )
                    else:
                        verification_pending = True
                        mandatory_pending = True
                except Exception as exc:
                    prefix = (
                        "optional URL verification adapter failed"
                        if verification_optional
                        else "URL verification adapter failed"
                    )
                    errors.append(f"{opportunity_id} {prefix}: {exc}")
                    if verification_optional:
                        # Optional work may remain unperformed, but only with
                        # the omission recorded and no false success.
                        attempts = []
                    else:
                        verification_pending = True
                        mandatory_pending = True
            elif verification_required(opportunity) and not attempts:
                if verification_optional:
                    # Record the omission explicitly; it does not block.
                    pass
                else:
                    verification_pending = True
                    mandatory_pending = True

            verification: URLVerification | None = None
            if research_pending or verification_pending:
                # Keep the preliminary clearly labeled; no final is created
                # while mandatory/triggered work is pending.
                stages["research_verification"] = "pending"
                retain_missing_final.append(opportunity_id)
                stages["final"] = "pending"
                pending_final = True
            else:
                pending_final = False
                verification = build_url_verification(
                    opportunity,
                    attempts,
                    omission_recorded=not bool(attempts),
                )

            if not pending_final:
                if submission_mode and (opportunity_id, "FINAL") in submission_index:
                    payload = submission_index[(opportunity_id, "FINAL")]
                    metadata = submission_metadata[(opportunity_id, "FINAL")]
                    correction_attempt = int(metadata.get("correction_attempt") or 0)
                    logical_call_id = f"eval:{opportunity_id}:FINAL:{policy_id}"
                    preliminary_id = preliminary.get("id") if preliminary else None
                    try:
                        final_record = build_evaluation_record(
                            payload,
                            opportunity_id=opportunity_id,
                            candidate_id=candidate_id,
                            policy_id=policy_id,
                            version=2,
                            stage="FINAL",
                            finalization_status="FINALIZED",
                            supersedes_id=preliminary_id,
                        )
                    except (EvaluationError, ScreeningError, ValueError) as exc:
                        _record_submission_attempt(
                            logical_call_id,
                            payload,
                            correction_attempt=correction_attempt,
                            stage="FINAL",
                            purpose="final_evaluation",
                            invalid_reason=str(exc),
                        )
                        raise AssessmentSubmissionError(
                            f"final submission rejected: {exc}",
                            code="INVALID_OUTPUT",
                            correction_required=True,
                        ) from exc
                    _record_submission_attempt(
                        logical_call_id,
                        payload,
                        correction_attempt=correction_attempt,
                        stage="FINAL",
                        purpose="final_evaluation",
                    )
                    final = screening.record_evaluation(final_record).to_dict()
                    evaluations.append(final)
                elif allow_missing_assessments:
                    final = None
                else:
                    try:
                        def invoke_final() -> Mapping[str, Any]:
                            if dependencies.evaluation_handler is not None:
                                return dependencies.evaluation_handler(
                                    opportunity,
                                    stage="FINAL",
                                    prior=preliminary,
                                )
                            if allow_offline_handlers:
                                return _default_evaluation_handler(
                                    opportunity,
                                    stage="FINAL",
                                    prior=preliminary,
                                )
                            raise HandlerConfigurationError(
                                "operational pipeline execution requires an evaluation handler"
                            )

                        final_payload = _ledger_invoke(
                            ledger,
                            None,
                            call_id=f"eval:{opportunity_id}:FINAL:{policy_id}",
                            stage="FINAL",
                            scope=run_id,
                            purpose="final_evaluation",
                            input_value={
                                "opportunity": opportunity,
                                "preliminary": preliminary,
                            },
                            invoke=invoke_final,
                            connection=dependencies.connection,
                            checkpoint=lambda: save_checkpoint(
                                "Partial", commit_after=False
                            ),
                        )
                        preliminary_id = (
                            preliminary.get("id") if preliminary else None
                        )
                        final_record = build_evaluation_record(
                            final_payload,
                            opportunity_id=opportunity_id,
                            candidate_id=candidate_id,
                            policy_id=policy_id,
                            version=2,
                            stage="FINAL",
                            finalization_status="FINALIZED",
                            supersedes_id=preliminary_id,
                        )
                        final = screening.record_evaluation(
                            final_record
                        ).to_dict()
                        evaluations.append(final)
                    except (EvaluationError, ScreeningError) as exc:
                        errors.append(f"{opportunity_id} final evaluation failed: {exc}")
                        mandatory_pending = True
                        retain_missing_final.append(opportunity_id)
                        stages["final"] = "pending"
                        pending_final = True
                    except LLMCallUncertain as exc:
                        errors.append(f"{opportunity_id} final uncertain: {exc}")
                        mandatory_pending = True
                        retain_missing_final.append(opportunity_id)
                        stages["final"] = "pending"
                        pending_final = True

            # Store verification/research provenance for reporting.
            if verification is not None:
                opportunity["verification"] = verification.to_dict()
            if research_record is not None:
                opportunity["research"] = dict(research_record)
            else:
                opportunity["research"] = _research_for(
                    opportunity_id, dependencies.research
                ) or {}

        # Build the Tracker row even for non-Retain outcomes so the report is
        # complete and explicit.
        tracker_row = build_tracker_row_v2(
            opportunity,
            evaluation=final
            if final is not None
            else (
                preliminary
                or next(
                    (
                        item
                        for item in reversed(evaluations)
                        if item.get("opportunity_id") == opportunity_id
                    ),
                    None,
                )
            ),
            screening=decision.to_dict(),
            verification=opportunity.get("verification"),
            research=opportunity.get("research"),
        )
        prior_index = prior_state.get("tracker_row_index")
        if (
            prior_state.get("preliminary") is True
            and isinstance(prior_index, int)
            and 0 <= prior_index < len(tracker_rows)
        ):
            tracker_rows[prior_index] = tracker_row
        else:
            tracker_rows.append(tracker_row)
            prior_index = len(tracker_rows) - 1
        opportunity_states[opportunity_id] = {
            "decision": decision.final_outcome,
            "decision_data": decision.to_dict(),
            "preliminary": preliminary is not None,
            "final": final is not None,
            "finalized": final is not None
            and final.get("finalization_status") == "FINALIZED",
            "verification": opportunity.get("verification") is not None,
            "research": bool(opportunity.get("research")),
            "tracker_row_index": prior_index,
        }
        if (
            opportunity_id in retain_missing_final
            and final is not None
            and final.get("finalization_status") == "FINALIZED"
        ):
            retain_missing_final.remove(opportunity_id)
        if allow_missing_assessments and decision.final_outcome == "RETAIN":
            if preliminary is None and (
                opportunity_id,
                "PRELIMINARY",
            ) not in submission_index and opportunity_id not in preliminary_pending:
                preliminary_pending.append(opportunity_id)
            if final is None and (
                opportunity_id,
                "FINAL",
            ) not in submission_index and opportunity_id not in retain_missing_final:
                retain_missing_final.append(opportunity_id)
        # A preliminary failure is mandatory even when a final evaluation later
        # succeeds; do not let the final path clear it.
        mandatory_pending = (
            bool(retain_missing_final or preliminary_pending) or mandatory_failed
        )
        # Prepare-only runs do not call a model or accept stage submissions.
        # Their repositories persist the deterministic L1/scope state directly,
        # and the complete checkpoint is written once after the loop; writing a
        # full growing snapshot for every opportunity makes large scopes O(n²).
        if not (
            allow_missing_assessments
            and scope_to_input_raw_listings
            and not submission_mode
        ):
            save_checkpoint("Partial")
    # already finalized still reports restored mandatory work accurately.
    mandatory_pending = (
        bool(retain_missing_final or preliminary_pending) or mandatory_failed
    )

    stages["l1"] = "completed" if not missing_l1 else "pending"
    stages["l2"] = "completed" if not missing_l2 else "pending"
    stages["preliminary"] = (
        "completed" if not preliminary_pending else "pending"
    )
    stages["research_verification"] = (
        "pending" if mandatory_pending else "completed"
    )
    stages["final"] = (
        "pending"
        if scope_to_input_raw_listings or retain_missing_final
        else "completed"
    )
    if scope_to_input_raw_listings:
        stages["assessment_finalization"] = "pending"

    # Ranking uses final persisted assessments only.
    final_evaluations = [
        item
        for item in evaluations
        if item.get("stage") == "FINAL"
        and item.get("finalization_status") == "FINALIZED"
        and item.get("is_final", True)
    ]
    ranking = compute_rankings(final_evaluations)
    stages["ranking"] = "completed"

    decisions = [dict(item) for item in decisions]
    counts = derive_counts(decisions, evaluations)
    unresolved_in_scope = any(
        raw.get("identity_status") in {"ambiguous", "unidentified"}
        for raw in saved_raw
    )
    material_unresolved_identity = (
        unresolved_in_scope
        if scope_to_input_raw_listings
        else bool(
            repository.has_material_unresolved_identity()
            if callable(
                getattr(repository, "has_material_unresolved_identity", None)
            )
            else unresolved_in_scope
        ) or unresolved_in_scope
    )
    # Coverage is restored from checkpoints on resume. Reconcile it with the
    # current opportunity state so a successful submission clears its stale
    # missing-work entry without losing genuinely pending work.
    for opportunity_id in list(missing_l2):
        state = opportunity_states.get(opportunity_id, {})
        decision = state.get("decision_data") or {}
        current_l1 = screening.current_l1(
            opportunity_id, candidate_id, policy_id
        )
        current_l2 = screening.current_l2(
            opportunity_id, candidate_id, policy_id
        )
        if not _l1_is_validation_passed(current_l1) or current_l2 is None:
            continue
        terminal_decision = str(decision.get("final_outcome") or "")
        terminal_l2 = (
            terminal_decision == "EXCLUDE"
            and _l2_is_terminal_exclude(current_l2)
        ) or (
            terminal_decision == "DEFER"
            and _l2_is_terminal_defer(current_l2)
        ) or (
            terminal_decision == "RETAIN"
            and current_l2.outcome == "RETAIN"
            and not current_l2.review_required
            and not current_l2.retryable
        )
        if terminal_l2:
            missing_l2.remove(opportunity_id)
    l2_pending_count = len(missing_l2)
    for opportunity_id in list(missing_decisions):
        state = opportunity_states.get(opportunity_id, {})
        if state.get("decision_data") or state.get("decision"):
            missing_decisions.remove(opportunity_id)
    for opportunity_id in list(retain_missing_final):
        state = opportunity_states.get(opportunity_id, {})
        if state.get("final") or (state.get("decision_data") or {}).get("final_evaluation_id"):
            retain_missing_final.remove(opportunity_id)
    # A finalized final supersedes its successful preliminary. A preliminary
    # that failed stays mandatory even when a later final succeeds, so only
    # clear this entry when the checkpoint records a successful preliminary
    # and a finalized final (the failed-preliminary test keeps preliminary
    # false and must not be reconciled away).
    for opportunity_id in list(preliminary_pending):
        state = opportunity_states.get(opportunity_id, {})
        if state.get("preliminary") and state.get("finalized"):
            preliminary_pending.remove(opportunity_id)

    # Recompute the derived stage flags after reconciliation; the earlier
    # assignments above reflect the restored checkpoint, not the reconciled
    # current opportunity state.
    mandatory_pending = bool(retain_missing_final or preliminary_pending) or mandatory_failed
    stages["l1"] = "completed" if not missing_l1 else "pending"
    stages["l2"] = "completed" if not missing_l2 else "pending"
    stages["preliminary"] = "completed" if not preliminary_pending else "pending"
    stages["research_verification"] = "pending" if mandatory_pending else "completed"
    stages["final"] = (
        "pending"
        if scope_to_input_raw_listings or retain_missing_final
        else "completed"
    )
    if scope_to_input_raw_listings:
        stages["assessment_finalization"] = "pending"

    coverage = {
        "raw_listings": len(raw_listings),
        "valid_raw_listings": len(saved_raw),
        "invalid_raw_listings": list(invalid_raw_listings),
        "confirmed_opportunities": len(opportunities),
        "scope_opportunity_ids": [
            opportunity["opportunity_id"] for opportunity in opportunities
        ],
        "scoped_unique_opportunity_ids": scoped_opportunity_ids,
        "raw_listing_provenance": raw_listing_provenance,
        "raw_listing_ids": [
            item["raw_listing_id"] for item in raw_listing_provenance
        ],
        "unresolved_identity_count": sum(
            1
            for item in raw_listing_provenance
            if item["identity_status"] in {"ambiguous", "unidentified"}
        ),
        "duplicate_raw_listing_count": max(
            0,
            sum(
                1
                for item in raw_listing_provenance
                if item["identity_status"] == "linked"
            )
            - len(scoped_opportunity_ids),
        ),
        "missing_l1": missing_l1,
        "missing_l2_for_passed": missing_l2,
        "missing_decisions": missing_decisions,
        "l1_not_evaluated_count": l1_not_evaluated_count,
        "l1_review_required_count": l1_review_required_count,
        "l2_pending_count": l2_pending_count,
        "retain_missing_final_evaluation": retain_missing_final,
        "preliminary_missing_evaluation": list(preliminary_pending),
        "mandatory_work_pending": mandatory_pending,
        "mandatory_work_failed": mandatory_failed,
        "material_unresolved_identity": material_unresolved_identity,
        "ambiguous_raw_listings": [
            str(raw.get("raw_listing_id") or raw.get("canonical_url") or "")
            for raw in saved_raw
            if raw.get("identity_status") == "ambiguous"
        ],
        "unidentified_raw_listings": [
            str(raw.get("raw_listing_id") or raw.get("canonical_url") or "")
            for raw in saved_raw
            if raw.get("identity_status") == "unidentified"
        ],
    }

    checklist_inputs = ChecklistInputs(
        confirmed_opportunity_ids=[opportunity["opportunity_id"] for opportunity in opportunities],
        raw_counts={
            "raw_listings": len(raw_listings),
            "valid_raw_listings": len(saved_raw),
            "invalid_raw_listings": len(invalid_raw_listings),
            "linked": sum(
                1
                for raw in saved_raw
                if raw.get("identity_status") == "linked"
            ),
            "ambiguous": sum(
                1
                for raw in saved_raw
                if raw.get("identity_status") == "ambiguous"
            ),
            "unidentified": sum(
                1
                for raw in saved_raw
                if raw.get("identity_status") == "unidentified"
            ),
        },
        material_unresolved_identity=coverage["material_unresolved_identity"],
        missing_l1=missing_l1,
        missing_l2_for_passed=missing_l2,
        l1_not_evaluated_count=l1_not_evaluated_count,
        l1_review_required_count=l1_review_required_count,
        l2_pending_count=l2_pending_count,
        missing_decisions=missing_decisions,
        retain_missing_final_evaluation=retain_missing_final,
        mandatory_work_pending=mandatory_pending,
        mandatory_work_failed=mandatory_failed,
        optional_omission_recorded=bool(
            dependencies.optional_verification_opportunities
        ),
    )
    checklist = run_checklist(checklist_inputs)
    failures = [item["check_id"] for item in checklist if item["status"] != "pass"]
    # Populate the checklist failures before deriving status so the final
    # status reflects the completed accounting, not an empty pre-checklist.
    checklist_inputs.checklist_failures = failures
    status = derive_run_status(checklist_inputs)
    if scope_to_input_raw_listings and status == "Completed":
        # Assessment workflows are only eligible for the explicit, durable
        # finalize gate after the committed result/readback reconciliation.
        status = "ReadyToFinalize"
    stages["reporting"] = (
        "pending" if scope_to_input_raw_listings else "completed"
    )

    run_record = {
        "run_id": run_id,
        "run_status": status,
        "assessment_scope": bool(scope_to_input_raw_listings),
        "candidate_profile_version": str(
            candidate.get("schema_version") or "1"
        ),
        "sources_configured": len(raw_listings),
        "sources_successfully_searched": len(saved_raw),
        "sources_with_errors": len(invalid_raw_listings),
        "jobs_discovered": len(opportunities),
        "jobs_evaluated": len(
            [
                item
                for item in evaluations
                if item.get("stage") == "FINAL"
                and item.get("finalization_status") == "FINALIZED"
            ]
        ),
        "new_opportunities": len(opportunities),
        "previously_known_opportunities": 0,
        "errors_and_limitations": "; ".join(errors),
        "run_summary": (
            f"{len(opportunities)} confirmed opportunities; "
            f"{len(final_evaluations)} finalized evaluations; "
            f"status {status}"
        ),
    }
    def build_run_row_for(
        run_status: str, gmail_status_value: str = "Disabled"
    ) -> list[Any]:
        record = dict(run_record)
        record["run_status"] = run_status
        record["run_summary"] = (
            f"{len(opportunities)} confirmed opportunities; "
            f"{len(final_evaluations)} finalized evaluations; "
            f"status {run_status}"
        )
        return build_run_row_v2(
            record,
            counts=counts,
            coverage_summary=(
                f"raw={len(raw_listings)}; saved_raw={len(saved_raw)}; "
                f"opportunities={len(opportunities)}; "
                f"L1 missing={len(missing_l1)}; L2 missing={len(missing_l2)}; "
                f"decisions missing={len(missing_decisions)}; "
                f"preliminary missing={len(preliminary_pending)}; "
                f"invalid raw={len(invalid_raw_listings)}"
            ),
            google_sheets_status="Not recorded",
            gmail_status=gmail_status_value,
            errors_and_limitations="; ".join(errors),
            run_summary=record["run_summary"],
        )

    run_row = build_run_row_for(status)
    generated_at = datetime.now(timezone.utc).isoformat()
    reporting_payload = {
        "run_id": run_id,
        "status": status,
        "tracker_rows": tracker_rows,
        "checklist_failures": failures,
        "generated_at": generated_at,
    }
    sheets_status = _sheets_recovery_status(
        dependencies.sheets_writer, run_id, reporting_payload
    )
    run_history_status = _run_history_recovery_status(
        dependencies.run_history_writer, run_id, run_row
    )
    gmail_status = "Disabled"
    if sheets_status == "uncertain":
        errors.append("Sheets write is uncertain; reconcile before retry")
    if run_history_status == "uncertain":
        errors.append("Run History append is uncertain; reconcile before retry")
    if sheets_status == "uncertain" or run_history_status == "uncertain":
        status = "Partial"
        run_row = build_run_row_for(status)
    else:
        gmail_status = _attempt_gmail(
            reporting_payload,
            dependencies,
            run_id,
            dependencies.gmail_run_number,
            failures,
        )
        if gmail_status == "Uncertain":
            errors.append("Gmail send is uncertain; reconcile before retry")
            status = "Partial"
        elif gmail_status in {"Denied", "Misconfigured"}:
            errors.append(f"Gmail report was not sent ({gmail_status})")
            status = "Partial"
        elif gmail_status == "DryRun":
            errors.append("Gmail dry run: validated without sending")
            if status == "Completed":
                status = "DryRun"
        run_row = build_run_row_for(status, gmail_status)

    result = PipelineResult(
        run_id=run_id,
        status=status,
        stages=stages,
        coverage=coverage,
        screening_counts=counts["screening"],
        recommendation_counts=counts["recommendations"],
        counts=counts,
        evaluations=evaluations,
        decisions=decisions,
        ranking=ranking,
        tracker_rows=tracker_rows,
        run_row=run_row,
        checklist=checklist,
        checklist_failures=failures,
        gmail_status=gmail_status,
        errors=errors,
        generated_at=generated_at,
    )
    checkpoint_status = (
        "Partial"
        if scope_to_input_raw_listings and status == "ReadyToFinalize"
        else status
    )
    save_checkpoint(checkpoint_status, result.to_dict())
    if (
        dependencies.run_repository is not None
        and hasattr(dependencies.run_repository, "put")
    ):
        dependencies.run_repository.put(result)
    return result
