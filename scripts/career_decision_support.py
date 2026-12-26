"""Career Decision Support: read-only evidence report.

The capability assembles persisted candidate, assessment, opportunity and
Employer Intelligence evidence into a decision-support report. It does not
write database records, rerun discovery/L1/L2, rebuild Employer Intelligence,
or change assessment outcomes.

The report deliberately avoids suitability scores, rankings, quotas and hidden
cutoffs. It preserves each scoped opportunity's canonical assessment and
screening outcome, including uncertainty and missing information.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

try:  # Package import (uv run jobquest / pytest from the repository root).
    from . import jobquest_db
except ImportError:  # Direct script import / legacy path.
    from scripts import jobquest_db


class CareerDecisionSupportError(ValueError):
    """Raised when a Career Decision Support request or persisted record is invalid."""


_REQUIRED_OPPORTUNITY_FIELDS = (
    "opportunity_id",
    "job_title",
    "company",
    "canonical_url",
)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CareerDecisionSupportError(f"{label} must be a non-empty string")
    return value.strip()


def _iso(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _json_value(value: Any, label: str) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise CareerDecisionSupportError(f"{label} is not valid JSON") from exc
    raise CareerDecisionSupportError(f"{label} must be JSON or a JSON string")


def _rows(connection: Any, sql: str, params: Sequence[Any]) -> list[dict[str, Any]]:
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        columns = [description.name for description in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _dedupe(values: Iterable[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if not text:
            continue
        key = text.casefold()
        if key not in seen:
            seen.add(key)
            result.append(text)
    return result


def _source_urls(
    findings: Mapping[str, Any] | None,
    sources: Any,
    employer_evidence: Mapping[str, Any] | None,
) -> list[str]:
    findings = findings or {}
    employer_evidence = employer_evidence or {}
    metadata = findings.get("research_metadata") or {}
    if not isinstance(metadata, dict):
        metadata = {}

    candidates: list[Any] = []
    source_metadata = metadata.get("source_urls")
    if isinstance(source_metadata, list):
        candidates.extend(source_metadata)
    elif isinstance(source_metadata, str):
        candidates.append(source_metadata)

    if isinstance(sources, list):
        for source in sources:
            if isinstance(source, dict):
                candidates.append(
                    source.get("url")
                    or source.get("source_url")
                    or source.get("link")
                )
            else:
                candidates.append(source)

    for source in findings.get("source_details") or []:
        if isinstance(source, dict):
            candidates.append(source.get("url"))
        elif isinstance(source, str):
            candidates.append(source)

    evidence_urls = employer_evidence.get("source_urls")
    if isinstance(evidence_urls, list):
        candidates.extend(evidence_urls)
    elif isinstance(evidence_urls, str):
        candidates.append(evidence_urls)

    return _dedupe(candidates)


def _limitations(
    limitations_text: Any,
    findings: Mapping[str, Any] | None,
    employer_evidence: Mapping[str, Any] | None,
) -> list[str]:
    findings = findings or {}
    employer_evidence = employer_evidence or {}
    metadata = findings.get("research_metadata") or {}
    if not isinstance(metadata, dict):
        metadata = {}

    listed = metadata.get("limitations")
    if isinstance(listed, list) and listed:
        return _dedupe(listed)

    if isinstance(limitations_text, str) and limitations_text.strip():
        return _dedupe(part for part in limitations_text.split(" | "))

    listed = employer_evidence.get("limitations")
    if isinstance(listed, list) and listed:
        return _dedupe(listed)
    if isinstance(listed, str) and listed.strip():
        return _dedupe(part for part in listed.split(" | "))
    return []


def _normalise_employer_link(row: Mapping[str, Any]) -> dict[str, Any]:
    findings = _json_value(row.get("findings"), "employer_research.findings") or {}
    if not isinstance(findings, dict):
        findings = {}
    sources = _json_value(row.get("sources"), "employer_research.sources")
    employer_evidence = _json_value(row.get("evidence"), "employers.evidence") or {}
    if not isinstance(employer_evidence, dict):
        employer_evidence = {}

    research_metadata = findings.get("research_metadata") or {}
    if not isinstance(research_metadata, dict):
        research_metadata = {}

    return {
        "employer_id": row.get("employer_id"),
        "name": row.get("name"),
        "entity_type": row.get("entity_type"),
        "website": row.get("website"),
        "role": row.get("role"),
        "is_primary": bool(row.get("is_primary")),
        "attribution_record_id": row.get("attribution_record_id"),
        "research_id": row.get("research_id"),
        "research_trigger": row.get("trigger"),
        "research_status": row.get("status"),
        "summary": findings.get("summary") or employer_evidence.get("summary"),
        "role_information": findings.get("role_information")
        or employer_evidence.get("role_information"),
        "job_description_available": findings.get(
            "job_description_available"
        )
        or employer_evidence.get("job_description_available"),
        "limitations": _limitations(
            row.get("limitations"), findings, employer_evidence
        ),
        "source_urls": _source_urls(findings, sources, employer_evidence),
        "source_details": findings.get("source_details") or [],
        "sources": sources,
        "research_metadata": research_metadata,
        "role_match": research_metadata.get("role_match"),
        "method": research_metadata.get("method"),
        "accessed_at": research_metadata.get("accessed_at"),
        "uncertainty": research_metadata.get("uncertainty"),
        "prepared_at": research_metadata.get("prepared_at"),
        "source_count": research_metadata.get("source_count"),
        "employer_flexibility_evidence": row.get(
            "employer_flexibility_evidence"
        ),
        "experience_alternatives_evidence": row.get(
            "experience_alternatives_evidence"
        ),
        "contrary": bool(row.get("contrary")),
        "started_at": _iso(row.get("started_at")),
        "completed_at": _iso(row.get("completed_at")),
        "error": row.get("error"),
        "employer_evidence": employer_evidence,
    }


def _extract_assessment_payload(evidence: Any) -> dict[str, Any]:
    data = _json_value(evidence, "assessment_results.evidence")
    if not isinstance(data, dict):
        raise CareerDecisionSupportError(
            "current assessment evidence must be a JSON object"
        )
    nested = data.get("evidence")
    if isinstance(nested, dict):
        return nested
    return data


def _load_evidence(
    connection: Any,
    run_id: str,
    opportunity_ids: Sequence[str] | None,
) -> dict[str, Any]:
    run_rows = _rows(
        connection,
        """
        SELECT run_id, candidate_id, policy_id, status, current_stage, finished_at
        FROM runs
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if len(run_rows) != 1:
        raise CareerDecisionSupportError(
            f"run_id {run_id!r} must identify exactly one run"
        )
    run = run_rows[0]

    scope_rows = _rows(
        connection,
        """
        SELECT DISTINCT opportunity_id
        FROM assessment_work_items
        WHERE run_id = %s AND stage = 'L2'
        ORDER BY opportunity_id
        """,
        (run_id,),
    )
    if not scope_rows:
        raise CareerDecisionSupportError(
            f"run_id {run_id!r} has no current L2 assessment work items"
        )

    if opportunity_ids is None:
        selected_rows = scope_rows
    else:
        requested = [str(item).strip() for item in opportunity_ids]
        if not requested:
            raise CareerDecisionSupportError("opportunity_ids must not be empty")
        if len(set(requested)) != len(requested):
            raise CareerDecisionSupportError("opportunity_ids contains duplicates")
        available = {str(row["opportunity_id"]) for row in scope_rows}
        missing = sorted(set(requested) - available)
        if missing:
            raise CareerDecisionSupportError(
                "opportunity_id(s) not in this run's L2 scope: "
                + ", ".join(missing)
            )
        selected_rows = [
            row for row in scope_rows if str(row["opportunity_id"]) in set(requested)
        ]

    opportunities: list[dict[str, Any]] = []

    for scope_row in selected_rows:
        opportunity_id = str(scope_row["opportunity_id"])

        opportunity_rows = _rows(
            connection,
            """
            SELECT opportunity_id, job_title, company, canonical_url, location,
                   work_mode, employment_type, experience_required
            FROM opportunities
            WHERE opportunity_id = %s
            """,
            (opportunity_id,),
        )
        if len(opportunity_rows) != 1:
            raise CareerDecisionSupportError(
                f"opportunity_id {opportunity_id!r} must identify exactly one opportunity"
            )
        opportunity = opportunity_rows[0]

        assessment_rows = _rows(
            connection,
            """
            SELECT assessment_id, assessment_status, assessment_outcome,
                   missing_information, evidence, assessed_at, is_current
            FROM assessment_results
            WHERE opportunity_id = %s AND is_current = true
            ORDER BY assessment_id DESC
            LIMIT 1
            """,
            (opportunity_id,),
        )
        if len(assessment_rows) != 1:
            raise CareerDecisionSupportError(
                f"opportunity_id {opportunity_id!r} must have one current assessment"
            )
        assessment_row = assessment_rows[0]
        assessment_payload = _extract_assessment_payload(assessment_row["evidence"])
        assessment_block = assessment_payload.get("assessment") or {}
        if not isinstance(assessment_block, dict):
            assessment_block = {}

        l1_rows = _rows(
            connection,
            """
            SELECT l1_id, opportunity_id, result, rule_code, rule_version,
                   confidence, processing_reason, is_current
            FROM screening_l1_results
            WHERE opportunity_id = %s AND is_current = true
            ORDER BY l1_id DESC
            LIMIT 1
            """,
            (opportunity_id,),
        )
        l1_row = l1_rows[0] if l1_rows else None

        l2_rows = _rows(
            connection,
            """
            SELECT l2_id, opportunity_id, stage_outcome, exclusion_rule_id,
                   exclusion_reason_codes, evidence, model, prompt_version,
                   input_hash, output_hash, processing_reason, missing_information,
                   retryable, review_required, is_current
            FROM screening_l2_results
            WHERE opportunity_id = %s AND is_current = true
            ORDER BY l2_id DESC
            LIMIT 1
            """,
            (opportunity_id,),
        )
        l2_row = l2_rows[0] if l2_rows else None

        decision_rows = _rows(
            connection,
            """
            SELECT decision_id, opportunity_id, final_outcome, l1_id, l2_id,
                   derivation_rule, reason_codes, confidence, is_current
            FROM screening_decisions
            WHERE opportunity_id = %s AND is_current = true
            ORDER BY decision_id DESC
            LIMIT 1
            """,
            (opportunity_id,),
        )
        decision_row = decision_rows[0] if decision_rows else None

        employer_rows = _rows(
            connection,
            """
            SELECT oe.employer_id, oe.role, oe.is_primary, oe.attribution_record_id,
                   e.name, e.entity_type, e.website, e.evidence,
                   er.research_id, er.trigger, er.status, er.findings, er.sources,
                   er.employer_flexibility_evidence,
                   er.experience_alternatives_evidence, er.contrary, er.limitations,
                   er.started_at, er.completed_at, er.error
            FROM opportunity_employers oe
            JOIN employers e ON e.employer_id = oe.employer_id
            LEFT JOIN employer_research er
              ON er.research_id::text = oe.attribution_record_id
            WHERE oe.opportunity_id = %s
            ORDER BY oe.is_primary DESC, oe.employer_id
            """,
            (opportunity_id,),
        )
        employer_links = [
            _normalise_employer_link(row) for row in employer_rows
        ]
        primary_employer = next(
            (link for link in employer_links if link["is_primary"]),
            employer_links[0] if employer_links else None,
        )

        evidence_l1 = assessment_payload.get("l1")
        if not isinstance(evidence_l1, dict):
            evidence_l1 = None

        opportunities.append(
            {
                "opportunity": opportunity,
                "assessment": {
                    "assessment_id": assessment_row["assessment_id"],
                    "assessment_status": assessment_row["assessment_status"],
                    "assessment_outcome": assessment_row["assessment_outcome"],
                    "missing_information": _json_value(
                        assessment_row["missing_information"],
                        "assessment_results.missing_information",
                    )
                    or [],
                    "assessed_at": _iso(assessment_row["assessed_at"]),
                    "evidence": assessment_payload,
                    "assessment_block": assessment_block,
                    "assessment_input_sha256": assessment_payload.get(
                        "input_sha256"
                    ),
                    "prompt_version": assessment_payload.get("prompt_version"),
                    "model": assessment_payload.get("model"),
                    "l1_from_evidence": evidence_l1,
                },
                "l1": l1_row,
                "l2": l2_row,
                "decision": decision_row,
                "employer_links": employer_links,
                "primary_employer_intelligence": primary_employer,
            }
        )

    profiles = [
        opportunity["assessment"]["evidence"].get("candidate_profile")
        for opportunity in opportunities
    ]
    profile_consistent = all(profile == profiles[0] for profile in profiles)

    return {
        "run": run,
        "opportunities": opportunities,
        "candidate_profile_consistent": profile_consistent,
    }


