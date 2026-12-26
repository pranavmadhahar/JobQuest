"""Hermes-supplied assessment workflow.

This module is the application-facing orchestration used by the JobQuest Hermes
plugin.  It never calls a model, selects a provider, owns fallback/retry, or
starts a proxy.  It prepares deterministic assessment packets/contracts and
persists structured results supplied by Hermes.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import replace
from contextlib import AbstractContextManager, ExitStack, nullcontext
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence, cast

from .assessment_repository import (
    AssessmentRepositoryError,
    JsonAssessmentRepository,
)
from .assessment_scope import assessment_context_fingerprint, persisted_scope_fingerprint
from .assessment_work_items import (
    AssessmentResult,
    AssessmentWorkItem,
    AssessmentScopeRevision,
    RunCompletionLedger,
    RunProtection,
    RunReconciliation,
    is_terminal_assessment_result,
)
from .evaluation import (
    EvaluationRecord,
    build_evaluation_record,
    extract_final_missing_information,
    final_assessment_outcome,
)
from .jobquest_db import close, commit, rollback
from .jobquest_run import build_dependencies
from .llm_context import build_evaluation_prompt, build_l2_prompt
from .llm_calls import JsonLLMCallLedger
from .normalization import normalize_raw_listing
from .opportunity_repository import JsonOpportunityRepository
from .pipeline import (
    AssessmentSubmissionError,
    PipelineDependencies,
    _offline_data_dir,
    run_pipeline,
)
from .resume_access import discovery_resume_context
from .run_checkpoint import JsonRunCheckpointRepository
from .screening import (
    L1Result,
    L2Result,
    ScreeningDecision,
    ScreeningError,
    derive_final_decision,
    evaluate_l1,
    load_l1_rules,
    validate_l2_payload,
)


ASSESSMENT_OUTPUT_CONTRACT = {
    "L2": {
        "required_keys": (
            "outcome",
            "exclusion_rule_id",
            "exclusion_reason_codes",
            "evidence",
            "processing_reason",
            "missing_information",
            "retryable",
        ),
        "allowed_outcomes": ("RETAIN", "EXCLUDE", "DEFER", "NOT_EVALUATED"),
    },
    "PRELIMINARY": {
        "required_keys": (
            "technical_alignment",
            "experience_eligibility",
            "overall_suitability",
            "recommendation",
            "confidence",
            "experience_flexibility",
            "employer_attribution",
            "mandatory_barrier",
            "barrier_evidence",
            "barrier_confidence",
            "reason_codes",
            "evidence",
        ),
        "stages": ("PRELIMINARY",),
    },
    "FINAL": {
        "required_keys": (
            "technical_alignment",
            "experience_eligibility",
            "overall_suitability",
            "recommendation",
            "confidence",
            "experience_flexibility",
            "employer_attribution",
            "mandatory_barrier",
            "barrier_evidence",
            "barrier_confidence",
            "reason_codes",
            "evidence",
            "missing_information",
        ),
        "stages": ("FINAL",),
    },
}


def _work_item(
    *,
    opportunity_id: str,
    stage: str,
    prompt: str,
    logical_call_id: str,
    prerequisite: str | None = None,
    raw_listing_ids: Sequence[str] = (),
) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "stage": stage,
        "raw_listing_ids": list(raw_listing_ids),
        "prompt": prompt,
        "output_contract": ASSESSMENT_OUTPUT_CONTRACT[stage],
        "logical_call_id": logical_call_id,
        "correction_bound": 1,
        "correction_attempt_allowed": True,
        "prerequisite": prerequisite,
    }


def _build_dependencies(
    *,
    research: Mapping[str, Mapping[str, Any]] | None,
    verification_attempts: Mapping[str, Sequence[Mapping[str, Any]]] | None,
    optional_verification_opportunities: Sequence[str] | None,
) -> tuple[Any, PipelineDependencies]:
    connection = None
    if os.environ.get("JOBQUEST_PERSISTENCE", "postgres").strip().lower() == "json":
        from .pipeline import (
            JsonLLMCallLedger as _JsonLedger,
            JsonRunCheckpointRepository as _JsonCheckpointRepo,
            _offline_data_dir,
        )

        data_dir = _offline_data_dir()
        dependencies = PipelineDependencies(
            opportunity_repository=JsonOpportunityRepository(
                data_dir / "opportunities.json"
            ),
            run_checkpoint_repository=_JsonCheckpointRepo(
                data_dir / "checkpoint.json"
            ),
            ledger=_JsonLedger(data_dir / "ledger.json"),
            assessment_repository=JsonAssessmentRepository(
                data_dir / "assessments.json"
            ),
        )
    else:
        connection, dependencies = build_dependencies()
        # Keep the connection open while building deterministic work items;
        # prepare/submit commits and closes it in a finally block.
        dependencies.owns_connection = False
    updates: dict[str, Any] = {}
    if research is not None:
        updates["research"] = dict(research)
    if verification_attempts is not None:
        updates["verification_attempts"] = {
            str(key): list(value) for key, value in verification_attempts.items()
        }
    if optional_verification_opportunities is not None:
        updates["optional_verification_opportunities"] = set(
            optional_verification_opportunities
        )
    if updates:
        dependencies = PipelineDependencies(
            **{
                **dependencies.__dict__,
                **updates,
            }
        )
    return connection, dependencies


def _scope_error(code: str, message: str, run_id: str) -> dict[str, Any]:
    return {
        "ok": False,
        "run_id": run_id,
        "status": "Partial",
        "error": {"code": code, "message": message},
    }


def _validate_saved_scope(
    *,
    payload: Mapping[str, Any],
    scope: Mapping[str, Any],
    reconciliation: RunReconciliation | None,
    repository: Any,
    require_prepared: bool,
) -> dict[str, Any] | None:
    run_id = str(scope["run_id"])
    if reconciliation is None:
        if require_prepared:
            return _scope_error(
                "SCOPE_NOT_PREPARED",
                "prepare the complete raw-listing scope before submitting work",
                run_id,
            )
        return None
    saved = _effective_scope_metrics(repository, reconciliation)
    if (
        saved.get("scope_id") != scope.get("scope_id")
        or saved.get("raw_batch_fingerprint")
        != scope.get("raw_batch_fingerprint")
        or saved.get("context_fingerprint") != scope.get("context_fingerprint")
        or int(saved.get("raw_record_count") or -1)
        != int(scope.get("raw_record_count") or 0)
    ):
        return _scope_error(
            "SCOPE_MISMATCH",
            "submission must use the complete original raw batch, candidate, preferences, and policy scope",
            run_id,
        )
    requested_scope_id = payload.get("scope_id")
    if requested_scope_id is not None and requested_scope_id != saved.get("scope_id"):
        return _scope_error(
            "SCOPE_MISMATCH",
            "scope_id does not match the prepared assessment scope",
            run_id,
        )
    return None


def _validate_submissions_in_scope(
    submissions: Sequence[Any], scope_metrics: Mapping[str, Any]
) -> str | None:
    scope_ids = {str(item) for item in scope_metrics.get("opportunity_ids") or []}
    seen: set[tuple[str, str]] = set()
    for index, submission in enumerate(submissions):
        if not isinstance(submission, Mapping):
            return f"submission {index} must be an object"
        opportunity_id = str(submission.get("opportunity_id") or "").strip()
        if not opportunity_id or opportunity_id not in scope_ids:
            return f"submission {index} is outside the declared opportunity scope"
        stages = [stage for stage in ("l2", "preliminary", "final") if submission.get(stage) is not None]
        if not stages:
            return f"submission {index} has no assessment stage"
        for stage in stages:
            key = (opportunity_id, stage)
            if key in seen:
                return f"duplicate submission stage for {opportunity_id}/{stage}"
            seen.add(key)
    return None


def _scope_snapshot(payload: Mapping[str, Any]) -> dict[str, Any]:
    run_id = str(payload.get("run_id") or "").strip()
    raw_listings = payload.get("raw_listings")
    if not run_id:
        raise ValueError("run_id is required for an assessment scope")
    if not isinstance(raw_listings, list) or not raw_listings:
        raise ValueError("raw_listings must be a non-empty list")

    serialized: list[str] = []
    for index, raw in enumerate(raw_listings):
        if not isinstance(raw, Mapping):
            raise ValueError(f"raw listing {index} must be an object")
        normalized = normalize_raw_listing(
            raw,
            source_id=raw.get("source_id") or raw.get("source"),
            source_job_id=raw.get("source_job_id") or raw.get("source_posting_id"),
            retrieved_at=raw.get("retrieved_at") or raw.get("first_seen_at"),
        )
        serialized.append(
            json.dumps(
                {"raw": dict(raw), "normalized": normalized},
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            )
        )
    fingerprint = hashlib.sha256(
        "\n".join(sorted(serialized)).encode("utf-8")
    ).hexdigest()
    context_fingerprint = assessment_context_fingerprint(payload)
    requested_scope_id = payload.get("scope_id")
    if requested_scope_id is not None and (
        not isinstance(requested_scope_id, str)
        or not requested_scope_id.strip()
    ):
        raise ValueError("scope_id must be a non-empty string")
    scope_id = str(
        requested_scope_id
        or f"{run_id}:{fingerprint[:16]}:{context_fingerprint[:8]}"
    )
    return {
        "run_id": run_id,
        "scope_id": scope_id,
        "raw_batch_fingerprint": fingerprint,
        "context_fingerprint": context_fingerprint,
        "raw_record_count": len(raw_listings),
        "candidate_id": str(payload.get("candidate_id") or "candidate"),
        "policy_id": str(payload.get("policy_id") or "policy"),
    }


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _has_finalized_completion(
    assessment_repository: Any,
    checkpoint_repository: Any,
    run_id: str,
) -> bool:
    ledger_getter = getattr(assessment_repository, "get_completion_ledger", None)
    checkpoint_getter = getattr(checkpoint_repository, "get", None)
    if not callable(ledger_getter) or not callable(checkpoint_getter):
        return False
    ledger = ledger_getter(run_id)
    checkpoint = checkpoint_getter(run_id)
    return bool(
        ledger is not None
        and getattr(ledger, "status", None) == "COMPLETE"
        and isinstance(checkpoint, Mapping)
        and checkpoint.get("status") == "Completed"
        and checkpoint.get("assessment_scope") is True
        and checkpoint.get("completion_ledger") == run_id
        and isinstance(checkpoint.get("result"), Mapping)
        and checkpoint["result"].get("status") == "Completed"
        and checkpoint["result"].get("completion_ledger") == run_id
    )


def _required_status(item: AssessmentWorkItem) -> bool:
    return item.status not in {"ASSESSED", "RESOLVED"}


def _assessment_consistency_failures(
    *,
    opportunity_id: str,
    current: AssessmentResult,
    decision: ScreeningDecision | None,
    final: EvaluationRecord | None,
    l2: L2Result | None,
) -> list[str]:
    """Reject canonical/decision/final records that describe different states."""

    failures: list[str] = []
    if decision is None:
        if final is not None:
            failures.append(
                f"screening decision is missing for detailed final: {opportunity_id}"
            )
        return failures

    if decision.final_outcome == "RETAIN":
        if final is None:
            failures.append(
                f"RETAIN screening decision lacks a current detailed FINAL: "
                f"{opportunity_id}"
            )
        else:
            final_outcome = _final_assessment_outcome(final)
            if current.assessment_outcome != final_outcome:
                failures.append(
                    f"canonical assessment {current.assessment_outcome} conflicts "
                    f"with detailed FINAL {final_outcome}: {opportunity_id}"
                )
        if l2 is not None and l2.outcome != "RETAIN":
            failures.append(
                f"RETAIN screening decision is backed by non-RETAIN L2: "
                f"{opportunity_id}"
            )
    elif decision.final_outcome == "EXCLUDE":
        if final is not None:
            failures.append(
                f"EXCLUDE screening decision has a current detailed FINAL: "
                f"{opportunity_id}"
            )
        if current.assessment_outcome != "NOT_SUITABLE":
            failures.append(
                f"EXCLUDE screening decision conflicts with canonical assessment "
                f"{current.assessment_outcome}: {opportunity_id}"
            )
        if l2 is not None and l2.outcome == "RETAIN":
            failures.append(
                f"EXCLUDE screening decision is backed by RETAIN L2: "
                f"{opportunity_id}"
            )
    elif decision.final_outcome == "DEFER":
        if final is not None:
            failures.append(
                f"DEFER screening decision has a current detailed FINAL: "
                f"{opportunity_id}"
            )
        if current.assessment_outcome != "INSUFFICIENT_INFORMATION":
            failures.append(
                f"DEFER screening decision conflicts with canonical assessment "
                f"{current.assessment_outcome}: {opportunity_id}"
            )
        if l2 is not None and l2.outcome == "RETAIN":
            failures.append(
                f"DEFER screening decision is backed by RETAIN L2: "
                f"{opportunity_id}"
            )
    else:  # NOT_EVALUATED
        if final is not None:
            failures.append(
                f"NOT_EVALUATED screening decision has a current detailed FINAL: "
                f"{opportunity_id}"
            )
    return failures


def _final_assessment_outcome(
    final: EvaluationRecord | Mapping[str, Any] | None,
) -> str | None:
    """Map a finalized detailed evaluation to its terminal assessment outcome."""

    if final is None:
        return None
    if isinstance(final, EvaluationRecord):
        recommendation = final.recommendation
        overall = final.overall_suitability
    else:
        recommendation = str(final.get("recommendation") or "")
        overall = str(final.get("overall_suitability") or "")
    return final_assessment_outcome(recommendation, overall)


def _canonical_final_result(
    *,
    opportunity_id: str,
    candidate_id: str,
    policy_id: str,
    final: Mapping[str, Any] | None,
) -> AssessmentResult | None:
    """Build the opportunity-level terminal result from a finalized final stage."""

    if final is None:
        return None
    outcome = _final_assessment_outcome(final)
    if outcome is None:
        return None
    recommendation = str(final.get("recommendation") or "")
    overall = str(final.get("overall_suitability") or "")
    missing = list(final.get("missing_information") or [])
    final_evidence = final.get("evidence") or {}
    if isinstance(final_evidence, Mapping):
        missing.extend(extract_final_missing_information(final_evidence))
    missing = list(dict.fromkeys(str(item).strip() for item in missing if str(item).strip()))
    if outcome == "INSUFFICIENT_INFORMATION" and not missing:
        return None
    evidence = dict(final_evidence) if isinstance(final_evidence, Mapping) else {}
    return AssessmentResult(
        opportunity_id=opportunity_id,
        candidate_id=candidate_id,
        policy_id=policy_id,
        assessment_status="ASSESSED",
        assessment_outcome=outcome,
        missing_information=missing,
        evidence={
            "source": "FINAL",
            "evaluation_id": final.get("id"),
            "recommendation": recommendation,
            "overall_suitability": overall,
            "evidence": evidence,
        },
        assessed_at=_utc_timestamp(),
    )


def _canonical_l2_result(
    *,
    opportunity_id: str,
    candidate_id: str,
    policy_id: str,
    l2: Any,
    allow_retryable: bool = False,
) -> AssessmentResult | None:
    if l2 is None or l2.review_required or not l2.evidence:
        return None
    if l2.outcome == "EXCLUDE" and l2.retryable:
        return None
    if l2.outcome == "EXCLUDE":
        if not l2.exclusion_rule_id or not l2.exclusion_reason_codes:
            return None
        return AssessmentResult(
            opportunity_id=opportunity_id,
            candidate_id=candidate_id,
            policy_id=policy_id,
            assessment_status="ASSESSED",
            assessment_outcome="NOT_SUITABLE",
            evidence={
                "source": "L2",
                "l2_id": l2.id,
                "exclusion_rule_id": l2.exclusion_rule_id,
                "reason_codes": list(l2.exclusion_reason_codes),
                "evidence": dict(l2.evidence),
            },
            assessed_at=_utc_timestamp(),
        )
    if l2.outcome == "DEFER":
        if not l2.processing_reason or not l2.missing_information:
            return None
        if l2.retryable and not allow_retryable:
            return None
        return AssessmentResult(
            opportunity_id=opportunity_id,
            candidate_id=candidate_id,
            policy_id=policy_id,
            assessment_status="ASSESSED",
            assessment_outcome="INSUFFICIENT_INFORMATION",
            missing_information=list(l2.missing_information),
            evidence={
                "source": "L2",
                "l2_id": l2.id,
                "processing_reason": l2.processing_reason,
                "evidence": dict(l2.evidence),
            },
            assessed_at=_utc_timestamp(),
        )
    return None


def _work_item_counts(items: Sequence[AssessmentWorkItem]) -> dict[str, int]:
    counts = {
        "total_work_items": len(items),
        "remaining_work_items": sum(_required_status(item) for item in items),
        "assessed_work_items": sum(item.status == "ASSESSED" for item in items),
        "resolved_work_items": sum(item.status == "RESOLVED" for item in items),
        "pending_work_items": sum(
            item.status in {"PENDING", "IN_PROGRESS", "PENDING_RESEARCH"}
            for item in items
        ),
        "retryable_work_items": sum(item.status == "RETRYABLE" for item in items),
        "failed_work_items": sum(item.status == "FAILED" for item in items),
        "blocked_work_items": sum(item.status == "BLOCKED" for item in items),
        "unresolved_identity_work_items": sum(
            item.status == "UNRESOLVED_IDENTITY" for item in items
        ),
    }
    return counts


def _synchronize_assessment_scope(
    *,
    result: Any,
    dependencies: PipelineDependencies,
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
    manifest: str,
    l1_rules: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None,
    candidate_id: str,
    policy_id: str,
    scope: Mapping[str, Any],
) -> dict[str, Any]:
    assessment_repository = dependencies.assessment_repository
    if assessment_repository is None:
        raise AssessmentRepositoryError("assessment repository is required")

    coverage = dict(result.coverage or {})
    opportunity_ids = [
        str(item) for item in coverage.get("scope_opportunity_ids") or []
    ]
    provenance = [
        dict(item) for item in coverage.get("raw_listing_provenance") or []
    ]
    raw_ids_by_opportunity: dict[str, list[str]] = {}
    unresolved_by_opportunity: dict[str, dict[str, Any]] = {}
    for raw in provenance:
        raw_id = str(raw.get("raw_listing_id") or "")
        opportunity_id = str(raw.get("opportunity_id") or "")
        identity_status = str(raw.get("identity_status") or "unidentified")
        if identity_status == "linked" and opportunity_id:
            raw_ids_by_opportunity.setdefault(opportunity_id, []).append(raw_id)
        elif raw_id:
            unresolved_id = opportunity_id or str(
                next(iter(raw.get("candidate_opportunity_ids") or []), "")
            )
            if unresolved_id:
                bucket = unresolved_by_opportunity.setdefault(
                    unresolved_id,
                    {"raw_listing_ids": [], "candidate_opportunity_ids": []},
                )
                bucket["raw_listing_ids"].append(raw_id)
                bucket["candidate_opportunity_ids"].extend(
                    str(item)
                    for item in raw.get("candidate_opportunity_ids") or []
                )

    packets = _work_items_from_result(
        result=result,
        dependencies=dependencies,
        candidate=candidate,
        preferences=preferences,
        manifest=manifest,
        l1_rules=l1_rules,
        candidate_id=candidate_id,
        policy_id=policy_id,
    )
    packet_by_key = {
        (str(item["opportunity_id"]), str(item["stage"])): item
        for item in packets
    }
    existing = {
        (item.opportunity_id, item.stage): item
        for item in assessment_repository.list_work_items(str(scope["run_id"]))
    }
    decisions: dict[str, dict[str, Any]] = {}
    for item in result.decisions:
        opportunity_id = str(item.get("opportunity_id") or "")
        if not opportunity_id:
            continue
        previous = decisions.get(opportunity_id)
        if previous is None or (
            item.get("is_current") and not previous.get("is_current")
        ):
            decisions[opportunity_id] = item
    current_decisions: dict[str, dict[str, Any]] = {}
    for opportunity_id in opportunity_ids:
        stored = assessment_repository.current_decision(
            opportunity_id, candidate_id, policy_id
        )
        if stored is not None:
            current_decisions[opportunity_id] = stored.to_dict()
    terminal_assessed_ids: set[str] = set()
    items_to_store: dict[tuple[str, str], AssessmentWorkItem] = {}

    for opportunity_id in opportunity_ids:
        previous_l2_item = existing.get((opportunity_id, "L2"))
        l1 = assessment_repository.current_l1(
            opportunity_id, candidate_id, policy_id
        )
        l2 = assessment_repository.current_l2(
            opportunity_id, candidate_id, policy_id
        )
        decision = (
            current_decisions.get(opportunity_id)
            or decisions.get(opportunity_id)
            or {}
        )
        status = "PENDING"
        last_error = ""
        completed_at = None
        if l2 is not None:
            if (
                l2.outcome == "NOT_EVALUATED"
                or l2.review_required
                or l2.retryable
            ):
                status = "RETRYABLE" if l2.retryable else "PENDING"
                last_error = l2.processing_reason
            else:
                status = "ASSESSED"
                completed_at = _utc_timestamp()
                canonical = _canonical_l2_result(
                    opportunity_id=opportunity_id,
                    candidate_id=candidate_id,
                    policy_id=policy_id,
                    l2=l2,
                )
                current_result = assessment_repository.current_assessment_result(
                    opportunity_id, candidate_id, policy_id
                )
                if canonical is not None and not is_terminal_assessment_result(
                    current_result
                ):
                    assessment_repository.record_assessment_result(canonical)
                    current_result = canonical
                if is_terminal_assessment_result(current_result):
                    terminal_assessed_ids.add(opportunity_id)
        elif l1 is not None and l1.result == "NOT_EVALUATED":
            last_error = l1.processing_reason or "L1_NOT_EVALUATED"

        items_to_store[(opportunity_id, "L2")] = AssessmentWorkItem(
            run_id=str(scope["run_id"]),
            opportunity_id=opportunity_id,
            stage="L2",
            status=status,
            attempt_count=(previous_l2_item.attempt_count if previous_l2_item else 0)
            + (1 if l2 is not None and (previous_l2_item is None or status != previous_l2_item.status) else 0),
            last_error=last_error,
            completed_at=completed_at,
            raw_listing_ids=list(
                dict.fromkeys(raw_ids_by_opportunity.get(opportunity_id, []))
            ),
        )

        if decision.get("final_outcome") == "RETAIN":
            evaluations_for_opportunity = [
                item
                for item in result.evaluations
                if str(item.get("opportunity_id") or "") == opportunity_id
            ]
            preliminary_eval = next(
                (
                    item
                    for item in reversed(evaluations_for_opportunity)
                    if item.get("stage") == "PRELIMINARY"
                ),
                None,
            )
            if preliminary_eval is None:
                persisted_preliminary = assessment_repository.current_evaluation(
                    "PRELIMINARY", opportunity_id, candidate_id, policy_id
                )
                preliminary_eval = (
                    persisted_preliminary.to_dict()
                    if persisted_preliminary is not None
                    else None
                )
            final_eval = next(
                (
                    item
                    for item in reversed(evaluations_for_opportunity)
                    if item.get("stage") == "FINAL"
                    and item.get("finalization_status") == "FINALIZED"
                ),
                None,
            )
            if final_eval is None:
                persisted_final = assessment_repository.current_evaluation(
                    "FINAL", opportunity_id, candidate_id, policy_id
                )
                if persisted_final is not None and persisted_final.finalization_status == "FINALIZED":
                    final_eval = persisted_final.to_dict()
            canonical_final = _canonical_final_result(
                opportunity_id=opportunity_id,
                candidate_id=candidate_id,
                policy_id=policy_id,
                final=final_eval,
            )
            current_result = assessment_repository.current_assessment_result(
                opportunity_id, candidate_id, policy_id
            )
            if canonical_final is not None and not is_terminal_assessment_result(
                current_result
            ):
                assessment_repository.record_assessment_result(canonical_final)
                current_result = canonical_final
            for stage, coverage_key in (
                ("PRELIMINARY", "preliminary_missing_evaluation"),
                ("FINAL", "retain_missing_final_evaluation"),
            ):
                current_eval = (
                    preliminary_eval
                    if stage == "PRELIMINARY"
                    else final_eval
                )
                if current_eval is None and opportunity_id not in (
                    str(item) for item in coverage.get(coverage_key) or []
                ):
                    # A missing checkpoint/report can make the stage appear
                    # complete. Keep a durable pending work item conservatively.
                    current_status = "PENDING"
                elif current_eval is not None:
                    current_status = "ASSESSED"
                else:
                    current_status = "PENDING"
                previous = existing.get((opportunity_id, stage))
                items_to_store[(opportunity_id, stage)] = AssessmentWorkItem(
                    run_id=str(scope["run_id"]),
                    opportunity_id=opportunity_id,
                    stage=stage,
                    status=current_status,
                    attempt_count=previous.attempt_count if previous else 0,
                    completed_at=(
                        _utc_timestamp() if current_status == "ASSESSED" else None
                    ),
                    raw_listing_ids=list(
                        dict.fromkeys(raw_ids_by_opportunity.get(opportunity_id, []))
                    ),
                )
        else:
            for stage in ("PRELIMINARY", "FINAL"):
                previous = existing.get((opportunity_id, stage))
                if previous is not None:
                    items_to_store[(opportunity_id, stage)] = AssessmentWorkItem(
                        run_id=str(scope["run_id"]),
                        opportunity_id=opportunity_id,
                        stage=stage,
                        status="RESOLVED",
                        attempt_count=previous.attempt_count,
                        last_error=previous.last_error,
                        blocked_reason=(
                            "no longer required after the current non-RETAIN decision"
                        ),
                        completed_at=_utc_timestamp(),
                        raw_listing_ids=list(
                            dict.fromkeys(raw_ids_by_opportunity.get(opportunity_id, []))
                        ),
                    )

    for opportunity_id, unresolved in unresolved_by_opportunity.items():
        raw_listing_ids = list(dict.fromkeys(unresolved["raw_listing_ids"]))
        candidates = list(dict.fromkeys(unresolved["candidate_opportunity_ids"]))
        existing_item = existing.get((opportunity_id, "IDENTITY_RECONCILIATION"))
        items_to_store[(opportunity_id, "IDENTITY_RECONCILIATION")] = AssessmentWorkItem(
            run_id=str(scope["run_id"]),
            opportunity_id=opportunity_id,
            stage="IDENTITY_RECONCILIATION",
            status="UNRESOLVED_IDENTITY",
            attempt_count=existing_item.attempt_count if existing_item else 0,
            last_error="identity is ambiguous or not yet established",
            raw_listing_ids=raw_listing_ids,
        )
        packet_by_key[(opportunity_id, "IDENTITY_RECONCILIATION")] = {
            "opportunity_id": opportunity_id,
            "stage": "IDENTITY_RECONCILIATION",
            "status": "UNRESOLVED_IDENTITY",
            "raw_listing_ids": raw_listing_ids,
            "candidate_opportunity_ids": candidates,
            "logical_call_id": f"identity:{scope['run_id']}:{opportunity_id}",
            "resolution_required": True,
        }

    unresolved_raw_ids = {
        str(raw.get("raw_listing_id") or "")
        for raw in provenance
        if raw.get("identity_status") != "linked"
    }
    for (opportunity_id, stage), previous in existing.items():
        if stage != "IDENTITY_RECONCILIATION" or (
            opportunity_id,
            stage,
        ) in items_to_store:
            continue
        remaining_raw_ids = [
            raw_id for raw_id in previous.raw_listing_ids
            if raw_id in unresolved_raw_ids
        ]
        if remaining_raw_ids:
            items_to_store[(opportunity_id, stage)] = AssessmentWorkItem(
                run_id=str(scope["run_id"]),
                opportunity_id=opportunity_id,
                stage=stage,
                status="UNRESOLVED_IDENTITY",
                attempt_count=previous.attempt_count,
                last_error=previous.last_error,
                raw_listing_ids=remaining_raw_ids,
            )
        else:
            items_to_store[(opportunity_id, stage)] = AssessmentWorkItem(
                run_id=str(scope["run_id"]),
                opportunity_id=opportunity_id,
                stage=stage,
                status="RESOLVED",
                attempt_count=previous.attempt_count,
                completed_at=_utc_timestamp(),
                raw_listing_ids=previous.raw_listing_ids,
            )

    for key, packet in packet_by_key.items():
        opportunity_id, stage = key
        if key not in items_to_store:
            previous = existing.get(key)
            if previous is None:
                items_to_store[key] = AssessmentWorkItem(
                    run_id=str(scope["run_id"]),
                    opportunity_id=opportunity_id,
                    stage=stage,
                    status="PENDING",
                    raw_listing_ids=list(
                        dict.fromkeys(raw_ids_by_opportunity.get(opportunity_id, []))
                    ),
                )
        item = items_to_store.get(key) or existing.get(key)
        if item is not None:
            packet["status"] = item.status
            packet["raw_listing_ids"] = list(item.raw_listing_ids)
            packet["scope_id"] = scope["scope_id"]
            if stage != "IDENTITY_RECONCILIATION":
                packet["required_submission_id"] = packet["logical_call_id"]

    defer_saving = getattr(
        assessment_repository, "deferred_save", None
    )
    if callable(defer_saving):
        with cast(AbstractContextManager[Any], defer_saving()):
            for item in items_to_store.values():
                assessment_repository.record_work_item(item)
    else:
        for item in items_to_store.values():
            assessment_repository.record_work_item(item)

    stored_items = assessment_repository.list_work_items(str(scope["run_id"]))
    counts = _work_item_counts(stored_items)
    assessment_result_count = sum(
        1
        for opportunity_id in opportunity_ids
        if is_terminal_assessment_result(
            assessment_repository.current_assessment_result(
                opportunity_id, candidate_id, policy_id
            )
        )
    )
    unresolved_identity_count = len(unresolved_raw_ids)
    duplicate_count = int(coverage.get("duplicate_raw_listing_count") or 0)
    invalid_raw_count = len(coverage.get("invalid_raw_listings") or [])
    declared_unique_count = len(opportunity_ids) + unresolved_identity_count
    protections = {
        item.opportunity_id: item
        for item in assessment_repository.list_protections(str(scope["run_id"]))
    }
    protected_ids: set[str] = set()
    for opportunity_id in opportunity_ids:
        result_for_opportunity = assessment_repository.current_assessment_result(
            opportunity_id, candidate_id, policy_id
        )
        protection = protections.get(opportunity_id)
        if (
            protection is not None
            and protection.assessment_id is not None
            and result_for_opportunity is not None
            and result_for_opportunity.assessment_id == protection.assessment_id
            and is_terminal_assessment_result(result_for_opportunity)
        ):
            protected_ids.add(opportunity_id)
    newly_assessed_count = assessment_result_count - len(protected_ids)
    remaining_assessments = max(0, declared_unique_count - assessment_result_count)
    previous_reconciliation = assessment_repository.get_reconciliation(
        str(scope["run_id"])
    )
    scope_created_at = (
        str((previous_reconciliation.metrics or {}).get("scope_created_at") or "")
        if previous_reconciliation is not None
        else ""
    ) or _utc_timestamp()
    scope_metrics = {
        **dict(scope),
        "scope_created_at": scope_created_at,
        "opportunity_ids": opportunity_ids,
        "provisional_opportunity_ids": sorted(unresolved_by_opportunity),
        "raw_listing_ids": list(coverage.get("raw_listing_ids") or []),
        "raw_listing_provenance": [
            dict(item) for item in coverage.get("raw_listing_provenance") or []
        ],
        "raw_record_count": int(scope["raw_record_count"]),
        "unique_opportunity_count": len(opportunity_ids),
        "unresolved_identity_count": unresolved_identity_count,
        "duplicate_raw_listing_count": duplicate_count,
        "invalid_raw_listing_count": invalid_raw_count,
        "protected_assessment_count": len(protected_ids),
        "protected_opportunity_ids": sorted(protected_ids),
        "newly_assessed_count": newly_assessed_count,
        "work_item_counts": counts,
        "terminal_assessment_count": assessment_result_count,
        "remaining_assessment_count": remaining_assessments,
        "pipeline_status": result.status,
        "status": "IN_PROGRESS",
    }
    reconciliation = RunReconciliation(
        run_id=str(scope["run_id"]),
        declared_unique_count=declared_unique_count,
        preserved_count=len(protected_ids),
        newly_assessed_count=newly_assessed_count,
        terminal_assessed_count=assessment_result_count,
        pending_count=remaining_assessments,
        failed_count=counts["failed_work_items"],
        blocked_count=counts["blocked_work_items"],
        unresolved_identity_count=unresolved_identity_count,
        duplicate_nonjob_invalid_count=invalid_raw_count,
        detailed_final_count=sum(
            1
            for item in result.evaluations
            if item.get("stage") == "FINAL"
            and item.get("finalization_status") == "FINALIZED"
        ),
        status="IN_PROGRESS",
        metrics=scope_metrics,
    )
    assessment_repository.record_reconciliation(reconciliation)
    stored_items = assessment_repository.list_work_items(str(scope["run_id"]))
    counts = _work_item_counts(stored_items)
    packet_items = list(packet_by_key.values())
    required_submission_ids = [
        str(item["required_submission_id"])
        for item in packet_items
        if item.get("required_submission_id")
    ]
    invalid_raw_count = len(coverage.get("invalid_raw_listings") or [])
    if counts["remaining_work_items"] or remaining_assessments or invalid_raw_count:
        workflow_status = "Partial"
    else:
        workflow_status = "ReadyToFinalize"
    next_action = (
        "resolve_identity"
        if unresolved_identity_count
        else "submit"
        if required_submission_ids
        else "finalize_or_report"
    )
    scope_response = {
        "scope_id": scope["scope_id"],
        "raw_record_count": int(scope["raw_record_count"]),
        "raw_listing_ids": list(coverage.get("raw_listing_ids") or []),
        "unique_opportunity_count": len(opportunity_ids),
        "opportunity_ids": opportunity_ids,
        "unresolved_identity_count": unresolved_identity_count,
        "duplicate_raw_listing_count": duplicate_count,
        "raw_batch_fingerprint": scope["raw_batch_fingerprint"],
    }
    return {
        "ok": True,
        "run_id": result.run_id,
        "status": workflow_status,
        "pipeline_status": result.status,
        "stages": result.stages,
        "coverage": result.coverage,
        "scope": scope_response,
        "counts": {
            **counts,
            "terminal_assessments": assessment_result_count,
            "remaining_assessments": remaining_assessments,
            "declared_unique_count": declared_unique_count,
            "preserved_assessments": len(protected_ids),
            "newly_assessed": newly_assessed_count,
            "invalid_raw_listing_count": invalid_raw_count,
        },
        "work_items": packet_items,
        "all_work_items": [item.to_dict() for item in stored_items],
        "required_submission_ids": required_submission_ids,
        "reconciliation_status": "IN_PROGRESS",
        "next_action": next_action,
        "checklist_failures": result.checklist_failures,
        "errors": result.errors,
    }


def _work_items_from_result(
    *,
    result: Any,
    dependencies: PipelineDependencies,
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
    manifest: str,
    l1_rules: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None,
    candidate_id: str,
    policy_id: str,
) -> list[dict[str, Any]]:
    resume_evidence = discovery_resume_context(candidate)
    rules = load_l1_rules(
        {"l1_rules": list(l1_rules)} if l1_rules is not None else None
    )
    items: list[dict[str, Any]] = []
    raw_listing_ids_by_opportunity: dict[str, list[str]] = {}
    for raw in result.coverage.get("raw_listing_provenance") or []:
        if raw.get("identity_status") != "linked":
            continue
        opportunity_id = str(raw.get("opportunity_id") or "")
        raw_listing_id = str(raw.get("raw_listing_id") or "")
        if opportunity_id and raw_listing_id:
            raw_listing_ids_by_opportunity.setdefault(opportunity_id, []).append(
                raw_listing_id
            )

    def raw_listing_ids(opportunity_id: str) -> list[str]:
        return list(
            dict.fromkeys(raw_listing_ids_by_opportunity.get(opportunity_id, []))
        )

    def opportunity(opportunity_id: str) -> Mapping[str, Any] | None:
        repository = dependencies.opportunity_repository
        getter = getattr(repository, "get_opportunity", None)
        if getter is None:
            return None
        value = getter(opportunity_id)
        return value if isinstance(value, Mapping) else None

    def l1_for(opportunity_id: str) -> L1Result | None:
        opportunity_value = opportunity(opportunity_id)
        if opportunity_value is None:
            return None
        return evaluate_l1(
            opportunity_value,
            rules,
            candidate_id=candidate_id,
            policy_id=policy_id,
        )

    missing_l2 = (
        result.coverage.get("missing_l2")
        or result.coverage.get("missing_l2_for_passed")
        or []
    )
    for opportunity_id in missing_l2:
        opportunity_value = opportunity(opportunity_id)
        l1 = l1_for(opportunity_id)
        if opportunity_value is None or l1 is None:
            continue
        items.append(
            _work_item(
                opportunity_id=opportunity_id,
                stage="L2",
                prompt=build_l2_prompt(
                    manifest=manifest,
                    candidate=candidate,
                    preferences=preferences,
                    opportunity=opportunity_value,
                    l1=l1,
                    resume_evidence=resume_evidence,
                ),
                logical_call_id=f"l2:{opportunity_id}:{policy_id}",
                raw_listing_ids=raw_listing_ids(opportunity_id),
            )
        )

    evaluations_by_opportunity: dict[str, list[Mapping[str, Any]]] = {}
    for evaluation in result.evaluations:
        evaluations_by_opportunity.setdefault(
            str(evaluation.get("opportunity_id")), []
        ).append(evaluation)

    for opportunity_id in result.coverage.get("preliminary_missing_evaluation") or []:
        opportunity_value = opportunity(opportunity_id)
        if opportunity_value is None:
            continue
        items.append(
            _work_item(
                opportunity_id=opportunity_id,
                stage="PRELIMINARY",
                prompt=build_evaluation_prompt(
                    manifest=manifest,
                    stage="preliminary",
                    candidate=candidate,
                    preferences=preferences,
                    opportunity=opportunity_value,
                    prior_evaluation=None,
                    resume_evidence=resume_evidence,
                ),
                logical_call_id=f"eval:{opportunity_id}:PRELIMINARY:{policy_id}",
                raw_listing_ids=raw_listing_ids(opportunity_id),
            )
        )

    for opportunity_id in result.coverage.get("retain_missing_final_evaluation") or []:
        opportunity_value = opportunity(opportunity_id)
        if opportunity_value is None:
            continue
        prior = next(
            (
                item
                for item in reversed(evaluations_by_opportunity.get(opportunity_id, []))
                if item.get("stage") == "PRELIMINARY"
                and item.get("is_current", True)
            ),
            None,
        )
        if prior is None:
            # Preliminary is still required; it is reported separately.
            continue
        items.append(
            _work_item(
                opportunity_id=opportunity_id,
                stage="FINAL",
                prompt=build_evaluation_prompt(
                    manifest=manifest,
                    stage="final",
                    candidate=candidate,
                    preferences=preferences,
                    opportunity=opportunity_value,
                    prior_evaluation=prior,
                    resume_evidence=resume_evidence,
                ),
                logical_call_id=f"eval:{opportunity_id}:FINAL:{policy_id}",
                prerequisite="preliminary evaluation must be current",
                raw_listing_ids=raw_listing_ids(opportunity_id),
            )
        )

    # De-duplicate while preserving order.
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, Any]] = []
    for item in items:
        key = (str(item["opportunity_id"]), str(item["stage"]))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def _result_response(
    *,
    result: Any,
    dependencies: PipelineDependencies,
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
    manifest: str,
    l1_rules: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None,
    candidate_id: str,
    policy_id: str,
    scope: Mapping[str, Any],
) -> dict[str, Any]:
    return _synchronize_assessment_scope(
        result=result,
        dependencies=dependencies,
        candidate=candidate,
        preferences=preferences,
        manifest=manifest,
        l1_rules=l1_rules,
        candidate_id=candidate_id,
        policy_id=policy_id,
        scope=scope,
    )


def _effective_scope_metrics(
    repository: Any,
    reconciliation: RunReconciliation,
) -> dict[str, Any]:
    metrics = dict(reconciliation.metrics or {})
    getter = getattr(repository, "get_active_scope_revision", None)
    revision = (
        cast(AssessmentScopeRevision | None, getter(reconciliation.run_id))
        if callable(getter)
        else None
    )
    if revision is None:
        return metrics
    metrics.update(
        {
            "scope_id": revision.scope_id,
            "raw_batch_fingerprint": revision.raw_batch_fingerprint,
            "context_fingerprint": revision.context_fingerprint,
            "candidate_id": revision.candidate_id,
            "policy_id": revision.policy_id,
            "raw_listing_ids": list(revision.raw_listing_ids),
            "opportunity_ids": list(revision.opportunity_ids),
            "raw_listing_provenance": [
                dict(item) for item in revision.raw_listing_provenance
            ],
            "raw_record_count": len(revision.raw_listing_ids),
            "unique_opportunity_count": len(revision.opportunity_ids),
            "scope_revision": revision.revision,
            "scope_revision_kind": revision.revision_kind,
            "scope_revision_parent": revision.parent_scope_id,
        }
    )
    return metrics


def reconcile_assessment_scope(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Append an audited continuation scope derived only from persisted rows."""

    run_id = str(payload.get("run_id") or "").strip()
    expected_scope_id = str(payload.get("expected_scope_id") or "").strip()
    reason = str(payload.get("reason") or "").strip()
    candidate = payload.get("candidate")
    preferences = payload.get("preferences")
    manifest = str(payload.get("manifest") or "").strip()
    expected_context_fingerprint = str(
        payload.get("expected_context_fingerprint") or ""
    ).strip()
    expected_raw_ids = payload.get("expected_raw_listing_ids")
    expected_opportunity_ids = payload.get("expected_opportunity_ids")
    expected_l1_ids = payload.get("expected_l1_ids")
    if (
        not run_id
        or not expected_scope_id
        or not reason
        or not isinstance(candidate, Mapping)
        or not isinstance(preferences, Mapping)
        or not manifest
        or not expected_context_fingerprint
        or not isinstance(expected_raw_ids, list)
        or not isinstance(expected_opportunity_ids, list)
        or not isinstance(expected_l1_ids, Mapping)
    ):
        return _scope_error(
            "INVALID_REQUEST",
            "run_id, expected scope/context, five persisted identities, candidate context, manifest, L1 IDs, and reason are required",
            run_id,
        )
    if len(expected_raw_ids) != 5 or len(expected_opportunity_ids) != 5:
        return _scope_error(
            "INVALID_SCOPE",
            "continuation scope revision is restricted to five unique raw listings and opportunities",
            run_id,
        )
    if len(set(str(item) for item in expected_raw_ids)) != 5 or len(
        set(str(item) for item in expected_opportunity_ids)
    ) != 5:
        return _scope_error(
            "INVALID_SCOPE", "expected raw and opportunity IDs must be unique", run_id
        )

    connection, dependencies = _build_dependencies(
        research=None,
        verification_attempts=None,
        optional_verification_opportunities=None,
    )
    repository = dependencies.assessment_repository
    opportunity_repository = dependencies.opportunity_repository
    try:
        if repository is None or opportunity_repository is None:
            return _scope_error(
                "PERSISTENCE_UNAVAILABLE", "assessment persistence is unavailable", run_id
            )
        reconciliation = repository.get_reconciliation(run_id)
        if reconciliation is None:
            return _scope_error("SCOPE_NOT_FOUND", "no prepared scope exists", run_id)
        metrics = dict(reconciliation.metrics or {})
        if metrics.get("scope_id") != expected_scope_id:
            active = repository.get_active_scope_revision(run_id)
            if active is not None:
                if (
                    active.revision_kind == "CONTINUATION"
                    and active.parent_scope_id == expected_scope_id
                    and active.context_fingerprint == expected_context_fingerprint
                    and list(active.raw_listing_ids) == list(expected_raw_ids)
                    and list(active.opportunity_ids) == list(expected_opportunity_ids)
                ):
                    return _scope_revision_response(
                        run_id=run_id,
                        revision=active,
                        repository=repository,
                        opportunity_repository=opportunity_repository,
                        candidate=candidate,
                        preferences=preferences,
                        manifest=manifest,
                        idempotent_replay=True,
                    )
            return _scope_error(
                "SCOPE_MISMATCH", "expected original scope is not the prepared scope", run_id
            )
        if repository.get_active_scope_revision(run_id) is not None:
            return _scope_error(
                "SCOPE_REVISION_EXISTS",
                "a scope revision already exists and cannot be replaced by a new transition",
                run_id,
            )

        candidate_id = str(metrics.get("candidate_id") or "candidate")
        policy_id = str(metrics.get("policy_id") or "policy")
        context_payload = {
            "candidate": candidate,
            "preferences": preferences,
            "manifest": manifest,
            "l1_rules": payload.get("l1_rules"),
            "candidate_id": candidate_id,
            "policy_id": policy_id,
        }
        context_fingerprint = assessment_context_fingerprint(context_payload)
        if (
            context_fingerprint != metrics.get("context_fingerprint")
            or context_fingerprint != expected_context_fingerprint
        ):
            return _scope_error(
                "SCOPE_MISMATCH", "candidate/context fingerprint does not match prepared scope", run_id
            )
        if len(expected_raw_ids) != int(metrics.get("raw_record_count") or 0):
            return _scope_error("SCOPE_MISMATCH", "raw record count differs from prepared scope", run_id)
        if set(str(item) for item in expected_raw_ids) != set(
            str(item) for item in metrics.get("raw_listing_ids") or []
        ):
            return _scope_error("SCOPE_MISMATCH", "raw IDs differ from prepared scope", run_id)
        if set(str(item) for item in expected_opportunity_ids) != set(
            str(item) for item in metrics.get("opportunity_ids") or []
        ):
            return _scope_error("SCOPE_MISMATCH", "opportunity IDs differ from prepared scope", run_id)

        raw_records = opportunity_repository.get_raw_listings(expected_raw_ids)
        provenance_rows = opportunity_repository.list_source_provenance(expected_raw_ids)
        provenance_by_raw = {
            str(row.get("raw_listing_id") or ""): row for row in provenance_rows
        }
        if set(provenance_by_raw) != set(expected_raw_ids):
            return _scope_error(
                "PROVENANCE_MISMATCH",
                "persisted provenance does not cover the approved raw batch",
                run_id,
            )
        provenance = [provenance_by_raw[raw_id] for raw_id in expected_raw_ids]
        if {str(item.get("raw_listing_id") or "") for item in raw_records} != set(
            str(item) for item in expected_raw_ids
        ):
            return _scope_error("RAW_SCOPE_MISMATCH", "persisted raw rows do not match expected IDs", run_id)
        raw_fingerprint = persisted_scope_fingerprint(raw_records, provenance)
        raw_by_id = {str(item["raw_listing_id"]): item for item in raw_records}
        sources_by_raw: dict[str, list[dict[str, Any]]] = {}
        for source in provenance:
            sources_by_raw.setdefault(str(source.get("raw_listing_id") or ""), []).append(
                dict(source)
            )
        old_provenance = {
            str(item.get("raw_listing_id") or ""): item
            for item in metrics.get("raw_listing_provenance") or []
        }
        linked_opportunities: set[str] = set()
        for raw_id in expected_raw_ids:
            raw = raw_by_id[str(raw_id)]
            linked_id = str(raw.get("linked_opportunity_id") or "")
            sources = sources_by_raw.get(str(raw_id), [])
            primary = [item for item in sources if item.get("is_primary") is True]
            original = old_provenance.get(str(raw_id))
            if (
                raw.get("identity_status") != "linked"
                or not linked_id
                or linked_id not in set(str(item) for item in expected_opportunity_ids)
                or len(primary) != 1
                or len(sources) != 1
                or original is None
                or original.get("identity_status") != "linked"
                or str(original.get("opportunity_id") or "") != linked_id
                or str(original.get("source_posting_id") or "")
                != str(raw.get("source_posting_id") or "")
                or str(original.get("source_id") or "") != str(raw.get("source_id") or "")
                or str(original.get("canonical_url") or "") != str(raw.get("canonical_url") or "")
            ):
                return _scope_error(
                    "PROVENANCE_MISMATCH", f"persisted identity/provenance changed for {raw_id}", run_id
                )
            linked_opportunities.add(linked_id)
        if linked_opportunities != set(str(item) for item in expected_opportunity_ids):
            return _scope_error("IDENTITY_MISMATCH", "persisted opportunity membership changed", run_id)

        l1_rows: list[dict[str, Any]] = []
        for opportunity_id in expected_opportunity_ids:
            opportunity = opportunity_repository.get_opportunity(str(opportunity_id))
            if (
                opportunity is None
                or opportunity.get("identity_status", "confirmed") != "confirmed"
                or bool(opportunity.get("ambiguity_flag", False))
            ):
                return _scope_error(
                    "IDENTITY_MISMATCH", f"opportunity is missing or not confirmed: {opportunity_id}", run_id
                )
            l1 = repository.current_l1(str(opportunity_id), candidate_id, policy_id)
            try:
                expected_l1_id = int(expected_l1_ids[str(opportunity_id)])
            except (KeyError, TypeError, ValueError):
                return _scope_error("L1_MISMATCH", f"expected L1 row ID missing: {opportunity_id}", run_id)
            if (
                l1 is None
                or l1.id != expected_l1_id
                or not l1.is_current
                or l1.candidate_id != candidate_id
                or l1.policy_id != policy_id
                or l1.result != "PASSED"
                or l1.review_required
            ):
                return _scope_error("L1_MISMATCH", f"current L1 row is invalid: {opportunity_id}", run_id)
            l1_rows.append(
                {
                    "l1_id": l1.id,
                    "opportunity_id": l1.opportunity_id,
                    "candidate_id": l1.candidate_id,
                    "policy_id": l1.policy_id,
                    "result": l1.result,
                    "rule_version": l1.rule_version,
                    "evidence": dict(l1.evidence),
                    "is_current": l1.is_current,
                }
            )
            if repository.current_l2(str(opportunity_id), candidate_id, policy_id) is not None:
                return _scope_error("ASSESSMENT_ACTIVITY_EXISTS", "an L2 result already exists", run_id)
            if repository.current_evaluation("PRELIMINARY", str(opportunity_id), candidate_id, policy_id) is not None:
                return _scope_error("ASSESSMENT_ACTIVITY_EXISTS", "a preliminary evaluation already exists", run_id)
            if repository.current_evaluation("FINAL", str(opportunity_id), candidate_id, policy_id) is not None:
                return _scope_error("ASSESSMENT_ACTIVITY_EXISTS", "a final evaluation already exists", run_id)
            if repository.current_assessment_result(str(opportunity_id), candidate_id, policy_id) is not None:
                return _scope_error("ASSESSMENT_ACTIVITY_EXISTS", "a canonical assessment already exists", run_id)
            logical_call_id = f"l2:{opportunity_id}:{policy_id}"
            ledger = dependencies.ledger
            if ledger is None or ledger.attempts_for(run_id, logical_call_id):
                return _scope_error("ASSESSMENT_ACTIVITY_EXISTS", f"an L2 call attempt exists: {opportunity_id}", run_id)

        work_items = repository.list_work_items(run_id)
        l2_items = [item for item in work_items if item.stage == "L2"]
        if (
            len(l2_items) != 5
            or {item.opportunity_id for item in l2_items}
            != set(str(item) for item in expected_opportunity_ids)
            or any(item.status != "PENDING" or item.attempt_count != 0 for item in l2_items)
        ):
            return _scope_error("WORK_STATE_MISMATCH", "all five L2 work items must remain PENDING at attempt zero", run_id)
        raw_ids_by_opportunity: dict[str, list[str]] = {str(item): [] for item in expected_opportunity_ids}
        for raw_id, raw in raw_by_id.items():
            raw_ids_by_opportunity[str(raw["linked_opportunity_id"])].append(raw_id)
        for item in l2_items:
            if set(item.raw_listing_ids) != set(raw_ids_by_opportunity[item.opportunity_id]):
                return _scope_error("WORK_STATE_MISMATCH", f"L2 raw provenance changed: {item.opportunity_id}", run_id)

        # Persist provenance in the canonical scope shape: one row per raw
        # listing carrying the raw identity status and linked opportunity.
        # Source-provenance rows use link_status and are not sufficient for
        # the finalization validator's linked/unresolved classification.
        raw_by_id = {str(item["raw_listing_id"]): item for item in raw_records}
        revision_provenance: list[dict[str, Any]] = []
        for source_row in provenance:
            entry = dict(source_row)
            raw = raw_by_id.get(str(entry.get("raw_listing_id") or ""))
            entry["opportunity_id"] = str(
                (raw or {}).get("linked_opportunity_id") or entry.get("opportunity_id") or ""
            )
            entry["identity_status"] = str(
                (raw or {}).get("identity_status") or entry.get("link_status") or ""
            )
            revision_provenance.append(entry)
        raw_record_fingerprints = {
            str(item["raw_listing_id"]): str(item.get("content_hash") or "")
            for item in raw_records
        }
        created_at = str(metrics.get("scope_created_at") or _utc_timestamp())
        original = AssessmentScopeRevision(
            run_id=run_id,
            revision=0,
            revision_kind="ORIGINAL",
            scope_id=str(metrics["scope_id"]),
            raw_batch_fingerprint=str(metrics["raw_batch_fingerprint"]),
            context_fingerprint=context_fingerprint,
            candidate_id=candidate_id,
            policy_id=policy_id,
            raw_listing_ids=[str(item) for item in metrics.get("raw_listing_ids") or []],
            opportunity_ids=[str(item) for item in metrics.get("opportunity_ids") or []],
            raw_listing_provenance=revision_provenance,
            raw_record_fingerprints=raw_record_fingerprints,
            l1_rows=l1_rows,
            scope_snapshot=dict(metrics),
            reason="immutable snapshot of the original prepared scope",
            created_at=created_at,
        )
        continuation_scope_id = (
            f"{run_id}:continuation:{raw_fingerprint[:16]}:{context_fingerprint[:8]}"
        )
        continuation_snapshot = {
            **dict(metrics),
            "scope_id": continuation_scope_id,
            "raw_batch_fingerprint": raw_fingerprint,
            "raw_fingerprint_algorithm": "jobquest-persisted-raw-scope-v1",
            "context_fingerprint": context_fingerprint,
            "raw_listing_ids": [str(item) for item in expected_raw_ids],
            "opportunity_ids": [str(item) for item in expected_opportunity_ids],
            "raw_listing_provenance": revision_provenance,
            "raw_record_count": len(raw_records),
            "unique_opportunity_count": len(expected_opportunity_ids),
            "candidate_id": candidate_id,
            "policy_id": policy_id,
            "scope_created_at": created_at,
        }
        continuation = AssessmentScopeRevision(
            run_id=run_id,
            revision=1,
            revision_kind="CONTINUATION",
            scope_id=continuation_scope_id,
            parent_scope_id=original.scope_id,
            raw_batch_fingerprint=raw_fingerprint,
            context_fingerprint=context_fingerprint,
            candidate_id=candidate_id,
            policy_id=policy_id,
            raw_listing_ids=[str(item) for item in expected_raw_ids],
            opportunity_ids=[str(item) for item in expected_opportunity_ids],
            raw_listing_provenance=revision_provenance,
            raw_record_fingerprints=raw_record_fingerprints,
            l1_rows=l1_rows,
            scope_snapshot=continuation_snapshot,
            reason=reason,
            created_at=_utc_timestamp(),
        )
        deferred = getattr(repository, "deferred_save", None)
        scope_context: AbstractContextManager[Any] = (
            cast(AbstractContextManager[Any], deferred())
            if callable(deferred)
            else nullcontext()
        )
        with scope_context:
            repository.append_scope_revision(original)
            repository.set_active_scope_revision(run_id, 0, expected_revision=None)
            repository.append_scope_revision(continuation)
            repository.set_active_scope_revision(run_id, 1, expected_revision=0)
        if connection is not None:
            commit(connection)
        return _scope_revision_response(
            run_id=run_id,
            revision=continuation,
            repository=repository,
            opportunity_repository=opportunity_repository,
            candidate=candidate,
            preferences=preferences,
            manifest=manifest,
            idempotent_replay=False,
        )
    except Exception as exc:
        if connection is not None:
            rollback(connection)
        return _scope_error(
            "SCOPE_REVISION_FAILED",
            f"scope revision was not committed: {exc}",
            run_id,
        )
    finally:
        if connection is not None:
            close(connection)


