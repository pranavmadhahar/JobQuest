"""Hermes-supplied assessment workflow.

This module is the application-facing orchestration used by the JobQuest Hermes
plugin.  It never calls a model, selects a provider, owns fallback/retry, or
starts a proxy.  It prepares deterministic assessment packets/contracts and
persists structured results supplied by Hermes.
"""

from __future__ import annotations

import os
from typing import Any, Mapping, Sequence

from .assessment_repository import JsonAssessmentRepository
from .evaluation import build_evaluation_record
from .jobquest_db import close, commit
from .jobquest_run import build_dependencies
from .llm_context import build_evaluation_prompt, build_l2_prompt
from .llm_calls import JsonLLMCallLedger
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
) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "stage": stage,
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
) -> dict[str, Any]:
    work_items = _work_items_from_result(
        result=result,
        dependencies=dependencies,
        candidate=candidate,
        preferences=preferences,
        manifest=manifest,
        l1_rules=l1_rules,
        candidate_id=candidate_id,
        policy_id=policy_id,
    )
    next_action = (
        "submit"
        if work_items
        else "finalize_or_report"
    )
    return {
        "ok": True,
        "run_id": result.run_id,
        "status": result.status,
        "stages": result.stages,
        "coverage": result.coverage,
        "work_items": work_items,
        "next_action": next_action,
        "checklist_failures": result.checklist_failures,
        "errors": result.errors,
    }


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

    run_id = str(payload["run_id"])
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
        )
        if connection is not None:
            commit(connection)
        return _result_response(
            result=result,
            dependencies=dependencies,
            candidate=candidate,
            preferences=preferences,
            manifest=manifest,
            l1_rules=l1_rules,
            candidate_id=candidate_id,
            policy_id=policy_id,
        )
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

    run_id = str(payload["run_id"])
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
        if connection is not None:
            commit(connection)
        return _result_response(
            result=result,
            dependencies=dependencies,
            candidate=candidate,
            preferences=preferences,
            manifest=manifest,
            l1_rules=l1_rules,
            candidate_id=candidate_id,
            policy_id=policy_id,
        )
    finally:
        if connection is not None:
            close(connection)