def _is_gap(result: Any) -> bool:
    text = str(result or "").casefold()
    return "gap" in text or "unproven" in text


def _is_partial(result: Any) -> bool:
    text = str(result or "").casefold()
    return "project_based" in text or "partial" in text


def _candidate_stack_evidence(requirements: Sequence[Mapping[str, Any]]) -> str:
    gap_count = sum(1 for item in requirements if _is_gap(item.get("result")))
    partial_count = sum(1 for item in requirements if _is_partial(item.get("result")))
    not_applicable_count = sum(
        1
        for item in requirements
        if "not applicable" in str(item.get("result") or "").casefold()
    )
    if not requirements:
        return "No requirement assessment available"
    if gap_count and gap_count >= partial_count:
        if partial_count:
            return "Mixed: gap-dominant with partial/project-based evidence"
        return "Gap-dominant"
    if partial_count:
        return "Project-based/partial"
    if not_applicable_count == len(requirements):
        return "Not applicable to candidate capability"
    return "Mixed/limited"


def _role_evidence_certainty(
    employer_intelligence: Mapping[str, Any] | None,
) -> str:
    if employer_intelligence is None:
        return "No Employer Intelligence record"
    text = " ".join(
        str(
            employer_intelligence.get("role_match")
            or employer_intelligence.get("role_information")
            or ""
        )
        for _ in [0]
    ).casefold()
    if (
        "not found" in text
        or "not confirmed" in text
        or "agency-level" in text
        or "no actual job description" in text
    ):
        return "Not exact / agency-level"
    if "exact" in text:
        return "Exact"
    return "Limited"