def _l2_submission_map(submissions: Any) -> dict[str, Mapping[str, Any]]:
    if not isinstance(submissions, list) or not submissions:
        raise ValueError("submissions must be a non-empty array")
    mapping: dict[str, Mapping[str, Any]] = {}
    for item in submissions:
        if not isinstance(item, Mapping):
            raise ValueError("each submission must be an object")
        opportunity_id = str(item.get("opportunity_id") or "").strip()
        payload = item.get("l2")
        if not opportunity_id or not isinstance(payload, Mapping):
            raise ValueError(
                "each continuation submission requires opportunity_id and an l2 object"
            )
        if "preliminary" in item or "final" in item:
            raise ValueError(
                "continuation submission accepts L2 only; PRELIMINARY/FINAL "
                "submissions are not part of the continuation path"
            )
        if opportunity_id in mapping:
            raise ValueError(f"duplicate L2 submission for opportunity {opportunity_id}")
        mapping[opportunity_id] = payload
    return mapping


def _l2_signature(result: L2Result) -> dict[str, Any]:
    """Compare L2 results ignoring the database-assigned row id."""

    data = result.to_dict()
    data["id"] = None
    data["is_current"] = True
    # PostgreSQL stores empty optional strings as NULL; normalise so a
    # freshly validated result compares equal to its persisted row.
    for key in (
        "exclusion_rule_id",
        "input_hash",
        "model",
        "output_hash",
        "processing_reason",
        "prompt_version",
    ):
        if data.get(key) is None:
            data[key] = ""
    return data


