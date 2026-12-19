"""Preliminary/final evaluation schema, matrix mapping, recommendation, ranking.

The matrix is deterministic and contains no numerical scores. A mandatory
eligibility barrier is a separate, explicitly evidenced override.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence


TECH_CATEGORIES = {"Strong", "Moderate", "Weak", "Insufficient Evidence"}
EXPERIENCE_CATEGORIES = {"Strong", "Moderate", "Weak", "Insufficient Evidence"}
OVERALL_SUITABILITY = {
    "Strong Match",
    "Potential Match",
    "Weak Match",
    "Insufficient Evidence",
    "Not Suitable",
}
RECOMMENDATIONS = {
    "Recommended",
    "Further Review",
    "Not Recommended",
    "Not Established",
}
EXPERIENCE_FLEXIBILITY = {
    "Confirmed Flexible",
    "Potentially Flexible",
    "Not Established",
}
EMPLOYER_ATTRIBUTION = {
    "Direct employer",
    "Recruitment agency",
    "Job-board publisher",
    "End client",
    "Unknown",
}
FINALIZATION_STATUSES = {
    "NOT_REQUIRED",
    "PENDING_RESEARCH",
    "PENDING_VERIFICATION",
    "BLOCKED",
    "FINALIZED",
    "NO_ENRICHMENT_NEEDED",
}
CONFIDENCE_VALUES = {"High", "Medium", "Low"}

PROHIBITED_REASON_CODES = {
    "experience_mismatch",
    "senior_title",
    "lead_title",
    "architect_title",
    "missing_technology",
    "missing_skill",
    "missing_salary",
    "incomplete_description",
    "ambiguous_description",
    "title_keyword_match",
    "preferred_requirement",
    "ambiguous_requirement",
    "numerical_years_mismatch",
}

MATRIX: dict[tuple[str, str], str] = {
    ("Strong", "Strong"): "Strong Match",
    ("Strong", "Moderate"): "Potential Match",
    ("Strong", "Weak"): "Weak Match",
    ("Strong", "Insufficient Evidence"): "Insufficient Evidence",
    ("Moderate", "Strong"): "Potential Match",
    ("Moderate", "Moderate"): "Potential Match",
    ("Moderate", "Weak"): "Weak Match",
    ("Moderate", "Insufficient Evidence"): "Insufficient Evidence",
    ("Weak", "Strong"): "Weak Match",
    ("Weak", "Moderate"): "Weak Match",
    ("Weak", "Weak"): "Weak Match",
    ("Weak", "Insufficient Evidence"): "Insufficient Evidence",
    (
        "Insufficient Evidence",
        "Strong",
    ): "Insufficient Evidence",
    (
        "Insufficient Evidence",
        "Moderate",
    ): "Insufficient Evidence",
    (
        "Insufficient Evidence",
        "Weak",
    ): "Insufficient Evidence",
    (
        "Insufficient Evidence",
        "Insufficient Evidence",
    ): "Insufficient Evidence",
}

RECOMMENDATION_BY_SUITABILITY = {
    "Strong Match": "Recommended",
    "Potential Match": "Further Review",
    "Weak Match": "Further Review",
    "Insufficient Evidence": "Further Review",
    "Not Suitable": "Not Recommended",
}


class EvaluationError(ValueError):
    """Raised when an evaluation violates the frozen taxonomy."""


def matrix_lookup(
    technical_alignment: str,
    experience_eligibility: str,
    *,
    mandatory_barrier: bool = False,
) -> str:
    """Return the approved matrix cell, or Not Suitable for a barrier."""

    if technical_alignment not in TECH_CATEGORIES:
        raise EvaluationError(
            f"invalid technical alignment: {technical_alignment!r}"
        )
    if experience_eligibility not in EXPERIENCE_CATEGORIES:
        raise EvaluationError(
            "invalid experience eligibility: "
            f"{experience_eligibility!r}"
        )
    if mandatory_barrier:
        return "Not Suitable"
    return MATRIX[(technical_alignment, experience_eligibility)]


def derive_recommendation(overall_suitability: str) -> str:
    try:
        return RECOMMENDATION_BY_SUITABILITY[overall_suitability]
    except KeyError as exc:
        raise EvaluationError(
            f"invalid overall suitability: {overall_suitability!r}"
        ) from exc


def _normalise_codes(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        return [str(item) for item in value if str(item).strip()]
    return [str(value)] if str(value).strip() else []


def validate_evaluation_payload(
    payload: Mapping[str, Any],
    *,
    stage: str = "FINAL",
    allow_not_established: bool = False,
) -> dict[str, Any]:
    """Validate an evaluation payload and return a normalized copy."""

    if not isinstance(payload, Mapping):
        raise EvaluationError("evaluation must be an object")
    if stage not in {"PRELIMINARY", "FINAL"}:
        raise EvaluationError(f"invalid evaluation stage: {stage!r}")

    technical = str(payload.get("technical_alignment") or "")
    experience = str(payload.get("experience_eligibility") or "")
    overall = str(payload.get("overall_suitability") or "")
    recommendation = str(payload.get("recommendation") or "")
    confidence = str(payload.get("confidence") or "")
    flexibility = str(payload.get("experience_flexibility") or "")
    attribution = str(payload.get("employer_attribution") or "")

    if technical not in TECH_CATEGORIES:
        raise EvaluationError(f"invalid technical alignment: {technical!r}")
    if experience not in EXPERIENCE_CATEGORIES:
        raise EvaluationError(
            f"invalid experience eligibility: {experience!r}"
        )
    if overall not in OVERALL_SUITABILITY:
        raise EvaluationError(f"invalid overall suitability: {overall!r}")
    if recommendation not in RECOMMENDATIONS:
        raise EvaluationError(f"invalid recommendation: {recommendation!r}")
    if confidence not in CONFIDENCE_VALUES:
        raise EvaluationError(f"invalid confidence: {confidence!r}")
    if flexibility not in EXPERIENCE_FLEXIBILITY:
        raise EvaluationError(
            f"invalid experience flexibility: {flexibility!r}"
        )
    if attribution not in EMPLOYER_ATTRIBUTION:
        raise EvaluationError(
            f"invalid employer attribution: {attribution!r}"
        )

    barrier = payload.get("mandatory_barrier", False)
    if not isinstance(barrier, bool):
        raise EvaluationError("mandatory_barrier must be a boolean")
    expected_overall = matrix_lookup(
        technical,
        experience,
        mandatory_barrier=barrier,
    )
    if overall != expected_overall:
        raise EvaluationError(
            f"overall suitability {overall!r} does not match the approved "
            f"matrix for {technical}/{experience} (expected {expected_overall!r})"
        )

    expected_recommendation = derive_recommendation(overall)
    if recommendation != expected_recommendation:
        if (
            allow_not_established
            and recommendation == "Not Established"
            and stage == "PRELIMINARY"
        ):
            pass
        else:
            raise EvaluationError(
                f"recommendation {recommendation!r} does not match overall "
                f"suitability {overall!r} (expected {expected_recommendation!r})"
            )

    if barrier:
        if not payload.get("barrier_evidence"):
            raise EvaluationError(
                "mandatory barrier requires barrier_evidence"
            )
        if str(payload.get("barrier_confidence") or "") not in CONFIDENCE_VALUES:
            raise EvaluationError(
                "mandatory barrier requires barrier_confidence"
            )

    codes = _normalise_codes(
        payload.get("reason_codes")
        or payload.get("prohibited_reason_codes")
    )
    prohibited = [code for code in codes if code in PROHIBITED_REASON_CODES]
    if prohibited:
        raise EvaluationError(
            f"prohibited evaluation reason(s): {prohibited}"
        )

    evidence = payload.get("evidence")
    if not isinstance(evidence, Mapping):
        raise EvaluationError("evaluation evidence must be an object")

    return {
        "technical_alignment": technical,
        "experience_eligibility": experience,
        "overall_suitability": overall,
        "recommendation": recommendation,
        "confidence": confidence,
        "experience_flexibility": flexibility,
        "employer_attribution": attribution,
        "mandatory_barrier": barrier,
        "barrier_evidence": payload.get("barrier_evidence") or {},
        "barrier_confidence": payload.get("barrier_confidence") or "",
        "reason_codes": codes,
        "evidence": dict(evidence),
        "stage": stage,
    }


@dataclass
class EvaluationRecord:
    opportunity_id: str
    candidate_id: str
    policy_id: str
    stage: str
    version: int
    technical_alignment: str
    experience_eligibility: str
    overall_suitability: str
    recommendation: str
    confidence: str
    experience_flexibility: str
    employer_attribution: str
    evidence: dict[str, Any] = field(default_factory=dict)
    reason_codes: list[str] = field(default_factory=list)
    mandatory_barrier: bool = False
    barrier_evidence: dict[str, Any] = field(default_factory=dict)
    barrier_confidence: str = ""
    professional_summary: str = ""
    project_summary: str = ""
    explanation: str = ""
    key_gaps: str = ""
    finalization_status: str = "NOT_REQUIRED"
    supersedes_id: int | None = None
    superseded_by: int | None = None
    is_current: bool = True
    is_final: bool = False
    status: str = "complete"
    evaluated_at: str = ""
    id: int | None = None

    def __post_init__(self) -> None:
        if self.stage not in {"PRELIMINARY", "FINAL"}:
            raise EvaluationError(f"invalid evaluation stage: {self.stage}")
        if self.finalization_status not in FINALIZATION_STATUSES:
            raise EvaluationError(
                f"invalid finalization status: {self.finalization_status!r}"
            )
        if self.stage == "FINAL" and self.finalization_status != "FINALIZED":
            raise EvaluationError(
                "a FINAL evaluation must have finalization_status FINALIZED"
            )
        if self.overall_suitability not in OVERALL_SUITABILITY:
            raise EvaluationError(
                f"invalid overall suitability: {self.overall_suitability!r}"
            )
        if self.recommendation not in RECOMMENDATIONS:
            raise EvaluationError(
                f"invalid recommendation: {self.recommendation!r}"
            )
        if self.confidence not in CONFIDENCE_VALUES:
            raise EvaluationError(
                f"invalid confidence: {self.confidence!r}"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "opportunity_id": self.opportunity_id,
            "candidate_id": self.candidate_id,
            "policy_id": self.policy_id,
            "stage": self.stage,
            "version": self.version,
            "is_current": self.is_current,
            "is_final": self.is_final,
            "finalization_status": self.finalization_status,
            "supersedes_id": self.supersedes_id,
            "technical_alignment": self.technical_alignment,
            "experience_eligibility": self.experience_eligibility,
            "overall_suitability": self.overall_suitability,
            "recommendation": self.recommendation,
            "confidence": self.confidence,
            "experience_flexibility": self.experience_flexibility,
            "employer_attribution": self.employer_attribution,
            "evidence": dict(self.evidence),
            "reason_codes": list(self.reason_codes),
            "mandatory_barrier": self.mandatory_barrier,
            "barrier_evidence": dict(self.barrier_evidence),
            "barrier_confidence": self.barrier_confidence,
            "professional_summary": self.professional_summary,
            "project_summary": self.project_summary,
            "explanation": self.explanation,
            "key_gaps": self.key_gaps,
            "superseded_by": self.superseded_by,
            "status": self.status,
            "evaluated_at": self.evaluated_at,
        }


def build_evaluation_record(
    payload: Mapping[str, Any],
    *,
    opportunity_id: str,
    candidate_id: str,
    policy_id: str,
    version: int,
    stage: str = "FINAL",
    finalization_status: str = "FINALIZED",
    supersedes_id: int | None = None,
    is_current: bool = True,
    is_final: bool | None = None,
) -> EvaluationRecord:
    normalized = validate_evaluation_payload(
        payload,
        stage=stage,
        allow_not_established=(stage == "PRELIMINARY"),
    )
    record = EvaluationRecord(
        opportunity_id=opportunity_id,
        candidate_id=candidate_id,
        policy_id=policy_id,
        stage=stage,
        version=version,
        technical_alignment=normalized["technical_alignment"],
        experience_eligibility=normalized["experience_eligibility"],
        overall_suitability=normalized["overall_suitability"],
        recommendation=normalized["recommendation"],
        confidence=normalized["confidence"],
        experience_flexibility=normalized["experience_flexibility"],
        employer_attribution=normalized["employer_attribution"],
        evidence=normalized["evidence"],
        reason_codes=normalized["reason_codes"],
        mandatory_barrier=normalized["mandatory_barrier"],
        barrier_evidence=normalized["barrier_evidence"],
        barrier_confidence=normalized["barrier_confidence"],
        professional_summary=str(payload.get("professional_summary") or ""),
        project_summary=str(payload.get("project_summary") or ""),
        explanation=str(payload.get("explanation") or ""),
        key_gaps=str(payload.get("key_gaps") or ""),
        finalization_status=finalization_status,
        supersedes_id=supersedes_id,
        is_current=is_current,
        is_final=(
            (stage == "FINAL")
            if is_final is None
            else bool(is_final)
        ),
        status="complete",
    )
    if not record.evaluated_at:
        record.evaluated_at = datetime.now(timezone.utc).isoformat()
    return record


def _tier_rank(suitability: str) -> int:
    return {
        "Strong Match": 0,
        "Potential Match": 1,
        "Weak Match": 2,
        "Insufficient Evidence": 3,
        "Not Suitable": 4,
    }.get(suitability, 9)


def _flexibility_rank(value: str) -> int:
    return {
        "Confirmed Flexible": 0,
        "Potentially Flexible": 1,
        "Not Established": 2,
    }.get(value, 3)


def _confidence_rank(value: str) -> int:
    return {"High": 0, "Medium": 1, "Low": 2}.get(value, 3)


def compute_rankings(
    records: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Rank final, non-Not-Suitable evaluations deterministically."""

    ranked: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, Mapping):
            continue
        if record.get("stage", "FINAL") != "FINAL":
            continue
        if record.get("finalization_status") != "FINALIZED":
            continue
        if record.get("is_final") is False:
            continue
        if record.get("overall_suitability") == "Not Suitable":
            continue
        ranked.append(dict(record))

    ranked.sort(
        key=lambda record: (
            _tier_rank(str(record.get("overall_suitability", ""))),
            _flexibility_rank(
                str(record.get("experience_flexibility", "Not Established"))
            ),
            _confidence_rank(str(record.get("confidence", "Low"))),
            str(record.get("opportunity_id", "")),
        )
    )

    output: list[dict[str, Any]] = []
    for rank, record in enumerate(ranked, start=1):
        basis = (
            "Overall Suitability tier; key-requirement experience flexibility; "
            "assessment confidence; opportunity_id"
        )
        output.append(
            {
                "rank": rank,
                "opportunity_id": record.get("opportunity_id", ""),
                "overall_suitability": record.get("overall_suitability", ""),
                "recommendation": record.get("recommendation", ""),
                "rank_basis": basis,
            }
        )
    return output
