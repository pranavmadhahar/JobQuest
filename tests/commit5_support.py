"""Shared synthetic fixtures for the Commit 5 assessment regression suite.

The helpers intentionally use the public assessment workflow. They never call
a model, provider, external service, or production database.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from scripts.assessment_repository import JsonAssessmentRepository
from scripts.assessment_workflow import (
    assessment_status,
    finalize_assessment,
    prepare_assessment,
    submit_assessment,
)

MANIFEST = str(Path(__file__).resolve().parents[1] / "references" / "manifest.yaml")


def raw(
    job_id: str,
    *,
    title: str = "Engineer",
    company: str = "Acme",
    **overrides: Any,
) -> dict[str, Any]:
    item = {
        "source_id": "jooble",
        "source_job_id": job_id,
        "job_url": f"https://example.com/jobs/{job_id}",
        "canonical_url": f"https://example.com/jobs/{job_id}",
        "job_title": title,
        "company": company,
        "location": "Remote",
        "description": "Python FastAPI PostgreSQL",
        "employment_type": "Full-time",
        "technical_alignment": "Strong",
        "experience_eligibility": "Strong",
        "experience_flexibility": "Confirmed Flexible",
        "employer_attribution": "Direct employer",
        "confidence": "High",
        "retrieved_at": "2026-12-18T00:00:00Z",
    }
    item.update(overrides)
    return item


def raw_without_identity(
    title: str,
    company: str,
    *,
    description: str = "Python FastAPI PostgreSQL",
) -> dict[str, Any]:
    item = raw("ambiguous", title=title, company=company, description=description)
    for key in ("job_url", "canonical_url", "source_job_id", "source_posting_id"):
        item.pop(key, None)
    return item


def payload(
    run_id: str,
    raw_listings: list[dict[str, Any]],
    *,
    l1_rules: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "run_id": run_id,
        "raw_listings": raw_listings,
        "candidate": {"schema_version": 1},
        "preferences": {},
        "manifest": MANIFEST,
    }
    if l1_rules is not None:
        data["l1_rules"] = l1_rules
    return data


def l1_rule(
    rule_id: str,
    field: str,
    operator: str,
    value: Any,
    *,
    reason_code: str,
    reason_summary: str,
) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "field": field,
        "operator": operator,
        "value": value,
        "reason_code": reason_code,
        "reason_summary": reason_summary,
    }


def l2_retain(opportunity_id: str) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "outcome": "RETAIN",
        "exclusion_rule_id": "",
        "exclusion_reason_codes": [],
        "evidence": {"basis": "synthetic_test"},
    }


def l2_exclude(
    opportunity_id: str,
    *,
    rule_id: str = "COMMIT5_RULE",
    codes: tuple[str, ...] = ("synthetic_rule",),
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "outcome": "EXCLUDE",
        "exclusion_rule_id": rule_id,
        "exclusion_reason_codes": list(codes),
        "evidence": evidence or {"basis": "synthetic_test", "source": "job_description"},
    }


def l2_defer(
    opportunity_id: str,
    *,
    processing_reason: str = "material job information is missing",
    missing: tuple[str, ...] = ("required qualification details",),
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "outcome": "DEFER",
        "exclusion_rule_id": "",
        "exclusion_reason_codes": [],
        "processing_reason": processing_reason,
        "missing_information": list(missing),
        "evidence": evidence or {"basis": "synthetic_test", "source": "job_description"},
    }


def evaluation(
    opportunity_id: str,
    *,
    stage: str = "FINAL",
    overall: str = "Strong Match",
    recommendation: str = "Recommended",
    missing: list[str] | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    item = {
        "opportunity_id": opportunity_id,
        "technical_alignment": "Strong",
        "experience_eligibility": "Strong",
        "overall_suitability": overall,
        "recommendation": recommendation,
        "confidence": "High",
        "experience_flexibility": "Confirmed Flexible",
        "employer_attribution": "Direct employer",
        "mandatory_barrier": False,
        "reason_codes": [],
        "evidence": {"basis": "synthetic_test"},
        "professional_summary": "summary",
        "project_summary": "projects",
        "explanation": "explanation",
        "key_gaps": "none",
        "stage": stage,
    }
    if missing is not None:
        item["missing_information"] = missing
        if missing:
            item["evidence"] = {**item["evidence"], "limitations": list(missing)}
    item.update(overrides)
    return item


def attempts() -> list[dict[str, Any]]:
    return [
        {"dimension": "accessibility", "attempted": True, "outcome": "reachable"},
        {"dimension": "listing_activity", "attempted": True, "outcome": "active"},
        {
            "dimension": "application_destination",
            "attempted": True,
            "outcome": "verified_accepting",
        },
    ]


def common(payload_data: dict[str, Any], opportunity_ids: list[str]) -> dict[str, Any]:
    return {
        "verification_attempts": {
            opportunity_id: attempts() for opportunity_id in opportunity_ids
        },
        "research": {
            opportunity_id: {"basis": "synthetic_test"}
            for opportunity_id in opportunity_ids
        },
    }


def submit(
    payload_data: dict[str, Any],
    submissions: list[dict[str, Any]],
    common_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    request = dict(payload_data)
    if common_data:
        request.update(common_data)
    request["submissions"] = submissions
    return submit_assessment(request)


def prepare(payload_data: dict[str, Any]) -> dict[str, Any]:
    return prepare_assessment(payload_data)


def status(run_id: str) -> dict[str, Any]:
    return assessment_status({"run_id": run_id})


def finalize(run_id: str) -> dict[str, Any]:
    return finalize_assessment({"run_id": run_id})


def protect(
    run_id: str, assessments: list[dict[str, Any]]
) -> dict[str, Any]:
    from scripts.assessment_workflow import protect_historical_assessments

    return protect_historical_assessments(
        {"run_id": run_id, "assessments": assessments}
    )


def repository() -> JsonAssessmentRepository:
    return JsonAssessmentRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "assessments.json"
    )


def ledger() -> list[dict[str, Any]]:
    return json.loads(
        (Path(os.environ["JOBQUEST_DATA_DIR"]) / "ledger.json").read_text(
            encoding="utf-8"
        )
    )


def current(opportunity_id: str):
    return repository().current_assessment_result(
        opportunity_id, "candidate", "policy"
    )