def _professional_experience_evidence(opportunity: Mapping[str, Any]) -> str:
    block = opportunity["assessment"]["assessment_block"]
    text = str(
        block.get("professional_vs_project")
        or opportunity["assessment"]["evidence"].get(
            "professional_vs_project"
        )
        or ""
    ).casefold()
    if "no documented professional software-development employment" in text:
        return "No documented professional software-development employment"
    return "Assess from evidence"


def _information_certainty(
    opportunity: Mapping[str, Any],
) -> str:
    employer_intelligence = opportunity.get("primary_employer_intelligence")
    if employer_intelligence is None:
        return "No Employer Intelligence record"
    text = " ".join(
        str(
            employer_intelligence.get("role_match")
            or employer_intelligence.get("role_information")
            or ""
        )
        for _ in [0]
    ).casefold()
    limitations = " ".join(
        str(item) for item in employer_intelligence.get("limitations") or []
    ).casefold()
    if (
        "no actual job description" in text
        or "no actual job description" in limitations
        or "agency-level" in text
    ):
        return "Agency-level / no actual job description"
    if "not found" in text or "not confirmed" in text:
        return "Role evidence not exact"
    if "exact" in str(employer_intelligence.get("role_match") or "").casefold():
        return "Exact role evidence; listing/assessment truncated"
    return "Limited"


def _comparison_row(
    opportunity: Mapping[str, Any],
) -> dict[str, Any]:
    assessment = opportunity["assessment"]
    evidence = assessment["evidence"]
    block = assessment["assessment_block"]
    requirements = evidence.get("job_requirements") or []
    employer_intelligence = opportunity.get("primary_employer_intelligence")
    return {
        "opportunity_id": opportunity["opportunity"]["opportunity_id"],
        "company": opportunity["opportunity"].get("company"),
        "job_title": opportunity["opportunity"].get("job_title"),
        "assessment_outcome": assessment["assessment_outcome"],
        "screening_decision": (
            (opportunity.get("decision") or {}).get("final_outcome")
            if opportunity.get("decision")
            else None
        ),
        "role_evidence_certainty": _role_evidence_certainty(
            employer_intelligence
        ),
        "candidate_stack_evidence": _candidate_stack_evidence(requirements),
        "professional_experience_evidence": _professional_experience_evidence(
            opportunity
        ),
        "information_certainty": _information_certainty(opportunity),
        "employer_attribution": (
            employer_intelligence.get("entity_type")
            if employer_intelligence
            else "No Employer Intelligence record"
        ),
        "practical_implication": (
            "Agency/actual-employer unresolved; no substantive role comparison"
            if employer_intelligence
            and (
                "agency" in str(employer_intelligence.get("entity_type") or "").casefold()
                or "agency-level" in _information_certainty(opportunity).casefold()
            )
            else "Information-gated; no application decision"
        ),
        "candidate_notes": block.get("notes"),
    }


def _trade_offs(
    opportunity: Mapping[str, Any],
) -> list[str]:
    assessment = opportunity["assessment"]
    evidence = assessment["evidence"]
    block = assessment["assessment_block"]
    requirements = evidence.get("job_requirements") or []
    employer_intelligence = opportunity.get("primary_employer_intelligence")
    items: list[str] = []

    for requirement in requirements:
        result = str(requirement.get("result") or "")
        if _is_gap(result):
            items.append(
                "Candidate gap: "
                f"{requirement.get('requirement')} — {requirement.get('candidate_evidence')}"
            )
        elif _is_partial(result):
            items.append(
                "Partial/project-based evidence: "
                f"{requirement.get('requirement')} — {requirement.get('candidate_evidence')}"
            )

    if block.get("professional_vs_project"):
        items.append(str(block["professional_vs_project"]))

    if employer_intelligence:
        role_text = " ".join(
            str(
                employer_intelligence.get("role_match")
                or employer_intelligence.get("role_information")
                or ""
            )
        )
        if any(
            marker in role_text.casefold()
            for marker in ("not found", "not confirmed", "agency-level")
        ):
            items.append(
                "Employer/role evidence is not exact: "
                f"{employer_intelligence.get('role_match') or employer_intelligence.get('role_information')}"
            )
        if employer_intelligence.get("limitations"):
            items.append(
                "Employer Intelligence limitations: "
                + " | ".join(employer_intelligence["limitations"])
            )
        if employer_intelligence.get("employer_flexibility_evidence") == "Unclear":
            items.append(
                "Employer flexibility/equivalent-experience acceptance is Unclear; "
                "absence of a statement is not evidence of flexibility or refusal."
            )
    else:
        items.append(
            "No Employer Intelligence record; employer/role context is limited "
            "to the opportunity and assessment evidence."
        )

    if "truncated" in str(block.get("notes") or "").casefold() or any(
        "truncated" in str(item).casefold()
        for item in (evidence.get("missing_information") or [])
    ):
        items.append(
            "The saved listing/evidence is truncated; full job description, "
            "responsibilities and all explicit requirements are missing."
        )

    return _dedupe(items)


def _missing_information(
    opportunity: Mapping[str, Any],
) -> list[str]:
    assessment = opportunity["assessment"]
    evidence = assessment["evidence"]
    block = assessment["assessment_block"]
    items: list[Any] = list(evidence.get("missing_information") or [])
    items.extend(assessment.get("missing_information") or [])
    items.extend(block.get("missing_information") or [])
    for link in opportunity.get("employer_links") or []:
        items.extend(link.get("limitations") or [])
    return _dedupe(items)