def _decision_signature(decision: ScreeningDecision) -> dict[str, Any]:
    """Compare decisions without depending on integer/string id storage."""

    data = decision.to_dict()
    return {
        **data,
        "id": None,
        "is_current": True,
        "l1_id": None if data.get("l1_id") is None else str(data.get("l1_id")),
        "l2_id": None if data.get("l2_id") is None else str(data.get("l2_id")),
    }


def _continuation_l1_rows(
    repository: Any,
    revision: AssessmentScopeRevision,
    candidate_id: str,
    policy_id: str,
) -> dict[str, L1Result]:
    """Re-verify every persisted L1 row against the approved revision."""

    rows: dict[str, L1Result] = {}
    for row in revision.l1_rows:
        opportunity_id = str(row.get("opportunity_id") or "").strip()
        raw_l1_id = row.get("l1_id")
        assert raw_l1_id is not None
        try:
            expected_id = int(cast(int, raw_l1_id))
        except (TypeError, ValueError) as exc:
            raise AssessmentRepositoryError(
                f"revision L1 row has an invalid id for {opportunity_id}"
            ) from exc
        current = repository.current_l1(opportunity_id, candidate_id, policy_id)
        if current is None:
            raise AssessmentRepositoryError(
                f"L1 is missing for {opportunity_id} in the approved continuation"
            )
        if current.id != expected_id:
            raise AssessmentRepositoryError(
                f"L1 row id changed for {opportunity_id}: "
                f"expected {expected_id}, found {current.id}"
            )
        if (
            current.result != str(row.get("result"))
            or current.rule_version != str(row.get("rule_version") or "")
            or dict(current.evidence) != dict(row.get("evidence") or {})
        ):
            raise AssessmentRepositoryError(
                f"L1 evidence or rule version changed for {opportunity_id}; "
                "continuation is refused"
            )
        rows[opportunity_id] = current
    return rows


