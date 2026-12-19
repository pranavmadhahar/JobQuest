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
from contextlib import AbstractContextManager, ExitStack
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence, cast

from .assessment_repository import (
    AssessmentRepositoryError,
    JsonAssessmentRepository,
)
from .assessment_work_items import (
    AssessmentResult,
    AssessmentWorkItem,
    RunReconciliation,
    is_terminal_assessment_result,
)
from .evaluation import build_evaluation_record
from .jobquest_db import close, commit
from .jobquest_run import build_dependencies
from .llm_context import build_evaluation_prompt, build_l2_prompt
from .llm_calls import JsonLLMCallLedger
from .normalization import normalize_raw_listing
from .opportunity_repository import JsonOpportunityRepository
from .pipeline import (
    AssessmentSubmissionError,
    PipelineDependencies,
    run_pipeline,
)
from .resume_access import discovery_resume_context
from .run_checkpoint import JsonRunCheckpointRepository
from .screening import (
    L1Result,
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
    return None, dependencies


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
    saved = dict(reconciliation.metrics or {})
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
    context = {
        "candidate": payload.get("candidate"),
        "preferences": payload.get("preferences"),
        "manifest": payload.get("manifest"),
        "l1_rules": payload.get("l1_rules"),
        "candidate_id": str(payload.get("candidate_id") or "candidate"),
        "policy_id": str(payload.get("policy_id") or "policy"),
    }
    context_fingerprint = hashlib.sha256(
        json.dumps(
            context,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()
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
        "candidate_id": context["candidate_id"],
        "policy_id": context["policy_id"],
    }


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _required_status(item: AssessmentWorkItem) -> bool:
    return item.status not in {"ASSESSED", "RESOLVED"}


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
    recommendation = str(final.get("recommendation") or "")
    overall = str(final.get("overall_suitability") or "")
    missing = list(final.get("missing_information") or [])
    if final.get("processing_reason"):
        missing.append(str(final["processing_reason"]))
    if recommendation in {"Not Suitable", "Reject"} or overall == "Not Suitable":
        outcome = "NOT_SUITABLE"
    elif recommendation in {"Recommended", "Strong Match"} or overall in {
        "Strong Match",
        "Match",
    }:
        outcome = "SUITABLE"
    else:
        outcome = "INSUFFICIENT_INFORMATION"
    evidence = dict(final.get("evidence") or {})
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
) -> AssessmentResult | None:
    if l2 is None or l2.review_required or l2.retryable or not l2.evidence:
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
            final_eval = next(
                (
                    item
                    for item in reversed(evaluations_for_opportunity)
                    if item.get("stage") == "FINAL"
                    and item.get("finalization_status") == "FINALIZED"
                ),
                None,
            )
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
    declared_unique_count = len(opportunity_ids) + unresolved_identity_count
    remaining_assessments = max(0, declared_unique_count - assessment_result_count)
    scope_metrics = {
        **dict(scope),
        "opportunity_ids": opportunity_ids,
        "provisional_opportunity_ids": sorted(unresolved_by_opportunity),
        "raw_listing_ids": list(coverage.get("raw_listing_ids") or []),
        "raw_record_count": int(scope["raw_record_count"]),
        "unique_opportunity_count": len(opportunity_ids),
        "unresolved_identity_count": unresolved_identity_count,
        "duplicate_raw_listing_count": duplicate_count,
        "work_item_counts": counts,
        "terminal_assessment_count": assessment_result_count,
        "remaining_assessment_count": remaining_assessments,
        "pipeline_status": result.status,
        "status": "IN_PROGRESS",
    }
    reconciliation = RunReconciliation(
        run_id=str(scope["run_id"]),
        declared_unique_count=declared_unique_count,
        preserved_count=0,
        newly_assessed_count=assessment_result_count,
        terminal_assessed_count=assessment_result_count,
        pending_count=remaining_assessments,
        unresolved_identity_count=unresolved_identity_count,
        duplicate_nonjob_invalid_count=duplicate_count,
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
    if counts["remaining_work_items"] or remaining_assessments:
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
            "preserved_assessments": 0,
            "newly_assessed": assessment_result_count,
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
        metrics = dict(reconciliation.metrics or {})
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
        terminal_ids = [
            opportunity_id
            for opportunity_id in opportunity_ids
            if is_terminal_assessment_result(
                repository.current_assessment_result(
                    opportunity_id, candidate_id, policy_id
                )
            )
        ]
        remaining_assessment_ids = sorted(set(opportunity_ids) - set(terminal_ids))
        remaining_assessments = len(remaining_assessment_ids) + int(
            metrics.get("unresolved_identity_count") or 0
        )
        ready = counts["remaining_work_items"] == 0 and remaining_assessments == 0
        return {
            "ok": True,
            "run_id": run_id,
            "status": "ReadyToFinalize" if ready else "Partial",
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
            },
            "counts": {
                **counts,
                "terminal_assessments": len(terminal_ids),
                "remaining_assessments": remaining_assessments,
                "remaining_assessment_opportunity_ids": remaining_assessment_ids,
                "declared_unique_count": reconciliation.declared_unique_count,
                "preserved_assessments": reconciliation.preserved_count,
                "newly_assessed": len(terminal_ids),
            },
            "work_items": [item.to_dict() for item in items],
            "required_submission_ids": [
                f"{item.stage.lower()}:{item.opportunity_id}"
                for item in items
                if _required_status(item)
                and item.stage != "IDENTITY_RECONCILIATION"
            ],
            "reconciliation_status": reconciliation.status,
            "checklist_failures": [],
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
            require_prepared=False,
        )
        if scope_error is not None:
            return scope_error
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
            require_prepared=True,
        )
        if scope_error is not None:
            return scope_error
        assert reconciliation is not None
        submission_error = _validate_submissions_in_scope(
            submissions, reconciliation.metrics
        )
        if submission_error is not None:
            return _scope_error("SUBMISSION_OUTSIDE_SCOPE", submission_error, run_id)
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