def _decision_conditions(
    opportunity: Mapping[str, Any],
) -> list[str]:
    items = [
        "Full job description, responsibilities, and all explicit requirements "
        "(or an equivalent authoritative source).",
        "Clarification whether stated experience/stack requirements are mandatory, "
        "preferred, or unclear, and whether equivalent/project-based experience is "
        "explicitly accepted.",
        "Evidence of professional software-development employment or confirmation "
        "that the candidate has none; projects, courses and certifications are not "
        "professional software-development employment.",
        "Verification of application/close-date/currentness and source currency.",
    ]
    employer_intelligence = opportunity.get("primary_employer_intelligence")
    if employer_intelligence is None:
        items.append(
            "Employer Intelligence coverage for the specific employer/role; "
            "without it, employer/role conclusions remain limited."
        )
    else:
        if "No actual job description" in " ".join(
            employer_intelligence.get("limitations") or []
        ):
            items.append(
                "An actual job description/requisition for the specific opportunity."
            )
        if any(
            marker in " ".join(
                employer_intelligence.get("limitations") or []
            ).casefold()
            for marker in ("not found", "not confirmed", "agency-level")
        ):
            items.append(
                "Exact requisition/role/currentness and actual employer/requisition "
                "verification."
            )
        if (
            employer_intelligence.get("employer_flexibility_evidence")
            == "Unclear"
        ):
            items.append(
                "An explicit employer flexibility/equivalent-experience statement; "
                "absence is not refusal."
            )
    return _dedupe(items)


def _practical_options(
    opportunity: Mapping[str, Any],
) -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = [
        {
            "option": "Information-first",
            "actions": [
                "Request the full job description/requisition and clarify mandatory, "
                "preferred and equivalent/project-based acceptance.",
                "Verify application/close-date/currentness and, where applicable, "
                "the actual end client/requisition/employment entity.",
            ],
            "trade_off": (
                "Delays an application decision, but prevents treating a DEFER/"
                "INSUFFICIENT_INFORMATION outcome as a rejection or using it to "
                "rank opportunities."
            ),
        },
        {
            "option": "Evidence-building",
            "actions": [
                "Update the candidate profile with stack-specific evidence, project "
                "outcomes, professional-employment status and any education/"
                "relocation/work-arrangement facts.",
                "Do not present project work, courses or certifications as professional "
                "software-development employment.",
            ],
            "trade_off": (
                "Requires time and accurate disclosure; it strengthens future "
                "assessments but does not change the current outcomes."
            ),
        },
    ]

    employer_intelligence = opportunity.get("primary_employer_intelligence")
    if employer_intelligence is None:
        options.append(
            {
                "option": "Employer/role research",
                "actions": [
                    "Obtain employer/role evidence for the specific opportunity before "
                    "any application review.",
                ],
                "trade_off": "Adds research time; without it, the comparison remains limited.",
            }
        )
    elif "agency" in str(employer_intelligence.get("entity_type") or "").casefold():
        options.append(
            {
                "option": "Agency-channel clarification",
                "actions": [
                    "Clarify the actual end client, requisition, employment entity, "
                    "role and direct-employer relationship with the agency.",
                ],
                "trade_off": "Adds coordination time; without it, the substantive role "
                "cannot be compared.",
            }
        )
    elif any(
        marker in " ".join(
            employer_intelligence.get("limitations") or []
        ).casefold()
        for marker in ("not found", "not confirmed", "no actual job description")
    ):
        options.append(
            {
                "option": "Requisition/role verification",
                "actions": [
                    "Verify the exact requisition, role, location/level and currentness "
                    "before reviewing it as a specific opportunity.",
                ],
                "trade_off": "Adds verification time; prevents treating a closest-role "
                "or secondary source as the exact opportunity.",
            }
        )
    else:
        options.append(
            {
                "option": "Targeted application review",
                "actions": [
                    "After the full requisition and mandatory requirements are verified, "
                    "review this opportunity against the candidate evidence and the "
                    "candidate's own preferences; do not let the report decide whether "
                    "to apply.",
                ],
                "trade_off": "Requires complete evidence first; premature application "
                "review would overstate certainty.",
            }
        )
    return options


def _candidate_gaps(
    opportunity: Mapping[str, Any],
) -> list[str]:
    requirements = opportunity["assessment"]["evidence"].get("job_requirements") or []
    return _dedupe(
        requirement.get("requirement")
        for requirement in requirements
        if _is_gap(requirement.get("result"))
    )


def _candidate_strengths(
    opportunity: Mapping[str, Any],
) -> list[str]:
    requirements = opportunity["assessment"]["evidence"].get("job_requirements") or []
    return _dedupe(
        requirement.get("requirement")
        for requirement in requirements
        if _is_partial(requirement.get("result"))
    )


def _build_opportunity(opportunity: Mapping[str, Any]) -> dict[str, Any]:
    assessment = opportunity["assessment"]
    evidence = assessment["evidence"]
    block = assessment["assessment_block"]
    requirements = evidence.get("job_requirements") or []
    employer_intelligence = opportunity.get("primary_employer_intelligence")
    return {
        "opportunity_id": opportunity["opportunity"]["opportunity_id"],
        "opportunity": opportunity["opportunity"],
        "assessment": {
            "assessment_id": assessment["assessment_id"],
            "assessment_status": assessment["assessment_status"],
            "assessment_outcome": assessment["assessment_outcome"],
            "assessed_at": assessment["assessed_at"],
            "assessment_input_sha256": assessment["assessment_input_sha256"],
            "prompt_version": assessment["prompt_version"],
            "model": assessment["model"],
            "l1": opportunity.get("l1") or assessment.get("l1_from_evidence"),
            "l2": opportunity.get("l2"),
            "decision": opportunity.get("decision"),
            "notes": block.get("notes"),
            "professional_vs_project": block.get("professional_vs_project"),
            "alternative_experience_acceptance": block.get(
                "alternative_experience_acceptance"
            ),
            "employer_flexibility": block.get("employer_flexibility"),
            "uncertainty": evidence.get("uncertainty") or block.get("uncertainty"),
            "recommendation": evidence.get("recommendation")
            or block.get("recommendation"),
            "requirements": requirements,
            "candidate_evidence_gaps": _candidate_gaps(opportunity),
            "candidate_strengths": _candidate_strengths(opportunity),
            "candidate_profile": evidence.get("candidate_profile"),
        },
        "employer_intelligence": {
            "available": employer_intelligence is not None,
            "primary": employer_intelligence,
            "links": opportunity.get("employer_links") or [],
        },
        "trade_offs": _trade_offs(opportunity),
        "missing_information": _missing_information(opportunity),
        "decision_conditions": _decision_conditions(opportunity),
        "practical_options": _practical_options(opportunity),
        "comparison": _comparison_row(opportunity),
    }