def _continuation_reconciliation(
    repository: Any,
    reconciliation: RunReconciliation,
    revision: AssessmentScopeRevision,
    metrics: Mapping[str, Any],
    terminal_outcomes: Mapping[str, int],
    terminal_count: int,
    pending_count: int,
) -> None:
    """Refresh the run reconciliation in place without changing scope history."""

    work_items = repository.list_work_items(reconciliation.run_id)
    counts = _work_item_counts(work_items)
    updated_metrics = dict(metrics)
    updated_metrics.update(
        {
            "scope_id": revision.scope_id,
            "scope_revision": revision.revision,
            "scope_revision_kind": revision.revision_kind,
            "scope_revision_parent": revision.parent_scope_id,
            "raw_batch_fingerprint": revision.raw_batch_fingerprint,
            "context_fingerprint": revision.context_fingerprint,
            "raw_record_count": len(revision.raw_listing_ids),
            "unique_opportunity_count": len(revision.opportunity_ids),
            "terminal_assessment_count": terminal_count,
            "newly_assessed_count": terminal_count,
            "remaining_assessment_count": pending_count,
            "protected_assessment_count": 0,
            "protected_opportunity_ids": [],
            "newly_assessed_opportunity_ids": sorted(
                opportunity_id
                for opportunity_id, outcome in terminal_outcomes.items()
                if outcome
            ),
            "terminal_outcomes": dict(terminal_outcomes),
            "work_item_counts": counts,
            "status": "ReadyToFinalize" if pending_count == 0 else "IN_PROGRESS",
            "pipeline_status": "Partial" if pending_count else "Completed",
        }
    )
    reconciliation.newly_assessed_count = terminal_count
    reconciliation.terminal_assessed_count = terminal_count
    reconciliation.pending_count = pending_count
    reconciliation.status = "IN_PROGRESS"
    reconciliation.metrics = updated_metrics
    repository.record_reconciliation(reconciliation)


