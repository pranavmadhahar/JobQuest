"""PostgreSQL-to-Sheets v2 projection, count derivation, and checklist logic.

The functions are pure and offline. They preserve the approved 32/24 schemas,
the base 22/20 values, the Run History base-column blank rule, and the
authoritative counts in columns 23-24.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence


TRACKER_V2_HEADERS = [
    "Job ID",
    "Job Title",
    "Company",
    "Location",
    "Work Mode",
    "Employment Type",
    "Experience Required",
    "Key Skills",
    "Salary",
    "Job Source(s)",
    "Job URL",
    "URL Verification Status",
    "Date Discovered",
    "Suitability",
    "Confidence",
    "Experience Assessment",
    "Match Explanation",
    "Key Gaps",
    "Company Research",
    "Research Sources",
    "Application Status",
    "Notes",
    "Record Source",
    "Screening Outcome",
    "Screening Note",
    "Technical Alignment",
    "Experience Eligibility",
    "Overall Suitability",
    "Experience Flexibility",
    "Recommendation",
    "Employer Attribution",
    "Evaluation Status",
]

RUN_V2_HEADERS = [
    "Run ID",
    "Run Date",
    "Run Status",
    "Candidate Profile Version",
    "Sources Configured",
    "Sources Successfully Searched",
    "Sources With Errors",
    "Jobs Discovered",
    "Jobs Evaluated",
    "Good Potential",
    "Not Suitable",
    "Insufficient Information",
    "Excluded by Role Profile",
    "Jobs Recommended",
    "New Opportunities",
    "Previously Known Opportunities",
    "Google Sheets Status",
    "Gmail Status",
    "Errors and Limitations",
    "Run Summary",
    "Record State",
    "Coverage Summary",
    "Screening Counts",
    "Recommendation Counts",
]


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item).strip() for item in value if str(item).strip())
    return str(value).strip()


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _evaluation_summary(
    evaluation: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if not isinstance(evaluation, Mapping):
        return {}
    return dict(evaluation)


def _finalized(evaluation: Mapping[str, Any] | None) -> bool:
    return bool(
        isinstance(evaluation, Mapping)
        and evaluation.get("stage") == "FINAL"
        and evaluation.get("finalization_status") == "FINALIZED"
    )


def _evaluation_status(evaluation: Mapping[str, Any] | None) -> str:
    if not isinstance(evaluation, Mapping):
        return "Not Evaluated"
    if _finalized(evaluation):
        return "Final"
    stage = str(evaluation.get("stage") or "")
    status = str(evaluation.get("finalization_status") or "")
    if stage == "PRELIMINARY":
        return "Preliminary"
    if status == "PENDING_RESEARCH":
        return "Pending research/verification"
    if status == "PENDING_VERIFICATION":
        return "Pending research/verification"
    if status == "BLOCKED":
        return "Blocked"
    if status == "NO_ENRICHMENT_NEEDED":
        return "No enrichment needed"
    return "Not Evaluated"


def _url_display(verification: Mapping[str, Any] | None) -> str:
    if not isinstance(verification, Mapping):
        return "not_checked"
    job_url = str(verification.get("job_url") or "")
    if not job_url:
        return "not_provided"
    accessibility = str(verification.get("accessibility") or "unknown")
    activity = str(verification.get("listing_activity") or "unknown")
    destination = str(
        verification.get("application_destination") or "unknown"
    )

    if accessibility == "not_checked":
        return "not_checked"
    if accessibility == "not_provided":
        return "not_provided"
    if accessibility == "blocked_or_challenged":
        return "blocked_or_challenged"
    if accessibility == "inaccessible":
        return "inaccessible"

    if activity == "active" and destination == "verified_accepting":
        return "verified"
    if activity == "inactive" or destination == "not_accepting_or_closed":
        return "unavailable"
    return "available_but_not_verified"


def _screening_note(
    screening: Mapping[str, Any] | None,
) -> str:
    if not isinstance(screening, Mapping):
        return "Not Evaluated"
    outcome = str(screening.get("final_outcome") or "")
    if outcome == "RETAIN":
        return "Retained for detailed evaluation"
    if outcome == "EXCLUDE":
        codes = screening.get("reason_codes") or []
        if codes:
            return "Excluded: " + ", ".join(str(code) for code in codes)
        return "Excluded"
    if outcome == "DEFER":
        return "Deferred: pending information"
    return "Not Evaluated"


def build_tracker_row_v2(
    opportunity: Mapping[str, Any],
    *,
    evaluation: Mapping[str, Any] | None = None,
    screening: Mapping[str, Any] | None = None,
    verification: Mapping[str, Any] | None = None,
    research: Mapping[str, Any] | None = None,
    record_source: str = "JobQuest",
    application_status: str = "Not Reviewed",
    notes: str = "",
) -> list[Any]:
    """Build one 32-column Tracker row for a new/current opportunity."""

    if not isinstance(opportunity, Mapping):
        raise ValueError("opportunity must be an object")

    if evaluation is None:
        # CLI raw inputs often carry final recommendation fields directly rather
        # than a full evaluation object. Promote only an explicit final status;
        # preliminary/absent data remains Not Established.
        raw_status = _text(
            opportunity.get("evaluation_status")
            or opportunity.get("Evaluation Status")
        ).lower()
        raw_recommendation = _text(
            opportunity.get("recommendation")
            or opportunity.get("Recommendation")
        )
        if raw_status in {"final", "finalized"} and raw_recommendation:
            evaluation = {
                "stage": "FINAL",
                "finalization_status": "FINALIZED",
                "recommendation": raw_recommendation,
                "technical_alignment": _text(
                    opportunity.get("technical_alignment")
                    or opportunity.get("Technical Alignment")
                )
                or "Not Evaluated",
                "experience_eligibility": _text(
                    opportunity.get("experience_eligibility")
                    or opportunity.get("Experience Eligibility")
                )
                or "Not Evaluated",
                "overall_suitability": _text(
                    opportunity.get("overall_suitability")
                    or opportunity.get("Overall Suitability")
                )
                or "Not Evaluated",
                "experience_flexibility": _text(
                    opportunity.get("experience_flexibility")
                    or opportunity.get("Experience Flexibility")
                )
                or "Not Established",
                "employer_attribution": _text(
                    opportunity.get("employer_attribution")
                    or opportunity.get("Employer Attribution")
                )
                or "Unknown",
                "confidence": _text(
                    opportunity.get("confidence")
                    or opportunity.get("Confidence")
                ),
                "reason_codes": opportunity.get("reason_codes", []),
                "evidence": {"basis": "raw_cli_input"},
            }

    evaluation = _evaluation_summary(evaluation)
    screening = _evaluation_summary(screening)
    verification = _evaluation_summary(verification)
    research = _evaluation_summary(research)

    final = _finalized(evaluation)
    status = _evaluation_status(evaluation)

    technical = (
        str(evaluation.get("technical_alignment") or "Not Evaluated")
        if evaluation
        else "Not Evaluated"
    )
    experience = (
        str(evaluation.get("experience_eligibility") or "Not Evaluated")
        if evaluation
        else "Not Evaluated"
    )
    overall = (
        str(evaluation.get("overall_suitability") or "Not Evaluated")
        if evaluation
        else "Not Evaluated"
    )
    flexibility = (
        str(evaluation.get("experience_flexibility") or "Not Established")
        if evaluation
        else "Not Established"
    )
    attribution = (
        str(evaluation.get("employer_attribution") or "Unknown")
        if evaluation
        else "Unknown"
    )
    recommendation = (
        str(evaluation.get("recommendation") or "Not Established")
        if final
        else "Not Established"
    )
    confidence = (
        str(evaluation.get("confidence") or "")
        if evaluation
        else ""
    )

    screening_outcome = str(
        (screening or {}).get("final_outcome") or "NOT_EVALUATED"
    )
    screening_sheet = {
        "RETAIN": "Retain",
        "EXCLUDE": "Exclude",
        "DEFER": "Defer",
        "NOT_EVALUATED": "Not Evaluated",
    }.get(screening_outcome, "Not Evaluated")

    research_findings = research.get("findings") if isinstance(research, Mapping) else None
    if isinstance(research_findings, Mapping):
        research_summary = _text(research_findings.get("summary") or research_findings.get("summary_text"))
        research_sources = _text(
            research_findings.get("sources")
            or research_findings.get("source_urls")
            or ""
        )
    elif isinstance(research, Mapping):
        research_summary = _text(research.get("summary") or research.get("company_research"))
        research_sources = _text(
            research.get("sources") or research.get("research_sources") or ""
        )
    else:
        research_summary = ""
        research_sources = ""

    tracker_suitability = (
        _text(evaluation.get("overall_suitability")) if final else ""
    ) or _text(
        opportunity.get("suitability")
        or opportunity.get("Suitability")
        or opportunity.get("legacy_suitability")
    )

    return [
        str(opportunity.get("opportunity_id") or opportunity.get("job_id") or ""),
        str(opportunity.get("job_title") or ""),
        str(opportunity.get("company") or ""),
        str(opportunity.get("location") or ""),
        str(opportunity.get("work_mode") or ""),
        str(opportunity.get("employment_type") or ""),
        str(opportunity.get("experience_required") or ""),
        _text(opportunity.get("key_skills")),
        str(opportunity.get("salary") or ""),
        _text(opportunity.get("job_sources") or opportunity.get("Job Source(s)") or ""),
        str(opportunity.get("canonical_url") or opportunity.get("job_url") or ""),
        _url_display(verification),
        str(opportunity.get("first_seen_at") or opportunity.get("date_discovered") or ""),
        tracker_suitability,
        confidence,
        _text(evaluation.get("experience_assessment") or evaluation.get("experience_summary") or experience),
        _text(evaluation.get("match_explanation") or evaluation.get("explanation") or overall),
        _text(evaluation.get("key_gaps") or ""),
        research_summary,
        research_sources,
        application_status or "Not Reviewed",
        notes or "",
        record_source or "JobQuest",
        screening_sheet,
        _screening_note(screening),
        technical,
        experience,
        overall,
        flexibility,
        recommendation,
        attribution,
        status,
    ]


def derive_screening_counts(
    decisions: Iterable[Mapping[str, Any]],
) -> dict[str, int]:
    retain = exclude = defer = not_evaluated = 0
    for decision in decisions:
        if not isinstance(decision, Mapping):
            continue
        outcome = str(decision.get("final_outcome") or "")
        if outcome == "RETAIN":
            retain += 1
        elif outcome == "EXCLUDE":
            exclude += 1
        elif outcome == "DEFER":
            defer += 1
        else:
            not_evaluated += 1
    return {
        "total": retain + exclude + defer + not_evaluated,
        "retain": retain,
        "exclude": exclude,
        "defer": defer,
        "not_evaluated": not_evaluated,
    }


def derive_recommendation_counts(
    evaluations: Iterable[Mapping[str, Any]],
) -> dict[str, int]:
    recommended = further = not_recommended = not_established = 0
    for evaluation in evaluations:
        if not isinstance(evaluation, Mapping):
            continue
        if evaluation.get("stage") != "FINAL":
            continue
        if evaluation.get("finalization_status") != "FINALIZED":
            continue
        recommendation = str(evaluation.get("recommendation") or "")
        if recommendation == "Recommended":
            recommended += 1
        elif recommendation == "Further Review":
            further += 1
        elif recommendation == "Not Recommended":
            not_recommended += 1
        else:
            not_established += 1
    return {
        "total": recommended + further + not_recommended + not_established,
        "recommended": recommended,
        "further_review": further,
        "not_recommended": not_recommended,
        "not_established": not_established,
    }


def derive_counts(
    decisions: Iterable[Mapping[str, Any]],
    evaluations: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    screening = derive_screening_counts(decisions)
    recommendations = derive_recommendation_counts(evaluations)
    return {
        "screening": screening,
        "recommendations": recommendations,
        "total_screening": screening["total"],
        "total_recommendations": recommendations["total"],
    }


def _counts_json(counts: Mapping[str, Any]) -> str:
    return _json(counts)


def build_run_row_v2(
    record: Mapping[str, Any],
    *,
    counts: Mapping[str, Any] | None = None,
    coverage_summary: str = "",
    google_sheets_status: str = "Not recorded",
    gmail_status: str = "Disabled",
    errors_and_limitations: str = "",
    run_summary: str = "",
) -> list[Any]:
    """Build one 24-column Run History row for a new/current run."""

    if not isinstance(record, Mapping):
        raise ValueError("run record must be an object")

    counts = dict(counts or {})
    screening = counts.get("screening") or {}
    recommendations = counts.get("recommendations") or {}

    def value(*names: str) -> Any:
        for name in names:
            if name in record and record[name] is not None:
                return record[name]
        return None

    return [
        value("run_id", "Run ID")
        or f"RUN-{_text(value('run_id')) or 'UNKNOWN'}",
        value("run_date", "Run Date") or "",
        (
            "Partial"
            if record.get("assessment_scope")
            and not record.get("assessment_complete")
            else value("run_status", "Run Status") or "Partial"
        ),
        value("candidate_profile_version", "Candidate Profile Version") or "",
        value("sources_configured", "Sources Configured") or "",
        value("sources_successfully_searched", "Sources Successfully Searched") or "",
        value("sources_with_errors", "Sources With Errors") or "",
        value("jobs_discovered", "Jobs Discovered") or "",
        value("jobs_evaluated", "Jobs Evaluated") or "",
        # Base columns 10-14 are intentionally blank for new runs. Their
        # historical vocabulary is not remapped and they are not count sources.
        "",
        "",
        "",
        "",
        "",
        value("new_opportunities", "New Opportunities") or "",
        value("previously_known_opportunities", "Previously Known Opportunities") or "",
        google_sheets_status or "Not recorded",
        gmail_status or "Disabled",
        errors_and_limitations or "",
        run_summary or "",
        "Current v2",
        coverage_summary or "",
        _counts_json(screening),
        _counts_json(recommendations),
    ]


def validate_counts(
    expected: Mapping[str, Any],
    actual: Mapping[str, Any],
) -> None:
    """Raise when projected counts differ from the authoritative counts."""

    expected_screening = dict(expected.get("screening") or {})
    actual_screening = dict(actual.get("screening") or {})
    for key, value in expected_screening.items():
        if actual_screening.get(key) != value:
            raise ValueError(
                f"screening count mismatch for {key}: "
                f"expected {value}, got {actual_screening.get(key)}"
            )

    expected_recommendations = dict(expected.get("recommendations") or {})
    actual_recommendations = dict(actual.get("recommendations") or {})
    for key, value in expected_recommendations.items():
        if actual_recommendations.get(key) != value:
            raise ValueError(
                f"recommendation count mismatch for {key}: "
                f"expected {value}, got {actual_recommendations.get(key)}"
            )


@dataclass
class ChecklistInputs:
    confirmed_opportunity_ids: list[str] = field(default_factory=list)
    raw_counts: dict[str, int] = field(default_factory=dict)
    material_unresolved_identity: bool = False
    missing_l1: list[str] = field(default_factory=list)
    missing_l2_for_passed: list[str] = field(default_factory=list)
    l1_not_evaluated_count: int = 0
    l1_review_required_count: int = 0
    l2_pending_count: int = 0
    missing_decisions: list[str] = field(default_factory=list)
    retain_missing_final_evaluation: list[str] = field(default_factory=list)
    mandatory_work_pending: bool = False
    mandatory_work_failed: bool = False
    optional_omission_recorded: bool = False
    checklist_failures: list[str] = field(default_factory=list)
    sheets_status: str = "Not recorded"
    gmail_status: str = "Disabled"
    failed_run: bool = False


def derive_run_status(inputs: ChecklistInputs) -> str:
    if inputs.failed_run:
        return "Failed"

    if inputs.checklist_failures:
        return "Partial"

    if inputs.material_unresolved_identity:
        return "Partial"

    if inputs.missing_l1:
        return "Partial"

    if inputs.l1_not_evaluated_count:
        # L1 NOT_EVALUATED is a separate coverage failure; it is not an L2
        # candidate and must not enter the L2 denominator.
        return "Partial"

    if inputs.missing_l2_for_passed:
        return "Partial"

    if inputs.missing_decisions:
        return "Partial"

    if inputs.retain_missing_final_evaluation:
        return "Partial"

    if inputs.mandatory_work_pending or inputs.mandatory_work_failed:
        return "Partial"

    if inputs.sheets_status not in {"OK", "Not recorded"}:
        return "Partial"

    if inputs.gmail_status in {
        "Uncertain",
        "Denied",
        "Blocked",
        "Needs review",
        "Misconfigured",
    }:
        return "Partial"

    return "Completed"


def run_checklist(inputs: ChecklistInputs) -> list[dict[str, Any]]:
    """Return a deterministic checklist with pass/fail records."""

    checks: list[dict[str, Any]] = []

    def add(check_id: str, passed: bool, message: str) -> None:
        checks.append(
            {
                "check_id": check_id,
                "status": "pass" if passed else "fail",
                "message": message,
            }
        )

    raw_total = int(inputs.raw_counts.get("raw_listings", 0))
    accounted = sum(
        int(inputs.raw_counts.get(key, 0))
        for key in ("linked", "ambiguous", "unidentified")
    )
    add(
        "raw_identity_accounting",
        raw_total == accounted,
        f"raw listings {raw_total} vs linked/ambiguous/unidentified {accounted}",
    )

    add(
        "material_unresolved_identity",
        not inputs.material_unresolved_identity,
        "no material unresolved identity work",
    )

    add(
        "l1_coverage",
        not inputs.missing_l1,
        f"missing L1: {len(inputs.missing_l1)}",
    )

    # L1 NOT_EVALUATED is a separate coverage failure and is not an L2
    # denominator member. It prevents Completed without entering L2.
    add(
        "l1_not_evaluated_coverage",
        inputs.l1_not_evaluated_count == 0,
        f"L1 NOT_EVALUATED count: {inputs.l1_not_evaluated_count}",
    )

    add(
        "l2_coverage_for_passed",
        not inputs.missing_l2_for_passed,
        f"missing L2 for L1=PASSED: {len(inputs.missing_l2_for_passed)}",
    )

    add(
        "one_current_final_decision",
        not inputs.missing_decisions,
        f"missing final decisions: {len(inputs.missing_decisions)}",
    )

    add(
        "retain_final_evaluation_completeness",
        not inputs.retain_missing_final_evaluation,
        f"Retain without completed final evaluation: "
        f"{len(inputs.retain_missing_final_evaluation)}",
    )

    add(
        "mandatory_triggered_work",
        not (inputs.mandatory_work_pending or inputs.mandatory_work_failed),
        "mandatory/triggered research/verification complete",
    )

    add(
        "optional_omission_recorded",
        True,
        "optional unchecked verification may be recorded without blocking",
    )

    add(
        "sheets_validation",
        inputs.sheets_status in {"OK", "Not recorded"},
        f"Sheets status: {inputs.sheets_status}",
    )

    add(
        "gmail_validation",
        inputs.gmail_status
        not in {"Uncertain", "Denied", "Blocked", "Needs review", "Misconfigured"},
        f"Gmail status: {inputs.gmail_status}",
    )

    add(
        "no_hard_checklist_failure",
        not inputs.checklist_failures,
        "; ".join(inputs.checklist_failures) or "no checklist failures",
    )

    return checks


def checklist_failures(checks: Sequence[Mapping[str, Any]]) -> list[str]:
    return [
        str(check.get("check_id", "check"))
        for check in checks
        if check.get("status") != "pass"
    ]