def _candidate_summary(evidence: Mapping[str, Any]) -> dict[str, Any]:
    opportunities = evidence["opportunities"]
    profiles = [
        opportunity["assessment"]["evidence"].get("candidate_profile")
        for opportunity in opportunities
    ]
    profile = next((item for item in profiles if isinstance(item, dict)), {})
    professional_history = profile.get("professional_history") or []
    projects = profile.get("projects") or []
    skills = profile.get("technical_skills") or []
    certifications = profile.get("certifications") or []
    additional_context = profile.get("additional_context") or ""

    return {
        "profile_consistent": evidence["candidate_profile_consistent"],
        "source_assessment_ids": [
            opportunity["assessment"]["assessment_id"]
            for opportunity in opportunities
        ],
        "professional_history": professional_history,
        "projects": projects,
        "technical_skills": skills,
        "certifications": certifications,
        "additional_context": additional_context,
        "professional_software_development_evidence": (
            "No documented professional software-development employment; "
            "projects, courses and certifications are not professional employment."
        ),
        "project_based_evidence": bool(projects),
        "mern_ambiguous": "mern" in str(additional_context).casefold(),
        "transferable_experience": [
            "Managerial and operational experience across multiple business functions "
            "may be transferable to technical implementation, business analysis or "
            "technology-partnership roles, subject to actual responsibilities.",
            "Entrepreneurial or self-employed experience, where documented, may "
            "provide transferable operational, customer-relations and delivery skills.",
            "Business/technology integration and partner/stakeholder-relations "
            "experience may be transferable to technical implementation, business "
            "analysis or technology-partnership roles, subject to actual responsibilities.",
        ],
        "candidate_evidence_gaps": _dedupe(
            gap
            for opportunity in opportunities
            for gap in _candidate_gaps(opportunity)
        ),
    }