def submit_continuation_assessment(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Submit L2 assessments against an approved five-opportunity revision.

    This path deliberately bypasses ``run_pipeline``: it never upserts raw
    listings, never resolves identities and never evaluates L1.  It reuses the
    persisted raw records, opportunity identities and L1 rows captured in the
    active continuation scope revision.
    """

    run_id = str(payload.get("run_id") or "").strip()
    expected_scope_id = str(payload.get("expected_scope_id") or "").strip()
    expected_context_fingerprint = str(
        payload.get("expected_context_fingerprint") or ""
    ).strip()
    expected_raw_ids = payload.get("expected_raw_listing_ids")
    expected_opportunity_ids = payload.get("expected_opportunity_ids")
    expected_l1_ids = payload.get("expected_l1_ids")
    candidate = payload.get("candidate")
    preferences = payload.get("preferences")
    manifest = str(payload.get("manifest") or "").strip()
    submissions = payload.get("submissions")

    invalid = []
    if not run_id:
        invalid.append("run_id")
    if not expected_scope_id:
        invalid.append("expected_scope_id")
    if not expected_context_fingerprint:
        invalid.append("expected_context_fingerprint")
    if not isinstance(expected_raw_ids, list) or len(expected_raw_ids) != 5:
        invalid.append("expected_raw_listing_ids (exactly five)")
    if not isinstance(expected_opportunity_ids, list) or len(expected_opportunity_ids) != 5:
        invalid.append("expected_opportunity_ids (exactly five)")
    if not isinstance(expected_l1_ids, Mapping) or len(expected_l1_ids) != 5:
        invalid.append("expected_l1_ids (exactly five)")
    if not isinstance(candidate, Mapping) or not isinstance(preferences, Mapping):
        invalid.append("candidate/preferences")
    if not manifest:
        invalid.append("manifest")
    if not isinstance(submissions, list) or not submissions:
        invalid.append("submissions")
    if invalid:
        return _scope_error(
            "INVALID_REQUEST",
            "missing or malformed continuation submission fields: " + ", ".join(invalid),
            run_id,
        )

    assert isinstance(expected_raw_ids, list)
    assert isinstance(expected_opportunity_ids, list)
    expected_raw_ids = [str(item) for item in expected_raw_ids]
    expected_opportunity_ids = [str(item) for item in expected_opportunity_ids]
    if (
        len(set(expected_raw_ids)) != 5
        or len(set(expected_opportunity_ids)) != 5
        or set(expected_raw_ids) != set(expected_raw_ids)
    ):
        return _scope_error(
            "INVALID_SCOPE", "expected raw listing IDs must be five unique IDs", run_id
        )
    if len(set(expected_opportunity_ids)) != 5:
        return _scope_error(
            "INVALID_SCOPE", "expected opportunity IDs must be five unique IDs", run_id
        )
    try:
        l2_payloads = _l2_submission_map(submissions)
    except ValueError as exc:
        return _scope_error("INVALID_REQUEST", str(exc), run_id)
    if set(l2_payloads) != set(expected_opportunity_ids):
        return _scope_error(
            "SUBMISSION_OUTSIDE_SCOPE",
            "submissions must cover exactly the five approved opportunities",
            run_id,
        )

    connection, dependencies = _build_dependencies(
        research=None,
        verification_attempts=None,
        optional_verification_opportunities=None,
    )
    try:
        repository = dependencies.assessment_repository
        opportunity_repository = dependencies.opportunity_repository
        if repository is None or opportunity_repository is None:
            return _scope_error(
                "PERSISTENCE_UNAVAILABLE",
                "assessment or opportunity persistence is unavailable",
                run_id,
            )

        reconciliation = repository.get_reconciliation(run_id)
        if reconciliation is None:
            return _scope_error("SCOPE_NOT_FOUND", "no prepared scope exists for this run", run_id)
        metrics = _effective_scope_metrics(repository, reconciliation)
        history = repository.list_scope_revisions(run_id)
        if len(history) != 2:
            return _scope_error(
                "SCOPE_REVISION_NOT_APPROVED",
                "continuation requires exactly one original and one continuation revision",
                run_id,
            )
        original, continuation = history[0], history[1]
        # The caller must name the original prepared scope, never the
        # continuation scope id, and the active head must be that revision 1.
        if original.scope_id != expected_scope_id:
            return _scope_error(
                "SCOPE_MISMATCH",
                "expected_scope_id is not the prepared original scope",
                run_id,
            )
        if (
            original.revision != 0
            or original.revision_kind != "ORIGINAL"
            or continuation.revision != 1
            or continuation.revision_kind != "CONTINUATION"
        ):
            return _scope_error(
                "SCOPE_REVISION_NOT_APPROVED",
                "scope revision chain is not the approved original/continuation pair",
                run_id,
            )
        if continuation.parent_scope_id != original.scope_id:
            return _scope_error(
                "SCOPE_MISMATCH",
                "continuation revision parent does not match the original scope",
                run_id,
            )
        active = repository.get_active_scope_revision(run_id)
        if active is None or active.scope_id != continuation.scope_id:
            return _scope_error(
                "SCOPE_REVISION_NOT_APPROVED",
                "the approved continuation revision is not the active revision",
                run_id,
            )

        if (
            continuation.context_fingerprint != expected_context_fingerprint
            or continuation.context_fingerprint != metrics.get("context_fingerprint")
        ):
            return _scope_error(
                "SCOPE_MISMATCH",
                "candidate/context fingerprint does not match the approved revision",
                run_id,
            )
        if list(continuation.raw_listing_ids) != expected_raw_ids or list(
            continuation.opportunity_ids
        ) != expected_opportunity_ids:
            return _scope_error(
                "SCOPE_MISMATCH",
                "revision identities do not match the approved five-opportunity scope",
                run_id,
            )

        expected_l1_by_opportunity: dict[str, int] = {}
        for opportunity_id in expected_opportunity_ids:
            try:
                expected_l1_by_opportunity[opportunity_id] = int(
                    expected_l1_ids[opportunity_id]  # type: ignore[index]
                )
            except (KeyError, TypeError, ValueError):
                return _scope_error(
                    "L1_MISMATCH",
                    f"expected L1 row id missing or invalid: {opportunity_id}",
                    run_id,
                )
        revision_l1_ids: dict[str, int] = {}
        for row in continuation.l1_rows:
            row_l1_id = row.get("l1_id")
            assert row_l1_id is not None
            revision_l1_ids[str(row.get("opportunity_id"))] = int(
                cast(int, row_l1_id)
            )
        if revision_l1_ids != expected_l1_by_opportunity:
            return _scope_error(
                "L1_MISMATCH",
                "expected L1 row IDs do not match the approved revision",
                run_id,
            )

        # Re-read the authoritative persisted rows.  Any change to raw,
        # provenance or L1 content fails closed before any write.
        raw_records = opportunity_repository.get_raw_listings(expected_raw_ids)
        provenance_rows = opportunity_repository.list_source_provenance(expected_raw_ids)
        provenance_by_raw = {
            str(row.get("raw_listing_id") or ""): row for row in provenance_rows
        }
        if set(provenance_by_raw) != set(expected_raw_ids):
            return _scope_error(
                "PROVENANCE_MISMATCH",
                "persisted provenance does not cover the approved raw batch",
                run_id,
            )
        provenance = [provenance_by_raw[raw_id] for raw_id in expected_raw_ids]
        if len(raw_records) != 5 or {
            str(item.get("raw_listing_id") or "") for item in raw_records
        } != set(expected_raw_ids):
            return _scope_error(
                "RAW_SCOPE_MISMATCH",
                "persisted raw listings no longer cover the approved five IDs",
                run_id,
            )
        persisted_fingerprint = persisted_scope_fingerprint(raw_records, provenance)
        if persisted_fingerprint != continuation.raw_batch_fingerprint:
            return _scope_error(
                "SCOPE_MISMATCH",
                "persisted raw/provenance content no longer matches the approved revision",
                run_id,
            )
        raw_by_id = {str(item["raw_listing_id"]): item for item in raw_records}
        for raw_id, expected_hash in continuation.raw_record_fingerprints.items():
            if str(raw_by_id.get(str(raw_id), {}).get("content_hash") or "") != str(
                expected_hash or ""
            ):
                return _scope_error(
                    "RAW_SCOPE_MISMATCH",
                    f"persisted raw content changed for {raw_id}",
                    run_id,
                )
        l1_rows = _continuation_l1_rows(
            repository, continuation, continuation.candidate_id, continuation.policy_id
        )
        if set(l1_rows) != set(expected_opportunity_ids):
            return _scope_error(
                "L1_MISMATCH",
                "approved revision does not cover exactly the five opportunities",
                run_id,
            )

        # Apply the existing L2 validator against the existing L1 rows.  No L1
        # evaluation is performed here.
        validated: dict[str, L2Result] = {}
        for opportunity_id in expected_opportunity_ids:
            try:
                validated[opportunity_id] = validate_l2_payload(
                    l2_payloads[opportunity_id], l1_rows[opportunity_id]
                )
            except (ScreeningError, ValueError) as exc:
                return _scope_error(
                    "INVALID_OUTPUT",
                    f"L2 submission rejected for {opportunity_id}: {exc}",
                    run_id,
                )

        candidate_id = continuation.candidate_id
        policy_id = continuation.policy_id
        existing_l2 = {
            opportunity_id: repository.current_l2(
                opportunity_id, candidate_id, policy_id
            )
            for opportunity_id in expected_opportunity_ids
        }
        existing_decisions = {
            opportunity_id: repository.current_decision(
                opportunity_id, candidate_id, policy_id
            )
            for opportunity_id in expected_opportunity_ids
        }
        # Derive against the effective L2 (persisted when replaying, otherwise
        # the submitted L2) so decision comparisons use the same L2 id.
        derived_decisions: dict[str, ScreeningDecision] = {}
        for opportunity_id in expected_opportunity_ids:
            existing_for_opportunity = existing_l2[opportunity_id]
            effective_l2 = (
                existing_for_opportunity
                if existing_for_opportunity is not None
                else validated[opportunity_id]
            )
            assert effective_l2 is not None
            derived_decisions[opportunity_id] = derive_final_decision(
                l1_rows[opportunity_id],
                effective_l2,
                l1_id=str(l1_rows[opportunity_id].id or ""),
                l2_id=str(effective_l2.id or ""),
            )
        existing_evaluations = {
            opportunity_id: repository.current_evaluation(
                "FINAL", opportunity_id, candidate_id, policy_id
            )
            for opportunity_id in expected_opportunity_ids
        }
        for opportunity_id in expected_opportunity_ids:
            if existing_evaluations[opportunity_id] is not None:
                return _scope_error(
                    "ASSESSMENT_ACTIVITY_EXISTS",
                    f"a detailed FINAL already exists for {opportunity_id}",
                    run_id,
                )
            current = repository.current_assessment_result(
                opportunity_id, candidate_id, policy_id
            )
            current_l2 = existing_l2[opportunity_id]
            validated_l2 = validated[opportunity_id]
            existing_decision = existing_decisions[opportunity_id]
            if current is not None and is_terminal_assessment_result(current):
                if current_l2 is None or (
                    _l2_signature(current_l2) != _l2_signature(validated_l2)
                ):
                    return _scope_error(
                        "ASSESSMENT_ACTIVITY_EXISTS",
                        f"a terminal canonical result exists without matching L2 for {opportunity_id}",
                        run_id,
                    )
            if existing_decision is not None:
                # prepare leaves a NOT_EVALUATED placeholder before L2 exists;
                # that is superseded by the continuation decision.  Any other
                # existing decision must already match this exact L2.
                if not (
                    existing_decision.final_outcome == "NOT_EVALUATED"
                    and current_l2 is None
                ):
                    if _decision_signature(existing_decision) != _decision_signature(
                        derived_decisions[opportunity_id]
                    ):
                        return _scope_error(
                            "ASSESSMENT_ACTIVITY_EXISTS",
                            f"a screening decision already exists for {opportunity_id}",
                            run_id,
                        )

        work_items = repository.list_work_items(run_id)
        l2_items = {
            item.opportunity_id: item
            for item in work_items
            if item.stage == "L2"
        }
        other_required = [
            item
            for item in work_items
            if item.stage != "L2" and _required_status(item)
        ]
        if len(work_items) != 5 or set(l2_items) != set(expected_opportunity_ids):
            return _scope_error(
                "WORK_STATE_MISMATCH",
                "continuation requires exactly five L2 work items for the five opportunities",
                run_id,
            )
        if other_required:
            return _scope_error(
                "WORK_STATE_MISMATCH",
                "non-L2 work items are still required before continuation submission",
                run_id,
            )
        replay_eligible = True
        for opportunity_id in expected_opportunity_ids:
            item = l2_items[opportunity_id]
            current_l2 = existing_l2[opportunity_id]
            validated_l2 = validated[opportunity_id]
            existing_decision = existing_decisions[opportunity_id]
            if item.status == "ASSESSED":
                decision_matches = (
                    existing_decision is None
                    or _decision_signature(existing_decision)
                    == _decision_signature(derived_decisions[opportunity_id])
                )
                if (
                    current_l2 is None
                    or _l2_signature(current_l2) != _l2_signature(validated_l2)
                    or not decision_matches
                ):
                    replay_eligible = False
                    break
            elif item.status == "PENDING" and item.attempt_count == 0:
                if current_l2 is not None:
                    replay_eligible = False
                    break
                if (
                    existing_decision is not None
                    and existing_decision.final_outcome != "NOT_EVALUATED"
                ):
                    replay_eligible = False
                    break
            else:
                replay_eligible = False
                break
        if not replay_eligible:
            return _scope_error(
                "WORK_STATE_MISMATCH",
                "L2 work items are not all pending at attempt zero or matching existing results",
                run_id,
            )
        all_replayed = all(
            existing_l2[opportunity_id] is not None
            for opportunity_id in expected_opportunity_ids
        )

        before_raw_fingerprint = persisted_scope_fingerprint(
            opportunity_repository.get_raw_listings(expected_raw_ids),
            opportunity_repository.list_source_provenance(expected_raw_ids),
        )
        before_l1_ids = {
            opportunity_id: l1_rows[opportunity_id].id
            for opportunity_id in expected_opportunity_ids
        }
        try:
            written: list[str] = []
            for opportunity_id in expected_opportunity_ids:
                if existing_l2[opportunity_id] is not None:
                    continue
                l2 = validated[opportunity_id]
                repository.record_l2(l2)
                written.append(opportunity_id)
                repository.record_decision(
                    derive_final_decision(
                        l1_rows[opportunity_id],
                        l2,
                        l1_id=str(l1_rows[opportunity_id].id or ""),
                        l2_id=str(l2.id or ""),
                    )
                )
                canonical = _canonical_l2_result(
                    opportunity_id=opportunity_id,
                    candidate_id=candidate_id,
                    policy_id=policy_id,
                    l2=l2,
                )
                current = repository.current_assessment_result(
                    opportunity_id, candidate_id, policy_id
                )
                if canonical is not None and not is_terminal_assessment_result(current):
                    repository.record_assessment_result(canonical)
                item = l2_items[opportunity_id]
                repository.record_work_item(
                    AssessmentWorkItem(
                        run_id=run_id,
                        opportunity_id=opportunity_id,
                        stage="L2",
                        status="ASSESSED",
                        attempt_count=item.attempt_count + 1,
                        completed_at=_utc_timestamp(),
                        raw_listing_ids=list(item.raw_listing_ids),
                    )
                )

            terminal_outcomes = {"SUITABLE": 0, "NOT_SUITABLE": 0, "INSUFFICIENT_INFORMATION": 0}
            terminal_ids: list[str] = []
            for opportunity_id in expected_opportunity_ids:
                current = repository.current_assessment_result(
                    opportunity_id, candidate_id, policy_id
                )
                if current is not None and is_terminal_assessment_result(current):
                    terminal_ids.append(opportunity_id)
                    outcome = str(current.assessment_outcome)
                    if outcome not in terminal_outcomes:
                        raise AssessmentRepositoryError(
                            f"invalid terminal outcome for {opportunity_id}"
                        )
                    terminal_outcomes[outcome] += 1
            terminal_count = len(terminal_ids)
            pending_count = 5 - terminal_count
            _continuation_reconciliation(
                repository,
                reconciliation,
                continuation,
                metrics,
                terminal_outcomes,
                terminal_count,
                pending_count,
            )
            if connection is not None:
                commit(connection)

            # Post-commit readback: raw and L1 must be byte-identical to the
            # pre-submission snapshot, and the scope revision must be intact.
            if connection is not None:
                after_raw_fingerprint = persisted_scope_fingerprint(
                    opportunity_repository.get_raw_listings(expected_raw_ids),
                    opportunity_repository.list_source_provenance(expected_raw_ids),
                )
                after_l1_ids: dict[str, int] = {}
                for opportunity_id in expected_opportunity_ids:
                    current_l1 = repository.current_l1(
                        opportunity_id, candidate_id, policy_id
                    )
                    assert current_l1 is not None and current_l1.id is not None
                    after_l1_ids[opportunity_id] = int(current_l1.id)
                if after_raw_fingerprint != before_raw_fingerprint:
                    raise AssessmentRepositoryError("raw listings changed during continuation")
                if after_l1_ids != before_l1_ids:
                    raise AssessmentRepositoryError("L1 rows changed during continuation")
                active_after = repository.get_active_scope_revision(run_id)
                if active_after is None or active_after.scope_id != continuation.scope_id:
                    raise AssessmentRepositoryError("scope revision head changed during continuation")
                readback_reconciliation = repository.get_reconciliation(run_id)
                if readback_reconciliation is None:
                    raise AssessmentRepositoryError("reconciliation disappeared after continuation")
                readback_metrics = _effective_scope_metrics(
                    repository, readback_reconciliation
                )
                if readback_metrics.get("scope_revision") != 1:
                    raise AssessmentRepositoryError(
                        "continuation revision did not survive persistence"
                    )
                if readback_metrics.get("terminal_assessment_count") != terminal_count:
                    raise AssessmentRepositoryError(
                        "terminal count did not survive persistence"
                    )

            stored_items = repository.list_work_items(run_id)
            counts = _work_item_counts(stored_items)
            status = "ReadyToFinalize" if pending_count == 0 else "Partial"
            return {
                "ok": True,
                "operation": "assessment.submit_continuation",
                "run_id": run_id,
                "status": status,
                "scope": {
                    "scope_id": continuation.scope_id,
                    "revision": continuation.revision,
                    "revision_kind": continuation.revision_kind,
                    "parent_scope_id": continuation.parent_scope_id,
                    "raw_batch_fingerprint": continuation.raw_batch_fingerprint,
                    "context_fingerprint": continuation.context_fingerprint,
                    "raw_record_count": len(continuation.raw_listing_ids),
                    "unique_opportunity_count": len(continuation.opportunity_ids),
                },
                "scope_history": [item.to_dict() for item in history],
                "work_items": [
                    item.to_dict()
                    for item in repository.list_work_items(run_id)
                ],
                "counts": {
                    **counts,
                    "terminal_assessments": terminal_count,
                    "remaining_assessments": pending_count,
                    "declared_unique_count": int(reconciliation.declared_unique_count),
                    "protected_assessments": 0,
                    "newly_assessed": terminal_count,
                },
                "required_submission_ids": [],
                "idempotent_replay": all_replayed,
                "l1_reused": 5,
                "raw_records_reused": 5,
                "written_l2": written,
                "replayed_l2": [
                    opportunity_id
                    for opportunity_id in expected_opportunity_ids
                    if opportunity_id not in written
                ],
                "next_action": "finalize_or_report" if pending_count == 0 else "submit",
            }
        except Exception as exc:
            if connection is not None:
                rollback(connection)
            return _scope_error(
                "CONTINUATION_FAILED",
                f"continuation submission was not committed: {exc}",
                run_id,
            )
    finally:
        if connection is not None:
            close(connection)


def _scope_revision_response(
    *,
    run_id: str,
    revision: AssessmentScopeRevision,
    repository: Any,
    opportunity_repository: Any,
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
    manifest: str,
    idempotent_replay: bool,
) -> dict[str, Any]:
    resume_evidence = discovery_resume_context(candidate)
    raw_ids_by_opportunity: dict[str, list[str]] = {
        str(opportunity_id): [] for opportunity_id in revision.opportunity_ids
    }
    for raw in revision.raw_listing_provenance:
        raw_ids_by_opportunity.setdefault(str(raw["opportunity_id"]), []).append(
            str(raw["raw_listing_id"])
        )
    items: list[dict[str, Any]] = []
    l1_by_opportunity = {
        str(item["opportunity_id"]): item for item in revision.l1_rows
    }
    for opportunity_id in revision.opportunity_ids:
        work = repository.get_work_item(run_id, opportunity_id, "L2")
        if work is None or work.status != "PENDING" or work.attempt_count != 0:
            return _scope_error(
                "WORK_STATE_MISMATCH", f"L2 work item is not pending: {opportunity_id}", run_id
            )
        opportunity = opportunity_repository.get_opportunity(opportunity_id)
        l1 = l1_by_opportunity.get(opportunity_id)
        if opportunity is None or l1 is None:
            return _scope_error(
                "SCOPE_REVISION_CORRUPT", f"persisted opportunity/L1 snapshot missing: {opportunity_id}", run_id
            )
        items.append(
            _work_item(
                opportunity_id=opportunity_id,
                stage="L2",
                prompt=build_l2_prompt(
                    manifest=manifest,
                    candidate=candidate,
                    preferences=preferences,
                    opportunity=opportunity,
                    l1=L1Result(
                        id=int(l1["l1_id"]),
                        opportunity_id=opportunity_id,
                        candidate_id=revision.candidate_id,
                        policy_id=revision.policy_id,
                        result=str(l1["result"]),
                        rule_version=str(l1.get("rule_version") or "1"),
                        evidence=dict(l1.get("evidence") or {}),
                    ),
                    resume_evidence=resume_evidence,
                ),
                logical_call_id=f"l2:{opportunity_id}:{revision.policy_id}",
                raw_listing_ids=raw_ids_by_opportunity.get(opportunity_id, []),
            )
        )
    counts = _work_item_counts(repository.list_work_items(run_id))
    return {
        "ok": True,
        "operation": "assessment.scope.reconcile",
        "run_id": run_id,
        "status": "Partial",
        "scope": {
            "scope_id": revision.scope_id,
            "revision": revision.revision,
            "revision_kind": revision.revision_kind,
            "parent_scope_id": revision.parent_scope_id,
            "raw_batch_fingerprint": revision.raw_batch_fingerprint,
            "context_fingerprint": revision.context_fingerprint,
            "raw_fingerprint_algorithm": revision.scope_snapshot.get(
                "raw_fingerprint_algorithm", "original-caller-payload"
            ),
            "raw_record_count": len(revision.raw_listing_ids),
            "raw_listing_ids": list(revision.raw_listing_ids),
            "opportunity_ids": list(revision.opportunity_ids),
        },
        "scope_history": [item.to_dict() for item in repository.list_scope_revisions(run_id)],
        "work_items": items,
        "counts": counts,
        "required_submission_ids": [item["logical_call_id"] for item in items],
        "reconciliation_status": "IN_PROGRESS",
        "idempotent_replay": idempotent_replay,
        "l1_reused": len(revision.l1_rows),
        "raw_records_reused": len(revision.raw_listing_ids),
    }


def assessment_status(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Read durable scope, work-item, and canonical-result status without writes."""

    run_id = str(payload.get("run_id") or "").strip()
    if not run_id:
        return {
            "ok": False,
            "error": {"code": "INVALID_REQUEST", "message": "run_id is required"},
        }
    connection, dependencies = _build_dependencies(
        research=None,
        verification_attempts=None,
        optional_verification_opportunities=None,
    )
    try:
        repository = dependencies.assessment_repository
        if repository is None:
            return _scope_error(
                "PERSISTENCE_UNAVAILABLE",
                "assessment repository is unavailable",
                run_id,
            )
        reconciliation = repository.get_reconciliation(run_id)
        if reconciliation is None:
            return _scope_error(
                "SCOPE_NOT_FOUND",
                "no prepared assessment scope exists for this run_id",
                run_id,
            )
        metrics = _effective_scope_metrics(repository, reconciliation)
        requested_scope_id = payload.get("scope_id")
        if requested_scope_id is not None and requested_scope_id != metrics.get("scope_id"):
            return _scope_error(
                "SCOPE_MISMATCH",
                "scope_id does not match the persisted assessment scope",
                run_id,
            )
        items = repository.list_work_items(run_id)
        counts = _work_item_counts(items)
        opportunity_ids = [
            str(item) for item in metrics.get("opportunity_ids") or []
        ]
        candidate_id = str(metrics.get("candidate_id") or "candidate")
        policy_id = str(metrics.get("policy_id") or "policy")
        result_by_id = {
            opportunity_id: repository.current_assessment_result(
                opportunity_id, candidate_id, policy_id
            )
            for opportunity_id in opportunity_ids
        }
        terminal_results = {
            opportunity_id: result
            for opportunity_id, result in result_by_id.items()
            if result is not None and is_terminal_assessment_result(result)
        }
        terminal_ids = list(terminal_results)
        protections = {
            item.opportunity_id: item
            for item in repository.list_protections(run_id)
        }
        protected_ids = [
            opportunity_id
            for opportunity_id in terminal_ids
            if protections.get(opportunity_id) is not None
            and protections[opportunity_id].assessment_id
            == terminal_results[opportunity_id].assessment_id
        ]
        remaining_scope_ids = set(opportunity_ids) - set(terminal_ids)
        provisional_ids = {
            str(item)
            for item in (metrics.get("provisional_opportunity_ids") or [])
        }
        # Unresolved identity work items are the durable record of the same
        # cases. Include their IDs as a fallback so a stale metrics snapshot
        # cannot hide an unresolved identity from the detailed list.
        unresolved_identity_ids = {
            item.opportunity_id
            for item in items
            if item.stage == "IDENTITY_RECONCILIATION"
            and item.status == "UNRESOLVED_IDENTITY"
        }
        # An unresolved provisional identity is a real remaining assessment
        # even when it is not a scoped opportunity. Keep it visible in the ID
        # list and count it once, not once per scope opportunity or per work
        # item.
        remaining_assessment_ids = sorted(
            (remaining_scope_ids | provisional_ids | unresolved_identity_ids)
            - set(terminal_ids)
        )
        remaining_assessments = len(remaining_assessment_ids)
        invalid_count = int(metrics.get("invalid_raw_listing_count") or 0)
        ready = (
            counts["remaining_work_items"] == 0
            and remaining_assessments == 0
            and not invalid_count
            and not reconciliation.failed_count
            and not reconciliation.blocked_count
            and not reconciliation.unresolved_identity_count
            and not reconciliation.duplicate_nonjob_invalid_count
        )
        outcome_counts = {"SUITABLE": 0, "NOT_SUITABLE": 0, "INSUFFICIENT_INFORMATION": 0}
        for opportunity_id in terminal_ids:
            outcome = terminal_results[opportunity_id].assessment_outcome
            if outcome in outcome_counts:
                outcome_counts[outcome] += 1
        completion_ledger = repository.get_completion_ledger(run_id)
        checkpoint_reader = getattr(
            dependencies.run_checkpoint_repository, "get", None
        )
        completion_checkpoint = (
            checkpoint_reader(run_id) if callable(checkpoint_reader) else None
        )
        completion_authorized = (
            completion_ledger is not None
            and completion_ledger.status == "COMPLETE"
            and isinstance(completion_checkpoint, Mapping)
            and completion_checkpoint.get("status") == "Completed"
            and completion_checkpoint.get("completion_ledger") == run_id
        )
        if protected_ids:
            # Historical protections are original canonicals; the remaining
            # terminal canonicals are newly reconciled for this status view.
            preserved_ids = set(protected_ids)
            newly_reconciled_ids = set(terminal_ids) - preserved_ids
        else:
            preserved_ids, newly_reconciled_ids = _canonical_reconciliation_ids(
                reconciliation=reconciliation,
                current_results=terminal_results,
                pre_reconciliation_ids=None,
                ledger_was_complete=completion_authorized,
            )
        return {
            "ok": True,
            "run_id": run_id,
            "status": (
                "Completed" if completion_authorized
                else "ReadyToFinalize" if ready else "Partial"
            ),
            "assessment_status": (
                "Completed" if completion_authorized
                else "ReadyToFinalize" if ready else "Partial"
            ),
            "pipeline_status": metrics.get("pipeline_status", "Partial"),
            "scope": {
                "scope_id": metrics.get("scope_id"),
                "raw_batch_fingerprint": metrics.get("raw_batch_fingerprint"),
                "raw_record_count": metrics.get("raw_record_count", 0),
                "raw_listing_ids": metrics.get("raw_listing_ids", []),
                "opportunity_ids": opportunity_ids,
                "unique_opportunity_count": metrics.get(
                    "unique_opportunity_count", len(opportunity_ids)
                ),
                "unresolved_identity_count": metrics.get(
                    "unresolved_identity_count", 0
                ),
                "duplicate_raw_listing_count": metrics.get(
                    "duplicate_raw_listing_count", 0
                ),
                "scope_revision": metrics.get("scope_revision", 0),
                "raw_fingerprint_algorithm": metrics.get(
                    "raw_fingerprint_algorithm", "original-caller-payload"
                ),
            },
            "scope_history": [
                item.to_dict() for item in repository.list_scope_revisions(run_id)
            ],
            "counts": {
                **counts,
                "terminal_assessments": len(terminal_ids),
                "terminal_outcomes": outcome_counts,
                "remaining_assessments": remaining_assessments,
                "remaining_assessment_opportunity_ids": remaining_assessment_ids,
                "declared_unique_count": reconciliation.declared_unique_count,
                "preserved_assessments": len(preserved_ids),
                "newly_assessed": len(newly_reconciled_ids),
                "protected_assessments": len(protected_ids),
                "preserved_opportunity_ids": sorted(preserved_ids),
                "newly_assessed_opportunity_ids": sorted(newly_reconciled_ids),
                "invalid_raw_listing_count": invalid_count,
            },
            "dimensions": (
                completion_ledger.dimensions
                if completion_authorized and completion_ledger is not None
                else {"assessment": "READY_TO_FINALIZE" if ready else "IN_PROGRESS"}
            ),
            "work_items": [item.to_dict() for item in items],
            "required_submission_ids": [
                f"{item.stage.lower()}:{item.opportunity_id}"
                for item in items
                if _required_status(item)
            ],
            "reconciliation_status": reconciliation.status,
            "checklist_failures": [],
        }
    finally:
        if connection is not None:
            close(connection)


def protect_historical_assessments(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Protect explicitly declared, valid results assessed before this scope."""

    run_id = str(payload.get("run_id") or "").strip()
    selections = payload.get("assessments")
    if not run_id or not isinstance(selections, list) or not selections:
        return {
            "ok": False,
            "error": {
                "code": "INVALID_REQUEST",
                "message": "run_id and a non-empty assessments array are required",
            },
        }
    connection, dependencies = _build_dependencies(
        research=None,
        verification_attempts=None,
        optional_verification_opportunities=None,
    )
    try:
        repository = dependencies.assessment_repository
        if repository is None:
            return _scope_error("PERSISTENCE_UNAVAILABLE", "assessment repository is unavailable", run_id)
        reconciliation = repository.get_reconciliation(run_id)
        if reconciliation is None:
            return _scope_error("SCOPE_NOT_FOUND", "no prepared assessment scope exists for this run_id", run_id)
        metrics = _effective_scope_metrics(repository, reconciliation)
        scope_ids = set(str(item) for item in metrics.get("opportunity_ids") or [])
        candidate_id = str(metrics.get("candidate_id") or "candidate")
        policy_id = str(metrics.get("policy_id") or "policy")
        try:
            scope_created_at = datetime.fromisoformat(str(metrics["scope_created_at"]))
        except (KeyError, TypeError, ValueError):
            return _scope_error("INVALID_SCOPE", "scope creation timestamp is unavailable", run_id)
        existing = {item.opportunity_id: item for item in repository.list_protections(run_id)}
        for index, selection in enumerate(selections):
            if not isinstance(selection, Mapping):
                return _scope_error("INVALID_PROTECTION", f"assessment selection {index} must be an object", run_id)
            opportunity_id = str(selection.get("opportunity_id") or "")
            reason = str(selection.get("reason") or "").strip()
            assessment_id_value = selection.get("assessment_id")
            if assessment_id_value is None:
                return _scope_error("INVALID_PROTECTION", f"assessment selection {index} requires an assessment_id", run_id)
            try:
                assessment_id = int(str(assessment_id_value))
            except (TypeError, ValueError):
                return _scope_error("INVALID_PROTECTION", f"assessment selection {index} requires an assessment_id", run_id)
            if opportunity_id not in scope_ids or not reason:
                return _scope_error("INVALID_PROTECTION", f"assessment selection {index} is outside scope or has no reason", run_id)
            result = repository.current_assessment_result(opportunity_id, candidate_id, policy_id)
            if (
                result is None
                or result.assessment_id != assessment_id
                or not is_terminal_assessment_result(result)
            ):
                return _scope_error("INVALID_PROTECTION", f"assessment {assessment_id} is not the current valid terminal result for {opportunity_id}", run_id)
            try:
                assessed_at = datetime.fromisoformat(result.assessed_at)
            except ValueError:
                return _scope_error("INVALID_PROTECTION", f"assessment {assessment_id} has an invalid assessed_at", run_id)
            if assessed_at.tzinfo is None:
                assessed_at = assessed_at.replace(tzinfo=timezone.utc)
            if scope_created_at.tzinfo is None:
                scope_created_at = scope_created_at.replace(tzinfo=timezone.utc)
            if assessed_at >= scope_created_at:
                return _scope_error("INVALID_PROTECTION", f"assessment {assessment_id} was not completed before this scope", run_id)
            previous = existing.get(opportunity_id)
            if previous is not None and previous.assessment_id != assessment_id:
                return _scope_error("INVALID_PROTECTION", f"conflicting protection already exists for {opportunity_id}", run_id)
            protection = RunProtection(
                run_id=run_id,
                opportunity_id=opportunity_id,
                assessment_id=assessment_id,
                reason=reason,
            )
            repository.protect_assessment(protection)
            existing[opportunity_id] = protection
        terminal_results = {
            opportunity_id: result
            for opportunity_id in scope_ids
            if (result := repository.current_assessment_result(
                opportunity_id, candidate_id, policy_id
            )) is not None
            and is_terminal_assessment_result(result)
        }
        protected_ids = {
            opportunity_id
            for opportunity_id, protection in existing.items()
            if opportunity_id in terminal_results
            and protection.assessment_id == terminal_results[opportunity_id].assessment_id
        }
        reconciliation.preserved_count = len(protected_ids)
        reconciliation.newly_assessed_count = len(terminal_results) - len(protected_ids)
        reconciliation.terminal_assessed_count = len(terminal_results)
        metrics["protected_assessment_count"] = len(protected_ids)
        metrics["protected_opportunity_ids"] = sorted(protected_ids)
        reconciliation.metrics = metrics
        repository.record_reconciliation(reconciliation)
        if connection is not None:
            commit(connection)
            readback = repository.list_protections(run_id)
            if len(readback) != len(existing):
                return _scope_error("COMMITTED_READBACK_FAILED", "protection rows did not survive commit", run_id)
        else:
            repository.save()
            readback_repo = JsonAssessmentRepository(_offline_data_dir() / "assessments.json")
            readback = readback_repo.list_protections(run_id)
            if len(readback) != len(existing):
                return _scope_error("COMMITTED_READBACK_FAILED", "protection rows did not survive persistence", run_id)
        return {
            "ok": True,
            "run_id": run_id,
            "protected_assessments": len(protected_ids),
            "newly_assessed_opportunities": len(terminal_results) - len(protected_ids),
            "terminal_assessments": len(terminal_results),
            "protected_opportunity_ids": sorted(protected_ids),
        }
    finally:
        if connection is not None:
            close(connection)


def _checkpoint_stage_state(
    *,
    checkpoint: Mapping[str, Any],
    repository: Any,
    run_id: str,
    opportunity_ids: Sequence[str],
    candidate_id: str,
    policy_id: str,
    terminal_count: int,
    remaining_count: int,
) -> dict[str, Any]:
    """Persist a truthful partial checkpoint after reconciliation recovery."""

    result = dict(checkpoint.get("result") or {})
    raw_stages = checkpoint.get("stages") or result.get("stages") or {}
    stages = dict(raw_stages) if isinstance(raw_stages, Mapping) else {}
    work_items = {
        (item.opportunity_id, item.stage): item
        for item in repository.list_work_items(run_id)
    }
    final_complete = all(
        item.status in {"ASSESSED", "RESOLVED"}
        for item in work_items.values()
        if item.stage == "FINAL"
    )
    l2_complete = all(
        work_items.get((opportunity_id, "L2")) is not None
        and work_items[(opportunity_id, "L2")].status in {"ASSESSED", "RESOLVED"}
        for opportunity_id in opportunity_ids
    )
    for opportunity_id in opportunity_ids:
        decision = repository.current_decision(
            opportunity_id, candidate_id, policy_id
        )
        if decision is None or decision.final_outcome != "RETAIN":
            continue
        final = repository.current_evaluation(
            "FINAL", opportunity_id, candidate_id, policy_id
        )
        item = work_items.get((opportunity_id, "FINAL"))
        current = repository.current_assessment_result(
            opportunity_id, candidate_id, policy_id
        )
        expected = _final_assessment_outcome(final)
        if (
            final is None
            or final.finalization_status != "FINALIZED"
            or item is None
            or item.status != "ASSESSED"
            or not is_terminal_assessment_result(current)
            or current.assessment_outcome != expected
        ):
            final_complete = False
            break
    stages["l2"] = "completed" if l2_complete else "pending"
    stages["final"] = "completed" if final_complete else "pending"
    stages["assessment_finalization"] = "pending"
    # Assessment finalization does not itself create or publish reports.
    stages["reporting"] = "pending"
    result["stages"] = stages
    result["status"] = "Partial"
    result["assessment_reconciliation"] = {
        "terminal_assessments": terminal_count,
        "remaining_assessments": remaining_count,
    }
    updated = dict(checkpoint)
    updated["status"] = "Partial"
    updated["stages"] = stages
    updated["assessment_scope"] = True
    updated.pop("completion_ledger", None)
    result.pop("completion_ledger", None)
    updated["result"] = result
    return updated


def _recover_persisted_final_assessments(
    *,
    repository: Any,
    dependencies: PipelineDependencies,
    reconciliation: RunReconciliation,
    metrics: dict[str, Any],
    opportunity_ids: Sequence[str],
    candidate_id: str,
    policy_id: str,
    run_id: str,
    scope_created_at: datetime | None,
) -> int:
    """Idempotently materialize canonical rows from persisted FINAL evidence."""

    recovered = 0
    detailed_final_count = 0
    pre_recovery_ids = {
        opportunity_id
        for opportunity_id in opportunity_ids
        if (
            current := repository.current_assessment_result(
                opportunity_id, candidate_id, policy_id
            )
        ) is not None
        and is_terminal_assessment_result(current)
    }
    for opportunity_id in opportunity_ids:
        decision = repository.current_decision(
            opportunity_id, candidate_id, policy_id
        )
        if decision is None or decision.final_outcome != "RETAIN":
            continue
        final = repository.current_evaluation(
            "FINAL", opportunity_id, candidate_id, policy_id
        )
        if final is None or final.finalization_status != "FINALIZED":
            continue
        detailed_final_count += 1
        canonical = _canonical_final_result(
            opportunity_id=opportunity_id,
            candidate_id=candidate_id,
            policy_id=policy_id,
            final=final.to_dict(),
        )
        if canonical is None:
            continue
        current = repository.current_assessment_result(
            opportunity_id, candidate_id, policy_id
        )
        if is_terminal_assessment_result(current):
            if current.assessment_outcome != canonical.assessment_outcome:
                continue
        else:
            repository.record_assessment_result(canonical)
            current = canonical
            recovered += 1
        if (
            not is_terminal_assessment_result(current)
            or current.assessment_outcome != canonical.assessment_outcome
        ):
            continue
        item = repository.get_work_item(run_id, opportunity_id, "FINAL")
        if item is not None and item.status != "ASSESSED":
            repository.record_work_item(
                AssessmentWorkItem(
                    run_id=item.run_id,
                    opportunity_id=item.opportunity_id,
                    stage=item.stage,
                    status="ASSESSED",
                    attempt_count=item.attempt_count,
                    last_error="",
                    blocked_reason="",
                    completed_at=item.completed_at or _utc_timestamp(),
                    raw_listing_ids=list(item.raw_listing_ids),
                )
            )

    protections = {
        item.opportunity_id: item
        for item in repository.list_protections(run_id)
    }
    terminal_results: dict[str, AssessmentResult] = {}
    protected_ids: set[str] = set()
    for opportunity_id in opportunity_ids:
        result = repository.current_assessment_result(
            opportunity_id, candidate_id, policy_id
        )
        if result is None or not is_terminal_assessment_result(result):
            continue
        terminal_results[opportunity_id] = result
        protection = protections.get(opportunity_id)
        if protection is None or scope_created_at is None:
            continue
        try:
            assessed_at = datetime.fromisoformat(result.assessed_at)
            if assessed_at.tzinfo is None:
                assessed_at = assessed_at.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if (
            assessed_at < scope_created_at
            and protection.assessment_id == result.assessment_id
            and protection.reason.strip()
        ):
            protected_ids.add(opportunity_id)
    preserved_ids = set(pre_recovery_ids) & set(terminal_results)
    newly_ids = set(terminal_results) - set(pre_recovery_ids)

    outcome_counts = {"SUITABLE": 0, "NOT_SUITABLE": 0, "INSUFFICIENT_INFORMATION": 0}
    for result in terminal_results.values():
        if result.assessment_outcome in outcome_counts:
            outcome_counts[result.assessment_outcome] += 1
    terminal_count = len(terminal_results)
    remaining_count = max(0, reconciliation.declared_unique_count - terminal_count)
    reconciliation.status = "IN_PROGRESS"
    reconciliation.preserved_count = len(preserved_ids)
    reconciliation.newly_assessed_count = len(newly_ids)
    reconciliation.terminal_assessed_count = terminal_count
    reconciliation.pending_count = remaining_count
    reconciliation.detailed_final_count = detailed_final_count
    metrics.update(
        {
            "pipeline_status": "Partial",
            "status": "IN_PROGRESS",
            "remaining_assessment_count": remaining_count,
            "terminal_assessment_count": terminal_count,
            "newly_assessed_count": len(newly_ids),
            "preserved_assessment_count": len(preserved_ids),
            "preserved_assessment_ids": sorted(preserved_ids),
            "newly_reconciled_assessment_ids": sorted(newly_ids),
            "detailed_final_count": detailed_final_count,
            "terminal_outcomes": outcome_counts,
            "protected_opportunity_ids": sorted(protected_ids),
            "work_item_counts": _work_item_counts(
                repository.list_work_items(run_id)
            ),
        }
    )
    reconciliation.metrics = metrics
    repository.record_reconciliation(reconciliation)
    checkpoint_repository = dependencies.run_checkpoint_repository
    reader = getattr(checkpoint_repository, "get", None)
    writer = getattr(checkpoint_repository, "put", None)
    if callable(reader) and callable(writer):
        checkpoint = reader(run_id)
        if isinstance(checkpoint, Mapping):
            checkpoint_payload = _checkpoint_stage_state(
                checkpoint=checkpoint,
                repository=repository,
                run_id=run_id,
                opportunity_ids=opportunity_ids,
                candidate_id=candidate_id,
                policy_id=policy_id,
                terminal_count=terminal_count,
                remaining_count=remaining_count,
            )
            writer(
                run_id,
                checkpoint_payload,
                candidate_id=candidate_id,
                policy_id=policy_id,
            )
    return recovered


def _final_counts(
    *,
    repository: Any,
    opportunity_ids: Sequence[str],
    candidate_id: str,
    policy_id: str,
) -> tuple[dict[str, int], dict[str, int]]:
    """Derive final screening and recommendation counts from authoritative rows."""

    screening = {
        "retain": 0,
        "defer": 0,
        "exclude": 0,
        "not_evaluated": 0,
        "total": len(opportunity_ids),
    }
    recommendations = {
        "recommended": 0,
        "further_review": 0,
        "not_established": 0,
        "not_recommended": 0,
        "total": 0,
    }
    recommendation_keys = {
        "recommended": "recommended",
        "further review": "further_review",
        "not established": "not_established",
        "not recommended": "not_recommended",
    }
    for opportunity_id in opportunity_ids:
        decision = repository.current_decision(
            opportunity_id, candidate_id, policy_id
        )
        if decision is not None:
            key = decision.final_outcome.lower()
            if key in {"retain", "defer", "exclude", "not_evaluated"}:
                screening[key] += 1
        final = repository.current_evaluation(
            "FINAL", opportunity_id, candidate_id, policy_id
        )
        if final is not None:
            recommendations["total"] += 1
            recommendation = str(
                getattr(final, "recommendation", "") or ""
            ).strip().lower()
            key = recommendation_keys.get(recommendation)
            if key is not None:
                recommendations[key] += 1
    return screening, recommendations


def _canonical_reconciliation_ids(
    *,
    reconciliation: Any,
    current_results: Mapping[str, Any],
    pre_reconciliation_ids: set[str] | None,
    ledger_was_complete: bool,
) -> tuple[set[str], set[str]]:
    """Return original and newly reconciled canonical opportunity IDs.

    Original canonicals are those that existed before this reconciliation
    batch, or, for an already-completed run that predates the stored baseline,
    the FINAL-sourced canonicals (the four L2-reconciled rows are L2-sourced).
    The baseline is stored in the reconciliation metrics so repeated
    finalization remains idempotent and does not relabel the original 16.
    """

    current_ids = set(current_results)
    metrics = reconciliation.metrics or {}
    stored_preserved = {
        str(item) for item in (metrics.get("preserved_assessment_ids") or [])
    }
    stored_newly = {
        str(item) for item in (metrics.get("newly_reconciled_assessment_ids") or [])
    }
    if ledger_was_complete and (stored_preserved or stored_newly):
        if stored_preserved.isdisjoint(stored_newly) and (
            stored_preserved | stored_newly
        ) == current_ids:
            return stored_preserved, stored_newly
        # A stale baseline is invalid; fall through to current-state inference.
    if ledger_was_complete:
        # Bootstrap an existing completed run that predates the stored baseline.
        # FINAL-sourced canonicals are original; L2-sourced canonicals were
        # created by the retryable-L2 reconciliation.
        preserved = {
            opportunity_id
            for opportunity_id, result in current_results.items()
            if result.evidence.get("source") != "L2"
        }
        return preserved, current_ids - preserved
    if pre_reconciliation_ids is not None:
        preserved = pre_reconciliation_ids & current_ids
        return preserved, current_ids - pre_reconciliation_ids
    preserved = {
        opportunity_id
        for opportunity_id, result in current_results.items()
        if result.evidence.get("source") != "L2"
    }
    return preserved, current_ids - preserved


def _reconcile_retryable_l2_assessments(
    *,
    repository: Any,
    opportunity_ids: Sequence[str],
    candidate_id: str,
    policy_id: str,
    run_id: str,
) -> int:
    """Reconcile terminal DEFER/FINAL evidence into L2 work-item state.

    A retryable L2 row is not a fresh model request: it is the persisted result
    of an earlier attempt that recorded a terminal DEFER with missing
    information, or a RETAIN that was superseded by a FINAL evaluation. This
    helper only reads those durable rows, materializes the canonical INSUFFICIENT_
    INFORMATION result where one is missing, and marks the L2 work item ASSESSED
    when the canonical result and decision are consistent. It never invokes a
    model and never rewrites the L2 row or an existing canonical result.
    """

    reconciled = 0

    def mark_l2_assessed(opportunity_id: str, item: Any) -> None:
        repository.record_work_item(
            AssessmentWorkItem(
                run_id=item.run_id,
                opportunity_id=item.opportunity_id,
                stage=item.stage,
                status="ASSESSED",
                attempt_count=item.attempt_count,
                last_error="",
                blocked_reason="",
                completed_at=item.completed_at or _utc_timestamp(),
                raw_listing_ids=list(item.raw_listing_ids),
            )
        )

    for opportunity_id in opportunity_ids:
        current = repository.current_assessment_result(
            opportunity_id, candidate_id, policy_id
        )
        l2 = repository.current_l2(opportunity_id, candidate_id, policy_id)
        if current is not None and is_terminal_assessment_result(current):
            if (
                l2 is None
                or l2.outcome not in {"DEFER", "RETAIN"}
                or l2.review_required
            ):
                continue
            item = repository.get_work_item(run_id, opportunity_id, "L2")
            if item is None or item.status != "RETRYABLE":
                continue
            decision = repository.current_decision(
                opportunity_id, candidate_id, policy_id
            )
            final = repository.current_evaluation(
                "FINAL", opportunity_id, candidate_id, policy_id
            )
            if _assessment_consistency_failures(
                opportunity_id=opportunity_id,
                current=current,
                decision=decision,
                final=final,
                l2=l2,
            ):
                continue
            mark_l2_assessed(opportunity_id, item)
            reconciled += 1
            continue

        if (
            l2 is None
            or l2.outcome != "DEFER"
            or l2.review_required
            or not l2.processing_reason
            or not l2.missing_information
        ):
            continue
        item = repository.get_work_item(run_id, opportunity_id, "L2")
        if item is None or item.status != "RETRYABLE":
            continue
        canonical = _canonical_l2_result(
            opportunity_id=opportunity_id,
            candidate_id=candidate_id,
            policy_id=policy_id,
            l2=l2,
            allow_retryable=True,
        )
        if canonical is None:
            continue
        repository.record_assessment_result(canonical)
        mark_l2_assessed(opportunity_id, item)
        reconciled += 1
    return reconciled


def _reconcile_retryable_l2_decisions(
    *,
    repository: Any,
    opportunity_ids: Sequence[str],
    candidate_id: str,
    policy_id: str,
    run_id: str,
) -> int:
    """Reconcile terminal retryable DEFER evidence into a DEFER decision.

    A retryable L2 DEFER is still a terminal screening result when it carries
    a processing reason, missing information, and no review requirement.  The
    persistent NOT_EVALUATED decision is a placeholder for "still retrying";
    once the canonical INSUFFICIENT_INFORMATION assessment exists, the existing
    derivation contract is re-applied to the same L2 row with retryable=false
    so the decision, L2, and canonical assessment describe one DEFER state.
    The prior NOT_EVALUATED row is preserved as superseded history.
    """

    reconciled = 0
    for opportunity_id in opportunity_ids:
        current = repository.current_assessment_result(
            opportunity_id, candidate_id, policy_id
        )
        if current is None or current.assessment_outcome != "INSUFFICIENT_INFORMATION":
            continue
        l2 = repository.current_l2(opportunity_id, candidate_id, policy_id)
        if (
            l2 is None
            or l2.outcome != "DEFER"
            or l2.retryable is not True
            or l2.review_required
            or not l2.processing_reason
            or not l2.missing_information
        ):
            continue
        item = repository.get_work_item(run_id, opportunity_id, "L2")
        if item is None:
            continue
        decision = repository.current_decision(
            opportunity_id, candidate_id, policy_id
        )
        if decision is None:
            continue
        if decision.final_outcome == "DEFER" and decision.derivation_rule == "L2_DEFER":
            continue
        l1 = repository.current_l1(opportunity_id, candidate_id, policy_id)
        if l1 is None:
            continue
        derived = derive_final_decision(
            l1=l1,
            l2=replace(l2, retryable=False),
            l1_id=str(l1.id) if l1.id is not None else "",
            l2_id=str(l2.id) if l2.id is not None else "",
        )
        if derived.final_outcome != "DEFER":
            continue
        repository.record_decision(derived)
        reconciled += 1
    return reconciled


def finalize_assessment(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Finalize only after durable scope and canonical-row reconciliation."""

    run_id = str(payload.get("run_id") or "").strip()
    if not run_id:
        return {"ok": False, "error": {"code": "INVALID_REQUEST", "message": "run_id is required"}}
    connection, dependencies = _build_dependencies(
        research=None,
        verification_attempts=None,
        optional_verification_opportunities=None,
    )
    try:
        repository = dependencies.assessment_repository
        if repository is None:
            return _scope_error("PERSISTENCE_UNAVAILABLE", "assessment repository is unavailable", run_id)
        if connection is not None:
            commit(connection)
        reconciliation = repository.get_reconciliation(run_id)
        if reconciliation is None:
            return _scope_error("SCOPE_NOT_FOUND", "no prepared assessment scope exists for this run_id", run_id)
        metrics = _effective_scope_metrics(repository, reconciliation)
        try:
            scope_created_at = datetime.fromisoformat(
                str(metrics.get("scope_created_at") or "")
            )
        except ValueError:
            scope_created_at = None
        requested_scope = payload.get("scope_id")
        if requested_scope is not None and requested_scope != metrics.get("scope_id"):
            return _scope_error("SCOPE_MISMATCH", "scope_id does not match the persisted assessment scope", run_id)
        opportunity_ids = [str(item) for item in metrics.get("opportunity_ids") or []]
        raw_ids = [str(item) for item in metrics.get("raw_listing_ids") or []]
        candidate_id = str(metrics.get("candidate_id") or "candidate")
        policy_id = str(metrics.get("policy_id") or "policy")
        failures: list[str] = []
        if scope_created_at is None:
            failures.append("scope creation timestamp is missing or invalid")
        elif scope_created_at.tzinfo is None:
            scope_created_at = scope_created_at.replace(tzinfo=timezone.utc)
        if len(opportunity_ids) != len(set(opportunity_ids)):
            failures.append("duplicate opportunity IDs in declared scope")
        if len(raw_ids) != int(metrics.get("raw_record_count") or 0):
            failures.append("raw listing provenance does not cover the declared batch")
        if len(raw_ids) != len(set(raw_ids)):
            failures.append("raw listing IDs are not unique")
        if int(metrics.get("invalid_raw_listing_count") or 0):
            failures.append("invalid raw listings remain unaccounted")
        if int(metrics.get("duplicate_raw_listing_count") or 0) < 0:
            failures.append("invalid duplicate provenance count")

        existing_ledger = repository.get_completion_ledger(run_id)
        ledger_was_complete = (
            existing_ledger is not None and existing_ledger.status == "COMPLETE"
        )
        pre_reconciliation_ids = {
            opportunity_id
            for opportunity_id in opportunity_ids
            if (
                current := repository.current_assessment_result(
                    opportunity_id, candidate_id, policy_id
                )
            ) is not None
            and is_terminal_assessment_result(current)
        }
        pre_reconciliation_l2_retryable = {
            opportunity_id
            for opportunity_id in opportunity_ids
            if (
                item := repository.get_work_item(run_id, opportunity_id, "L2")
            ) is not None
            and item.status == "RETRYABLE"
        }
        if existing_ledger is None or existing_ledger.status != "COMPLETE":
            _reconcile_retryable_l2_assessments(
                repository=repository,
                opportunity_ids=opportunity_ids,
                candidate_id=candidate_id,
                policy_id=policy_id,
                run_id=run_id,
            )
            _recover_persisted_final_assessments(
                repository=repository,
                dependencies=dependencies,
                reconciliation=reconciliation,
                metrics=metrics,
                opportunity_ids=opportunity_ids,
                candidate_id=candidate_id,
                policy_id=policy_id,
                run_id=run_id,
                scope_created_at=scope_created_at,
            )
            _reconcile_retryable_l2_assessments(
                repository=repository,
                opportunity_ids=opportunity_ids,
                candidate_id=candidate_id,
                policy_id=policy_id,
                run_id=run_id,
            )
            _reconcile_retryable_l2_decisions(
                repository=repository,
                opportunity_ids=opportunity_ids,
                candidate_id=candidate_id,
                policy_id=policy_id,
                run_id=run_id,
            )
            if connection is not None:
                commit(connection)
            else:
                repository.save()
        protections = {
            item.opportunity_id: item
            for item in repository.list_protections(run_id)
        }
        current_results: dict[str, AssessmentResult] = {}
        protected_ids: set[str] = set()
        for opportunity_id in opportunity_ids:
            current = repository.current_assessment_result(
                opportunity_id, candidate_id, policy_id
            )
            if current is not None and is_terminal_assessment_result(current):
                current_results[opportunity_id] = current
            protection = protections.get(opportunity_id)
            if current is not None and is_terminal_assessment_result(current):
                try:
                    assessed_at = datetime.fromisoformat(current.assessed_at)
                    if assessed_at.tzinfo is None:
                        assessed_at = assessed_at.replace(tzinfo=timezone.utc)
                except ValueError:
                    assessed_at = None
                    failures.append(f"invalid assessment timestamp: {opportunity_id}")
                if assessed_at is not None:
                    historical = (
                        scope_created_at is not None
                        and assessed_at < scope_created_at
                    )
                    if historical and protection is None:
                        failures.append(
                            f"pre-scope terminal assessment is not explicitly protected: {opportunity_id}"
                        )
                    if (
                        historical
                        and protection is not None
                        and protection.assessment_id == current.assessment_id
                        and protection.reason.strip()
                    ):
                        protected_ids.add(opportunity_id)
                    elif protection is not None:
                        failures.append(
                            f"protection is not a valid pre-scope assessment: {opportunity_id}"
                        )
                    current_results[opportunity_id] = current
        for opportunity_id in opportunity_ids:
            if opportunity_id not in current_results and opportunity_id not in protected_ids:
                failures.append(f"missing or invalid terminal assessment: {opportunity_id}")

        for opportunity_id, current in current_results.items():
            decision = repository.current_decision(
                opportunity_id, candidate_id, policy_id
            )
            final = repository.current_evaluation(
                "FINAL", opportunity_id, candidate_id, policy_id
            )
            l2 = repository.current_l2(
                opportunity_id, candidate_id, policy_id
            )
            failures.extend(
                _assessment_consistency_failures(
                    opportunity_id=opportunity_id,
                    current=current,
                    decision=decision,
                    final=final,
                    l2=l2,
                )
            )

        items = repository.list_work_items(run_id)
        provenance = [
            dict(item) for item in metrics.get("raw_listing_provenance") or []
        ]
        provenance_ids = [str(item.get("raw_listing_id") or "") for item in provenance]
        if provenance_ids != raw_ids or len(provenance_ids) != int(metrics.get("raw_record_count") or 0):
            failures.append("declared raw provenance does not cover the original batch exactly")
        linked_provenance = [
            item for item in provenance if item.get("identity_status") == "linked"
        ]
        unresolved_provenance = [
            item for item in provenance if item.get("identity_status") in {"ambiguous", "unidentified"}
        ]
        linked_raw_ids = {
            str(item.get("raw_listing_id") or "") for item in linked_provenance
        }
        unresolved_raw_ids = {
            str(item.get("raw_listing_id") or "") for item in unresolved_provenance
        }
        if linked_raw_ids & unresolved_raw_ids:
            failures.append("raw listing provenance is both linked and unresolved")
        expected_duplicate_count = max(
            0,
            len(linked_raw_ids)
            - len({str(item.get("opportunity_id") or "") for item in linked_provenance}),
        )
        if expected_duplicate_count != int(metrics.get("duplicate_raw_listing_count") or 0):
            failures.append("duplicate raw-record provenance count does not reconcile")
        opportunity_by_raw_id = {
            str(item.get("raw_listing_id") or ""): str(item.get("opportunity_id") or "")
            for item in linked_provenance
        }
        for item in items:
            for raw_id in item.raw_listing_ids:
                if raw_id not in set(raw_ids):
                    failures.append(f"work item {item.opportunity_id}/{item.stage} has out-of-scope raw provenance")
                elif item.stage == "IDENTITY_RECONCILIATION":
                    if item.status != "RESOLVED" and raw_id not in unresolved_raw_ids:
                        failures.append("unresolved identity work item references a linked raw listing")
                    elif (
                        item.status == "RESOLVED"
                        and raw_id in opportunity_by_raw_id
                        and opportunity_by_raw_id[raw_id] != item.opportunity_id
                    ):
                        failures.append("resolved identity provenance points to a different opportunity")
                elif opportunity_by_raw_id.get(raw_id) != item.opportunity_id:
                    failures.append("work-item raw provenance is linked to the wrong opportunity")
        items_by_key = {(item.opportunity_id, item.stage): item for item in items}
        for opportunity_id in opportunity_ids:
            if opportunity_id in protected_ids:
                continue
            l2_item = items_by_key.get((opportunity_id, "L2"))
            if l2_item is None:
                failures.append(f"missing scoped L2 work item: {opportunity_id}")
            elif l2_item.status != "ASSESSED":
                failures.append(f"L2 work item is not assessed: {opportunity_id}")
            decision = repository.current_decision(
                opportunity_id, candidate_id, policy_id
            )
            if decision is not None and decision.final_outcome == "RETAIN":
                for stage in ("PRELIMINARY", "FINAL"):
                    stage_item = items_by_key.get((opportunity_id, stage))
                    if stage_item is None or stage_item.status != "ASSESSED":
                        failures.append(
                            f"missing or invalid {stage} work item: {opportunity_id}"
                        )
        failed_items = [item for item in items if item.status == "FAILED"]
        blocked_items = [item for item in items if item.status == "BLOCKED"]
        unresolved_items = [
            item for item in items
            if item.stage == "IDENTITY_RECONCILIATION"
            and item.status != "RESOLVED"
        ]
        pending_items = [
            item for item in items
            if _required_status(item) and item.opportunity_id not in protected_ids
        ]
        if failed_items:
            failures.append(f"{len(failed_items)} failed work items remain")
        if blocked_items:
            failures.append(f"{len(blocked_items)} blocked work items remain")
        if pending_items:
            failures.append(f"{len(pending_items)} pending or retryable work items remain")
        if unresolved_items or reconciliation.unresolved_identity_count:
            failures.append("identity reconciliation is unresolved")
        if reconciliation.duplicate_nonjob_invalid_count:
            failures.append("invalid raw records remain unresolved")

        prior_completed_ledger = (
            existing_ledger is not None and existing_ledger.status == "COMPLETE"
        )
        if protected_ids:
            # Historical protections are original canonicals; every other
            # current canonical is newly reconciled for this finalization.
            preserved_ids = set(protected_ids)
            newly_reconciled_ids = set(current_results) - preserved_ids
        elif prior_completed_ledger:
            # A prior completed run establishes the original baseline; current
            # L2-sourced canonicals are the newly reconciled additions.
            preserved_ids, newly_reconciled_ids = _canonical_reconciliation_ids(
                reconciliation=reconciliation,
                current_results=current_results,
                pre_reconciliation_ids=None,
                ledger_was_complete=True,
            )
        else:
            # Fresh run: preserve only a pre-existing canonical that a retryable
            # L2 row is reconciling to. Current FINAL results that the finalizer
            # is materializing are newly assessed, even if the submission row
            # predates this finalization block.
            preserved_ids = set()
            for opportunity_id in pre_reconciliation_ids & set(current_results):
                l2 = repository.current_l2(
                    opportunity_id, candidate_id, policy_id
                )
                if (
                    opportunity_id not in pre_reconciliation_l2_retryable
                    or l2 is None
                    or l2.outcome not in {"DEFER", "RETAIN"}
                    or l2.review_required
                ):
                    continue
                # A retryable L2 row is reconciling to a canonical that already
                # existed before this finalization block; preserve that canonical
                # and let the reconciliation mark the L2 work item ASSESSED.
                preserved_ids.add(opportunity_id)
            newly_reconciled_ids = set(current_results) - preserved_ids

        terminal_outcomes = {"SUITABLE": 0, "NOT_SUITABLE": 0, "INSUFFICIENT_INFORMATION": 0}
        for result in current_results.values():
            outcome = result.assessment_outcome
            if outcome in terminal_outcomes:
                terminal_outcomes[outcome] += 1
            else:
                failures.append(f"invalid terminal outcome for {result.opportunity_id}")
        newly_reconciled = len(newly_reconciled_ids)
        declared = int(reconciliation.declared_unique_count)
        terminal_count = len(current_results)
        # Keep the embedded metrics snapshot aligned with the authoritative
        # finalization state. prepare/submit intentionally records
        # pipeline_status/status before completion; finalize must refresh those
        # keys so the persisted reconciliation and ledger do not retain a
        # pre-final ReadyToFinalize/IN_PROGRESS snapshot.
        metrics["pipeline_status"] = "Completed"
        metrics["status"] = "COMPLETE"
        metrics["remaining_assessment_count"] = 0
        metrics["terminal_assessment_count"] = terminal_count
        metrics["newly_assessed_count"] = newly_reconciled
        metrics["preserved_assessment_count"] = len(preserved_ids)
        metrics["preserved_assessment_ids"] = sorted(preserved_ids)
        metrics["newly_reconciled_assessment_ids"] = sorted(newly_reconciled_ids)
        metrics["protected_assessment_count"] = len(protected_ids)
        metrics["protected_opportunity_ids"] = sorted(protected_ids)
        metrics["preserved_opportunity_ids"] = sorted(preserved_ids)
        metrics["newly_assessed_opportunity_ids"] = sorted(newly_reconciled_ids)
        metrics["work_item_counts"] = _work_item_counts(
            repository.list_work_items(run_id)
        )
        metrics["terminal_outcomes"] = terminal_outcomes
        screening_counts, recommendation_counts = _final_counts(
            repository=repository,
            opportunity_ids=opportunity_ids,
            candidate_id=candidate_id,
            policy_id=policy_id,
        )
        metrics["screening_counts"] = screening_counts
        metrics["recommendation_counts"] = recommendation_counts
        reconciliation.preserved_count = len(preserved_ids)
        reconciliation.newly_assessed_count = len(newly_reconciled_ids)
        reconciliation.terminal_assessed_count = terminal_count
        reconciliation.metrics = metrics
        if declared != terminal_count + len(unresolved_items):
            failures.append(
                f"population mismatch: declared={declared}, terminal={terminal_count}, unresolved={len(unresolved_items)}"
            )
        if not protected_ids <= preserved_ids:
            failures.append(
                "historical protection is not a preserved canonical assessment"
            )
        if reconciliation.preserved_count != len(preserved_ids):
            failures.append(
                "preserved canonical count does not match validated canonical set"
            )
        if reconciliation.newly_assessed_count != len(newly_reconciled_ids):
            failures.append(
                "newly reconciled canonical count does not match current canonical set"
            )
        if reconciliation.terminal_assessed_count != terminal_count:
            failures.append("terminal assessment count does not match committed canonical results")
        if failures:
            return {
                "ok": False,
                "run_id": run_id,
                "status": "Partial",
                "error": {"code": "COMPLETION_REJECTED", "message": "; ".join(dict.fromkeys(failures))},
                "counts": {
                    "declared_unique_count": declared,
                    "protected_assessments": len(protected_ids),
                    "preserved_canonical_assessments": len(preserved_ids),
                    "newly_assessed_opportunities": newly_reconciled,
                    "terminal_assessments": terminal_count,
                    "pending_work_items": len(pending_items),
                    "failed_work_items": len(failed_items),
                    "blocked_work_items": len(blocked_items),
                    "unresolved_identity_work_items": len(unresolved_items),
                    "duplicate_raw_listing_count": int(metrics.get("duplicate_raw_listing_count") or 0),
                    "invalid_raw_listing_count": int(metrics.get("invalid_raw_listing_count") or 0),
                    "terminal_outcomes": terminal_outcomes,
                },
            }

        dimensions = dict(payload.get("dimensions") or {})
        dimensions.setdefault("assessment", "COMPLETE")
        for dimension in ("research", "url_verification", "enrichment", "reporting", "synchronization"):
            dimensions.setdefault(dimension, "NOT_RECORDED")
        ledger = RunCompletionLedger(
            run_id=run_id,
            finalized_at=_utc_timestamp(),
            declared_unique_count=declared,
            preserved_count=len(preserved_ids),
            newly_assessed_count=len(newly_reconciled_ids),
            terminal_assessed_count=terminal_count,
            pending_count=0,
            failed_count=0,
            blocked_count=0,
            unresolved_identity_count=0,
            duplicate_nonjob_invalid_count=0,
            detailed_final_count=reconciliation.detailed_final_count,
            dimensions=dimensions,
            metrics={
                **metrics,
                "terminal_outcomes": terminal_outcomes,
                "raw_record_count": int(metrics.get("raw_record_count") or 0),
                "unique_opportunity_count": len(opportunity_ids),
                "protected_opportunity_ids": sorted(protected_ids),
                "preserved_opportunity_ids": sorted(preserved_ids),
                "newly_assessed_opportunity_ids": sorted(newly_reconciled_ids),
            },
            run_summary=str(payload.get("run_summary") or ""),
        )
        reconciliation.status = "COMPLETE"
        reconciliation.pending_count = 0
        reconciliation.failed_count = 0
        reconciliation.blocked_count = 0
        reconciliation.unresolved_identity_count = 0
        repository.record_reconciliation(reconciliation)
        repository.record_completion_ledger(
            ledger,
            repair=(
                existing_ledger is not None
                and existing_ledger.status == "COMPLETE"
            ),
        )
        if connection is not None:
            commit(connection)
            readback_repository = repository
        else:
            repository.save()
            readback_repository = JsonAssessmentRepository(
                _offline_data_dir() / "assessments.json"
            )
        readback = readback_repository.get_completion_ledger(run_id)
        if readback is None or readback.status != "COMPLETE":
            return _scope_error("COMMITTED_READBACK_FAILED", "completion ledger was not visible after persistence", run_id)
        for opportunity_id in opportunity_ids:
            persisted = readback_repository.current_assessment_result(
                opportunity_id, candidate_id, policy_id
            )
            expected = current_results.get(opportunity_id)
            if expected is None or persisted is None or persisted.to_dict() != expected.to_dict():
                return _scope_error("COMMITTED_READBACK_FAILED", f"canonical assessment readback failed for {opportunity_id}", run_id)
        committed_reconciliation = readback_repository.get_reconciliation(run_id)
        if (
            committed_reconciliation is None
            or committed_reconciliation.status != "COMPLETE"
            or committed_reconciliation.declared_unique_count != declared
            or committed_reconciliation.preserved_count != len(preserved_ids)
            or committed_reconciliation.newly_assessed_count != len(newly_reconciled_ids)
            or committed_reconciliation.terminal_assessed_count != terminal_count
            or committed_reconciliation.pending_count != 0
            or committed_reconciliation.failed_count != 0
            or committed_reconciliation.blocked_count != 0
            or committed_reconciliation.unresolved_identity_count != 0
        ):
            return _scope_error("COMMITTED_READBACK_FAILED", "completed reconciliation counts did not survive persistence", run_id)
        committed_protections = {
            item.opportunity_id: item
            for item in readback_repository.list_protections(run_id)
        }
        if set(protected_ids) != {
            opportunity_id
            for opportunity_id, protection in committed_protections.items()
            if protection.assessment_id is not None
            and opportunity_id in current_results
            and current_results[opportunity_id].assessment_id == protection.assessment_id
        }:
            return _scope_error("COMMITTED_READBACK_FAILED", "historical protection rows did not survive persistence", run_id)
        committed_metrics = _effective_scope_metrics(
            readback_repository, committed_reconciliation
        )
        if (
            committed_metrics.get("scope_id") != metrics.get("scope_id")
            or committed_metrics.get("raw_listing_ids") != metrics.get("raw_listing_ids")
            or committed_metrics.get("opportunity_ids") != metrics.get("opportunity_ids")
            or committed_metrics.get("pipeline_status") != "Completed"
            or committed_metrics.get("status") != "COMPLETE"
            or committed_metrics.get("terminal_assessment_count") != terminal_count
            or committed_metrics.get("newly_assessed_count") != len(newly_reconciled_ids)
            or committed_metrics.get("preserved_assessment_count") != len(preserved_ids)
            or committed_metrics.get("preserved_assessment_ids") != sorted(preserved_ids)
            or committed_metrics.get("newly_reconciled_assessment_ids") != sorted(newly_reconciled_ids)
            or committed_metrics.get("work_item_counts") != _work_item_counts(
                repository.list_work_items(run_id)
            )
            or committed_metrics.get("remaining_assessment_count") != 0
        ):
            return _scope_error(
                "COMMITTED_READBACK_FAILED",
                "finalized reconciliation metrics snapshot did not survive persistence",
                run_id,
            )
        if (
            readback.metrics.get("pipeline_status") != "Completed"
            or readback.metrics.get("status") != "COMPLETE"
        ):
            return _scope_error(
                "COMMITTED_READBACK_FAILED",
                "finalized ledger metrics snapshot did not survive persistence",
                run_id,
            )
        checkpoint_repository = dependencies.run_checkpoint_repository
        checkpoint_reader = getattr(checkpoint_repository, "get", None)
        checkpoint_writer = getattr(checkpoint_repository, "put", None)
        if not callable(checkpoint_reader) or not callable(checkpoint_writer):
            return _scope_error("PERSISTENCE_UNAVAILABLE", "run checkpoint repository cannot persist finalization", run_id)
        checkpoint_payload_value = checkpoint_reader(run_id)
        if not isinstance(checkpoint_payload_value, Mapping):
            return _scope_error("COMMITTED_READBACK_FAILED", "prepared run checkpoint is missing", run_id)
        completed_checkpoint = dict(checkpoint_payload_value)
        completed_result = dict(completed_checkpoint.get("result") or {})
        raw_stages = completed_checkpoint.get("stages") or completed_result.get("stages") or {}
        completed_stages = dict(raw_stages) if isinstance(raw_stages, Mapping) else {}
        completed_stages["l2"] = "completed"
        completed_stages["final"] = "completed"
        completed_stages["assessment_finalization"] = "completed"
        completed_stages["reporting"] = "pending"
        completed_result["stages"] = completed_stages
        counts_payload = dict(completed_result.get("counts") or {})
        counts_payload["screening"] = screening_counts
        counts_payload["recommendations"] = recommendation_counts
        counts_payload["total_screening"] = len(opportunity_ids)
        counts_payload["total_recommendations"] = recommendation_counts["total"]
        completed_result["counts"] = counts_payload
        completed_result["status"] = "Completed"
        completed_result["assessment_scope"] = True
        completed_result["completion_ledger"] = run_id
        completed_checkpoint["result"] = completed_result
        completed_checkpoint["stages"] = completed_stages
        completed_checkpoint["status"] = "Completed"
        completed_checkpoint["assessment_scope"] = True
        completed_checkpoint["completion_ledger"] = run_id
        checkpoint_writer(
            run_id,
            completed_checkpoint,
            candidate_id=candidate_id,
            policy_id=policy_id,
        )
        if connection is not None:
            commit(connection)
        verified_checkpoint = checkpoint_reader(run_id)
        verified_result = (
            verified_checkpoint.get("result")
            if isinstance(verified_checkpoint, Mapping)
            else None
        )
        verified_stages = (
            verified_checkpoint.get("stages")
            if isinstance(verified_checkpoint, Mapping)
            else None
        )
        if not isinstance(verified_stages, Mapping) and isinstance(
            verified_result, Mapping
        ):
            verified_stages = verified_result.get("stages")
        if (
            not isinstance(verified_checkpoint, Mapping)
            or verified_checkpoint.get("status") != "Completed"
            or verified_checkpoint.get("completion_ledger") != run_id
            or not isinstance(verified_result, Mapping)
            or verified_result.get("status") != "Completed"
            or verified_result.get("completion_ledger") != run_id
            or not isinstance(verified_stages, Mapping)
            or verified_stages.get("assessment_finalization") != "completed"
            or verified_stages.get("reporting") != "pending"
        ):
            return _scope_error("COMMITTED_READBACK_FAILED", "finalized checkpoint did not survive commit", run_id)
        return {
            "ok": True,
            "run_id": run_id,
            "status": "Completed",
            "assessment_status": "Completed",
            "scope": {
                "scope_id": metrics.get("scope_id"),
                "raw_record_count": int(metrics.get("raw_record_count") or 0),
                "unique_opportunity_count": len(opportunity_ids),
                "declared_unique_count": declared,
                "raw_listing_ids": raw_ids,
                "duplicate_raw_listing_count": int(metrics.get("duplicate_raw_listing_count") or 0),
            },
            "dimensions": readback.dimensions,
            "counts": {
                "declared_unique_count": readback.declared_unique_count,
                "total_work_items": len(items),
                "remaining_work_items": 0,
                "protected_assessments": readback.preserved_count,
                "newly_assessed_opportunities": readback.newly_assessed_count,
                "terminal_assessments": readback.terminal_assessed_count,
                "remaining_assessments": 0,
                "terminal_outcomes": terminal_outcomes,
                "pending_work_items": 0,
                "failed_work_items": 0,
                "blocked_work_items": 0,
                "unresolved_identity_work_items": 0,
                "duplicate_raw_listing_count": int(metrics.get("duplicate_raw_listing_count") or 0),
                "invalid_raw_listing_count": int(metrics.get("invalid_raw_listing_count") or 0),
            },
            "ledger": readback.to_dict(),
        }
    finally:
        if connection is not None:
            close(connection)


def prepare_assessment(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Persist raw/opportunity/L1 state and return deterministic work items."""

    required = (
        "run_id",
        "raw_listings",
        "candidate",
        "preferences",
        "manifest",
    )
    missing = [key for key in required if key not in payload]
    if missing:
        return {
            "ok": False,
            "error": {
                "code": "INVALID_REQUEST",
                "message": f"missing assessment preparation fields: {', '.join(missing)}",
            },
        }

    try:
        scope = _scope_snapshot(payload)
    except (TypeError, ValueError) as exc:
        return _scope_error("INVALID_SCOPE", str(exc), str(payload.get("run_id") or ""))
    run_id = str(scope["run_id"])
    raw_listings = payload["raw_listings"]
    candidate = payload["candidate"]
    preferences = payload["preferences"]
    manifest = payload["manifest"]
    candidate_id = str(payload.get("candidate_id") or "candidate")
    policy_id = str(payload.get("policy_id") or "policy")
    l1_rules = payload.get("l1_rules")
    research = payload.get("research")
    verification_attempts = payload.get("verification_attempts")
    optional = payload.get("optional_verification_opportunities")

    connection, dependencies = _build_dependencies(
        research=research,
        verification_attempts=verification_attempts,
        optional_verification_opportunities=optional,
    )
    try:
        assessment_repository = dependencies.assessment_repository
        if assessment_repository is None:
            return _scope_error(
                "PERSISTENCE_UNAVAILABLE",
                "assessment repository is unavailable",
                run_id,
            )
        scope_error = _validate_saved_scope(
            payload=payload,
            scope=scope,
            reconciliation=assessment_repository.get_reconciliation(run_id),
            repository=assessment_repository,
            require_prepared=False,
        )
        if scope_error is not None:
            return scope_error
        if _has_finalized_completion(
            assessment_repository,
            dependencies.run_checkpoint_repository,
            run_id,
        ):
            if connection is not None:
                commit(connection)
            replay = assessment_status(
                {"run_id": run_id, "scope_id": scope["scope_id"]}
            )
            replay["idempotent_replay"] = True
            return replay
        with ExitStack() as stack:
            for repository in (
                dependencies.opportunity_repository,
                assessment_repository,
            ):
                defer_saving = getattr(repository, "deferred_save", None)
                if callable(defer_saving):
                    stack.enter_context(
                        cast(AbstractContextManager[Any], defer_saving())
                    )
            result = run_pipeline(
                run_id=run_id,
                raw_listings=raw_listings,
                candidate=candidate,
                preferences=preferences,
                manifest=manifest,
                l1_rules=l1_rules,
                dependencies=dependencies,
                candidate_id=candidate_id,
                policy_id=policy_id,
                allow_missing_assessments=True,
                scope_to_input_raw_listings=True,
            )
            response = _result_response(
                result=result,
                dependencies=dependencies,
                candidate=candidate,
                preferences=preferences,
                manifest=manifest,
                l1_rules=l1_rules,
                candidate_id=candidate_id,
                policy_id=policy_id,
                scope=scope,
            )
        if connection is not None:
            commit(connection)
        return response
    finally:
        if connection is not None:
            close(connection)


def submit_assessment(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and persist Hermes-submitted assessments, then return work."""

    required = (
        "run_id",
        "raw_listings",
        "submissions",
        "candidate",
        "preferences",
        "manifest",
    )
    missing = [key for key in required if key not in payload]
    if missing:
        return {
            "ok": False,
            "error": {
                "code": "INVALID_REQUEST",
                "message": f"missing assessment submission fields: {', '.join(missing)}",
            },
        }
    submissions = payload["submissions"]
    if not isinstance(submissions, list) or not submissions:
        return {
            "ok": False,
            "error": {
                "code": "INVALID_REQUEST",
                "message": "submissions must be a non-empty array",
            },
        }

    try:
        scope = _scope_snapshot(payload)
    except (TypeError, ValueError) as exc:
        return _scope_error("INVALID_SCOPE", str(exc), str(payload.get("run_id") or ""))
    run_id = str(scope["run_id"])
    candidate = payload["candidate"]
    preferences = payload["preferences"]
    manifest = payload["manifest"]
    candidate_id = str(payload.get("candidate_id") or "candidate")
    policy_id = str(payload.get("policy_id") or "policy")
    l1_rules = payload.get("l1_rules")
    research = payload.get("research")
    verification_attempts = payload.get("verification_attempts")
    optional = payload.get("optional_verification_opportunities")

    connection, dependencies = _build_dependencies(
        research=research,
        verification_attempts=verification_attempts,
        optional_verification_opportunities=optional,
    )
    try:
        assessment_repository = dependencies.assessment_repository
        if assessment_repository is None:
            return _scope_error(
                "PERSISTENCE_UNAVAILABLE",
                "assessment repository is unavailable",
                run_id,
            )
        reconciliation = assessment_repository.get_reconciliation(run_id)
        scope_error = _validate_saved_scope(
            payload=payload,
            scope=scope,
            reconciliation=reconciliation,
            repository=assessment_repository,
            require_prepared=True,
        )
        if scope_error is not None:
            return scope_error
        assert reconciliation is not None
        submission_error = _validate_submissions_in_scope(
            submissions,
            _effective_scope_metrics(assessment_repository, reconciliation),
        )
        if submission_error is not None:
            return _scope_error("SUBMISSION_OUTSIDE_SCOPE", submission_error, run_id)
        if _has_finalized_completion(
            assessment_repository,
            dependencies.run_checkpoint_repository,
            run_id,
        ):
            if connection is not None:
                commit(connection)
            replay = assessment_status(
                {"run_id": run_id, "scope_id": scope["scope_id"]}
            )
            replay["idempotent_replay"] = True
            return replay
        try:
            result = run_pipeline(
                run_id=run_id,
                raw_listings=payload.get("raw_listings", []),
                candidate=candidate,
                preferences=preferences,
                manifest=manifest,
                l1_rules=l1_rules,
                dependencies=dependencies,
                candidate_id=candidate_id,
                policy_id=policy_id,
                allow_missing_assessments=True,
                assessment_submissions=submissions,
                scope_to_input_raw_listings=True,
            )
        except AssessmentSubmissionError as exc:
            if connection is not None:
                commit(connection)
            return {
                "ok": False,
                "run_id": run_id,
                "status": "NeedsCorrection",
                "error": {
                    "code": exc.code,
                    "message": str(exc),
                    "correction_required": bool(exc.correction_required),
                    "correction_bound": 1,
                },
            }
        except ValueError as exc:
            if connection is not None:
                commit(connection)
            return {
                "ok": False,
                "run_id": run_id,
                "status": "Failed",
                "error": {
                    "code": "INVALID_SUBMISSION",
                    "message": str(exc),
                    "correction_required": False,
                },
            }
        response = _result_response(
            result=result,
            dependencies=dependencies,
            candidate=candidate,
            preferences=preferences,
            manifest=manifest,
            l1_rules=l1_rules,
            candidate_id=candidate_id,
            policy_id=policy_id,
            scope=scope,
        )
        if connection is not None:
            commit(connection)
        return response
    finally:
        if connection is not None:
            close(connection)