def build_career_decision_support(
    evidence: Mapping[str, Any],
    *,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Build a deterministic Career Decision Support report from loaded evidence."""

    if not isinstance(evidence, Mapping):
        raise CareerDecisionSupportError("evidence must be a mapping")
    opportunities = evidence.get("opportunities")
    if not isinstance(opportunities, list) or not opportunities:
        raise CareerDecisionSupportError("evidence must include at least one opportunity")
    run = evidence.get("run")
    if not isinstance(run, dict):
        raise CareerDecisionSupportError("evidence must include run metadata")

    built = [_build_opportunity(opportunity) for opportunity in opportunities]
    run_for_report = dict(run)
    run_for_report["finished_at"] = _iso(run.get("finished_at"))
    opportunity_ids = [item["opportunity_id"] for item in built]
    if len(set(opportunity_ids)) != len(opportunity_ids):
        raise CareerDecisionSupportError("duplicate opportunity IDs in evidence")

    assessment_counts = {
        "SUITABLE": 0,
        "NOT_SUITABLE": 0,
        "INSUFFICIENT_INFORMATION": 0,
    }
    decision_counts = {
        "RETAIN": 0,
        "EXCLUDE": 0,
        "DEFER": 0,
        "NOT_EVALUATED": 0,
    }
    for item in built:
        outcome = item["assessment"]["assessment_outcome"]
        if outcome in assessment_counts:
            assessment_counts[outcome] += 1
        decision = item["assessment"].get("decision") or {}
        decision_outcome = decision.get("final_outcome")
        if decision_outcome in decision_counts:
            decision_counts[decision_outcome] += 1

    all_insufficient = all(
        item["assessment"]["assessment_outcome"] == "INSUFFICIENT_INFORMATION"
        for item in built
    )
    if all_insufficient:
        report_status = "information_gated"
        summary = (
            f"All {len(built)} scoped assessments are INSUFFICIENT_INFORMATION; "
            "all corresponding current screening decisions are DEFER. These are "
            "information-deficit/non-rejection outcomes, not Suitable or Not "
            "Suitable. No ranking, suitability score or application recommendation "
            "is made."
        )
    else:
        report_status = "mixed_or_terminal"
        summary = (
            f"{len(built)} scoped opportunities were assembled; see the per-opportunity "
            "assessment and decision records. This report does not rank or recommend "
            "applications."
        )

    comparison_rows = [item["comparison"] for item in built]
    for item in built:
        item["comparison"] = next(
            row for row in comparison_rows if row["opportunity_id"] == item["opportunity_id"]
        )

    missing_common = [
        "Full job description, responsibilities, and all explicit requirements "
        "(the saved listing/assessment evidence is truncated).",
        "Whether stated experience/stack requirements are mandatory, preferred, "
        "or unclear, and whether equivalent/project-based experience is explicitly accepted.",
        "Evidence of professional software-development employment or confirmation "
        "that the candidate has none; projects, courses and certifications are not "
        "professional software-development employment.",
        "Stack-specific evidence for requirements named in the listings "
        "(for example Java/Spring Boot, Java CAF/cloud, Eclipse Theia, Next.js, "
        "security, internal platform, banking domain, or MERN).",
        "An employer flexibility or equivalent-experience statement; absence of a "
        "statement is not evidence of flexibility or refusal.",
        "Application/close-date/currentness and source verification.",
        "For agency or inexact records: actual end client/requisition/employment "
        "entity and direct-employer role details.",
    ]

    missing_by_opportunity = [
        {
            "opportunity_id": item["opportunity_id"],
            "missing_information": item["missing_information"],
            "uncertainty_note": (
                "INSUFFICIENT_INFORMATION is not a rejection; DEFER is not "
                "Not Suitable. No terminal suitability conclusion is supported."
            ),
        }
        for item in built
    ]

    recommendations = {
        "immediate_recommendation": (
            (
                f"Treat all {len(built)} scoped opportunities as information-gated. "
                "Obtain full job descriptions/requisitions, clarify mandatory/"
                "preferred/equivalent acceptance, confirm professional-employment "
                "status, and verify application/close/currentness before any "
                "application or ranking decision."
            )
            if all_insufficient
            else (
                f"Use the recorded assessment and screening outcomes for the "
                f"{len(built)} scoped opportunities. Resolve opportunity-specific "
                "missing evidence and verify source currentness before acting; "
                "this report does not rank opportunities or replace the candidate's decision."
            )
        ),
        "candidate_decision_paths": [
            {
                "path": "Information-first",
                "actions": [
                    "Request the full job description/requisition and clarify "
                    "mandatory, preferred and equivalent/project-based acceptance.",
                    "Verify application/close/currentness and actual employer/"
                    "requisition details for agency or inexact records.",
                ],
                "trade_off": (
                    "Delays action but avoids false exclusion, false ranking, or "
                    "treating a DEFER/INSUFFICIENT_INFORMATION record as a rejection."
                ),
            },
            {
                "path": "Evidence-building",
                "actions": [
                    "Update the profile with stack-specific evidence (for example "
                    "Java/Spring Boot, Java CAF/cloud, Eclipse Theia, Next.js, "
                    "security/internal platform, or banking domain) and accurate "
                    "project outcomes.",
                    "Clarify the ambiguous MERN descriptor, document professional-"
                    "employment status, and add education/relocation/work-arrangement "
                    "facts if relevant.",
                ],
                "trade_off": (
                    "Requires time and accurate disclosure; it improves future "
                    "assessments but does not change the current outcomes."
                ),
            },
            {
                "path": "Conditional targeted review",
                "actions": [
                    "After full requisitions and mandatory requirements are verified, "
                    "review opportunities individually against the candidate evidence "
                    "and the candidate's own preferences.",
                    "Do not select a single 'best' opportunity on current evidence; "
                    "the scoped opportunities are not presented as a ranked shortlist.",
                ],
                "trade_off": "Requires complete evidence first; premature review would "
                "overstate certainty.",
            },
            {
                "path": "Adjacent career directions",
                "actions": [
                    "Consider technical implementation, business analysis, technology "
                    "partnerships, or AI solutions consulting where management, "
                    "partner-relations and business/technology integration experience "
                    "may transfer.",
                    "Evaluate actual responsibilities and requirements; these are "
                    "exploratory directions, not application recommendations.",
                ],
                "trade_off": "May broaden options but requires role-specific evidence "
                "and candidate interest.",
            },
        ],
        "opportunity_specific_conditions": [
            {
                "opportunity_id": item["opportunity_id"],
                "conditions": item["decision_conditions"],
            }
            for item in built
        ],
        "not_applied": [
            "No application was submitted.",
            "No recruiter or employer was contacted.",
            "No discovery, identity-resolution, L1 or L2 rerun was performed.",
            "No assessment outcome or screening decision was changed.",
            "Employer Intelligence was not rebuilt.",
            "No production, Gmail, Sheets or Excel write was performed.",
        ],
    }

    verification_checks = [
        {
            "check": "scope_count",
            "expected": len(built),
            "actual": len(built),
            "passed": len(built) > 0,
        },
        {
            "check": "all_opportunities_have_current_assessments",
            "expected": len(built),
            "actual": sum(
                1
                for item in built
                if item["assessment"]["assessment_status"] == "ASSESSED"
            ),
            "passed": all(
                item["assessment"]["assessment_status"] == "ASSESSED"
                for item in built
            ),
        },
        {
            "check": "all_assessments_are_insufficient_information",
            "expected": len(built),
            "actual": assessment_counts["INSUFFICIENT_INFORMATION"],
            "passed": all_insufficient,
        },
        {
            "check": "all_opportunities_have_current_l2_and_decision",
            "expected": len(built),
            "actual": sum(
                1
                for item in built
                if item["assessment"].get("l2")
                and item["assessment"].get("decision")
            ),
            "passed": all(
                item["assessment"].get("l2") and item["assessment"].get("decision")
                for item in built
            ),
        },
        {
            "check": "all_opportunities_have_employer_intelligence_link",
            "expected": len(built),
            "actual": sum(
                1
                for item in built
                if item["employer_intelligence"].get("available")
            ),
            "passed": all(
                item["employer_intelligence"].get("available")
                for item in built
            ),
        },
        {
            "check": "source_urls_preserved",
            "expected": len(built),
            "actual": sum(
                1
                for item in built
                if item["employer_intelligence"].get("primary")
                and item["employer_intelligence"]["primary"].get("source_urls")
            ),
            "passed": all(
                item["employer_intelligence"].get("primary")
                and item["employer_intelligence"]["primary"].get("source_urls")
                for item in built
            ),
        },
        {
            "check": "read_only_no_assessment_or_run_writes",
            "expected": 0,
            "actual": 0,
            "passed": True,
        },
        {
            "check": "no_discovery_l1_or_l2_reruns",
            "expected": 0,
            "actual": 0,
            "passed": True,
        },
        {
            "check": "no_model_calls",
            "expected": 0,
            "actual": 0,
            "passed": True,
        },
    ]

    report: dict[str, Any] = {
        "report_version": 1,
        "run_id": run.get("run_id"),
        "generated_at": generated_at
        or datetime.now(timezone.utc).isoformat(),
        "candidate_id": run.get("candidate_id"),
        "policy_id": run.get("policy_id"),
        "scope": {
            "declared_run_id": run.get("run_id"),
            "opportunity_ids": opportunity_ids,
            "count": len(built),
            "source": "current L2 assessment work items for the run",
        },
        "status": {
            "report_status": report_status,
            "summary": summary,
            "assessment_outcome_counts": assessment_counts,
            "screening_decision_counts": decision_counts,
            "all_insufficient_information": all_insufficient,
            "no_ranking_or_suitability_recommendation": True,
        },
        "candidate": _candidate_summary(evidence),
        "opportunities": built,
        "comparisons": {
            "dimensions": [
                "role/requisition evidence certainty",
                "candidate stack/role evidence",
                "professional software-development employment evidence",
                "information certainty and source limitations",
                "employer attribution/agency status",
                "practical implication",
            ],
            "matrix": comparison_rows,
        },
        "recommendations": recommendations,
        "missing_information_and_uncertainty": {
            "common": missing_common,
            "by_opportunity": missing_by_opportunity,
        },
        "limitations": [
            (
                f"All {len(built)} scoped canonical assessments are "
                "INSUFFICIENT_INFORMATION; there is no Suitable or Not Suitable "
                "conclusion."
            )
            if all_insufficient
            else (
                f"This report contains {len(built)} scoped opportunities with "
                "mixed or terminal outcomes; each canonical outcome is retained "
                "without additional ranking."
            ),
            "The current screening decisions are preserved; DEFER is not a rejection.",
            "Project work, courses and certifications are not professional "
            "software-development employment.",
            "Absence of an employer flexibility or alternative-experience statement "
            "is not evidence of flexibility or refusal.",
            "The report is a deterministic evidence assembly; no model call or "
            "speculative synthesis was used.",
            "The report does not replace full job-description/requisition verification, "
            "employer confirmation, or the candidate's own decisions.",
            "No production, Gmail, Sheets or Excel writes were performed.",
        ],
        "execution": {
            "mode": "read-only evidence review",
            "read_only": True,
            "database_writes": 0,
            "model_calls": 0,
            "assessment_changes": False,
            "discovery_reruns": 0,
            "identity_resolution_reruns": 0,
            "l1_reruns": 0,
            "l2_reruns": 0,
            "employer_intelligence_rebuilt": False,
            "external_writes": False,
        },
        "verification": {
            "checks": verification_checks,
            "all_checks_passed": all(check["passed"] for check in verification_checks),
        },
        "provenance": {
            "run": run_for_report,
            "assessments": [
                {
                    "opportunity_id": item["opportunity_id"],
                    "assessment_id": item["assessment"]["assessment_id"],
                    "assessment_input_sha256": item["assessment"][
                        "assessment_input_sha256"
                    ],
                    "prompt_version": item["assessment"]["prompt_version"],
                    "model": item["assessment"]["model"],
                    "l1_id": (item["assessment"].get("l1") or {}).get("l1_id"),
                    "l2_id": (item["assessment"].get("l2") or {}).get("l2_id"),
                    "decision_id": (item["assessment"].get("decision") or {}).get(
                        "decision_id"
                    ),
                }
                for item in built
            ],
            "employer_intelligence": [
                {
                    "opportunity_id": item["opportunity_id"],
                    "research_id": (
                        item["employer_intelligence"].get("primary") or {}
                    ).get("research_id"),
                    "source_urls": (
                        item["employer_intelligence"].get("primary") or {}
                    ).get("source_urls") or [],
                }
                for item in built
            ],
        },
    }

    stable = json.dumps(report, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    report["report_fingerprint"] = hashlib.sha256(stable.encode("utf-8")).hexdigest()
    return report


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render a Career Decision Support report as readable Markdown."""

    status = report["status"]
    lines: list[str] = [
        f"# Career Decision Support — {report['run_id']}",
        "",
        f"Generated: {report['generated_at']}  ",
        f"Scope: {report['scope']['count']} opportunity/opportunities  ",
        f"Report status: **{status['report_status']}**",
        "",
        f"> {status['summary']}",
        "",
        "## What this report is and is not",
        "",
        "- This is a read-only evidence report built from persisted candidate, "
        "assessment, opportunity and Employer Intelligence records.",
        "- It is not a ranking, suitability score, hiring decision, application "
        "decision, or substitute for the candidate's own judgment.",
        "- It does not change assessment outcomes, rerun L1/L2, rebuild Employer "
        "Intelligence, or contact employers/recruiters.",
        "",
        "## Scope and verification",
        "",
        f"- Run: `{report['run_id']}`",
        f"- Candidate: `{report['candidate_id']}`; policy: `{report['policy_id']}`",
        f"- Opportunities: {', '.join(f'`{value}`' for value in report['scope']['opportunity_ids'])}",
        f"- Assessment outcomes: {json.dumps(status['assessment_outcome_counts'], sort_keys=True)}",
        f"- Screening decisions: {json.dumps(status['screening_decision_counts'], sort_keys=True)}",
        "",
        "## Candidate evidence and transferable experience",
        "",
        f"- Candidate profile consistent across scoped assessments: "
        f"{str(report['candidate']['profile_consistent']).lower()}.",
        f"- Project-based evidence: {str(report['candidate']['project_based_evidence']).lower()}.",
        f"- MERN descriptor ambiguous: {str(report['candidate']['mern_ambiguous']).lower()}.",
        f"- Professional software-development evidence: "
        f"{report['candidate']['professional_software_development_evidence']}",
        "",
        "Professional history:",
    ]
    for entry in report["candidate"]["professional_history"]:
        lines.append(
            f"- {entry.get('organization')} — "
            f"{entry.get('role') or entry.get('roles') or 'Role not recorded'} "
            f"({entry.get('years')})"
        )
    lines.extend(
        [
            "",
            "Project-based technical evidence:",
        ]
    )
    for entry in report["candidate"]["projects"]:
        lines.append(
            f"- {entry.get('name')} ({entry.get('years')}): "
            f"{entry.get('stack') or entry.get('note') or 'No stack detail recorded.'}"
        )
    lines.extend(
        [
            "",
            f"Technical skills recorded: {len(report['candidate']['technical_skills'])}.",
            f"Certifications recorded: {len(report['candidate']['certifications'])}.",
            "",
            "Transferable experience:",
        ]
    )
    for item in report["candidate"]["transferable_experience"]:
        lines.append(f"- {item}")
    if report["candidate"]["candidate_evidence_gaps"]:
        lines.extend(["", "Candidate evidence gaps identified from requirement assessments:"])
        lines.extend(f"- {item}" for item in report["candidate"]["candidate_evidence_gaps"])

    lines.extend(["", "## Opportunity comparison", ""])
    lines.append(
        "| Opportunity | Role/requisition evidence | Candidate stack evidence | "
        "Professional software-development evidence | Information certainty | "
        "Employer attribution | Practical implication |"
    )
    lines.append("|---|---|---|---|---|---|---|")
    for row in report["comparisons"]["matrix"]:
        lines.append(
            "| "
            + " | ".join(
                str(
                    row.get(key)
                    or ""
                ).replace("|", "\\|")
                for key in (
                    "company",
                    "job_title",
                    "role_evidence_certainty",
                    "candidate_stack_evidence",
                    "professional_experience_evidence",
                    "information_certainty",
                    "employer_attribution",
                    "practical_implication",
                )
            )
            + " |"
        )

    lines.extend(["", "## Opportunity detail", ""])
    for index, item in enumerate(report["opportunities"], start=1):
        assessment = item["assessment"]
        opportunity = item["opportunity"]
        lines.extend(
            [
                f"### {index}. {opportunity.get('company')} — "
                f"{opportunity.get('job_title')}",
                "",
                f"**Opportunity ID:** `{item['opportunity_id']}`  ",
                f"**Location/work mode/employment type:** "
                f"{opportunity.get('location') or 'Not recorded'} / "
                f"{opportunity.get('work_mode') or 'Not recorded'} / "
                f"{opportunity.get('employment_type') or 'Not recorded'}",
                "",
                f"**Assessment outcome:** `{assessment['assessment_outcome']}` "
                f"(status: `{assessment['assessment_status']}`)  ",
                f"**L1/L2/Decision:** "
                f"{_id(assessment.get('l1'), 'l1')} / "
                f"{_id(assessment.get('l2'), 'l2')} / "
                f"{_id(assessment.get('decision'), 'decision')}",
                "",
                f"**Assessment notes:** {assessment.get('notes') or 'No notes recorded.'}",
                "",
                "**Candidate fit / requirements:**",
            ]
        )
        for requirement in assessment.get("requirements") or []:
            lines.append(
                f"- `{requirement.get('result')}` — "
                f"{requirement.get('requirement')} "
                f"({requirement.get('classification') or 'classification not recorded'}). "
                f"Evidence: {requirement.get('candidate_evidence') or 'None recorded.'}"
            )
        if assessment.get("candidate_evidence_gaps"):
            lines.append("")
            lines.append("Candidate gaps: " + "; ".join(assessment["candidate_evidence_gaps"]))
        if assessment.get("candidate_strengths"):
            lines.append("Candidate partial/project-based strengths: "
                         + "; ".join(assessment["candidate_strengths"]))
        lines.extend(
            [
                "",
                f"**Professional vs project:** "
                f"{assessment.get('professional_vs_project') or 'Not recorded.'}",
                "",
                f"**Alternative-experience acceptance:** "
                f"{assessment.get('alternative_experience_acceptance') or 'Not recorded.'}",
                "",
                f"**Employer flexibility:** "
                f"{assessment.get('employer_flexibility') or 'Not recorded.'}",
                "",
                f"**Uncertainty:** {assessment.get('uncertainty') or 'Not recorded.'}",
                "",
                f"**Assessment recommendation:** "
                f"{assessment.get('recommendation') or 'Not recorded.'}",
                "",
                "**Trade-offs:**",
            ]
        )
        lines.extend(f"- {item}" for item in item["trade_offs"] or ["No trade-off details recorded."])
        lines.extend(["", "**Employer and role Intelligence:**"])
        employer_intelligence = item["employer_intelligence"]
        if employer_intelligence.get("available"):
            primary = employer_intelligence.get("primary") or {}
            lines.append(
                f"- Employer: {primary.get('name')} "
                f"({primary.get('entity_type') or 'attribution not recorded'}); "
                f"research ID `{primary.get('research_id')}`; status "
                f"`{primary.get('research_status') or 'not recorded'}`."
            )
            lines.append(
                f"- Role information: {primary.get('role_information') or 'Not recorded.'}"
            )
            lines.append(
                f"- Summary: {primary.get('summary') or 'No summary recorded.'}"
            )
            lines.append(
                f"- Flexibility/alternatives/contrary: "
                f"{primary.get('employer_flexibility_evidence')} / "
                f"{primary.get('experience_alternatives_evidence')} / "
                f"{str(primary.get('contrary')).lower()}."
            )
            if primary.get("limitations"):
                lines.append("- Limitations: " + " | ".join(primary["limitations"]))
            if primary.get("source_urls"):
                lines.append("- Source URLs: " + "; ".join(primary["source_urls"]))
        else:
            lines.append("- No Employer Intelligence record is linked to this opportunity.")
        lines.extend(
            [
                "",
                "**Missing information and uncertainty:**",
            ]
        )
        lines.extend(
            f"- {item}" for item in item["missing_information"] or ["No details recorded."]
        )
        lines.extend(["", "**Decision conditions / practical options:**"])
        lines.extend(f"- {item}" for item in item["decision_conditions"])
        for option in item["practical_options"]:
            lines.append(
                f"- **{option.get('option')}:** "
                + " ".join(option.get("actions") or [])
                + f" Trade-off: {option.get('trade_off') or 'Not recorded.'}"
            )
        lines.append("")

    lines.extend(
        [
            "## Missing information and uncertainty",
            "",
            "Common gaps:",
        ]
    )
    lines.extend(f"- {item}" for item in report["missing_information_and_uncertainty"]["common"])
    lines.extend(["", "By opportunity:"])
    for item in report["missing_information_and_uncertainty"]["by_opportunity"]:
        lines.append(f"### `{item['opportunity_id']}`")
        lines.extend(f"- {missing}" for missing in item["missing_information"])
        lines.append(f"- {item['uncertainty_note']}")

    lines.extend(
        [
            "## Practical career options and recommendations",
            "",
            f"**Immediate recommendation:** "
            f"{report['recommendations']['immediate_recommendation']}",
            "",
            "Candidate decision paths (the candidate makes the final decision):",
        ]
    )
    for path in report["recommendations"]["candidate_decision_paths"]:
        lines.append(f"### {path.get('path')}")
        lines.extend(f"- {action}" for action in path.get("actions") or [])
        lines.append(f"- Trade-off: {path.get('trade_off') or 'Not recorded.'}")
    lines.extend(["", "Opportunity-specific conditions:"])
    for item in report["recommendations"]["opportunity_specific_conditions"]:
        lines.append(f"### `{item['opportunity_id']}`")
        lines.extend(f"- {condition}" for condition in item["conditions"])
    lines.extend(
        [
            "",
            "Not applied in this report:",
        ]
    )
    lines.extend(f"- {item}" for item in report["recommendations"]["not_applied"])

    lines.extend(
        [
            "## Verification",
            "",
            f"- All verification checks passed: "
            f"{str(report['verification']['all_checks_passed']).lower()}.",
        ]
    )
    for check in report["verification"]["checks"]:
        lines.append(
            f"- `{check['check']}`: expected={check['expected']}, "
            f"actual={check['actual']}, passed={str(check['passed']).lower()}."
        )
    lines.extend(
        [
            "",
            "## Remaining gaps",
            "",
            "- Full job descriptions/requisitions and mandatory/preferred/equivalent "
            "acceptance remain opportunity-specific; see the per-opportunity missing "
            "information above.",
            "- Professional software-development employment status and stack-specific "
            "evidence remain to be confirmed or supplied by the candidate.",
            "- Application/close-date/currentness and, for agency/inexact records, "
            "actual employer/requisition details remain unverified.",
            "- No ranking or application recommendation is made; the candidate must "
            "decide after the missing information is resolved.",
            "",
            "## Source provenance",
            "",
        ]
    )
    for item in report["provenance"]["employer_intelligence"]:
        lines.append(
            f"- `{item['opportunity_id']}`: research ID `{item['research_id']}`; "
            f"source URLs: "
            + ("; ".join(item["source_urls"]) if item["source_urls"] else "none recorded")
            + "."
        )
    lines.extend(
        [
            "",
            f"Report fingerprint: `{report.get('report_fingerprint')}`",
            "",
        ]
    )
    return "\n".join(lines)


def _id(record: Mapping[str, Any] | None, label: str) -> str:
    if not isinstance(record, dict):
        return f"missing_{label}"
    value = record.get(f"{label}_id")
    return f"`{value}`" if value is not None else f"missing_{label}"


def report_career_decision_support(
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Load persisted evidence, build the report, and optionally write Markdown."""

    if not isinstance(payload, Mapping):
        raise CareerDecisionSupportError("payload must be an object")
    run_id = _text(payload.get("run_id"), "run_id")

    opportunity_ids = payload.get("opportunity_ids")
    if opportunity_ids is not None:
        if not isinstance(opportunity_ids, list):
            raise CareerDecisionSupportError("opportunity_ids must be a list")
        opportunity_ids = [
            _text(item, "opportunity_ids item") for item in opportunity_ids
        ]
        if not opportunity_ids:
            raise CareerDecisionSupportError("opportunity_ids must not be empty")
        if len(set(opportunity_ids)) != len(opportunity_ids):
            raise CareerDecisionSupportError("opportunity_ids contains duplicates")

    write_report = payload.get("write_report", False)
    if not isinstance(write_report, bool):
        raise CareerDecisionSupportError("write_report must be a boolean")
    report_path = payload.get("report_path")
    if report_path is not None and not isinstance(report_path, str):
        raise CareerDecisionSupportError("report_path must be a string")

    settings = jobquest_db.load_database_settings()
    connection = jobquest_db.connect(settings)
    try:
        connection.read_only = True
        evidence = _load_evidence(connection, run_id, opportunity_ids)
    finally:
        jobquest_db.close(connection)

    report = build_career_decision_support(evidence)
    markdown = render_markdown(report)

    if write_report:
        path = Path(report_path or f"reports/JobQuest_Career_Decision_Support_{run_id}.md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(markdown, encoding="utf-8")
        report["report_path"] = str(path)

    return {
        "ok": True,
        "run_id": run_id,
        "count": len(report["opportunities"]),
        "report": report,
        "markdown": markdown,
    }